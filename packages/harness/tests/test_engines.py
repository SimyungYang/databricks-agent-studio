"""Knowledge engines (AI Search · Lakebase Search) and model selection — pure, with fakes (live: test_engines_live)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from harness import engines as EN
from harness import models as M
from harness.engines import lakebase as LB
from harness.engines.base import EngineBlock, blocks_from_spec, names_of
from harness.knowledge import Hit

IDX = "agent_studio.agt_zz_test.kb_regs_idx"


def _row(cid, path, code, score, pos=0):
    return {"chunk_id": cid, "path": path, "doc_code": code, "doc_title": code, "chunk_position": pos,
            "chunk_to_retrieve": f"text {cid}", "page_image": None, "score": score}


class FakeIndexes:
    def __init__(self, rows):
        self.calls, self.rows = [], rows

    def query_index(self, **kw):
        self.calls.append(kw)
        f = json.loads(kw.get("filters_json") or "{}")
        rows = self.rows.get("code" if "doc_code" in f else "main", [])
        cols = kw["columns"] + ["score"]
        return SimpleNamespace(manifest=SimpleNamespace(columns=[SimpleNamespace(name=c) for c in cols]),
                               result=SimpleNamespace(data_array=[[r.get(c) for c in kw["columns"]] + [r["score"]]
                                                                  for r in rows]))


class FakePg:
    """Answers the Lakebase engine's SQL: code-match / neighbour selects vs. ranked search."""

    def __init__(self, main, code=(), neighbors=()):
        self.calls, self.main, self.code, self.nb = [], list(main), list(code), list(neighbors)

    def query(self, sql, params):
        self.calls.append((sql, params))
        where = sql.split("WHERE", 1)[-1]
        rows = (self.main if sql.startswith("WITH") else self.code if '"doc_code"::text = ANY' in where
                else self.nb if '"chunk_position" = ANY' in where else [])
        return [tuple(r.get(c) for c in (*LB.SELECT_COLS, "score")) for r in rows]


def lb_block(**kw):
    d = names_of(IDX)
    return EngineBlock(name=d["name"], engine="lakebase", index=d["index"], chunks_table=d["chunks_table"],
                       pg_table=d["pg_table"], pg_bm25_index=d["pg_bm25_index"], **kw)


# ── spec → blocks ───────────────────────────────────────────────────────────────
def test_blocks_from_v1_spec_default_to_ai_search_and_derive_names():
    blocks, ret = blocks_from_spec([{"block": IDX, "retrieval": {"top_k": 3}}])
    b = blocks[0]
    assert (b.name, b.engine, b.index) == ("regs", "ai_search", IDX)
    assert b.chunks_table.endswith("agt_zz_test.kb_regs_chunks") and b.pg_table == "agt_zz_test.kb_regs_lb"
    assert ret == {"regs": {"top_k": 3}}
    blocks, _ = blocks_from_spec([{"block": IDX, "engine": "lakebase"}, {"block": IDX, "engine": "nope"}])
    assert [b.engine for b in blocks] == ["lakebase"] and "korean_morph" in blocks[0].capabilities


# ── Lakebase SQL (pure) ────────────────────────────────────────────────────────
def test_lakebase_sql_hybrid_acl_and_weights():
    b = lb_block()
    sql, p = LB.search_sql(b, {"static_filters": {"folder": "hr"}, "semantic_weight": 0.7}, "hybrid", 24, 24,
                           groups=["g1"])
    assert "sem AS" in sql and "kw AS" in sql and '"agt_zz_test"."kb_regs_lb"' in sql
    assert sql.count('"allowed_groups" ?| %(acl_groups)s') == 2 and p["acl_groups"] == ["g1"]
    assert "1.400000" in sql and "0.600000" in sql  # 2·w / (60 + r)
    assert p["cfg"] == "tokenizer_ext.tokenizer_korean" and p["bm25"] == "agt_zz_test.kb_regs_lb_bm25"
    assert p["f0"] == ["hr"]
    ann, _ = LB.search_sql(b, {}, "ann", 5, 5, groups=["g"])
    kw, _ = LB.search_sql(b, {}, "full_text", 5, 5, groups=["g"])
    assert "kw AS" not in ann and "sem AS" not in kw


def test_lakebase_sql_rejects_injection():
    with pytest.raises(ValueError):
        LB.search_sql(lb_block(), {"static_filters": {"x; drop table y": "1"}}, "hybrid", 5, 5, groups=["g"])
    with pytest.raises(ValueError):
        LB.qident('a"; drop')
    with pytest.raises(ValueError):  # the ACL column cannot be overridden by a static filter
        LB.where_sql(lb_block(), {"static_filters": {"allowed_groups": ["everyone"]}}, ["g"])


