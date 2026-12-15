"""멀티 에이전트 흐름 — Spec workflow 검사 · 패턴 · Jobs 변환 · 실행기 · 실행 결과 해석 · 배치 태스크 (pure, no I/O)."""

from __future__ import annotations

import asyncio
import base64
import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_spec import validate_spec
from agent_spec.workflow import Workflow, check, errors_of
from backend.modules.workflows import (fold_supervisor, function_sql, node_of_task, rank, run_detail, task_state, yes)
from backend.modules.workflows import compile_jobs, engine, patterns

ROOT = Path(__file__).resolve().parents[3]
HUB = [{"source": "hub", "ref": "hub://a1", "name": "요약"}, {"source": "genie", "ref": "genie://s1", "name": "매출"},
       {"source": "hub", "ref": "hub://a3", "name": "검토"}]


def wf_of(pattern: str, targets=HUB) -> Workflow:
    return Workflow.model_validate(patterns.build(pattern, targets))


def codes(issues):
    return {i["rule"] for i in issues if i["level"] == "error"}


# ── patterns · checks ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("p", ["supervisor", "sequential", "parallel", "handoff", "review_loop", "custom"])
def test_every_pattern_is_valid_when_slots_are_filled(p):
    wf = wf_of(p)
    assert errors_of(check(wf)) == [], check(wf)
    assert wf.pattern == p


def test_empty_slots_ask_to_pick_an_agent():
    wf = wf_of("sequential", [])
    errs = errors_of(check(wf))
    assert {e["rule"] for e in errs} == {"W08"} and len(errs) == 3


def test_cycle_unreachable_and_branch_rules():
    raw = patterns.build("sequential", HUB)
    raw["edges"].append({"from": "step_3", "to": "step_1"})
    # 대화형: 되돌아가는 연결 = 반복 한도 안에서 허용(경고), 예약 · 배치: 오류
    assert [i["level"] for i in check(Workflow.model_validate(raw)) if i["rule"] == "W02"] == ["warn"]
    raw["run"] = {"mode": "batch"}
    assert "W02" in codes(check(Workflow.model_validate(raw)))
    raw = patterns.build("sequential", HUB)
    raw["nodes"].append({"id": "lonely", "kind": "transform", "template": "x"})
    assert "W03" in codes(check(Workflow.model_validate(raw)))
    raw = patterns.build("handoff", HUB)
    raw["edges"][1]["branch"] = "maybe"
    assert "W04" in codes(check(Workflow.model_validate(raw)))
    raw = patterns.build("sequential", HUB)
    raw["edges"].append({"from": "step_1", "to": "ghost"})
    assert "W01" in codes(check(Workflow.model_validate(raw)))


def test_batch_rules_supervisor_blocked_and_identity_warning():
    raw = patterns.build("supervisor", HUB)
    raw["run"] = {"mode": "batch"}
    assert "W05" in codes(check(Workflow.model_validate(raw)))
    raw = patterns.build("sequential", HUB)
    raw["run"] = {"mode": "batch"}
    errs = [i for i in check(Workflow.model_validate(raw)) if i["level"] == "error"]
    # 리드 결정 12-16 — 예약 · 배치는 게시 에이전트를 못 부름(실행 SP 없음): 노드마다 W09 오류 + 이유
    assert [i["node"] for i in errs if i["rule"] == "W09"] == [n["id"] for n in raw["nodes"]
                                                                if n["kind"] == "agent" and n["target"]["source"] != "genie"]
    assert all("Genie · UC 함수 · 모델 호출" in i["message"] for i in errs if i["rule"] == "W09")


def test_for_each_body_must_be_one_node():
    raw = patterns.build("review_loop", HUB)
    raw["nodes"][1]["loop"] = {"mode": "for_each", "items": "{{input}}", "body": ["writer", "reviewer"]}
    assert "W06" in codes(check(Workflow.model_validate(raw)))


