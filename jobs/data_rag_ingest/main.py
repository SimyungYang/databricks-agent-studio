"""data_rag_ingest — document connection pipeline (wizard DC-06), all steps are Databricks native functions.

Steps (each reported in the result's ``steps``):
  1 files    — list the volume folder (``read_files`` binaryFile), drop rows of deleted / changed files
  2 parse    — ``ai_parse_document`` for new · changed files only (figure descriptions · page images options)
  3 chunk    — ``ai_prep_search`` semantic chunks (default) or fixed 256 · 512 · 1024 characters;
               metadata fields per chunk (``ai_prep_search`` schema option / ``ai_extract`` for fixed chunks)
  4 acl      — ``allowed_groups`` per folder (harness enforces it at query time; the model cannot change it)
  5 index    — Databricks AI Search Delta Sync index on the existing endpoint (create once, then sync)
  6 evalset  — test questions generated from chunks with the project model service (people review them)

Runs SQL on the serverless SQL warehouse through the Statement Execution API (the job itself needs no DBR).
Idempotent: re-running only processes changed files; chunking change → ``rebuild`` clears chunks first.
Last line: ``AGENT_STUDIO_RESULT=<json>``.

Parameters: --root --config_b64 (base64 JSON, see ``Config``) --connection_id
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import re
import sys
import time
import zlib
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("data_rag_ingest")

GROUP_RE = re.compile(r"^[A-Za-z0-9 ._@+-]{1,128}$")
FIELD_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
FOLDER_RE = re.compile(r"^[A-Za-z0-9 ._-]{1,128}$")
IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
SOURCE_RE = re.compile(r"^/Volumes/[A-Za-z0-9_]+/[A-Za-z0-9_]+/[A-Za-z0-9_]+(/[A-Za-z0-9 ._-]+)*/?$")
CHUNKINGS = {"semantic": 0, "fixed_256": 256, "fixed_512": 512, "fixed_1024": 1024}


@dataclass
class Config:
    catalog: str
    schema: str
    block: str
    source: str
    warehouse_id: str
    chunking: str = "semantic"
    parse_figures: bool = True
    page_images: bool = False
    meta_fields: list[dict] = field(default_factory=list)  # [{name, description}]
    embedding: str = "databricks-qwen3-embedding-0-6b"
    endpoint: str = "agent-studio-vs"
    default_groups: list[str] = field(default_factory=list)
    folder_groups: dict[str, list[str]] = field(default_factory=dict)
    code_pattern: str = r"\b[A-Z]{2,}(?:-[A-Z0-9]{2,})+\b"
    model: str = ""
    evalset_n: int = 30
    rebuild: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> Config:
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        c = cls(**known)
        c.validate()
        return c

    def validate(self) -> None:
        for name in ("catalog", "schema"):
            if not re.match(r"^[A-Za-z0-9_]{1,128}$", getattr(self, name)):
                raise ValueError(f"invalid {name}")
        if not IDENT_RE.match(self.block):
            raise ValueError("invalid block name")
        if not SOURCE_RE.match(self.source):
            raise ValueError("source must be a /Volumes/<catalog>/<schema>/<volume>/… folder")
        if self.chunking not in CHUNKINGS:
            raise ValueError(f"chunking must be one of {sorted(CHUNKINGS)}")
        for f in self.meta_fields:
            if not FIELD_RE.match(str(f.get("name", ""))):
                raise ValueError(f"invalid metadata field name {f.get('name')!r}")
        groups = list(self.default_groups) + [g for gs in self.folder_groups.values() for g in gs]
        if not self.default_groups:
            raise ValueError("default_groups is required (documents need at least one allowed group)")
        for g in groups:
            if not GROUP_RE.match(g):
                raise ValueError(f"invalid group name {g!r}")
        for folder in self.folder_groups:
            if not FOLDER_RE.match(folder):
                raise ValueError(f"invalid folder {folder!r}")
        if not 0 <= int(self.evalset_n) <= 100:
            raise ValueError("evalset_n must be 0..100")

    # ── names ──
    def t(self, suffix: str) -> str:
        return f"{self.catalog}.{self.schema}.kb_{self.block}_{suffix}"

    @property
    def index_name(self) -> str:
        return self.t("idx")

    @property
    def source_dir(self) -> str:
        return self.source.rstrip("/") + "/"


# ═══════════════════════════════════════════════════════════════════════════════
# SQL builders (pure — unit tested)
# ═══════════════════════════════════════════════════════════════════════════════
def q(s: str) -> str:
    """SQL string literal (Databricks: backslash is an escape character inside '…')."""
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def arr(values: list[str]) -> str:
    return "array(" + ", ".join(q(v) for v in values) + ")"


def folder_expr(cfg: Config, path_col: str = "path") -> str:
    """First folder under the source root ('' for files directly in it)."""
    root = re.escape(cfg.source_dir.lstrip("/"))
    return f"coalesce(regexp_extract({path_col}, {q('^(?:dbfs:)?/' + root + '([^/]+)/')}, 1), '')"


def acl_expr(cfg: Config, folder_col: str = "folder") -> str:
    if not cfg.folder_groups:
        return arr(sorted(set(cfg.default_groups)))
    whens = " ".join(f"WHEN {folder_col} = {q(f)} THEN {arr(sorted(set(gs)))}"
                     for f, gs in sorted(cfg.folder_groups.items()) if gs)
    return f"CASE {whens} ELSE {arr(sorted(set(cfg.default_groups)))} END" if whens else arr(sorted(set(cfg.default_groups)))


def parse_options(cfg: Config) -> str:
    opts = {"version": "2.0", "descriptionElementTypes": "*" if cfg.parse_figures else ""}
    if cfg.page_images:
        opts["imageOutputPath"] = f"/Volumes/{cfg.catalog}/{cfg.schema}/artifacts/kb_pages/{cfg.block}/"
    return "map(" + ", ".join(f"{q(k)}, {q(v)}" for k, v in opts.items()) + ")"


def meta_schema(cfg: Config) -> str:
    return json.dumps({f["name"]: {"type": "string", "description": str(f.get("description") or f["name"])[:200]}
                       for f in cfg.meta_fields}, ensure_ascii=False)


def doc_text_expr(cfg: Config) -> str:
    content = "variant_get(e, '$.content', 'STRING')"
    if cfg.parse_figures:
        content = f"concat_ws(' ', {content}, variant_get(e, '$.description', 'STRING'))"
    return f"concat_ws('\\n', transform(variant_get(parsed, '$.document.elements', 'ARRAY<VARIANT>'), e -> {content}))"


def title_expr() -> str:
    first = ("try_element_at(filter(variant_get(parsed, '$.document.elements', 'ARRAY<VARIANT>'), "
             "e -> variant_get(e, '$.type', 'STRING') = 'title'), 1)")
    return (f"coalesce(nullif(trim(variant_get({first}, '$.content', 'STRING')), ''), "
            "regexp_extract(path, '([^/]+?)(\\\\.[^./]+)?$', 1))")


def meta_cols(cfg: Config) -> list[str]:
    return [f"meta_{f['name']}" for f in cfg.meta_fields]


def ddl(cfg: Config) -> list[str]:
    metas = "".join(f", {c} STRING" for c in meta_cols(cfg))
    return [
        f"CREATE TABLE IF NOT EXISTS {cfg.t('parsed')} (path STRING, modification_time TIMESTAMP, folder STRING, "
        f"parsed VARIANT, parse_error STRING, parsed_at TIMESTAMP)",
        f"CREATE TABLE IF NOT EXISTS {cfg.t('chunks')} (chunk_id STRING, path STRING, modification_time TIMESTAMP, "
        f"folder STRING, doc_code STRING, doc_title STRING, chunk_position INT, chunk_to_retrieve STRING, "
        f"chunk_to_embed STRING, page_image STRING, allowed_groups ARRAY<STRING>{metas}) "
        f"TBLPROPERTIES (delta.enableChangeDataFeed = true)",
    ]


def files_sql(cfg: Config) -> str:
    return (f"SELECT path, modificationTime FROM read_files({q(cfg.source_dir)}, format => 'binaryFile', "
            f"recursiveFileLookup => true)")


def drop_stale_sql(cfg: Config) -> list[str]:
    f = files_sql(cfg)
    return [
        f"DELETE FROM {cfg.t('parsed')} p WHERE NOT EXISTS (SELECT 1 FROM ({f}) x "
        f"WHERE x.path = p.path AND x.modificationTime = p.modification_time)",
        f"DELETE FROM {cfg.t('chunks')} c WHERE NOT EXISTS (SELECT 1 FROM {cfg.t('parsed')} p "
        f"WHERE p.path = c.path AND p.modification_time = c.modification_time)",
    ]


def parse_sql(cfg: Config) -> str:
    return (f"INSERT INTO {cfg.t('parsed')} "
            f"SELECT path, modificationTime, {folder_expr(cfg)}, parsed, "
            f"CASE WHEN variant_get(parsed, '$.error_status', 'STRING') IN ('[]', 'null') THEN NULL "
            f"ELSE variant_get(parsed, '$.error_status', 'STRING') END, current_timestamp() "
            f"FROM (SELECT path, modificationTime, ai_parse_document(content, {parse_options(cfg)}) AS parsed "
            f"FROM read_files({q(cfg.source_dir)}, format => 'binaryFile', recursiveFileLookup => true) f "
            f"WHERE NOT EXISTS (SELECT 1 FROM {cfg.t('parsed')} p WHERE p.path = f.path))")


def chunk_sql(cfg: Config) -> str:
    """INSERT chunks for parsed documents that have none yet (new · changed files)."""
    size = CHUNKINGS[cfg.chunking]
    code = f"nullif(regexp_extract(doc_text, {q(cfg.code_pattern)}, 0), '')"
    new_docs = (f"SELECT p.path, p.modification_time, p.folder, p.parsed, {doc_text_expr(cfg)} AS doc_text, "
                f"{title_expr()} AS doc_title FROM {cfg.t('parsed')} p WHERE p.parse_error IS NULL "
                f"AND NOT EXISTS (SELECT 1 FROM {cfg.t('chunks')} c WHERE c.path = p.path)")
    metas = meta_cols(cfg)
    cols = ("chunk_id, path, modification_time, folder, doc_code, doc_title, chunk_position, chunk_to_retrieve, "
            "chunk_to_embed, page_image, allowed_groups" + "".join(f", {c}" for c in metas))
    if size == 0:  # ai_prep_search semantic chunks (+ metadata via schema option)
        opts = f"map('schema', {q(meta_schema(cfg))})" if cfg.meta_fields else "CAST(map() AS MAP<STRING, STRING>)"  # untyped map() = NullType → rejected
        meta_sel = "".join(f", variant_get(ch, '$.metadata.{f['name']}', 'STRING')" for f in cfg.meta_fields)
        return (f"INSERT INTO {cfg.t('chunks')} ({cols}) "
                f"SELECT concat(md5(path), '_', cast(variant_get(ch, '$.chunk_position', 'INT') AS STRING)), path, "
                f"modification_time, folder, {code}, doc_title, variant_get(ch, '$.chunk_position', 'INT'), "
                f"variant_get(ch, '$.chunk_to_retrieve', 'STRING'), variant_get(ch, '$.chunk_to_embed', 'STRING'), "
                f"nullif(variant_get(ch, '$.pages[0].image_uri', 'STRING'), ''), {acl_expr(cfg)}{meta_sel} "
                f"FROM (SELECT d.*, explode(variant_get(ai_prep_search(parsed, {opts}), '$.document.contents', "
                f"'ARRAY<VARIANT>')) AS ch FROM ({new_docs}) d)")
    meta_sel = "".join(f", variant_get(m, '$.response.{f['name']}', 'STRING')" for f in cfg.meta_fields)
    extract = (f", ai_extract(doc_text, {q(meta_schema(cfg))}, map('version', '2.0')) AS m"
               if cfg.meta_fields else "")
    return (f"INSERT INTO {cfg.t('chunks')} ({cols}) "
            f"SELECT concat(md5(path), '_', cast(pos AS STRING)), path, modification_time, folder, {code}, doc_title, "
            f"pos, substring(doc_text, pos * {size} + 1, {size}), "
            f"concat(doc_title, '\\n', substring(doc_text, pos * {size} + 1, {size})), CAST(NULL AS STRING), "
            f"{acl_expr(cfg)}{meta_sel} "
            f"FROM (SELECT d.*{extract} FROM ({new_docs}) d) "
            f"LATERAL VIEW explode(sequence(0, greatest(ceil(length(doc_text) / {size}) - 1, 0))) s AS pos")


def acl_refresh_sql(cfg: Config) -> str:
    """Folder → groups mapping may change between runs; rows only change when the value differs."""
    expr = acl_expr(cfg)
    return (f"UPDATE {cfg.t('chunks')} SET allowed_groups = {expr} "
            f"WHERE NOT (array_sort(allowed_groups) <=> array_sort({expr}))")


def index_columns(cfg: Config) -> list[str]:
    return ["chunk_id", "path", "folder", "doc_code", "doc_title", "chunk_position", "chunk_to_retrieve",
            "page_image", "allowed_groups", *meta_cols(cfg)]


def evalset_ddl(cfg: Config) -> str:
    return (f"CREATE TABLE IF NOT EXISTS {cfg.t('evalset')} (id STRING, question STRING, expected_chunk_id STRING, "
            f"expected_doc STRING, kind STRING, reviewed BOOLEAN, created_at TIMESTAMP)")


EVAL_PROMPT = """다음은 사내 문서에서 뽑은 조각들입니다. 조각마다 그 조각만 보고 답할 수 있는 한국어 질문을 1개씩 만드세요.
- 실제 직원이 묻듯 자연스럽게, 조각의 낱말을 그대로 베끼지 말고 바꿔 말하기(동의어 · 조사 변형)도 섞으세요
- 문서 코드가 있으면 3개 중 1개 정도는 코드를 넣은 질문으로 만드세요
- JSON 배열만 출력: [{"i": 조각번호, "question": "...", "kind": "paraphrase|code|fact"}]

