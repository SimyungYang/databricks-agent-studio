"""Unit tests — data connections · memory (pure functions of the shell module, the four jobs and the shared
knowledge search). No Databricks calls: the search / memory APIs are replaced by small fakes."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
for p in ("packages/harness/src", "packages/agent-spec/src", "packages/platform-core/src"):
    if str(ROOT / p) not in sys.path:
        sys.path.insert(0, str(ROOT / p))


def _job(name: str):
    spec = importlib.util.spec_from_file_location(f"job_{name}", ROOT / "jobs" / name / "main.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve their module
    spec.loader.exec_module(mod)
    return mod


ingest = _job("data_rag_ingest")
genie = _job("data_genie_builder")
seval = _job("data_search_eval")
purge = _job("memory_purge")

from harness import knowledge as K  # noqa: E402

BASE = {"catalog": "c", "schema": "agt_x", "block": "regs", "source": "/Volumes/c/agt_x/knowledge/regs",
        "warehouse_id": "w", "default_groups": ["agt-x-users"]}


# ── ingest job ────────────────────────────────────────────────────────────────────
def test_ingest_config_validation():
    ingest.Config.from_dict(BASE)
    for bad in ({"block": "Bad-Name"}, {"source": "/tmp/x"}, {"chunking": "fixed_9"}, {"default_groups": []},
                {"folder_groups": {"hr": ["bad'group"]}}, {"meta_fields": [{"name": "Dept"}]}):
        with pytest.raises(ValueError):
            ingest.Config.from_dict(BASE | bad)


def test_ingest_sql_quoting_and_acl():
    assert ingest.q("a'b\\c") == "'a\\'b\\\\c'"
    cfg = ingest.Config.from_dict(BASE | {"folder_groups": {"hr": ["agt-x-dev"], "exec": ["agt-x-owners"]}})
    expr = ingest.acl_expr(cfg)
    assert expr.startswith("CASE ") and "WHEN folder = 'hr' THEN array('agt-x-dev')" in expr
    assert expr.endswith("ELSE array('agt-x-users') END")
    assert "regexp_extract(path" in ingest.folder_expr(cfg)
    assert ingest.acl_expr(ingest.Config.from_dict(BASE)) == "array('agt-x-users')"


def test_ingest_chunk_sql_semantic_and_fixed():
    meta = [{"name": "department", "description": "주관 부서"}]
    sem = ingest.chunk_sql(ingest.Config.from_dict(BASE | {"meta_fields": meta}))
    assert "ai_prep_search(parsed, map('schema'" in sem and "$.metadata.department" in sem
    assert "NOT EXISTS (SELECT 1 FROM c.agt_x.kb_regs_chunks" in sem  # only new / changed documents
    fixed = ingest.chunk_sql(ingest.Config.from_dict(BASE | {"chunking": "fixed_512", "meta_fields": meta}))
    assert "substring(doc_text, pos * 512 + 1, 512)" in fixed and "ai_extract(doc_text" in fixed
    assert "ai_parse_document(content, map('version', '2.0', 'descriptionElementTypes', '*'))" in ingest.parse_sql(
        ingest.Config.from_dict(BASE))
    no_fig = ingest.parse_options(ingest.Config.from_dict(BASE | {"parse_figures": False, "page_images": True}))
    assert "'descriptionElementTypes', ''" in no_fig and "imageOutputPath" in no_fig
    assert ingest.index_columns(ingest.Config.from_dict(BASE | {"meta_fields": meta}))[-1] == "meta_department"


def test_ingest_eval_json_parse():
    got = ingest.parse_eval_json('설명\n[{"i": 0, "question": "연차는?", "kind": "fact"}, {"i": "x"}, {"question": ""}]')
    assert got == [{"i": 0, "question": "연차는?", "kind": "fact"}]
    assert ingest.parse_eval_json("no json") == []


# ── genie job ─────────────────────────────────────────────────────────────────────
def test_genie_space_sorted_and_limits():
    cfg = {"tables": ["s.w.b", "s.w.a"], "instructions": "한국어로", "sample_questions": ["q1", "q2"],
           "examples": [{"question": "e2", "sql": "SELECT 2"}, {"question": "e1", "sql": "SELECT 1"}],
           "benchmarks": [{"question": "q1", "sql": "SELECT 1"}],
           "column_descriptions": {"s.w.a": {"x": "엑스"}}, "column_synonyms": {"s.w.a": {"x": ["x값"]}}}
    sp = genie.build_space(cfg)
    assert [t["identifier"] for t in sp["data_sources"]["tables"]] == ["s.w.a", "s.w.b"]
    ids = [e["id"] for e in sp["instructions"]["example_question_sqls"]]
    assert ids == sorted(ids) and all(len(i) == 32 for i in ids)
    sample_ids = {s["id"] for s in sp["config"]["sample_questions"]}
    assert not sample_ids & {b["id"] for b in sp["benchmarks"]["questions"]}  # unique across both
    assert sp["data_sources"]["tables"][0]["column_configs"][0] == {"column_name": "x", "description": ["엑스"],
                                                                     "synonyms": ["x값"]}
    assert genie.build_space(cfg) == sp  # deterministic ids → re-run safe
    with pytest.raises(ValueError):
        genie.build_space({"tables": [f"a.b.t{i}" for i in range(51)]})
    with pytest.raises(ValueError):
        genie.build_space({"tables": ["a.b"]})
    assert genie.acl({"users_groups": ["u"], "developer_groups": ["d", "bad'"]}) == [
        {"group_name": "u", "permission_level": "CAN_RUN"}, {"group_name": "d", "permission_level": "CAN_EDIT"}]


# ── knowledge search (shared by harness and eval job) ─────────────────────────────
class FakeIndexes:
    def __init__(self, rows_by_filter):
        self.calls = []
        self.rows_by_filter = rows_by_filter

    def query_index(self, **kw):
        self.calls.append(kw)
        f = json.loads(kw.get("filters_json") or "{}")
        key = "code" if "doc_code" in f else "main"
        cols = kw["columns"] + ["score"]
        rows = [[r.get(c) for c in kw["columns"]] + [r["score"]] for r in self.rows_by_filter[key]]
        return SimpleNamespace(manifest=SimpleNamespace(columns=[SimpleNamespace(name=c) for c in cols]),
                               result=SimpleNamespace(data_array=rows))


def _row(cid, path, code, score):
    return {"chunk_id": cid, "path": path, "doc_code": code, "doc_title": code, "chunk_position": 0,
            "chunk_to_retrieve": f"text {cid}", "score": score}


def test_knowledge_acl_empty_groups_skips_search():
    api = FakeIndexes({"main": [], "code": []})
    client = SimpleNamespace(vector_search_indexes=api)
    assert K.search(client, K.Block("b", "c.s.kb_b_idx"), {}, "연차", []) == []
    assert api.calls == []


def test_knowledge_code_match_first_acl_forced_and_cap():
    main = [_row("a1", "/p/a", "HR-WK-012", 0.9), _row("a2", "/p/a", "HR-WK-012", 0.8),
            _row("a3", "/p/a", "HR-WK-012", 0.7), _row("a4", "/p/a", "HR-WK-012", 0.6), _row("b1", "/p/b", "HR-WK-010", 0.5)]
    api = FakeIndexes({"main": main, "code": [_row("b1", "/p/b", "HR-WK-010", 0.4)]})
    client = SimpleNamespace(vector_search_indexes=api)
    hits = K.search(client, K.Block("b", "c.s.kb_b_idx"), {"top_k": 4, "expand": "none", "query_rewrite": "none",
                                                            "static_filters": {"folder": "all"}},
                    "HR-WK-010 재택 기준", ["g2", "g1"])
    assert hits[0].chunk_id == "b1" and hits[0].via == "code_match"
    assert [h.chunk_id for h in hits] == ["b1", "a1", "a2", "a3"]  # max 3 chunks per document
    for kw in api.calls:
        f = json.loads(kw["filters_json"])
        assert f["allowed_groups"] == ["g1", "g2"] and f["folder"] == "all"  # ACL always applied by code
        assert kw["query_type"] == "HYBRID" and "reranker" not in kw
    assert json.loads(api.calls[0]["filters_json"])["doc_code"] == ["HR-WK-010"]


def test_knowledge_options():
    assert K.retrieval_defaults(None)["rerank"] is False and K.retrieval_defaults(None)["mode"] == "hybrid"
    assert K.find_codes("FIN-TR-007 와 HR-WK-010, FIN-TR-007", K.retrieval_defaults(None)["code_pattern"]) == [
        "FIN-TR-007", "HR-WK-010"]
    assert K.expand_synonyms("재택 몇 번?", "재택=재택근무,집에서 일하기\n# 주석") == "재택 몇 번? (재택근무 집에서 일하기)"
    assert K.acl_filter(["", "a"]) == {"allowed_groups": ["a"]} and K.acl_filter([]) is None
    assert K.merge_filters({"g": ["a", "b"]}, {"g": ["b"]}) == {"g": ["b"]}
    r = K.retrieval_defaults({"query_rewrite": "multi_query", "multi_query_n": 2})
    assert K.queries_for("q", r, lambda m, q, n: ["q1", "q2"]) == ["q", "q1", "q2"]
    assert K.queries_for("q", K.retrieval_defaults({"query_rewrite": "rewrite"}), lambda *a: ["better"]) == ["better"]
    assert K.queries_for("q", K.retrieval_defaults({"query_rewrite": "rewrite"}), None) == ["q"]
    kw = K.query_kwargs(K.Block("b", "i"), K.retrieval_defaults({"rerank": True, "mode": "full_text"}), "q", {}, 500)
    assert kw["num_results"] == 200 and kw["query_type"] == "FULL_TEXT"
    assert kw["reranker"].parameters.columns_to_rerank == ["chunk_to_retrieve", "doc_title"]
    a = [K.Hit("x", "", 1), K.Hit("y", "", 1)]
    b = [K.Hit("y", "", 1), K.Hit("z", "", 1)]
    assert [h.chunk_id for h in K.rrf([a, b])][0] == "y"
    blocks, rets = K.blocks_from_spec([{"block": "c.s.kb_regs_idx", "retrieval": {"rerank": True}}, {"block": "bad"}])
    assert [b.name for b in blocks] == ["regs"] and rets["regs"] == {"rerank": True}
    assert "근거 번호" in K.format_hits([K.Hit("x", "본문", 1, doc_title="연차")]) and "모른다" in K.format_hits([])
    assert K.parse_rewrites("multi_query", "1. 가\n- 나\n\n다") == ["가", "나", "다"]


# ── search eval job ───────────────────────────────────────────────────────────────
def test_search_eval_metrics():
    hits = [SimpleNamespace(path="/a", chunk_id="1"), SimpleNamespace(path="/b", chunk_id="2")]
    assert seval.rank_of(hits, "/b", None) == 2 and seval.rank_of(hits, "/z", "1") == 1
    assert seval.rank_of(hits, "/z", None) is None
    assert seval.rank_of(hits, "/b|/a", None) == 2 and seval.rank_of(hits, "/a|/z", None) is None
    m = seval.summarize([1, 2, None, 1], [0.1, 0.2, 0.3, 0.4], 5)
    assert m["recall@1"] == 0.5 and m["recall@5"] == 0.75 and m["mrr"] == pytest.approx(0.625, abs=1e-3)
    assert seval.label_of({"mode": "hybrid", "rerank": True, "query_rewrite": "none"}) == "하이브리드 + 리랭커 + 코드 일치"


# ── memory purge job ──────────────────────────────────────────────────────────────
class FakeMemApi:
    def __init__(self, now):
        old, new = now - timedelta(days=100), now - timedelta(days=1)
        self.sessions = [SimpleNamespace(name="s/1", session_id="a:1", actor_id="me@x", last_activity_time=old,
                                         update_time=None, create_time=old),
                         SimpleNamespace(name="s/2", session_id="a:2", actor_id="other@x", last_activity_time=new,
                                         update_time=None, create_time=new),
                         SimpleNamespace(name="s/3", session_id="a:3", actor_id="me@x", last_activity_time=new,
                                         update_time=None, create_time=new)]
        self.memories = {"me@x": [SimpleNamespace(name="m/1", actor_id="me@x", update_time=old, create_time=old)],
                         "other@x": [SimpleNamespace(name="m/2", actor_id="other@x", update_time=new, create_time=new)]}
        self.deleted = []

    def list_sessions(self, store, filter=None, order_by=None, page_size=None):
        if filter:
            actor = filter.split('"')[1]
            return [s for s in self.sessions if s.actor_id == actor]
        return list(self.sessions)

    def list_memories(self, store, actor, page_size=None):
        return list(self.memories.get(actor, []))

    def delete_session(self, name):
        self.deleted.append(name)

    def delete_memory(self, name):
        self.deleted.append(name)


def test_memory_purge_user_and_retention():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        purge.validate({"mode": "user", "actor": ""})
    with pytest.raises(ValueError):
        purge.validate({"mode": "user", "actor": "a", "session_stores": ["bad"]})
    api = FakeMemApi(now)
    out = purge.purge_user(api, {"actor": "me@x", "session_stores": ["session-stores/s"],
                                 "memory_stores": ["memory-stores/m"]})
    assert out["sessions"] == 2 and out["memories"] == 1 and sorted(api.deleted) == ["m/1", "s/1", "s/3"]
    api = FakeMemApi(now)
    assert purge.purge_user(api, {"actor": "me@x", "session_stores": ["session-stores/s"], "dry_run": True,
                                  "memory_stores": []})["sessions"] == 2 and api.deleted == []
    api = FakeMemApi(now)
    out = purge.purge_retention(api, {"retention": [{"session_store": "session-stores/s",
                                                     "memory_store": "memory-stores/m", "days": 30}]}, now=now)
    assert out == {"sessions": 1, "memories": 1, "stores": out["stores"]} and sorted(api.deleted) == ["m/1", "s/1"]
    assert purge.actor_filter('a"b') == 'actor_id = "a\\"b"'


# ── shell modules (pure parts) ────────────────────────────────────────────────────
def test_data_connect_helpers():
    from backend.modules import data_connect as D

    assert D.decode_payload(D.encode_payload({"한글": [1]})) == {"한글": [1]}
    r = D.validate_retrieval(None)
    assert r["mode"] == "hybrid" and r["rerank"] is False and r["code_match"] is True
    with pytest.raises(D.Problem):
        D.validate_retrieval({"mode": "magic"})
    assert D.retrieval_label({"mode": "ann", "code_match": False}) == "벡터"
    assert D.ident("a.b.c") == "`a`.`b`.`c`"
    with pytest.raises(D.Problem):
        D.ident("a.b;drop")
    st = D.term_statements({"term": "객단가", "description": "예약 1건 평균", "table": "c.s.t", "column": "amt",
                            "synonyms": ["평균 금액"]})
    assert st[0].startswith("ALTER TABLE `c`.`s`.`t` ALTER COLUMN `amt` COMMENT '객단가: 예약 1건 평균 (같은 말: 평균 금액)'")
    assert "SET TAGS ('business_term' = '객단가')" in st[1] and D.term_statements({"term": "x"}) == []
    y = D.metric_view_yaml("c.s.t", "예약 지표", [{"name": "도시", "expr": "city"}], [{"name": "예약 수", "expr": "COUNT(1)"}])
    assert "version: 1.1" in y and "source: c.s.t" in y and "COUNT(1)" in y
    d = D.clean_draft(D.parse_json_block('앞말 {"instructions": "한국어", // 주석\n "examples": [{"question": "q", '
                                         '"sql": "SELECT 1"}, {"question": "no sql"}], "column_descriptions": '
                                         '{"a.b.c": {"x": "엑스"}, "other.t.t": {"y": "z"}}}'), ["a.b.c"])
    assert d["examples"] == [{"question": "q", "sql": "SELECT 1"}] and list(d["column_descriptions"]) == ["a.b.c"]
    assert "a.b.c" in D.genie_draft_prompt([{"name": "a.b.c", "columns": [{"name": "x", "type": "int"}]}], [])


def test_presets_and_passthrough_spec():
    from agent_spec import AgentSpec

    from backend.modules import data_connect as D

    g = {"name": "bookings", "display_name": "예약 데이터", "resource_ref": "01f1", "kind": "genie"}
    doc = {"name": "regs", "display_name": "규정", "resource_ref": "c.s.kb_regs_idx", "retrieval": {"rerank": False}}
    frag = D.spec_fragment([g], [doc])
    assert frag["tools"][0] == {"kind": "genie_agent", "id": "genie_bookings", "space_id": "01f1", "auth": "user",
                                "risk": "read", "description": "예약 데이터 — 표 데이터 질문(건수 · 합계 · 추이)에 답한다"}
    assert frag["knowledge"][0]["block"] == "c.s.kb_regs_idx" and frag["knowledge"][0]["acl"]["mode"] == "group_filter"
    assert "search_documents" in frag["instructions_hint"] and "두 도구" in frag["instructions_hint"]
    spec = {"api_version": "agentstudio/v1", "kind": "Agent",
            "metadata": {"name": "combo", "display_name": "결합", "project": "zz-test", "owner_group": "o"},
            "spec": {"model": {"service": "c.s.llm"}, "instructions": {"text": "x\n" + frag["instructions_hint"]},
                     "tools": frag["tools"], "knowledge": frag["knowledge"]}}
    AgentSpec.model_validate(spec)  # the fragment fits Spec v1
    pt = AgentSpec.model_validate(D.passthrough_spec("zz-test", "agt-zz-test-owners", g, "c.s.llm"))
    assert pt.spec.harness.mode == "passthrough" and pt.metadata.name == "bookings"


def test_memory_rules():
    from backend.modules import memory as M

    p = {"key": "zz-test", "data_class": "confidential"}
    rules = [{"scope_type": "data_class", "scope_key": "confidential", "session_store": "session-stores/c",
              "memory_store": "memory-stores/c", "retention_days": 30},
             {"scope_type": "project", "scope_key": "zz-test", "session_store": "session-stores/p",
              "memory_store": None, "retention_days": 7}]
    assert M.resolve_rule(rules, p)["session_store"] == "session-stores/p"
    assert M.resolve_rule(rules[:1], p)["source"] == "data_class"
    assert M.resolve_rule([], p)["session_store"] == M.RUNTIME_SESSION_STORE
    assert M.store_names_for("zz-test") == {"memory_store": "memory-stores/agent-studio-zz-test-memory",
                                            "session_store": "session-stores/agent-studio-zz-test-sessions"}
    assert M.agent_memory(None) == {"session": True, "long_term": "off", "retention_days": 90}


# ── long-term memory tools (harness) ──────────────────────────────────────────────
class FakeAgentKit:
    def __init__(self):
        self.entries = []

    def create_memory(self, store, entry):
        if any(e.actor_id == entry.actor_id and e.path == entry.path for e in self.entries):
            raise RuntimeError("ALREADY_EXISTS: entry exists")
        entry.name = f"{store}/entries/{len(self.entries)}"
        self.entries.append(entry)
        return entry

    def list_memories(self, store, actor, page_size=None):
        return [e for e in self.entries if e.actor_id == actor]

    def update_memory(self, name, entry, mask):
        cur = next(e for e in self.entries if e.name == name)
        cur.content = entry.content

    def search_memories(self, store, actor, query, page_size=None):
        # a misbehaving backend that leaks another actor must still be filtered by the harness
        return [SimpleNamespace(managed_memory_entry=e, score=1.0) for e in self.entries]


def test_memory_tools_actor_and_isolation():
    from harness import memory_tools as MT

    cfg = MT.MemoryConfig.from_plan({"long_term": "per_user", "store": "memory-stores/agent-studio-p-memory"}, "p")
    assert cfg.enabled and MT.actor_for(cfg, "a@x.com") == "a@x.com"
    with pytest.raises(PermissionError):
        MT.actor_for(cfg, "")
    team = MT.MemoryConfig.from_plan({"long_term": "per_team", "store": "memory-stores/s1"}, "p")
    assert MT.actor_for(team, "a@x.com") == "team:p"
    assert not MT.MemoryConfig.from_plan({"long_term": "off", "store": "memory-stores/s1"}).enabled
    assert not MT.MemoryConfig.from_plan({"long_term": "per_user"}).enabled  # no store resolved → off
    with pytest.raises(ValueError):
        MT.MemoryConfig.from_plan({"long_term": "per_user", "store": "bad"})
    assert MT.topic_path("출장 숙소 선호", "x") == "/facts/출장-숙소-선호" and MT.topic_path("", "x").startswith("/notes/")
    assert MT.check_content("password: abcd1234") and MT.check_content("") and MT.check_content("x" * 3000)
    assert MT.check_content("역 근처 선호") is None
    api = FakeAgentKit()
    a, b = MT.MemoryClient(api, cfg, "a@x.com"), MT.MemoryClient(api, cfg, "b@x.com")
    assert a.remember("역 근처", "숙소")["action"] == "created"
    assert a.remember("공항 근처", "숙소")["action"] == "updated" and len(api.entries) == 1
    assert a.remember("dapi" + "0" * 32)["ok"] is False
    assert [h["content"] for h in a.recall("숙소")] == ["공항 근처"]
    assert b.recall("숙소") == [] and b.list_all() == []
    assert "공항 근처" in MT.recall_context(a, "숙소") and MT.recall_context(b, "숙소") == ""
    assert MT.make_client({"long_term": "off"}, SimpleNamespace(agent_kit=api), "a@x.com") is None


# ── N60: AI Search retrieval-quality evaluation covers mode × reranker; the app Job keeps the rest ──
def test_split_combos_sends_plain_mode_reranker_to_native():
    from backend.modules import data_connect as D

    def c(**r):
        return {"label": "x", "retrieval": D.validate_retrieval(r)}

    plain = c(mode="ann", code_match=False, query_rewrite="none", expand="none")
    rerank = c(mode="hybrid", rerank=True, code_match=False, query_rewrite="none", expand="none")
    code = c(mode="hybrid", code_match=True, query_rewrite="none", expand="none")
    window = c(mode="hybrid", code_match=False, query_rewrite="none")  # expand=neighbors by default
    keep, native = D.split_combos([plain, rerank, code, window], True)
    assert native == [plain, rerank] and keep == [code, window]
    assert D.split_combos([plain, code], False) == ([plain, code], [])
    info = D.native_eval_info({"kind": "search", "resource_ref": "c.s.kb_idx"})
    assert info["url"].endswith("/explore/data/c/s/kb_idx") and info["covers"] == ["mode", "rerank"]
    assert D.native_eval_info({"kind": "genie", "resource_ref": "x"}) is None