def test_disabled_node_is_bypassed():
    raw = patterns.build("sequential", HUB)
    raw["nodes"][2]["disabled"] = True  # step_2
    raw["nodes"][3]["input"] = "{{nodes.step_1.output}}"
    wf = Workflow.model_validate(raw)
    assert errors_of(check(wf)) == []
    from agent_spec.workflow import effective_edges

    assert ("step_1", "step_3", None) in effective_edges(wf)


def spec_with(workflow: dict | None) -> dict:
    s = {"metadata": {"name": "flow-bot", "display_name": "흐름", "project": "zz-test", "owner_group": "agt-zz-test-owners"},
         "spec": {"model": {"service": "c.s.llm"}, "instructions": {"text": "흐름을 돕니다"}}}
    if workflow is not None:
        s["spec"]["workflow"] = workflow
    return s


def test_r27_blocks_broken_flow_and_passes_valid_one():
    ok = validate_spec(spec_with(wf_of("sequential").dump()))
    assert ok.ok, ok.errors
    broken = patterns.build("sequential", HUB)
    broken["edges"].append({"from": "step_3", "to": "step_1"})
    broken["run"] = {"mode": "batch"}
    bad = validate_spec(spec_with(broken))
    assert not bad.ok and bad.errors[0].rule == "R27"
    # no workflow → hash unchanged by the new field
    assert validate_spec(spec_with(None)).spec_hash == validate_spec(spec_with(None)).spec_hash
    assert "workflow" not in validate_spec(spec_with(None)).spec["spec"]


def test_supervisor_folds_members_into_tools_and_replaces_previous():
    wf = wf_of("supervisor")
    spec = {"tools": [{"kind": "mcp_service", "id": "genie_one", "service": "system.ai.genie_one_mcp", "include_tools": ["x"]}]}
    fold_supervisor(spec, wf, None)
    kinds = {t["id"]: t["kind"] for t in spec["tools"]}
    assert kinds == {"genie_one": "mcp_service", "member_1": "a2a", "member_2": "genie_agent", "member_3": "a2a"}
    assert next(t for t in spec["tools"] if t["id"] == "member_1")["agent"] == "hub://a1"
    fold_supervisor(spec, wf_of("sequential"), wf.dump())  # switching away removes folded tools
    assert [t["id"] for t in spec["tools"]] == ["genie_one"]
    r = validate_spec(spec_with(None) | {"spec": spec_with(None)["spec"] | {"tools": patterns.supervisor_tools(wf.dump()),
                                                                             "workflow": wf.dump()}})
    assert r.ok, r.errors


def test_rank_puts_matching_agents_first():
    items = [{"name": "회의록 정리", "description": "회의 요약"}, {"name": "매출 분석", "description": "월별 매출 질문"}]
    assert rank(items, "매출")[0]["name"] == "매출 분석"
    assert rank(items, "") == items


# ── Jobs compile ────────────────────────────────────────────────────────────────────────────────────
def compiled(raw: dict, **kw) -> dict:
    return compile_jobs.compile_workflow(Workflow.model_validate(raw), name="zz-flow-zz-test-x", root="/Workspace/b/files",
                                         project="zz-test", agent_id="A", **kw)


def tasks_by_key(s):
    return {t["task_key"]: t for t in s["tasks"]}


def payload(t):
    p = next(x for x in t["spark_python_task"]["parameters"] if x.startswith("--payload_b64="))
    return json.loads(base64.b64decode(p.split("=", 1)[1]))


def refs(t):
    p = next(x for x in t["spark_python_task"]["parameters"] if x.startswith("--refs_b64="))
    return json.loads(base64.b64decode(p.split("=", 1)[1]))


