"""실시간 데이터 검색 = Lakebase Search (GA on AWS) in the **search-only** Lakebase project (리드 결정).

Native pieces only — the app writes no search code beyond the SQL it assembles:
- the shared chunk Delta table (``kb_<b>_chunks``) + an ``embedding`` column (same embedding model service as the
  block, computed with ``ai_query`` offline) is synced into Postgres by a **synced table** (``kb_<b>_lb``) with
  ``type_overrides`` embedding → ``vector(n)`` and an ``extra_columns`` STORED_GENERATED
  ``search_tsv = to_tsvector('tokenizer_ext.tokenizer_korean', chunk_to_retrieve)`` (Korean morphology)
- indexes: ``lakebase_ann`` (vector, IVF + RaBitQ) and ``lakebase_bm25`` (BM25 over the tsvector)
- hybrid = both lists fused by RRF in one SQL statement; weight = ``retrieval.semantic_weight`` (섞는 비율)
- permission: the harness puts the caller's verified groups in the WHERE clause (``allowed_groups ?| groups``) — the
  model only supplies the question; no group → no query. Reranker: not available on this engine (R24 lock).
- query embedding: the caller's token → Unity Gateway embeddings (usage under the caller)

The Postgres connection uses the runtime's own identity (app SP) with a Lakebase OAuth credential
(``postgres.generate_database_credential``); ``psycopg`` is imported lazily.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

from harness.engines.base import IDENT, EngineBlock, require_groups
from harness.knowledge import Hit, Rewriter, finalize, find_codes, queries_for, retrieval_defaults, rrf

log = logging.getLogger(__name__)
RRF_K = 60
SELECT_COLS = ("chunk_id", "path", "doc_code", "doc_title", "chunk_position", "chunk_to_retrieve", "page_image")
DEFAULT_ENDPOINT = "projects/agent-studio-search/branches/production/endpoints/primary"


def qident(dotted: str) -> str:
    parts = dotted.split(".")
    if not 1 <= len(parts) <= 2 or not all(IDENT.match(p) for p in parts):
        raise ValueError(f"invalid Postgres identifier {dotted!r}")
    return ".".join(f'"{p}"' for p in parts)


def where_sql(block: EngineBlock, r: dict, groups: list[str], extra: dict | None = None) -> tuple[str, dict]:
    """ACL (always) + static filters + extra equality filters. Columns are validated identifiers; values are params."""
    acl = block.acl_column
    if not IDENT.match(acl):
        raise ValueError("invalid acl column")
    clauses, params = [f'"{acl}" ?| %(acl_groups)s'], {"acl_groups": groups}
    merged = {**(r.get("static_filters") or {}), **(extra or {})}
    for i, (col, val) in enumerate(sorted(merged.items())):
        if not IDENT.match(col) or col == acl:
            raise ValueError(f"invalid filter column {col!r}")
        vals = val if isinstance(val, list) else [val]
        if col == "chunk_position":
            clauses.append(f'"{col}" = ANY(%(f{i})s::int[])')
            params[f"f{i}"] = [int(v) for v in vals]
        else:
            clauses.append(f'"{col}"::text = ANY(%(f{i})s::text[])')
            params[f"f{i}"] = [str(v) for v in vals]
    return " AND ".join(clauses), params


def search_sql(block: EngineBlock, r: dict, mode: str, n: int, k: int, extra: dict | None = None,
               groups: list[str] | None = None) -> tuple[str, dict]:
    """One statement per query text: semantic list · keyword (BM25) list → RRF (weighted) → top ``k``.

    Params the caller fills: ``qvec`` (vector literal) for semantic, ``qtext`` for keyword."""
    t = qident(block.pg_table or "")
    where, params = where_sql(block, r, groups or [], extra)
    cols = ", ".join(f't."{c}"' for c in SELECT_COLS)
    w = r.get("semantic_weight")
    w = 0.5 if w is None else float(w)
    parts, fused = [], []
    if mode in ("hybrid", "ann"):
        parts.append(f"sem AS (SELECT chunk_id, row_number() OVER (ORDER BY embedding <=> %(qvec)s::vector) AS r "
                     f"FROM {t} WHERE {where} ORDER BY embedding <=> %(qvec)s::vector LIMIT %(n)s)")
        fused.append(("sem", w if mode == "hybrid" else 1.0))
    if mode in ("hybrid", "full_text"):
        bm = "search_tsv <@> to_bm25query(to_tsvector(%(cfg)s::regconfig, %(qtext)s), %(bm25)s::regclass)"
        parts.append(f"kw AS (SELECT chunk_id, row_number() OVER (ORDER BY {bm}) AS r FROM {t} "
                     f"WHERE {where} AND ({bm}) < 0 ORDER BY {bm} LIMIT %(n)s)")
        fused.append(("kw", (1 - w) if mode == "hybrid" else 1.0))
        params.update(cfg=block.text_config, bm25=block.pg_bm25_index)
    union = " UNION ".join(f"SELECT chunk_id FROM {name}" for name, _ in fused)
    score = " + ".join(f"coalesce({2 * wt:.6f} / ({RRF_K} + {name}.r), 0)" for name, wt in fused)
    joins = " ".join(f"LEFT JOIN {name} USING (chunk_id)" for name, _ in fused)
    sql = (f"WITH {', '.join(parts)} SELECT {cols}, ({score}) AS score FROM {t} t "
           f"JOIN ({union}) u USING (chunk_id) {joins} ORDER BY score DESC LIMIT %(k)s")
    params.update(n=int(n), k=int(k))
    return sql, params


def exact_sql(block: EngineBlock, r: dict, groups: list[str], extra: dict, k: int) -> tuple[str, dict]:
    """Code match · neighbours: plain filtered select (no ranking), ordered by position."""
    t = qident(block.pg_table or "")
    where, params = where_sql(block, r, groups, extra)
    cols = ", ".join(f'"{c}"' for c in SELECT_COLS)
    params["k"] = int(k)
    return f'SELECT {cols}, 1.0 AS score FROM {t} WHERE {where} ORDER BY path, chunk_position LIMIT %(k)s', params


def rows_to_hits(rows: list[tuple], block: EngineBlock, via: str) -> list[Hit]:
    out = []
    for row in rows:
        d = dict(zip((*SELECT_COLS, "score"), row))
        pos = d.get("chunk_position")
        out.append(Hit(chunk_id=str(d["chunk_id"]), text=str(d.get("chunk_to_retrieve") or ""), score=float(d["score"] or 0),
                       doc_code=d.get("doc_code"), doc_title=d.get("doc_title"), path=d.get("path"),
                       position=int(pos) if pos is not None else None, page_image=d.get("page_image") or None,
                       block=block.name, via=via))
    return out


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in v) + "]"


def gateway_embed(user_client, model: str, text: str, *, timeout: float = 30.0) -> list[float]:
    """Query embedding through Unity Gateway with the caller's identity (same model service as the block)."""
    r = user_client.api_client.do("POST", "/ai-gateway/mlflow/v1/embeddings", body={"model": model, "input": [text]})
    return list(r["data"][0]["embedding"])


