"""Unit tests — observe module pure helpers (no Databricks)."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

from backend.modules import observe as O


def fake_info(tid="tr-1", *, ms=1000, state="TraceState.OK", fb=None, tokens=120, user="u@x.com", session="s1",
              channel="hub-chat", t=1_700_000_000_000, scores=None, expectations=None, label=None):
    assess = []
    if fb is not None:
        assess.append(NS(assessment_id="a1", name="user_feedback", feedback=NS(value=fb), expectation=None,
                         source=NS(source_type="HUMAN", source_id=user), rationale="별로", create_time_ms=t))
    for n, v in (scores or {}).items():
        assess.append(NS(assessment_id=f"s-{n}", name=n, feedback=NS(value=v), expectation=None,
                         source=NS(source_type="LLM_JUDGE", source_id="m"), rationale="r", create_time_ms=t))
    for n, v in (expectations or {}).items():
        assess.append(NS(assessment_id=f"e-{n}", name=n, feedback=None, expectation=NS(value=v),
                         source=NS(source_type="HUMAN", source_id=user), rationale=None, create_time_ms=t))
    tags = {"agent_studio.agent_id": "ag1", "agent_studio.channel": channel, "agent_studio.version": "0.1.0"}
    if label:
        tags["agent_studio.label.reason"] = label
    return NS(trace_id=tid, request_time=t, state=state, execution_duration=ms, request_preview="질문?",
              response_preview="답", assessments=assess, tags=tags,
              trace_metadata={"mlflow.trace.user": user, "mlflow.trace.session": session,
                              "mlflow.trace.tokenUsage": json.dumps({"input_tokens": 100, "output_tokens": 20,
                                                                     "total_tokens": tokens})})


def test_trace_row_normalizes_feedback_scores_expectations_labels():
    r = O.trace_row(fake_info(fb=False, scores={"safety": "yes"}, expectations={"expected_response": "42"},
                              label="needs-fix"))
    assert r["state"] == "OK" and r["ms"] == 1000 and r["tokens"]["total_tokens"] == 120
    assert r["feedback"] == {"value": False, "comment": "별로", "by": "u@x.com"}
    assert r["scores"] == {"safety": "yes"} and r["expectations"] == {"expected_response": "42"}
    assert r["labels"] == {"reason": "needs-fix"} and r["agent_id"] == "ag1" and r["version"] == "0.1.0"


def test_trace_row_falls_back_to_metadata_previews():
    i = fake_info()
    i.request_preview = None
    i.response_preview = None
    i.trace_metadata["mlflow.traceInputs"] = json.dumps({"messages": [{"role": "user", "content": "원래 질문"}]})
    i.trace_metadata["mlflow.traceOutputs"] = json.dumps({"answer": "원래 답"})
    r = O.trace_row(i)
    assert r["question"] == "원래 질문" and r["answer"] == "원래 답"


def test_server_filter_builds_store_syntax_and_escapes_quotes():
    f = O.server_filter({"status": "ERROR", "min_ms": 5000, "user": "a'b@x.com", "channel": "hub-chat",
                         "tag": "reason=needs-fix", "version": "0.2.0"})
    assert "attributes.status = 'ERROR'" in f and "attributes.execution_time_ms > 5000" in f
    assert "metadata.`mlflow.trace.user` = 'ab@x.com'" in f
    assert "tags.`agent_studio.label.reason` = 'needs-fix'" in f and " AND " in f
    assert O.server_filter({}) is None
    assert "attributes.timestamp_ms >" in O.server_filter({"since_h": 24})
    assert O.server_filter({"status": "DROP TABLE"}) is None


def test_client_filter_feedback_tokens_text_and_eval_channel():
    rows = [O.trace_row(fake_info("a", fb=False, tokens=10)), O.trace_row(fake_info("b", fb=True, tokens=5000)),
            O.trace_row(fake_info("c", tokens=50, channel="eval"))]
    assert [r["trace_id"] for r in O.client_filter(rows, {"feedback": "down"})] == ["a"]
    assert [r["trace_id"] for r in O.client_filter(rows, {"feedback": "up"})] == ["b"]
    assert [r["trace_id"] for r in O.client_filter(rows, {"min_tokens": 1000})] == ["b"]
    assert [r["trace_id"] for r in O.client_filter(rows, {})] == ["a", "b"]  # eval replays hidden by default
    assert len(O.client_filter(rows, {"include_eval": True})) == 3
    assert [r["trace_id"] for r in O.client_filter(rows, {"channel": "eval"})] == ["c"]
    assert O.client_filter(rows, {"q": "없는말"}) == []


def test_span_tree_depth_offsets_tokens_and_documents():
    sp = lambda sid, parent, name, typ, s, e, **kw: NS(  # noqa: E731
        span_id=sid, parent_id=parent, name=name, span_type=typ, start_time_ns=s, end_time_ns=e,
        status=NS(status_code="StatusCode.OK"), inputs=kw.get("inputs"), outputs=kw.get("outputs"),
        attributes=kw.get("attributes", {}))
    trace = NS(data=NS(spans=[
        sp("r", None, "agent:x", "AGENT", 0, 3_000_000_000, inputs={"q": "hi"}),
        sp("m", "r", "model", "CHAT_MODEL", 100_000_000, 900_000_000,
           attributes={"mlflow.chat.tokenUsage": json.dumps({"input_tokens": 10, "output_tokens": 2})}),
        sp("k", "r", "search", "RETRIEVER", 1_000_000_000, 1_500_000_000,
           outputs=[{"id": "d1", "page_content": "본문", "metadata": {"doc_uri": "/v/a.pdf"}}]),
    ]))
    out = O.span_tree(trace)
    assert [s["depth"] for s in out] == [0, 1, 1] and out[1]["start_ms"] == 100.0 and out[0]["ms"] == 3000.0
    assert out[1]["tokens"] == {"input_tokens": 10, "output_tokens": 2} and out[1]["status"] == "OK"
    assert out[2]["documents"][0] == {"id": "d1", "uri": "/v/a.pdf", "text": "본문"}
    assert O.span_tree(NS(data=NS(spans=[]))) == []


def test_sessions_and_usage_summary():
    rows = [O.trace_row(fake_info("a", session="s1", t=1_700_000_000_000, fb=False)),
            O.trace_row(fake_info("b", session="s1", t=1_700_000_100_000, state="ERROR")),
            O.trace_row(fake_info("c", session="s2", user="v@x.com", t=1_700_086_400_000, fb=True, ms=9000))]
    ss = O.group_sessions(rows)
    assert ss[0]["session"] == "s2" and ss[1]["turns"] == 2 and ss[1]["errors"] == 1 and ss[1]["thumbs_down"] == 1
    u = O.usage_summary(rows)
    assert u["traces"] == 3 and u["errors"] == 1 and u["sessions"] == 2 and u["users"] == 2
    assert u["thumbs_up"] == 1 and u["thumbs_down"] == 1 and len(u["by_day"]) == 2 and u["p90_ms"] == 9000
    assert O.usage_summary([])["traces"] == 0


# ── traces in UC (decision 2026-12-11): runtime trace experiment + the agent's own experiment ──
def test_trace_sources_and_agent_filter(monkeypatch):
    from backend.modules import observe as O

    a = {"id": "ag-1", "experiment_id": "111"}
    monkeypatch.delenv("AS_TRACE_EXPERIMENT_ID", raising=False)
    assert O.trace_sources(a) == [("111", {})]
    monkeypatch.setenv("AS_TRACE_EXPERIMENT_ID", "999")
    assert O.trace_sources(a) == [("999", {"agent_id": "ag-1"}), ("111", {})]
    assert "tags.`agent_studio.agent_id` = 'ag-1'" in O.server_filter({"agent_id": "ag-1"})


def test_search_agent_rows_merges_and_dedupes(monkeypatch):
    import asyncio

    from backend.modules import observe as O

    monkeypatch.setenv("AS_TRACE_EXPERIMENT_ID", "999")
    seen = []

    async def fake(exp, f, *, limit=200, fresh=False):
        seen.append((exp, f.get("agent_id")))
        return {"999": [{"trace_id": "t2", "time_ms": 2}, {"trace_id": "t1", "time_ms": 1}],
                "111": [{"trace_id": "t1", "time_ms": 1}, {"trace_id": "t0", "time_ms": 0}]}[exp]

    monkeypatch.setattr(O, "search_rows", fake)
    rows = asyncio.run(O.search_agent_rows({"id": "ag-1", "experiment_id": "111"}, {"since_h": 1}, limit=10))
    assert [r["trace_id"] for r in rows] == ["t2", "t1", "t0"]
    assert sorted(seen) == [("111", None), ("999", "ag-1")]