def test_sequential_chain_and_job_fields():
    raw = patterns.build("sequential", HUB)
    raw["run"] = {"mode": "batch", "schedule": {"cron": "0 0 9 ? * MON-FRI"}, "parameters": [{"name": "month", "default": "2026-11"}],
                  "notifications": {"on_failure": ["a@x.com"]}, "run_as": {"kind": "service_principal", "application_id": "sp-1"},
                  "limits": {"timeout_s": 7200, "max_concurrent_runs": 2, "budget_policy_id": "bp-1"},
                  "trigger": {"kind": "table_update", "tables": ["c.s.t"]}}
    s = compiled(raw, agent_urls={"hub://a1": {"url": "https://app-a1", "agent_ref": "a1@1.0.0"}})
    t = tasks_by_key(s)
    assert list(t) == ["step_1", "step_2", "step_3", "finish"]
    assert "depends_on" not in t["step_1"] and t["step_2"]["depends_on"] == [{"task_key": "step_1"}]
    assert payload(t["step_1"])["app_url"] == "https://app-a1" and payload(t["step_1"])["agent_ref"] == "a1@1.0.0"
    assert t["step_1"]["spark_python_task"]["python_file"] == "/Workspace/b/files/jobs/workflows_task/main.py"
    assert s["schedule"]["quartz_cron_expression"] == "0 0 9 ? * MON-FRI" and s["schedule"]["timezone_id"] == "Asia/Seoul"
    assert s["trigger"]["table_update"]["table_names"] == ["c.s.t"]
    assert s["email_notifications"] == {"on_failure": ["a@x.com"]}
    assert s["run_as"] == {"service_principal_name": "sp-1"}
    assert s["budget_policy_id"] == "bp-1" and s["max_concurrent_runs"] == 2 and s["timeout_seconds"] == 7200
    assert {p["name"] for p in s["parameters"]} == {"input", "params_b64", "month"}
    assert s["tags"]["agent_studio_flow"] == "A"
    from databricks.sdk.service.jobs import JobSettings

    js = JobSettings.from_dict(s)  # the SDK accepts every field
    assert len(js.tasks) == 4 and js.tasks[1].depends_on[0].task_key == "step_1"


def test_condition_branches_and_merge_run_if():
    raw = patterns.build("handoff", HUB)
    raw["nodes"][1]["condition"] = {"left": "{{nodes.start.output}}", "op": "eq", "right": "매출"}
    s = compiled(raw)
    t = tasks_by_key(s)
    assert t["triage"]["condition_task"] == {"op": "EQUAL_TO", "left": "{{tasks.start.values.response}}", "right": "매출"}
    assert t["agent_a"]["depends_on"] == [{"task_key": "triage", "outcome": "true"}]
    assert t["agent_b"]["depends_on"] == [{"task_key": "triage", "outcome": "false"}]
    assert t["finish"]["run_if"] == "NONE_FAILED" and len(t["finish"]["depends_on"]) == 2
    raw = patterns.build("handoff", HUB)  # judge → small judge task, then If/else on its answer
    s = compiled(raw, model_service="c.s.llm")
    t = tasks_by_key(s)
    assert payload(t["triage__judge"])["model_service"] == "c.s.llm"
    assert t["triage"]["depends_on"] == [{"task_key": "triage__judge"}]
    assert t["triage"]["condition_task"]["left"] == "{{tasks.triage__judge.values.response}}"


def test_parallel_join_and_on_error_continue():
    raw = patterns.build("parallel", HUB)
    raw["nodes"][2]["on_error"] = "continue"
    raw["nodes"][5]["join"] = {"mode": "any_success"}
    t = tasks_by_key(compiled(raw))
    assert "fan" not in t and "start" not in t  # pass-through nodes have no task
    assert {d["task_key"] for d in t["merge"]["depends_on"]} == {"branch_1", "branch_2", "branch_3"}
    assert t["merge"]["run_if"] == "AT_LEAST_ONE_SUCCESS"