class PgConnector:
    """Postgres connection to the search-only Lakebase project (runtime identity, OAuth credential ~1 h → refresh)."""

    def __init__(self, workspace_client_factory: Callable[[], Any], endpoint: str | None = None,
                 database: str | None = None, refresh_s: float = 1800.0) -> None:
        self._wf = workspace_client_factory
        self.endpoint = endpoint or os.environ.get("AS_SEARCH_LAKEBASE_ENDPOINT", DEFAULT_ENDPOINT)
        self.database = database or os.environ.get("AS_SEARCH_LAKEBASE_DATABASE", "databricks_postgres")
        self._refresh_s = refresh_s
        self._lock = threading.Lock()
        self._conn = None
        self._born = 0.0

    def _open(self):
        import psycopg

        w = self._wf()
        ep = w.postgres.get_endpoint(name=self.endpoint)
        user = os.environ.get("AS_SEARCH_LAKEBASE_USER") or getattr(w.config, "client_id", None) or w.current_user.me().user_name
        token = w.postgres.generate_database_credential(endpoint=self.endpoint).token
        return psycopg.connect(host=ep.status.hosts.host, dbname=self.database, user=user, password=token,
                               sslmode="require", autocommit=True, connect_timeout=15)

    def query(self, sql: str, params: dict) -> list[tuple]:
        with self._lock:
            for attempt in (1, 2):
                if self._conn is None or self._conn.closed or time.monotonic() - self._born > self._refresh_s:
                    if self._conn is not None and not self._conn.closed:
                        self._conn.close()
                    self._conn, self._born = self._open(), time.monotonic()
                try:
                    with self._conn.cursor() as cur:
                        cur.execute(sql, params)
                        return list(cur.fetchall()) if cur.description else []
                except Exception as e:  # noqa: BLE001 — reconnect once (scale-to-zero · token expiry), then raise
                    if attempt == 2 or type(e).__module__.split(".")[0] != "psycopg" or "syntax" in str(e).lower():
                        raise
                    log.info("lakebase search reconnect after %s", type(e).__name__)
                    self._conn = None
        return []