def test_lakebase_engine_acl_code_match_neighbors():
    pg = FakePg(main=[_row("a1", "/p/a", "HR-WK-012", 0.03, 1), _row("b1", "/p/b", "HR-WK-010", 0.02, 0)],
                code=[_row("b1", "/p/b", "HR-WK-010", 1.0, 0)], neighbors=[_row("a0", "/p/a", "HR-WK-012", 1.0, 0)])
    embedded = []
    eng = LB.LakebaseEngine(pg, embed=lambda ctx, model, q: embedded.append((model, q)) or [0.1, 0.2])
    assert eng.search(None, lb_block(), {}, "연차", []) == [] and pg.calls == []  # no group → no query
    hits = eng.search(None, lb_block(), {"query_rewrite": "none", "top_k": 3}, "HR-WK-010 재택 기준", ["g2", "g1"])
    ids = [h.chunk_id for h in hits]
    assert ids[0] == "b1" and hits[0].via == "code_match" and "a1" in ids
    assert any(h.via == "neighbor" and h.chunk_id == "a0" for h in hits)
    assert all(isinstance(h, Hit) and h.block == "regs" for h in hits)
    assert embedded == [("system.ai.qwen3-embedding-0-6b", "HR-WK-010 재택 기준")]
    for _sql, params in pg.calls:
        assert params["acl_groups"] == ["g1", "g2"]  # every statement carries the verified groups


def test_same_result_shape_across_engines_and_mixed_merge():
    api = FakeIndexes({"main": [_row("x1", "/p/x", "QA-01", 0.9)]})
    user = SimpleNamespace(vector_search_indexes=api)
    pg = FakePg(main=[_row("y1", "/p/y", None, 0.03)])
    reg = EN.Registry({"ai_search": EN.AiSearchEngine(), "lakebase": LB.LakebaseEngine(pg, embed=lambda *a: [0.0])})
    blocks, ret = blocks_from_spec([{"block": IDX}, {"block": IDX.replace("regs", "faq"), "engine": "lakebase"}])
    r = {"query_rewrite": "none", "expand": "none", "code_match": False}
    hits = EN.search_many(user, blocks, {k: r for k in ret}, "질문", ["g"], registry=reg)
    assert {h.chunk_id for h in hits} == {"x1", "y1"}
    assert {tuple(sorted(EN.hit_dict(h))) for h in hits} == {tuple(sorted(EN.hit_dict(hits[0])))}
    assert json.loads(api.calls[0]["filters_json"])["allowed_groups"] == ["g"]


def test_prepare_statements_shape():
    s = LB.prepare_statements(lb_block())
    assert s["source_table"].endswith("agt_zz_test.kb_regs_lbsrc")
    spec = s["synced_table"]["spec"]
    assert spec["type_overrides"][0] == {"column_name": "embedding", "pg_type": "PG_SPECIFIC_TYPE_VECTOR", "size": 1024}
    assert "tokenizer_korean" in spec["extra_columns"][0]["compute"] and spec["primary_key_columns"] == ["chunk_id"]
    assert any("lakebase_bm25 (search_tsv)" in x for x in s["postgres"])
    assert any("ai_query('databricks-qwen3-embedding-0-6b'" in x for x in s["delta"])


# ── model selection ────────────────────────────────────────────────────────────
SVC = "c.agt_x.llm"


def test_model_chain_modes():
    assert M.chain_of({"service": SVC}) == [SVC]
    assert M.chain_of({"service": SVC, "mode": "fixed", "endpoint": "system.ai.claude-haiku-4-5"}) == [
        "system.ai.claude-haiku-4-5"]
    assert M.chain_of({"service": SVC, "mode": "auto_tier", "tier": "fast",
                       "allowed": ["system.ai.claude-sonnet-5-5", "system.ai.claude-haiku-4-5"]}) == [
        "system.ai.claude-haiku-4-5", "system.ai.claude-sonnet-5-5", SVC]
    assert M.chain_of({"service": SVC, "mode": "auto_tier", "tier": "fast"}) == [SVC]  # nothing allowed → project
    t = M.trace_attrs({"service": SVC, "fallbacks": ["system.ai.claude-haiku-4-5"]})
    assert t == {"agent_studio.model_mode": "project_default", "agent_studio.model_chain": f"{SVC},system.ai.claude-haiku-4-5"}


def test_fallback_middleware_only_with_more_than_one_service():
    from databricks.sdk import WorkspaceClient

    user = WorkspaceClient(host="https://example.cloud.databricks.com", token="x")
    assert M.fallback_middleware({"service": SVC}, user) == []
    mw = M.fallback_middleware({"service": SVC, "fallbacks": ["system.ai.claude-haiku-4-5"]}, user)
    assert len(mw) == 1 and type(mw[0]).__name__ == "ModelFallbackMiddleware"
    assert [m.endpoint for m in mw[0].models] == ["system.ai.claude-haiku-4-5"]
