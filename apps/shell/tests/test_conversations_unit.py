"""Unit tests — conversations module (SQL building · role masking · paging · source fallback). No Databricks."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from backend.deps import Ctx
from backend.errors import Problem
from backend.modules import conversations as C
from platform_core.identity import Caller

PROJECT = {"id": "p1", "key": "hr-regs", "owner_email": "owner@x.com", "status": "active"}
AGENT = {"id": "ag1", "name": "regs-helper", "display_name": "규정", "project_key": "hr-regs", "experiment_id": "123"}
LONG_Q = "재택근무 " * 60
LONG_A = "답변 " * 200


def ctx(email: str, groups=(), admin=False, token="tok") -> Ctx:
    return Ctx(caller=Caller(email=email, user_token=token), groups=frozenset(groups), is_admin=admin)


OWNER = ctx("owner@x.com")
DEV = ctx("dev@x.com", groups=["agt-hr-regs-developers"])
ADMIN = ctx("admin@x.com", admin=True)


# ── pure helpers ────────────────────────────────────────────────────────────────
def test_unified_view_prefers_publish_result_then_naming_rule():
    assert C.unified_view("cat", "agt_hr_regs", "regs-helper") == "cat.agt_hr_regs.regs_helper_trace_unified"
    assert C.unified_view("cat", "s", "x", ["c.s.y_otel_logs", "c.s.y_otel_spans"]) == "c.s.y_trace_unified"


def test_extract_text_handles_messages_answer_responses_and_plain():
    assert C.extract_text(json.dumps({"messages": [{"role": "user", "content": "질문?"}], "agent_ref": "a"}), side="q") == "질문?"
    assert C.extract_text(json.dumps({"answer": "답"}), side="a") == "답"
    out = {"output": [{"type": "message", "content": [{"type": "output_text", "text": "응답"}]}]}
    assert C.extract_text(out, side="a") == "응답"
    assert C.extract_text("그냥 글", side="q") == "그냥 글" and C.extract_text(None, side="a") == ""


def test_parse_range_defaults_inclusive_end_and_limits():
    s, e = C.parse_range("2026-12-01", "2026-12-03")
    assert s == datetime(2026, 12, 1, tzinfo=timezone.utc) and e == datetime(2026, 12, 4, tzinfo=timezone.utc)
    s, e = C.parse_range(None, None)
    assert (e - s).days == 7
    for frm, to in (("2026-12-05", "2026-12-01"), ("2026-01-01", "2026-12-01"), ("어제", None)):
        with pytest.raises(Problem):
            C.parse_range(frm, to)


def test_build_list_sql_parameterizes_every_value_and_pages():
    s, e = C.parse_range("2026-12-01", "2026-12-07")
    sql, params = C.build_list_sql("c.s.v_trace_unified", {"from": s, "to": e, "q": "연차'; DROP", "user": "a@x.com",
                                                           "status": "ERROR", "feedback": "down"}, page=3, size=20)
    p = {x["name"]: x["value"] for x in params}
    assert "IDENTIFIER(:view)" in sql and p["view"] == "c.s.v_trace_unified"
    assert "DROP" not in sql and p["q"] == "%연차'; DROP%"
    assert "state = :status" in sql and p["status"] == "ERROR"
    assert "trace_metadata:['mlflow.trace.user']::string = :user" in sql
    assert "'false'" in sql and "LIMIT 20 OFFSET 40" in sql and "count(*) OVER ()" in sql
    assert "<> 'eval'" in sql
    sql2, params2 = C.build_list_sql("v", {"from": s, "to": e, "status": "DROP"}, page=1, size=10_000)
    assert ":status" not in sql2 and f"LIMIT {C.PAGE_SIZE_MAX} OFFSET 0" in sql2
    assert "IS NULL" in C.build_list_sql("v", {"from": s, "to": e, "feedback": "none"}, page=1, size=5)[0]


def test_role_masking_owner_admin_full_developer_preview():
    assert C.can_view_full(OWNER, PROJECT) and C.can_view_full(ADMIN, PROJECT)
    assert not C.can_view_full(DEV, PROJECT)
    assert C.can_view_full(ctx("o2@x.com", groups=["agt-hr-regs-owners"]), PROJECT)


def test_present_clips_previews_and_links_trace():
    r = C.present({"trace_id": "tr-1", "question": LONG_Q, "answer": LONG_A, "tokens": {"total_tokens": 9},
                   "feedback": {"value": False}}, experiment_id="123")
    assert len(r["question"]) <= C.PREVIEW_CHARS + 1 and r["question"].endswith("…")
    assert r["tokens"] == 9 and r["feedback"] is False and "selectedEvaluationId=tr-1" in r["trace_url"]


def test_row_from_uc_reads_feedback_tokens_and_texts():
    r = C.row_from_uc({"trace_id": "t1", "request_time": "2026-12-10T15:27:00.400Z", "state": "OK",
                       "execution_duration_ms": "38.7", "request": json.dumps({"messages": [{"role": "user", "content": "Q"}]}),
                       "response": json.dumps({"answer": "A"}), "user": "u@x.com", "feedback": '"false"',
                       "token_usage": json.dumps({"input_tokens": 1, "output_tokens": 2, "total_tokens": 3})})
    assert r["question"] == "Q" and r["answer"] == "A" and r["ms"] == 39 and r["tokens"]["total_tokens"] == 3
    assert r["feedback"] == {"value": False, "comment": None} and r["time_ms"] > 0


def test_steps_summary_tools_skills_sources():
    steps = [{"name": "search_documents", "type": "TOOL"}, {"name": "search_documents", "type": "TOOL"},
             {"name": "skill.load", "type": "TOOL", "inputs": json.dumps({"name": "leave-policy"})},
             {"name": "knowledge.search", "type": "RETRIEVER",
              "outputs": json.dumps([{"page_content": "연차는 3월까지", "metadata": {"doc_uri": "/Volumes/x/a.pdf"}},
                                     {"page_content": "중복", "metadata": {"doc_uri": "/Volumes/x/a.pdf"}}])}]
    s = C.steps_summary(steps)
    assert s["tools"] == [{"name": "search_documents", "calls": 2}] and s["skills"] == ["leave-policy"]
    assert len(s["sources"]) == 1 and s["sources"][0]["uri"] == "/Volumes/x/a.pdf"


def test_classify_sql_error():
    assert C.classify_sql_error("FAILED: [INSUFFICIENT_PERMISSIONS] User does not have SELECT") == "denied"
    assert C.classify_sql_error("[TABLE_OR_VIEW_NOT_FOUND] x") == "missing"
    assert C.classify_sql_error("boom") == "other"


def test_fallback_filter_time_user_status_feedback_and_eval():
    s, e = C.parse_range("2026-12-01", "2026-12-07")
    t = int(datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp() * 1000)
    rows = [{"trace_id": "a", "time_ms": t, "user": "u@x.com", "state": "OK", "question": "연차", "answer": "",
             "feedback": {"value": False}},
            {"trace_id": "b", "time_ms": t, "user": "v@x.com", "state": "OK", "question": "연차", "answer": ""},
            {"trace_id": "c", "time_ms": t - 10 * 86400_000, "user": "u@x.com", "state": "OK", "question": "연차"},
            {"trace_id": "d", "time_ms": t, "user": "u@x.com", "state": "OK", "question": "연차", "channel": "eval"}]
    got = C.fallback_filter(rows, {"from": s, "to": e, "user": "U@x.com", "q": "연차", "feedback": "down"})
    assert [r["trace_id"] for r in got] == ["a"]


# ── routes (seams replaced) ─────────────────────────────────────────────────────
class FakeSql:
    def __init__(self, *, populated=True, rows=None, error=None):
        self.populated, self.rows, self.error, self.calls = populated, rows or [], error, []

    def run(self, token, caller, sql, params):
        self.calls.append((sql, params))
        if self.error:
            raise RuntimeError(self.error)
        if "SELECT 1 AS one" in sql:
            return [{"one": 1}] if self.populated else []
        return self.rows


class FakeConn:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


@pytest.fixture
def env(monkeypatch):
    audits = []
    st = NS(settings=NS(catalog="cat", project_schema=lambda k: "agt_" + k.replace("-", "_"), warehouse_id="w"),
            engine=NS(begin=lambda: FakeConn()))

    async def observable_agent(x, agent_id, **kw):
        if x.email == "stranger@x.com":
            raise Problem(403, "FORBIDDEN", "과제 오너 · 개발자만 볼 수 있습니다")
        return AGENT, PROJECT

    async def agent_source(a, p):
        return {"view": "cat.agt_hr_regs.regs_helper_trace_unified", "location": "cat.agt_hr_regs.regs_helper",
                "experiment_id": "123"}

    async def record(conn, **kw):
        audits.append(kw)

    monkeypatch.setattr(C.O, "observable_agent", observable_agent)
    monkeypatch.setattr(C, "agent_source", agent_source)
    monkeypatch.setattr(C, "get_state", lambda: st)
    monkeypatch.setattr(C.audit, "record", record)
    C._POPULATED.clear()
    return NS(audits=audits, monkeypatch=monkeypatch)


def uc_row(i: int, total: int) -> dict:
    return {"trace_id": f"t{i}", "request_time": "2026-12-10T10:00:00Z", "state": "OK", "execution_duration_ms": 1200,
            "request": json.dumps({"messages": [{"role": "user", "content": LONG_Q}]}),
            "response": json.dumps({"answer": LONG_A}), "user": "u@x.com", "feedback": "true", "total": total}


async def test_list_from_uc_pages_with_total(env):
    sql = FakeSql(rows=[uc_row(i, 45) for i in range(20)])
    env.monkeypatch.setattr(C, "SQL", sql)
    r = await C.list_conversations("ag1", page=2, size=20, x=DEV, q=None, user=None, from_=None, to=None,
                                   feedback=None, status=None)
    assert r["source"] == "uc_trace_table" and r["total"] == 45 and len(r["items"]) == 20
    assert r["items"][0]["question"].endswith("…") and r["items"][0]["feedback"] is True
    assert "LIMIT 20 OFFSET 20" in sql.calls[-1][0] and r["can_view_full"] is False


async def test_list_uc_denied_is_403_with_request_hint(env):
    env.monkeypatch.setattr(C, "SQL", FakeSql(error="[INSUFFICIENT_PERMISSIONS] User does not have SELECT on view"))
    with pytest.raises(Problem) as e:
        await C.list_conversations("ag1", x=DEV, q=None, user=None, from_=None, to=None, feedback=None, status=None,
                                   page=1, size=20)
    assert e.value.status == 403 and e.value.code == "UC_PERMISSION_DENIED"


async def test_list_shell_role_check_first(env):
    with pytest.raises(Problem) as e:
        await C.list_conversations("ag1", x=ctx("stranger@x.com"), q=None, user=None, from_=None, to=None,
                                   feedback=None, status=None, page=1, size=20)
    assert e.value.status == 403


async def test_list_falls_back_to_experiment_when_uc_empty(env):
    env.monkeypatch.setattr(C, "SQL", FakeSql(populated=False))
    now = int(datetime.now(timezone.utc).timestamp() * 1000)

    async def search_agent_rows(a, f, limit=200, fresh=False):
        return [{"trace_id": f"tr-{i}", "time_ms": now - i * 1000, "user": "u@x.com", "state": "OK",
                 "question": "질문", "answer": "답", "tokens": {"total_tokens": 10}} for i in range(25)]

    env.monkeypatch.setattr(C.O, "search_agent_rows", search_agent_rows)
    env.monkeypatch.setattr(C.O, "trace_sources", lambda a: [("123", {})])
    r = await C.list_conversations("ag1", page=2, size=20, x=OWNER, q=None, user=None, from_=None, to=None,
                                   feedback=None, status=None)
    assert r["source"] == "mlflow_experiment" and r["note"] and r["total"] == 25 and len(r["items"]) == 5
    assert r["can_view_full"] is True


async def test_detail_masks_for_developer_full_for_owner_with_audit(env):
    det = [{"trace_id": "t1", "request_time": "2026-12-10T10:00:00Z", "state": "OK", "execution_duration_ms": 1000,
            "request": json.dumps({"messages": [{"role": "user", "content": LONG_Q}]}),
            "response": json.dumps({"answer": LONG_A}),
            "trace_metadata": json.dumps({"mlflow.trace.user": "u@x.com"}), "tags": "{}",
            "assessments": json.dumps([{"name": "user_feedback", "kind": "feedback", "value": "false", "rationale": "틀림",
                                        "by": "u@x.com"}, {"name": "safety", "kind": "feedback", "value": "\"yes\""}]),
            "steps": json.dumps([{"name": "search_documents", "type": "TOOL"}])}]
    env.monkeypatch.setattr(C, "SQL", FakeSql(rows=det))
    d = await C.conversation_detail("ag1", "t1", x=DEV)
    assert d["masked"] and len(d["answer"]) <= C.MASKED_DETAIL_CHARS + 1 and not env.audits
    assert d["feedback"] == {"value": False, "comment": "틀림", "by": "u@x.com"} and d["tools"][0]["name"] == "search_documents"
    d = await C.conversation_detail("ag1", "t1", x=OWNER)
    assert not d["masked"] and d["answer"] == C.extract_text(json.dumps({"answer": LONG_A}), side="a")
    assert env.audits and env.audits[0]["action"] == "conversation.view_full"
    assert d["scores"] == [{"name": "safety", "value": "yes", "source": None}]