class LakebaseEngine:
    name = "lakebase"

    def __init__(self, connector: PgConnector, embed: Callable[[Any, str, str], list[float]] = gateway_embed) -> None:
        self.pg = connector
        self.embed = embed

    def search(self, ctx, block: EngineBlock, retrieval: dict | None, question: str, groups: Iterable[str], *,
               rewriter: Rewriter | None = None) -> list[Hit]:
        """``ctx`` = the request user's WorkspaceClient (embeddings under the caller)."""
        r = retrieval_defaults(retrieval)
        gs = require_groups(groups)
        if not gs:
            return []  # POC-27
        mode = r.get("mode") or "hybrid"
        pinned: list[Hit] = []
        codes = find_codes(question, r["code_pattern"]) if r.get("code_match") else []
        if codes:
            sql, p = exact_sql(block, r, gs, {"doc_code": codes}, r["top_k"])
            pinned = rows_to_hits(self.pg.query(sql, p), block, "code_match")
        n = min(int(r["candidates"]), int(r["top_k"]) * 3)
        lists = []
        for q in queries_for(question, r, rewriter):
            sql, p = search_sql(block, r, mode, n, n, groups=gs)
            if mode in ("hybrid", "ann"):
                p["qvec"] = vector_literal(self.embed(ctx, block.embedding_model, q))
            if mode in ("hybrid", "full_text"):
                p["qtext"] = q
            lists.append(rows_to_hits(self.pg.query(sql, p), block, "search"))
        merged = lists[0] if len(lists) == 1 else rrf(lists)
        hits = finalize(merged, r, pinned)
        if r.get("expand") == "neighbors" and int(r.get("expand_n") or 0) > 0:
            hits = self.add_neighbors(block, r, gs, hits, int(r["expand_n"]))
        return hits

    def add_neighbors(self, block: EngineBlock, r: dict, groups: list[str], hits: list[Hit], n: int) -> list[Hit]:
        out, have = list(hits), {h.chunk_id for h in hits}
        for h in hits[:3]:
            if h.position is None or not h.path:
                continue
            want = [p for p in range(h.position - n, h.position + n + 1) if p >= 0 and p != h.position]
            try:
                sql, p = exact_sql(block, {"static_filters": r.get("static_filters")}, groups,
                                   {"path": h.path, "chunk_position": want}, len(want))
                rows = self.pg.query(sql, p)
            except Exception:  # noqa: BLE001 — neighbours are optional context
                continue
            for nb in rows_to_hits(rows, block, "neighbor"):
                if nb.chunk_id not in have:
                    have.add(nb.chunk_id)
                    out.insert(out.index(h) + 1, nb)
        return out

    def status(self, ctx, block: EngineBlock) -> dict:
        try:
            rows = self.pg.query(f"SELECT count(*), max(modification_time) FROM {qident(block.pg_table or '')}", {})
            cnt, last = rows[0] if rows else (0, None)
            return {"engine": self.name, "ready": bool(cnt), "rows": int(cnt or 0), "state": "ready" if cnt else "empty",
                    "last_update": str(last) if last else None, "object": block.pg_table}
        except Exception as e:  # noqa: BLE001
            return {"engine": self.name, "ready": False, "state": "error", "detail": f"{type(e).__name__}: {str(e)[:200]}",
                    "object": block.pg_table}


