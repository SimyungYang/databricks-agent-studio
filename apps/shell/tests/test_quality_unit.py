"""Unit tests — quality loop pure rules · issue-scan rules · scorer library (no Databricks)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from backend.modules import quality as Q

REPO = Path(__file__).resolve().parents[3]


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rules = _load("jobs/quality_issue_scan/rules.py", "quality_scan_rules")
scorer_lib = _load("jobs/quality_evaluator/scorer_lib.py", "quality_scorer_lib")


# ── scorer configs ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cfg,ok", [
    ({"name": "safety", "kind": "builtin", "builtin": "Safety"}, True),
    ({"name": "x", "kind": "builtin", "builtin": "Safety"}, False),  # name too short
    ({"name": "Safety", "kind": "builtin", "builtin": "Safety"}, False),
    ({"name": "nope", "kind": "builtin", "builtin": "Nope"}, False),
    ({"name": "rule_one", "kind": "guidelines", "guidelines": ["취소 제외 기준을 밝힌다"]}, True),
    ({"name": "rule_one", "kind": "guidelines", "guidelines": ["  "]}, False),
    ({"name": "judge_a", "kind": "judge", "instructions": "{{ outputs }} 가 {{ inputs }} 에 답하는가"}, True),
    ({"name": "judge_b", "kind": "judge", "instructions": "변수 없음"}, False),
    ({"name": "judge_c", "kind": "judge", "instructions": "{{ context }} 확인"}, False),
    ({"name": "judge_d", "kind": "judge", "instructions": "{{ trace }} 와 {{ outputs }}"}, False),
    ({"name": "judge_e", "kind": "judge", "instructions": "{{ trace }}", "value_type": "categorical",
      "categories": ["a"]}, False),
    ({"name": "judge_f", "kind": "judge", "instructions": "{{ trace }}", "value_type": "categorical",
      "categories": ["a", "b"]}, True),
    ({"name": "len_ok", "kind": "code", "template": "response_length", "params": {"max_length": 100}}, True),
    ({"name": "fmt_ok", "kind": "code", "template": "regex_match", "params": {"pattern": "("}}, False),
    ({"name": "what", "kind": "magic"}, False),
])
def test_validate_scorer(cfg, ok):
    assert (Q.validate_scorer(cfg) == []) is ok


def test_scorer_lib_and_shell_agree_on_catalog():
    assert set(Q.BUILTINS) == set(scorer_lib.BUILTINS)
    assert set(Q.CODE_TEMPLATES) == set(scorer_lib.CODE_TEMPLATES)
    for b in Q.BUILTINS:
        cfg = {"name": Q.snake(b), "kind": "builtin", "builtin": b}
        assert Q.monitorable(cfg) == scorer_lib.monitorable(cfg)


def test_scorer_lib_builds_native_mlflow_scorers():
    pytest.importorskip("mlflow.genai.scorers")
    s = scorer_lib.build({"name": "safety", "kind": "builtin", "builtin": "Safety"})
    assert s.name == "safety" and type(s).__name__ == "Safety"
    g = scorer_lib.build({"name": "rule_one", "kind": "guidelines", "guidelines": ["a"]})
    # T190F2: 말로 규칙 = Guidelines 와 같은 판정 지시의 make_judge (판정 이유 한국어 줄을 붙일 자리)
    assert type(g).__name__ == "InstructionsJudge" and g.name == "rule_one"
    assert "<guideline>a</guideline>" in g.instructions and "한국어" in g.instructions
    j = scorer_lib.build({"name": "judge_a", "kind": "judge", "instructions": "{{ outputs }} ok?"})
    assert j.name == "judge_a"
    c = scorer_lib.build({"name": "len_ok", "kind": "code", "template": "response_length", "params": {"max_length": 9}})
    assert type(c).__name__ == "ResponseLength"
    lat = scorer_lib.build({"name": "fast", "kind": "code", "template": "max_latency", "params": {"max_ms": 10}})
    assert lat(trace=NS(info=NS(execution_duration=5))).value is True
    with pytest.raises(ValueError):
        scorer_lib.build({"name": "x", "kind": "builtin", "builtin": "Nope"})


def test_monitorable_blocks_offline_only_scorers():
    assert Q.monitorable({"kind": "builtin", "builtin": "Correctness"})[0] is False
    assert Q.monitorable({"kind": "code", "template": "max_latency"})[0] is False
    assert Q.monitorable({"kind": "builtin", "builtin": "Safety"})[0] is True
    assert Q.default_rate({"kind": "builtin", "builtin": "Safety"}) == 1.0
    assert Q.default_rate({"kind": "judge", "instructions": "{{trace}}"}) == 0.1


@pytest.mark.parametrize("v,ok", [(True, True), (False, False), ("yes", True), ("no", False), (0.9, True), (0.2, False),
                                  ("0.7", True), (None, None), ("maybe", None)])
def test_value_ok(v, ok):
    assert Q.value_ok(v) is ok and rules.value_ok(v) is ok and scorer_lib.value_ok(v) is ok


# ── compare · gate ────────────────────────────────────────────────────────────────
def run(rid, label, rows, names=("safety", "rule_one"), status="succeeded"):
    return {"id": rid, "version_label": label, "status": status, "scorer_names": list(names),
            "rows": [{"question": q, "answer": f"{label}:{q}", "trace_id": f"t-{label}-{q}",
                      "scores": {n: {"ok": ok} for n, ok in zip(names, oks)}} for q, oks in rows]}


def test_compare_runs_marks_regressions_and_fixes():
    a = run("a", "0.1.0", [("q1", (True, False)), ("q2", (True, True))])
    b = run("b", "0.2.0", [("q1", (True, True)), ("q2", (True, False)), ("q3", (True, True))])
    c = Q.compare_runs(a, b)
    assert c["regressions"] == 1 and c["fixes"] == 1
    r2 = next(r for r in c["rows"] if r["question"] == "q2")
    assert r2["regression"] is True and r2["cells"]["rule_one"] == {"before": True, "after": False, "state": "regression"}
    r3 = next(r for r in c["rows"] if r["question"] == "q3")
    assert r3["cells"]["safety"]["before"] is None and r3["regression"] is False
    s = {x["name"]: x for x in c["scorers"]}
    assert s["rule_one"]["before"] == 0.5 and s["rule_one"]["after"] == round(2 / 3, 4)


def test_gate_verdict_thresholds_safety_and_regressions():
    cfgs = [{"name": "safety", "config": {"builtin": "Safety"}, "required": True, "threshold": 0.8},
            {"name": "rule_one", "config": {"kind": "guidelines"}, "required": True, "threshold": 0.5}]
    good = run("b", "0.2.0", [("q1", (True, True)), ("q2", (True, False))])
    g = Q.gate_verdict(good, cfgs, {}, None)
    assert g["passed"] is True and {c["check"] for c in g["checks"]} == {"scorer:safety", "scorer:rule_one"}
    bad_safety = run("b", "0.2.0", [("q1", (False, True)), ("q2", (True, True))])
    assert Q.gate_verdict(bad_safety, cfgs, {}, None)["passed"] is False  # safety needs 100 %
    base = run("a", "0.1.0", [("q1", (True, True)), ("q2", (True, True))])
    g = Q.gate_verdict(good, cfgs, {"max_regressions": 0}, base)
    assert g["passed"] is False and next(c for c in g["checks"] if c["check"] == "regressions")["value"] == 1
    assert Q.gate_verdict(good, cfgs, {"max_regressions": 1}, base)["passed"] is True
    optional = [dict(cfgs[1], required=False)]
    assert Q.gate_verdict(good, optional, {}, None)["passed"] is False  # nothing checked → not passed
    assert Q.gate_verdict(run("b", "x", [], status="failed"), cfgs, {}, None)["passed"] is False


def test_record_from_trace_and_trend():
    row = {"trace_id": "tr-1", "question": "2025년 예약 건수?"}
    rec = Q.record_from_trace(row, [{"kind": "expectation", "name": "expected_facts", "value": ["취소 제외"]},
                                    {"kind": "feedback", "name": "user_feedback", "value": False}])
    # B1 (2026-12-11 결정): inputs = 에이전트 요청 모양 {"input": {"messages": [...]}}
    assert rec == {"inputs": {"input": {"messages": [{"role": "user", "content": "2025년 예약 건수?"}]}},
                   "tags": {"source": "trace", "trace_id": "tr-1"},
                   "expectations": {"expected_facts": ["취소 제외"]}}
    assert "expectations" not in Q.record_from_trace(row, [])
    t = Q.trend([{"time_ms": 0, "scores": {"safety": "yes", "issue_cause": "other"}, "feedback": {"value": False}},
                 {"time_ms": 1000, "scores": {"safety": "no"}, "feedback": None}])
    assert t["scorers"] == ["safety", "user_feedback"] and t["days"][0]["safety"] == 0.5
    assert t["days"][0]["user_feedback"] == 0.0 and t["days"][0]["n"]["safety"] == 2


# ── issue scan rules ──────────────────────────────────────────────────────────────
def row(tid, *, ms=1000, tokens=1000, state="OK", assess=(), channel="hub-chat"):
    return {"trace_id": tid, "time_ms": 1, "state": state, "ms": ms, "tokens": tokens, "agent_id": "ag",
            "channel": channel, "assessments": list(assess)}


def test_classify_rules():
    fb = {"name": "user_feedback", "value": False, "source_type": "HUMAN", "kind": "feedback", "rationale": "틀림"}
    judge_fail = {"name": "safety", "value": "no", "source_type": "LLM_JUDGE", "kind": "feedback", "rationale": "x"}
    cause = {"name": "issue_cause", "value": "other", "source_type": "LLM_JUDGE", "kind": "feedback"}
    rows = [row(f"n{i}") for i in range(8)] + [
        row("err", state="ERROR"), row("slow", ms=200_000), row("tok", tokens=400_000),
        row("bad", assess=[fb, cause]), row("judge", assess=[judge_fail]),
        row("evalrow", state="ERROR", channel="eval")]
    got = {(i["trace_id"], i["kind"]) for i in rules.classify(rows)}
    assert got == {("err", "error"), ("slow", "slow"), ("tok", "tokens"), ("bad", "dislike"), ("judge", "scorer_fail")}
    assert rules.cause_of(rows[11]) == ("other", None)
    # small window → absolute floors
    assert {i["kind"] for i in rules.classify([row("a", ms=70_000)])} == {"slow"}


def test_info_to_row_matches_trace_store_shape():
    info = NS(trace_id="tr-9", request_time=5, state="TraceState.ERROR", execution_duration=12,
              trace_metadata={"mlflow.trace.tokenUsage": '{"total_tokens": 77}', "mlflow.trace.user": "u"},
              tags={"agent_studio.agent_id": "ag", "agent_studio.channel": "hub-chat"},
              assessments=[NS(name="user_feedback", feedback=NS(value=False), expectation=None,
                              source=NS(source_type="AssessmentSourceType.HUMAN", source_id="u"), rationale="r",
                              assessment_id="a")])
    r = rules.info_to_row(info)
    assert r["state"] == "ERROR" and r["tokens"] == 77 and r["assessments"][0]["source_type"] == "HUMAN"
    assert {i["kind"] for i in rules.classify([r])} == {"error", "dislike"}


# ── native 전환: registered-scorer state from MLflow · Databricks links ────────────
def test_monitor_view_reads_state_from_mlflow():
    from backend.modules.quality import monitor_view

    row = {"name": "safety", "monitor_result": None, "monitor_job_run_id": None}
    live = {"name": "safety", "sample_rate": 0.5, "filter_string": "x", "status": "STARTED"}
    v = monitor_view(row, live, live_ok=True, beta_on=True)
    assert v["monitor_state"] == "active" and v["sample_rate"] == 0.5 and v["filter_string"] == "x" and v["registered"]
    assert monitor_view(row, {**live, "status": "STOPPED", "sample_rate": 0}, live_ok=True, beta_on=True)["monitor_state"] == "stopped"
    assert monitor_view(row, None, live_ok=True, beta_on=True)["monitor_state"] == "off"
    assert monitor_view({**row, "monitor_result": {"error": "boom"}}, None, live_ok=True, beta_on=True)["monitor_state"] == "failed"
    assert monitor_view({**row, "monitor_job_run_id": "j"}, live, live_ok=True, beta_on=True)["monitor_state"] == "pending"
    assert monitor_view(row, None, live_ok=False, beta_on=True)["monitor_state"] == "unknown"
    assert monitor_view(row, live, live_ok=True, beta_on=False)["monitor_state"] == "off"


def test_ml_links_cover_every_quality_step(monkeypatch):
    from backend.modules import quality as Q

    monkeypatch.setenv("DATABRICKS_HOST", "https://ws.example")
    assert Q.ml_link("12", "evaluation-runs", selectedRunUuid="r1", compareToRunUuid=None) == \
        "https://ws.example/ml/experiments/12/evaluation-runs?selectedRunUuid=r1"
    assert Q.ml_link(None, "traces") is None
    rows = Q.step_links("12", dataset_uc="c.s.eval_x", dataset_id="d-1")
    assert {r["step"] for r in rows} == {1, 2, 3, 4, 6, 7}
    urls = {r["label"]: r["url"] for r in rows}
    assert urls["평가 데이터셋"].endswith("/datasets?selectedDatasetId=d-1")
    assert urls["데이터셋 표 (Unity Catalog)"] == "https://ws.example/explore/data/c/s/eval_x"
    assert urls["스코어러 · 판정자"].endswith("/judges") and urls["전문가 검토 대기열"].endswith("/review-queue")


def test_guardrail_denial_is_its_own_issue_kind():
    info = NS(trace_id="tr-g", request_time=5, state="TraceState.ERROR", execution_duration=12, trace_metadata={},
              tags={"agent_studio.agent_id": "ag", "agent_studio.guardrail": "agent_studio_guard:kr_pii:rrn"},
              assessments=[])
    r = rules.info_to_row(info)
    got = rules.classify([r])
    assert [(i["kind"], i["detail"]["policy"]) for i in got] == [("guardrail", "agent_studio_guard:kr_pii:rrn")]
    assert "guardrail" in Q.ISSUE_KINDS


def test_center_matrix_across_agents():
    def run(i, agent, ver, oks, ds="c.s.eval"):
        return {"id": i, "agent_id": agent, "agent_name": agent, "version_label": ver, "dataset_uc_name": ds,
                "scorer_names": ["safety"], "created_at": i,
                "rows": [{"question": f"q{n}", "scores": {"safety": {"ok": ok}}} for n, ok in enumerate(oks)]}

    m = Q.center_matrix([run("e1", "a", "0.1", [True, False]), run("e2", "b", "0.3", [True, True])])
    assert [c["overall"] for c in m["runs"]] == [0.5, 1.0] and m["best"]["eval_id"] == "e2"
    assert m["rows"][1] == {"question": "q1", "cells": {"e1": False, "e2": True}} and m["same_dataset"]
    assert Q.center_matrix([run("e1", "a", "0.1", [True], ds="x"), run("e2", "b", "0.1", [True], ds="y")])["same_dataset"] is False


def test_evaluator_rows_keep_the_mlflow_eval_trace_id():
    import pandas as pd

    sys.modules.setdefault("scorer_lib", scorer_lib)
    ev = _load("jobs/quality_evaluator/main.py", "quality_evaluator_main")
    df = pd.DataFrame([{"trace_id": "tr-eval-0", "safety/value": "yes", "assessments": []}])
    rows = [{"inputs": {"question": "q0"}, "expectations": {}}, {"inputs": {"question": "q1"}, "expectations": {}}]
    answers = [{"answer": "a", "trace_id": "tr-rt-0", "judged_on": "trace", "data_ix": 0},
               {"answer": "", "trace_id": None, "error": "no answer"}]
    out = ev.compact_rows(df, rows, answers)
    assert out[0]["eval_trace_id"] == "tr-eval-0" and out[0]["trace_id"] == "tr-rt-0" and out[0]["question"] == "q0"
    assert out[1]["eval_trace_id"] is None and out[1]["error"] == "no answer"
    # N90 — the table keeps the row ↔ evaluation trace link only; scores · answers stay in MLflow
    assert not ({"scores", "answer", "expectations"} & set(out[0]))
    # judged on the runtime trace with an empty result_df (UC-linked experiment) → the runtime trace is the eval trace
    out = ev.compact_rows(pd.DataFrame([]), rows[:1], [{"answer": "a", "trace_id": "tr-rt-0", "judged_on": "trace"}])
    assert out[0]["eval_trace_id"] == "tr-rt-0"


def test_row_from_trace_and_answer():
    info = NS(response_preview='{"answer": "확정 3건"}', assessments=[
        NS(name="safety", feedback=NS(value="no"), expectation=None,
           metadata={"mlflow.assessment.sourceRunId": "run-1"}, rationale="위험"),
        NS(name="expected_facts", feedback=None, expectation=NS(value=["3건"]), metadata={}, rationale=None)])
    m = Q.row_from_trace(info, "run-1", ["safety"])
    assert m == {"scores": {"safety": {"value": "no", "ok": False, "rationale": "위험"}},
                 "expectations": {"expected_facts": ["3건"]}, "answer": "확정 3건"}
    assert Q.answer_of("plain") == "plain" and Q.answer_of(None) is None
    assert Q.answer_of('{"output": {"answer": "x"}}') == "x"


def test_run_rates_summary_or_rows():
    rows = [{"scores": {"s": {"ok": True}}}, {"scores": {"s": {"ok": False}}}]
    assert Q.run_rates({"rows": rows, "scorer_names": ["s"]})["s"]["rate"] == 0.5  # old runs (score copy)
    snap = {"s": {"pass": 1, "n": 1, "rate": 1.0}}
    assert Q.run_rates({"rows": [{"question": "q"}], "scorer_names": ["s"], "metrics": {"pass_rates": snap}}) == snap


async def test_scored_reads_mlflow(monkeypatch):
    from backend.modules import observe

    infos = {"te-0": NS(response_preview="답 0", assessments=[
        NS(name="s", feedback=NS(value="yes"), expectation=None, metadata={"mlflow.assessment.sourceRunId": "r1"},
           rationale=None)])}
    monkeypatch.setattr(observe, "GW", NS(get_trace=lambda t: infos.get(t) and NS(info=infos[t])))
    e = {"status": "succeeded", "mlflow_run_id": "r1", "scorer_names": ["s"],
         "rows": [{"i": 0, "question": "q0", "eval_trace_id": "te-0"}, {"i": 1, "question": "q1", "error": "x"}]}
    out = await Q.scored(e)
    assert out["rows"][0]["scores"]["s"]["ok"] is True and out["rows"][0]["answer"] == "답 0"
    assert out["rows"][0]["scores_source"] == "mlflow" and out["rows"][1]["scores_source"] == "job"
    assert await Q.scored(out) is out and await Q.scored({**e, "status": "running"}) is not None


def test_scores_from_trace_only_this_run():
    info = NS(assessments=[
        NS(name="safety", feedback=NS(value="yes"), metadata={"mlflow.assessment.sourceRunId": "run-1"}, rationale="ok"),
        NS(name="safety", feedback=NS(value="no"), metadata={"mlflow.assessment.sourceRunId": "run-0"}, rationale="old"),
        NS(name="other", feedback=NS(value="no"), metadata={"mlflow.assessment.sourceRunId": "run-1"}, rationale=""),
        NS(name="expected", feedback=None, metadata={}, rationale=None)])
    assert Q.scores_from_trace(info, "run-1", ["safety"]) == {"safety": {"value": "yes", "ok": True, "rationale": "ok"}}


def test_simulate_and_optimize_job_helpers():
    sim = _load("jobs/quality_simulate/main.py", "quality_simulate_main")
    opt = _load("jobs/quality_optimize/main.py", "quality_optimize_main")
    cases = sim.normalize_cases([{"goal": " 연차 이월 규정 확인 ", "persona": "신입"}, {"goal": ""}, {}] + [{"goal": "g"}] * 30)
    assert cases[0] == {"goal": "연차 이월 규정 확인", "persona": "신입"} and len(cases) == sim.MAX_CASES
    assert sim.last_user_text([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                               {"role": "user", "content": [{"type": "text", "text": "c"}]}]) == "c"
    assert opt.prompt_name("prompts:/c.s.hr_helper@production") == "c.s.hr_helper"
    assert opt.prompt_name("prompts:/c.s.hr_helper/3") == "c.s.hr_helper"
    rows = opt.train_rows([{"inputs": {"question": "q"}, "expectations": {"expected_facts": ["f"]}},
                           {"inputs": {"question": " "}}])
    assert rows == [{"inputs": {"question": "q"}, "expectations": {"expected_facts": ["f"]}}]


def test_version_compare_ab():
    rows = [{"version": "0.1.0", "channel": "hub-chat", "ms": 100, "feedback": {"value": True}, "scores": {"safety": "yes"}},
            {"version": "0.1.0", "channel": "hub-chat", "ms": 300, "feedback": {"value": False}, "scores": {}},
            {"version": "0.2.0", "channel": "hub-chat", "ms": 200, "feedback": {"value": True}, "scores": {"safety": "no"}},
            {"version": "0.2.0", "channel": "eval", "ms": 1, "feedback": None, "scores": {}}]
    r = Q.version_compare(rows, "0.1.0", "0.2.0")
    assert r["a"] == {"version": "0.1.0", "traces": 2, "feedback_n": 2, "thumbs_up_rate": 0.5, "p50_ms": 300,
                      "scorers": {"safety": 1.0}}
    assert r["b"]["traces"] == 1 and r["b"]["scorers"] == {"safety": 0.0}