"""


def parse_eval_json(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and str(it.get("question", "")).strip() and isinstance(it.get("i"), int):
            out.append({"i": it["i"], "question": str(it["question"]).strip()[:500],
                        "kind": str(it.get("kind") or "fact")[:20]})
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# Execution
# ═══════════════════════════════════════════════════════════════════════════════
class Sql:
    def __init__(self, w, warehouse_id: str) -> None:
        self.w, self.wh = w, warehouse_id

    def run(self, statement: str, params: list | None = None, timeout_s: int = 3600) -> list[list]:
        from databricks.sdk.service.sql import Disposition, Format, StatementState

        r = self.w.statement_execution.execute_statement(
            statement=statement, warehouse_id=self.wh, wait_timeout="50s", parameters=params,
            disposition=Disposition.INLINE, format=Format.JSON_ARRAY)
        t0 = time.time()
        while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
            if time.time() - t0 > timeout_s:
                self.w.statement_execution.cancel_execution(r.statement_id)
                raise TimeoutError(f"statement timed out after {timeout_s}s")
            time.sleep(3)
            r = self.w.statement_execution.get_statement(r.statement_id)
        if r.status.state != StatementState.SUCCEEDED:
            err = r.status.error.message if r.status.error else r.status.state.value
            raise RuntimeError(err[:1500])
        return (r.result.data_array if r.result and r.result.data_array else []) or []

    def scalar(self, statement: str):
        rows = self.run(statement)
        return rows[0][0] if rows and rows[0] else None


def chat(w, model: str, prompt: str, max_tokens: int = 4000) -> str:
    import httpx

    r = httpx.post(w.config.host.rstrip("/") + "/ai-gateway/mlflow/v1/chat/completions",
                   headers=w.config.authenticate(), timeout=180,
                   json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens})
    r.raise_for_status()
    c = r.json()["choices"][0]["message"]["content"]
    if isinstance(c, list):
        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
    return c or ""


def ensure_index(w, cfg: Config) -> dict:
    from databricks.sdk.service.vectorsearch import (DeltaSyncVectorIndexSpecRequest, EmbeddingSourceColumn,
                                                     PipelineType, VectorIndexType)

    try:
        idx = w.vector_search_indexes.get_index(cfg.index_name)
        try:
            w.vector_search_indexes.sync_index(cfg.index_name)
            action = "synced"
        except Exception as e:  # noqa: BLE001 — index still provisioning: its first sync picks up the rows
            action = f"sync_skipped: {str(e)[:120]}"
    except Exception as e:  # noqa: BLE001
        if "not found" not in str(e).lower() and "does not exist" not in str(e).lower():
            raise
        w.vector_search_indexes.create_index(
            name=cfg.index_name, endpoint_name=cfg.endpoint, primary_key="chunk_id",
            index_type=VectorIndexType.DELTA_SYNC,
            delta_sync_index_spec=DeltaSyncVectorIndexSpecRequest(
                source_table=cfg.t("chunks"), pipeline_type=PipelineType.TRIGGERED,
                embedding_source_columns=[EmbeddingSourceColumn(name="chunk_to_embed",
                                                                embedding_model_endpoint_name=cfg.embedding)],
                columns_to_sync=index_columns(cfg)))
        action = "created"
        idx = w.vector_search_indexes.get_index(cfg.index_name)
    st = idx.status
    return {"index": cfg.index_name, "endpoint": cfg.endpoint, "action": action,
            "ready": bool(getattr(st, "ready", False)), "indexed_rows": getattr(st, "indexed_row_count", None),
            "message": (getattr(st, "message", "") or "")[:300]}


def build_evalset(w, sql: Sql, cfg: Config) -> dict:
    from databricks.sdk.service.sql import StatementParameterListItem as P

    sql.run(evalset_ddl(cfg))
    have = int(sql.scalar(f"SELECT count(*) FROM {cfg.t('evalset')}") or 0)
    need = int(cfg.evalset_n) - have
    if need <= 0 or not cfg.model:
        return {"table": cfg.t("evalset"), "questions": have, "generated": 0}
    # spread over documents: one chunk per document first
    rows = sql.run(f"SELECT chunk_id, path, coalesce(doc_code, ''), doc_title, substring(chunk_to_retrieve, 1, 900) "
                   f"FROM (SELECT *, row_number() OVER (PARTITION BY path ORDER BY chunk_position) rn "
                   f"FROM {cfg.t('chunks')}) WHERE length(chunk_to_retrieve) > 40 "
                   f"ORDER BY rn, md5(chunk_id) LIMIT {need}")
    generated = 0
    for start in range(0, len(rows), 10):
        batch = rows[start:start + 10]
        body = EVAL_PROMPT + "\n\n".join(f"[조각 {i}] 문서: {r[3]} {r[2]}\n{r[4]}" for i, r in enumerate(batch))
        try:
            items = parse_eval_json(chat(w, cfg.model, body))
        except Exception as e:  # noqa: BLE001 — evalset is best-effort; ingest result stays valid
            log.warning("evalset batch failed: %s", e)
            continue
        values, params = [], []
        for n, it in enumerate(items):
            if not 0 <= it["i"] < len(batch):
                continue
            r = batch[it["i"]]
            values.append(f"(uuid(), :q{n}, :c{n}, :d{n}, :k{n}, false, current_timestamp())")
            params += [P(name=f"q{n}", value=it["question"]), P(name=f"c{n}", value=r[0]),
                       P(name=f"d{n}", value=r[1]), P(name=f"k{n}", value=it["kind"])]
        if values:
            sql.run(f"INSERT INTO {cfg.t('evalset')} VALUES " + ", ".join(values), params)
            generated += len(values)
    return {"table": cfg.t("evalset"), "questions": have + generated, "generated": generated}


def run(w, cfg: Config) -> dict[str, Any]:
    sql = Sql(w, cfg.warehouse_id)
    steps: list[dict] = []

    def step(name: str, fn):
        t0 = time.time()
        try:
            detail = fn()
            steps.append({"step": name, "status": "succeeded", "seconds": round(time.time() - t0, 1),
                          "detail": detail})
            return detail
        except Exception as e:
            steps.append({"step": name, "status": "failed", "seconds": round(time.time() - t0, 1),
                          "detail": str(e)[:800]})
            try:
                e.steps = list(steps)  # the result line shows which step failed
            except Exception:  # noqa: BLE001
                pass
            raise

    def files():
        for s in ddl(cfg):
            sql.run(s)
        prop = sql.run(f"SHOW TBLPROPERTIES {cfg.t('chunks')} ('agent_studio.chunking')")
        current = prop[0][1] if prop and len(prop[0]) > 1 else ""
        rebuilt = bool(cfg.rebuild or (current and current != cfg.chunking and "does not have" not in current))
        if rebuilt:
            sql.run(f"DELETE FROM {cfg.t('chunks')}")
        sql.run(f"ALTER TABLE {cfg.t('chunks')} SET TBLPROPERTIES ('agent_studio.chunking' = {q(cfg.chunking)})")
        for s in drop_stale_sql(cfg):
            sql.run(s)
        n = int(sql.scalar(f"SELECT count(*) FROM ({files_sql(cfg)})") or 0)
        if n == 0:
            raise RuntimeError(f"no files under {cfg.source_dir}")
        return {"files": n, "rebuilt": rebuilt}

    def parse():
        sql.run(parse_sql(cfg))
        r = sql.run(f"SELECT count(*), count(parse_error) FROM {cfg.t('parsed')}")[0]
        return {"documents": int(r[0]), "parse_errors": int(r[1])}

    def chunk():
        sql.run(chunk_sql(cfg))
        r = sql.run(f"SELECT count(*), count(DISTINCT path), count(doc_code) FROM {cfg.t('chunks')}")[0]
        return {"chunks": int(r[0]), "documents": int(r[1]), "with_code": int(r[2]), "chunking": cfg.chunking}

    def acl():
        sql.run(acl_refresh_sql(cfg))
        rows = sql.run(f"SELECT folder, array_join(array_sort(allowed_groups), ','), count(*) FROM {cfg.t('chunks')} "
                       f"GROUP BY 1, 2 ORDER BY 1")
        return {"by_folder": [{"folder": r[0] or "(최상위)", "groups": (r[1] or "").split(","), "chunks": int(r[2])}
                              for r in rows]}

    step("files", files)
    step("parse", parse)
    chunks = step("chunk", chunk)
    step("acl", acl)
    index = step("index", lambda: ensure_index(w, cfg))
    evalset = step("evalset", lambda: build_evalset(w, sql, cfg))
    return {"ok": True, "connection": {"index": cfg.index_name, "chunks_table": cfg.t("chunks"),
                                       "evalset_table": cfg.t("evalset"), "endpoint": cfg.endpoint},
            "chunks": chunks["chunks"], "documents": chunks["documents"], "index": index,
            "evalset": evalset, "steps": steps}


def decode_config(b64: str) -> dict:
    raw = base64.b64decode(b64)
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    return json.loads(raw.decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    ap.add_argument("--config_b64", required=True)
    ap.add_argument("--connection_id", default="")
    a, _ = ap.parse_known_args(argv)
    if a.root:
        sys.path.insert(0, f"{a.root.rstrip('/')}/packages/platform-core/src")
    logging.basicConfig(level=logging.INFO)
    from databricks.sdk import WorkspaceClient

    try:
        from platform_core.jobs import emit_result
    except ImportError:  # runs/submit without the bundle tree
        def emit_result(r):
            print("AGENT_STUDIO_RESULT=" + json.dumps(r, ensure_ascii=False, default=str, separators=(",", ":")),
                  flush=True)
    try:
        cfg = Config.from_dict(decode_config(a.config_b64))
        out = run(WorkspaceClient(), cfg)
        out["connection_id"] = a.connection_id
        emit_result(out)
        return 0
    except Exception as e:  # noqa: BLE001 — result line must always be printed
        log.exception("ingest failed")
        emit_result({"ok": False, "connection_id": a.connection_id, "error": str(e)[:2000],
                     "steps": getattr(e, "steps", [])})
        raise


if __name__ == "__main__":
    main()  # no sys.exit: serverless marks SystemExit(0) as a failed run