# ── preparation (one block) — run by the index job / the deployer, documented in docs/impl-engines.md ──────────
def prepare_statements(block: EngineBlock, *, dims: int = 1024, embedding_endpoint: str = "databricks-qwen3-embedding-0-6b",
                       branch: str = "projects/agent-studio-search/branches/production",
                       database: str = "databricks_postgres") -> dict[str, Any]:
    """Delta (SQL warehouse) → synced table (Lakebase API) → Postgres indexes. Idempotent statements.

    - ``delta``: ``kb_<b>_lbsrc`` = the shared chunk table + ``embedding`` (``ai_query`` on the same embedding model)
    - ``synced_table``: request body for ``POST /api/2.0/postgres/synced_tables`` (embedding → vector, tsvector extra)
    - ``postgres``: extensions · ANN · BM25 indexes (BM25 after the first sync — corpus statistics at build time)"""
    if not (block.chunks_table and block.pg_table):
        raise ValueError("chunks_table and pg_table are required")
    cat, sch, _ = block.chunks_table.split(".")
    src = f"{cat}.{sch}.kb_{block.name}_lbsrc"
    pg_schema, pg_leaf = block.pg_table.split(".")
    delta = [
        f"CREATE TABLE IF NOT EXISTS {src} TBLPROPERTIES (delta.enableChangeDataFeed = true) AS "
        f"SELECT c.*, CAST(NULL AS ARRAY<FLOAT>) AS embedding FROM {block.chunks_table} c WHERE false",
        f"MERGE INTO {src} t USING (SELECT c.*, ai_query('{embedding_endpoint}', c.chunk_to_embed) AS embedding "
        f"FROM {block.chunks_table} c LEFT ANTI JOIN {src} s ON s.chunk_id = c.chunk_id "
        f"AND s.modification_time <=> c.modification_time) u ON t.chunk_id = u.chunk_id "
        f"WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *",
        f"DELETE FROM {src} WHERE chunk_id NOT IN (SELECT chunk_id FROM {block.chunks_table})",
        f"UPDATE {src} s SET allowed_groups = (SELECT c.allowed_groups FROM {block.chunks_table} c "
        f"WHERE c.chunk_id = s.chunk_id) WHERE EXISTS (SELECT 1 FROM {block.chunks_table} c WHERE c.chunk_id = s.chunk_id "
        f"AND NOT (c.allowed_groups <=> s.allowed_groups))",
    ]
    synced = {"name": f"synced_tables/{cat}.{pg_schema}.{pg_leaf}", "spec": {
        "source_table_full_name": src, "branch": branch, "postgres_database": database,
        "primary_key_columns": ["chunk_id"], "scheduling_policy": "TRIGGERED", "create_database_objects_if_missing": True,
        "type_overrides": [{"column_name": "embedding", "pg_type": "PG_SPECIFIC_TYPE_VECTOR", "size": dims}],
        "extra_columns": [{"column_name": "search_tsv", "column_type": "tsvector", "maintenance": "STORED_GENERATED",
                           "compute": f"to_tsvector('{block.text_config}', coalesce(chunk_to_retrieve, ''))"}]}}
    t = qident(block.pg_table)
    bm25 = block.pg_bm25_index or f"{pg_schema}.{pg_leaf}_bm25"
    postgres = [
        "CREATE EXTENSION IF NOT EXISTS lakebase_vector CASCADE",
        "CREATE EXTENSION IF NOT EXISTS lakebase_text",
        "CREATE SCHEMA IF NOT EXISTS tokenizer_ext",
        "CREATE EXTENSION IF NOT EXISTS lakebase_tokenizer WITH SCHEMA tokenizer_ext",
        f'CREATE INDEX IF NOT EXISTS "{pg_leaf}_ann" ON {t} USING lakebase_ann (embedding vector_cosine_ops)',
        f'CREATE INDEX IF NOT EXISTS "{bm25.split(".")[-1]}" ON {t} USING lakebase_bm25 (search_tsv)',
    ]
    return {"delta": delta, "synced_table": synced, "postgres": postgres, "source_table": src}
