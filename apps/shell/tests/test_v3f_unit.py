"""T190F unit tests — B1 dataset inputs · feedback values · native issues view · dashboard helpers (ops.dash_*)."""

import pytest

from backend.errors import Problem
from backend.modules import ops
from backend.modules import quality as Q


# ── B1: dataset inputs in the agent request shape ─────────────────────────────────────
def test_request_inputs_puts_history_first_and_question_last():
    r = Q.request_inputs("  그럼 3박이면?  ", [{"role": "user", "content": "미국 출장 일비?"},
                                            {"role": "assistant", "content": "하루 US$60"}, {"role": "user", "content": " "}])
    assert r == {"input": {"messages": [{"role": "user", "content": "미국 출장 일비?"},
                                        {"role": "assistant", "content": "하루 US$60"},
                                        {"role": "user", "content": "그럼 3박이면?"}]}}


@pytest.mark.parametrize("inputs,q,hist", [
    ({"question": "연차 며칠?"}, "연차 며칠?", []),
    ({"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}]},
     "c", [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]),
    ({"input": {"messages": [{"role": "user", "content": "x"}]}}, "x", []),
    ({}, "", []),
])
def test_question_and_history_of_every_shape(inputs, q, hist):
    assert Q.question_of(inputs) == q
    assert Q.history_of(inputs) == hist


def test_record_from_trace_uses_full_request_messages():
    req = '{"messages": [{"role": "user", "content": "첫 질문"}, {"role": "assistant", "content": "답"}, {"role": "user", "content": "둘째"}]}'
    rec = Q.record_from_trace({"trace_id": "tr-9", "question": "둘째"}, [], req)
    assert rec["inputs"]["input"]["messages"][-1] == {"role": "user", "content": "둘째"}
    assert len(rec["inputs"]["input"]["messages"]) == 3
    assert Q.trace_request_messages("not json") is None


def test_record_of_keeps_tags_and_history():
    r = Q.RecordIn(question="반차 쓰면?", history=[Q.MessageIn(role="user", content="연차 규정")],
                   expected_facts=["0.5일", " "], tags={"topic": "휴가", "source": "x"})
    rec = Q.record_of(r)
    assert rec["inputs"]["input"]["messages"][0]["content"] == "연차 규정"
    assert rec["tags"] == {"topic": "휴가", "source": "human"}
    assert rec["expectations"] == {"expected_facts": ["0.5일"]}


def test_record_view_reads_both_shapes():
    old = Q._record_view({"dataset_record_id": "r1", "inputs": {"question": "q"}, "tags": {"source": "trace", "trace_id": "t"}})
    new = Q._record_view({"dataset_record_id": "r2", "inputs": Q.request_inputs("q2", [{"role": "user", "content": "h"}]),
                          "tags": {"source": "human", "topic": "출장"}})
    assert (old["question"], old["shape"], old["trace_id"]) == ("q", "question", "t")
    assert (new["question"], new["shape"], new["history"][0]["content"], new["tags"]) == ("q2", "messages", "h", {"topic": "출장"})


# ── 3.1 feedback ─────────────────────────────────────────────────────────────────────
def test_feedback_value_by_kind():
    assert Q.feedback_value("bool", "예") is True and Q.feedback_value("bool", False) is False
    assert Q.feedback_value("number", "4") == 4.0
    assert Q.feedback_value("category", " 일부 맞음 ") == "일부 맞음"
    for kind, v in (("bool", "maybe"), ("number", "x"), ("text", "  ")):
        with pytest.raises(Problem):
            Q.feedback_value(kind, v)


def test_feedback_in_name_rule():
    Q.FeedbackIn(agent_id="a", name="factual_correct", value=True)
    with pytest.raises(Exception):
        Q.FeedbackIn(agent_id="a", name="Bad Name", value=True)


# ── B6 native issues ─────────────────────────────────────────────────────────────────
def test_native_issue_view_reads_fields_defensively():
    v = Q.native_issue_view({"name": "experiments/1/issues/iss-7", "title": "근거 없는 금액 답", "severity": "HIGH",
                             "status": "PENDING", "evidence": [{"trace_id": "tr-1"}, "tr-2"]}, "1")
    assert v["id"] == "iss-7" and v["status_label"] == "미해결" and v["trace_ids"] == ["tr-1", "tr-2"]
    assert v["trace_count"] == 2 and "selectedIssueId=iss-7" in v["url"]


# ── dashboard helpers ────────────────────────────────────────────────────────────────
def test_dash_filter_uses_named_params_only():
    w, p = ops.dash_filter(days=400, project="hr-regs", agent="regs-helper", model="claude", has_model=True)
    assert ":project" in w and ":agent" in w and ":model" in w and "hr-regs" not in w
    assert {x["name"]: x["value"] for x in p} == {"days": "90", "project": "hr-regs", "agent": "regs-helper", "model": "claude"}
    w2, p2 = ops.dash_filter(days=7, agent="a", has_agent=False)
    assert ":agent" not in w2 and len(p2) == 1


def test_month_forecast_and_rate():
    assert ops.month_forecast(10.0, 15, 31) == pytest.approx(20.6667, rel=1e-3)
    assert ops.month_forecast(1, 0, 30) is None
    assert ops.rate(3, 4) == 0.75 and ops.rate(0, 0) is None


def test_spikes_orders_by_growth_and_drops_small():
    rows = [{"project_key": "a", "week": "prev", "usd": 1}, {"project_key": "a", "week": "cur", "usd": 3},
            {"project_key": "b", "week": "prev", "usd": 1}, {"project_key": "b", "week": "cur", "usd": 1.1},
            {"project_key": "c", "week": "cur", "usd": 0.5}, {"project_key": "d", "week": "cur", "usd": 0.001}]
    out = ops.spikes(rows)
    assert [d["project_key"] for d in out] == ["a", "c"]
    assert out[0]["pct"] == 200.0 and out[1]["pct"] is None


def test_drops_only_when_this_week_lower():
    rows = [{"project_key": "p", "agent": "x", "week": "prev", "avg": 0.9, "n": 5},
            {"project_key": "p", "agent": "x", "week": "cur", "avg": 0.7, "n": 5},
            {"project_key": "p", "agent": "y", "week": "prev", "avg": 0.5, "n": 5},
            {"project_key": "p", "agent": "y", "week": "cur", "avg": 0.8, "n": 5}]
    assert ops.drops(rows) == [{"project_key": "p", "agent": "x", "prev": 0.9, "cur": 0.7}]


def test_summary_overall_rate():
    from backend.modules import quality_summary as S

    assert S.overall_rate({"metrics": {"pass_rate": 0.9}}) == 0.9
    assert S.overall_rate({"pass_rates": {"a": {"rate": 1.0}, "b": {"rate": 0.5}, "c": {"rate": None}}}) == 0.75
    assert S.overall_rate({"pass_rates": {}}) is None