def test_until_loop_is_unrolled_with_checks_and_pick():
    s = compiled(patterns.build("review_loop", HUB))
    t = tasks_by_key(s)
    assert {"writer", "reviewer", "writer__r2", "reviewer__r2", "writer__r3", "reviewer__r3", "repeat__c1__judge",
            "repeat__c1", "repeat__c2", "repeat"} <= set(t)
    assert t["writer__r2"]["depends_on"] == [{"task_key": "repeat__c1", "outcome": "false"}]
    assert t["reviewer__r2"]["depends_on"] == [{"task_key": "writer__r2"}]
    assert t["repeat"]["run_if"] == "ALL_DONE"
    assert {d["task_key"] for d in t["repeat"]["depends_on"]} == {"reviewer", "reviewer__r2", "reviewer__r3"}
    assert refs(t["writer__r2"])["reviewer"] == ["reviewer", "response"]  # round 2 writer reads round 1 review
    assert refs(t["finish"])["writer"] == ["repeat", "writer"]  # after the loop: picked value
    assert t["finish"]["depends_on"] == [{"task_key": "repeat"}]


def test_for_each_loop_uses_native_task_and_collect():
    raw = patterns.build("sequential", HUB)
    raw["nodes"].insert(1, {"id": "each", "kind": "loop", "name": "목록마다",
                            "loop": {"mode": "for_each", "items": "{{params.items}}", "body": ["step_1"], "concurrency": 3}})
    raw["edges"] = [{"from": "start", "to": "each"}, {"from": "each", "to": "step_2"}, {"from": "step_2", "to": "step_3"},
                    {"from": "step_3", "to": "finish"}]
    raw["nodes"][3]["input"] = "{{nodes.each.output}}"
    wf = Workflow.model_validate(raw)
    assert errors_of(check(wf)) == [], check(wf)
    t = tasks_by_key(compiled(raw))
    fe = t["each__each"]["for_each_task"]
    assert fe["inputs"] == "{{job.parameters.items}}" and fe["concurrency"] == 3
    assert fe["task"]["task_key"] == "each__item" and "--item={{input}}" in fe["task"]["spark_python_task"]["parameters"]
    assert t["each"]["depends_on"] == [{"task_key": "each__each"}] and payload(t["each"])["kind"] == "collect"
    assert t["step_2"]["depends_on"] == [{"task_key": "each"}]


def test_approval_on_agent_node_adds_wait_task_and_retry():
    raw = patterns.build("sequential", HUB)
    raw["nodes"][1] |= {"approval": True, "on_error": "retry", "retries": 2}
    t = tasks_by_key(compiled(raw))
    assert t["step_1__approve"]["spark_python_task"]["parameters"][1] == "--kind=approval"
    assert t["step_1"]["depends_on"] == [{"task_key": "step_1__approve"}] and t["step_1"]["max_retries"] == 2


def test_dynamic_reference_translation():
    assert compile_jobs.dyn("{{nodes.a.output}} {{params.m}} {{input}}") == \
        "{{tasks.a.values.response}} {{job.parameters.m}} {{job.parameters.input}}"
    assert compile_jobs.job_name("zz-test", "flow-bot", "zz-flow") == "zz-flow-zz-test-flow-bot"


# ── engine (interactive preview) ───────────────────────────────────────────────────────────────────
def collect(wf, inp="질문", **cb):
    async def go():
        return [e async for e in engine.run_flow(wf, inp, **cb)]
    return asyncio.run(go())


def echo_agent(log):
    async def call(node, text):
        log.append((node.id, text))
        await asyncio.sleep(0.01)
        return {"answer": f"{node.id}:{text[:20]}", "trace_id": f"tr-{node.id}"}
    return call


def test_engine_sequential_passes_outputs_forward():
    log = []
    ev = collect(wf_of("sequential"), call_agent=echo_agent(log))
    done = ev[-1]
    assert done["type"] == "done" and done["ok"] and done["calls"] == 3
    assert log[0] == ("step_1", "질문") and log[1][1].startswith("step_1:")
    assert done["answer"].startswith("step_3:")
    assert any(e.get("trace_id") == "tr-step_2" for e in ev)


def test_engine_parallel_runs_branches_together_and_joins():
    log = []
    ev = collect(wf_of("parallel"), call_agent=echo_agent(log))
    starts = [e["node"] for e in ev if e["type"] == "node_start"]
    assert {"branch_1", "branch_2", "branch_3"} <= set(starts)
    assert ev[-1]["ok"] and "[1] branch_1:" in ev[-1]["answer"] and "[3] branch_3:" in ev[-1]["answer"]


def test_engine_condition_skips_the_branch_not_taken():
    log = []

    async def judge(q, text):
        return False
    ev = collect(wf_of("handoff"), call_agent=echo_agent(log), judge=judge)
    assert {"type": "node_skip", "node": "agent_a"} in ev
    assert [n for n, _ in log] == ["agent_b"] and ev[-1]["answer"].startswith("agent_b:")


def test_engine_until_loop_stops_when_review_passes():
    calls = []

    async def agent(node, text):
        calls.append(node.id)
        if node.id == "reviewer":
            return {"answer": "통과" if calls.count("reviewer") == 2 else "보완 필요"}
        return {"answer": f"초안 {calls.count('writer')}"}
    ev = collect(wf_of("review_loop"), call_agent=agent)
    assert calls == ["writer", "reviewer", "writer", "reviewer"]
    assert ev[-1]["answer"] == "초안 2"
    assert any(e["node"] == "repeat" and e.get("rounds") == 2 for e in ev if e["type"] == "node_done")


def test_engine_for_each_and_error_policies():
    raw = patterns.build("sequential", HUB)
    raw["nodes"].insert(1, {"id": "each", "kind": "loop", "loop": {"mode": "for_each", "items": "{{input}}", "body": ["step_1"],
                                                                  "concurrency": 2}})
    raw["nodes"][2]["input"] = "항목 {{item}}"
    raw["edges"] = [{"from": "start", "to": "each"}, {"from": "each", "to": "step_2"}, {"from": "step_2", "to": "step_3"},
                    {"from": "step_3", "to": "finish"}]
    raw["nodes"][3]["input"] = "{{nodes.each.output}}"
    log = []
    ev = collect(Workflow.model_validate(raw), inp='["가", "나", "다"]', call_agent=echo_agent(log))
    assert sorted(t for n, t in log if n == "step_1") == ["항목 가", "항목 나", "항목 다"] and ev[-1]["ok"]

    async def boom(node, text):
        if node.id == "step_2":
            raise RuntimeError("down")
        return {"answer": "ok"}
    ev = collect(wf_of("sequential"), call_agent=boom)
    assert ev[-1]["ok"] is False and ev[-1]["node"] == "step_2"
    assert {"type": "node_skip", "node": "step_3", "reason": "앞 노드 실패"} in ev
    raw = patterns.build("sequential", HUB)
    raw["nodes"][2]["on_error"] = "continue"
    assert collect(Workflow.model_validate(raw), call_agent=boom)[-1]["ok"] is True
    raw["nodes"][2] |= {"on_error": "retry", "retries": 2}
    tries = {"n": 0}

    async def flaky(node, text):
        if node.id == "step_2":
            tries["n"] += 1
            if tries["n"] < 3:
                raise RuntimeError("flaky")
        return {"answer": "ok"}
    assert collect(Workflow.model_validate(raw), call_agent=flaky)[-1]["ok"] and tries["n"] == 3


def test_engine_call_limit_and_approval_rejection():
    raw = patterns.build("sequential", HUB)
    raw["run"] = {"limits": {"max_node_calls": 2}}
    ev = collect(Workflow.model_validate(raw), call_agent=echo_agent([]))
    assert ev[-1]["ok"] is False and "횟수" in ev[-1]["error"]
    raw = patterns.build("sequential", HUB)
    raw["nodes"][1]["approval"] = True

    async def no(node, text):
        return False
    ev = collect(Workflow.model_validate(raw), call_agent=echo_agent([]), approve=no)
    assert ev[-1]["ok"] is False and "승인" in ev[-1]["error"]


def test_engine_supervisor_calls_only_the_lead():
    log = []
    ev = collect(wf_of("supervisor"), call_agent=echo_agent(log))
    assert [n for n, _ in log] == ["lead"] and ev[-1]["answer"].startswith("lead:")


def test_render_and_conditions():
    ctx = {"inp": "q", "outputs": {"a": "42"}, "params": {"m": "11"}, "item": None, "round_": 2}
    assert engine.render("{{input}}/{{nodes.a.output}}/{{params.m}}/{{loop.round}}/{{x}}", **ctx) == "q/42/11/2/{{x}}"
    from agent_spec.workflow import Condition

    ev = lambda **c: asyncio.run(engine.evaluate(Condition(**c), ctx, None))  # noqa: E731
    assert ev(left="{{nodes.a.output}}", op="gt", right="40") and ev(left="{{nodes.a.output}}", op="eq", right="42.0")
    assert ev(left="안녕 통과", op="contains", right="통과") and not ev(left="x", op="ne", right="x")


# ── run results (Jobs) ──────────────────────────────────────────────────────────────────────────────
def T(key, res=None, life="TERMINATED", term=None, run_id=1):
    st = SimpleNamespace(result_state=SimpleNamespace(value=res) if res else None,
                         life_cycle_state=SimpleNamespace(value=life))
    status = SimpleNamespace(state=None, termination_details=SimpleNamespace(code=SimpleNamespace(value=term)) if term else None)
    return SimpleNamespace(task_key=key, state=st, status=status, start_time=1, end_time=2, execution_duration=10,
                           attempt_number=0, run_id=run_id, run_page_url="u")


def test_task_key_and_state_mapping():
    assert node_of_task("writer__r2") == ("writer", {"round": 2})
    assert node_of_task("repeat__c1") == ("repeat", {"role": "check", "round": 1})
    assert node_of_task("step_1__approve") == ("step_1", {"role": "approval"})
    assert task_state(T("a", "SUCCESS")) == "succeeded"
    assert task_state(T("a", "FAILED")) == "failed"
    assert task_state(T("a", "EXCLUDED")) == "skipped"
    assert task_state(T("a", None, "RUNNING")) == "running"
    assert task_state(T("a", None, "TERMINATED", "EXCLUDED")) == "skipped"
    run = SimpleNamespace(run_id=9, state=SimpleNamespace(result_state=SimpleNamespace(value="FAILED"),
                                                          life_cycle_state=SimpleNamespace(value="TERMINATED"), state_message="x"),
                          start_time=0, end_time=1, run_duration=5, trigger=None, run_page_url="u",
                          tasks=[T("writer", "SUCCESS"), T("writer__r2", "FAILED", run_id=2), T("writer__r3", "EXCLUDED")])
    d = run_detail(run, {"writer": {"output": "초안"}})
    assert d["state"] == "failed" and d["nodes"]["writer"]["state"] == "failed" and d["nodes"]["writer"]["rounds"] == 3
    assert d["tasks"][0]["output"] == "초안"


def test_function_sql_uses_named_parameters_and_yes():
    sql, params = function_sql("c.s.f", {"a": "x'; drop", "n": 3, "bad-key": 1})
    assert sql == "SELECT c.s.f(a => :a, n => :n) AS result" and params == [{"name": "a", "value": "x'; drop"},
                                                                             {"name": "n", "value": "3"}]
    with pytest.raises(ValueError):
        function_sql("c.s.f; drop", {})
    assert yes("예, 맞습니다") and yes("Yes") and not yes("아니오")


# ── batch task script (jobs/workflows_task/main.py) ────────────────────────────────────────────────
def task_mod():
    spec = importlib.util.spec_from_file_location("workflows_task_main", ROOT / "jobs/workflows_task/main.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["workflows_task_main"] = m
    spec.loader.exec_module(m)
    return m


class FakeW:
    def __init__(self, logs: dict[str, str], iterations=None):
        self.logs = logs
        keys = list(logs)
        self.jobs = SimpleNamespace(
            get_run=lambda run_id: SimpleNamespace(
                tasks=[SimpleNamespace(task_key=k, run_id=100 + i) for i, k in enumerate(keys)],
                iterations=[SimpleNamespace(run_id=900 + i) for i in range(len(iterations or []))]),
            get_run_output=lambda run_id: SimpleNamespace(
                logs=(iterations or [])[run_id - 900] if run_id >= 900 else self.logs[keys[run_id - 100]]))


def mark(out):
    return f"x\nAGENT_STUDIO_RESULT={json.dumps(out, ensure_ascii=False)}\n"


def args(m, kind, node=None, refs_=None, extra=None, inp="질문", params=None):
    return SimpleNamespace(kind=kind, payload_b64=compile_jobs.b64({"kind": kind, "node": node, **(extra or {})}),
                           refs_b64=compile_jobs.b64(refs_ or {}), params_b64=compile_jobs.b64(params or {}), input=inp,
                           run_id="7", task_key="t", warehouse_id="", item="")


def test_task_script_templates_pick_and_collect():
    m = task_mod()
    w = FakeW({"writer": mark({"output": "초안1"}), "reviewer": mark({"output": "보완"}),
               "writer__r2": mark({"output": "초안2"}), "reviewer__r2": mark({"output": "통과"}), "writer__r3": ""})
    node = {"id": "finish", "kind": "output", "template": "{{nodes.writer.output}}|{{params.m}}|{{input}}"}
    r = m.run(args(m, "output", node, {"writer": ["writer__r2", "response"]}, params={"m": "11"}), w)
    assert r["output"] == "초안2|11|질문"
    rounds = [{"writer": "writer", "reviewer": "reviewer"}, {"writer": "writer__r2", "reviewer": "reviewer__r2"},
              {"writer": "writer__r3", "reviewer": "reviewer__r3"}]
    r = m.run(args(m, "pick", {"id": "repeat", "kind": "loop"}, {}, {"rounds": rounds, "body": ["writer", "reviewer"]}), w)
    assert r == {"output": "통과", "values": {"writer": "초안2", "reviewer": "통과"}, "rounds": 2}
    w2 = FakeW({"each__each": ""}, iterations=[mark({"output": "a"}), mark({"output": "b"})])
    r = m.run(args(m, "collect", {"id": "each", "kind": "loop"}, {}, {"each_task": "each__each"}), w2)
    assert json.loads(r["output"]) == ["a", "b"]
    assert m.evaluate({"op": "contains"}, "검토 통과", "통과", None, "", "") is True
    with pytest.raises(RuntimeError):
        m.run(args(m, "agent", {"id": "a", "kind": "agent", "target": {"source": "a2a", "ref": "https://x"}}), w)


def test_task_script_agent_needs_flow_runner_secret():
    m = task_mod()

    class NoSecrets:
        def get(self, scope, key):
            raise KeyError(key)
    w = SimpleNamespace(dbutils=SimpleNamespace(secrets=NoSecrets()), config=SimpleNamespace(host="https://h"))
    with pytest.raises(RuntimeError, match="관리자 작업 6"):
        m.call_agent_app(w, "https://app", "a@1", "hi", 5)
    with pytest.raises(RuntimeError, match="앱 주소"):
        m.call_agent_app(w, "", "a@1", "hi", 5)


def test_patterns_catalog_is_complete():
    kinds = {k["kind"] for k in patterns.NODE_KINDS}
    assert kinds == {"input", "output", "agent", "tool", "approval", "condition", "parallel", "join", "loop", "transform",
                     "llm", "code"}
    assert [p["id"] for p in patterns.PATTERNS] == ["supervisor", "sequential", "parallel", "handoff", "review_loop"]
    assert copy.deepcopy(patterns.build("custom"))["nodes"][0]["kind"] == "input"


def test_triggers_and_destinations_read_new_fields_with_defaults():
    run = SimpleNamespace(mode="batch", trigger=SimpleNamespace(kind="job_completion", job_ids=["12"], if_status="FAILED"))
    assert compile_jobs.triggers_of(run)["trigger"]["job_completion"] == {"jobs": [{"job_id": "12", "workspace_id": ""}],
                                                                           "if_status": "FAILED"}
    assert compile_jobs.triggers_of(SimpleNamespace(mode="batch", trigger=SimpleNamespace(kind="continuous"))) == \
        {"continuous": {"pause_status": "UNPAUSED"}}
    assert compile_jobs.triggers_of(SimpleNamespace(mode="interactive", trigger=SimpleNamespace(kind="continuous"))) == {}
    per = compile_jobs.triggers_of(SimpleNamespace(mode="both", trigger=SimpleNamespace(kind="periodic", interval=2, unit="DAYS")))
    assert per["trigger"]["periodic"] == {"interval": 2, "unit": "DAYS"}
    raw = patterns.build("sequential", HUB)
    raw["run"] = {"mode": "batch", "trigger": {"kind": "file_arrival", "url": "/Volumes/c/s/v/in/"}}
    s = compiled(raw)
    assert s["trigger"]["file_arrival"]["url"] == "/Volumes/c/s/v/in/" and "webhook_notifications" not in s


def test_task_script_human_task_and_write_table():
    m = task_mod()
    files: dict[str, bytes] = {}

    class Files:
        def upload(self, path, data, overwrite=False):
            files[path] = data.read()

        def download(self, path):
            if path not in files:
                raise RuntimeError("404 NOT_FOUND")
            import io
            return SimpleNamespace(contents=io.BytesIO(files[path]))
    t = {"now": 0.0}

    def sleep(s):
        t["now"] += s
        if t["now"] >= 30:  # a person answers after 30 s
            files["/Volumes/c/agt_x/artifacts/flows/a/7/n1.decision.json"] = json.dumps(
                {"decision": "approve", "value": "B", "by": "kim@x.com"}).encode()
    w = SimpleNamespace(files=Files())
    node = {"id": "n1", "name": "고르기", "task": "choose", "choices": ["A", "B"]}
    d = m.human_task(w, "/Volumes/c/agt_x/artifacts/flows/a", 7, "n1", node, "어느 쪽?", 600, poll_s=15,
                     clock=lambda: t["now"], sleep=sleep)
    req = json.loads(files["/Volumes/c/agt_x/artifacts/flows/a/7/n1.request.json"])
    assert req["choices"] == ["A", "B"] and req["message"] == "어느 쪽?" and d["value"] == "B"
    t["now"] = 0.0
    with pytest.raises(RuntimeError, match="대기 시간"):
        m.human_task(w, "/Volumes/c/agt_x/artifacts/flows/a", 8, "n1", node, "x", 90, clock=lambda: t["now"],
                     sleep=lambda s: t.__setitem__("now", t["now"] + 100))
    executed = {}

    def exe(**kw):
        executed.update(kw)
        return SimpleNamespace(status=None)
    w2 = SimpleNamespace(statement_execution=SimpleNamespace(execute_statement=exe))
    assert "1행" in m.insert_row(w2, "wh", "c.s.t", {"label": "불량", "bad col": "x"})
    assert executed["statement"] == "INSERT INTO c.s.t (`label`) VALUES (:label)"
    with pytest.raises(ValueError):
        m.insert_row(w2, "wh", "c.s.t; drop", {})
