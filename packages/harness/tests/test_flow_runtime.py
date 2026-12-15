"""T190D2 — published flows in a chat turn · Gateway request tags · member pinning."""

import json
from pathlib import Path

import pytest

from agent_spec.workflow import Workflow
from harness.plan import PlacementPlan, PlanPrompt, flow_member_ids, flow_of, member_ids

ROOT = Path(__file__).resolve().parents[3]


def _plan(**kw) -> PlacementPlan:
    base = dict(runtime_id="rt-std-a", agent_id="lead", agent_name="lead-helper", display_name="대표", project_key="zz-test",
                agent_version_id="v1", semver="0.2.0", spec_hash="h" * 64, allowed_groups=["agt-zz-test-users"],
                experiment_id="1", model={"service": "c.agt_zz_test.llm"}, prompt=PlanPrompt(text_snapshot="p"),
                harness={"max_steps": 15, "model_call_limit": 6, "tool_call_limit": 5})
    base.update(kw)
    return PlacementPlan(**base)


def _agent(nid, ref, inp, source="hub", name=""):
    return {"id": nid, "kind": "agent", "name": name or nid, "target": {"source": source, "ref": ref, "name": name}, "input": inp}


SEQ = {"pattern": "sequential", "nodes": [
    {"id": "start", "kind": "input"},
    _agent("step_1", "hub://m1", "{{input}}", name="규정"),
    _agent("step_2", "m2", "요약: {{nodes.step_1.output}}", name="요약"),
    {"id": "finish", "kind": "output", "template": "{{nodes.step_2.output}}"}],
    "edges": [{"from": "start", "to": "step_1"}, {"from": "step_1", "to": "step_2"}, {"from": "step_2", "to": "finish"}]}

PAR = {"pattern": "parallel", "nodes": [
    {"id": "start", "kind": "input"}, {"id": "fan", "kind": "parallel"},
    _agent("branch_1", "m1", "{{input}}"), _agent("branch_2", "genie://sp1", "{{input}}", source="genie"),
    {"id": "merge", "kind": "join", "join": {"mode": "all_success"},
     "template": "[1] {{nodes.branch_1.output}}\n[2] {{nodes.branch_2.output}}"},
    {"id": "finish", "kind": "output", "template": "{{nodes.merge.output}}"}],
    "edges": [{"from": "start", "to": "fan"}, {"from": "fan", "to": "branch_1"}, {"from": "fan", "to": "branch_2"},
              {"from": "branch_1", "to": "merge"}, {"from": "branch_2", "to": "merge"}, {"from": "merge", "to": "finish"}]}


def _members(**over):
    m = {k: _plan(agent_id=k, agent_name=k, display_name=k.upper(), **over).model_dump(mode="json") for k in ("m1", "m2")}
    return m


def _cb(log):
    async def run_member(m, q):
        log.append(("member", m.agent_id, q))
        return f"{m.agent_id}:{q}"

    async def run_self(q):
        log.append(("self", q))
        return f"self:{q}"

    async def call_llm(model, msgs):
        log.append(("llm", model, msgs[-1]["content"][:40]))
        return "예" if "예' 또는" in msgs[0]["content"] else "모델답"

    async def genie(space, q):
        log.append(("genie", space, q))
        return f"genie[{space}]"

    return dict(run_member=run_member, run_self=run_self, call_llm=call_llm, ask_genie=genie)


def test_flow_of_only_real_interactive_flows():
    assert flow_of(None) == {}
    assert flow_of(Workflow.model_validate({**SEQ, "pattern": "supervisor"})) == {}
    assert flow_of(Workflow.model_validate({**SEQ, "run": {"mode": "batch"}})) == {}
    bare = {"pattern": "custom", "nodes": [{"id": "start", "kind": "input"}, {"id": "finish", "kind": "output"}],
            "edges": [{"from": "start", "to": "finish"}]}
    assert flow_of(Workflow.model_validate(bare)) == {}
    got = flow_of(Workflow.model_validate(SEQ))
    assert got["pattern"] == "sequential" and len(got["nodes"]) == 4


def test_member_ids_from_flow_and_supervisor_tools():
    assert flow_member_ids(SEQ, "lead") == ["m1", "m2"]
    p = _plan(workflow=PAR, tools=[{"kind": "a2a", "id": "x", "agent": "hub://m3"}, {"kind": "a2a", "id": "y", "agent": "hub://lead"},
                                   {"kind": "a2a", "id": "z", "agent": "https://ext/card"}])
    assert member_ids(p) == ["m1", "m3"]  # genie node · self · external card are not hub members


async def test_sequential_flow_chains_members_with_caller_groups():
    from harness.flow_runtime import run_flow_turn

    log = []
    done = await run_flow_turn(_plan(workflow=SEQ, members=_members()), question="연차 이월?",
                               groups=frozenset({"agt-zz-test-users"}), **_cb(log))
    assert done["ok"] and done["answer"] == "m2:요약: m1:연차 이월?"
    assert [x[:2] for x in log] == [("member", "m1"), ("member", "m2")]


async def test_parallel_flow_runs_branches_and_merges():
    from harness.flow_runtime import run_flow_turn

    log = []
    done = await run_flow_turn(_plan(workflow=PAR, members=_members()), question="q",
                               groups=frozenset({"agt-zz-test-users"}), **_cb(log))
    assert done["ok"] and done["answer"] == "[1] m1:q\n[2] genie[sp1]"
    assert {x[0] for x in log} == {"member", "genie"}


async def test_member_without_access_fails_the_node_not_the_runtime():
    from harness.flow_runtime import failure_text, run_flow_turn

    p = _plan(workflow=SEQ, members=_members(allowed_groups=["agt-other-users"]))
    done = await run_flow_turn(p, question="q", groups=frozenset({"agt-zz-test-users"}), **_cb([]))
    assert not done["ok"] and "권한" in done["error"] and done["node"] == "step_1"
    assert failure_text(done, p).startswith("흐름을 끝까지 돌리지 못했습니다 — 규정 단계")


async def test_missing_member_uses_lookup_then_asks_to_republish():
    from harness.flow_runtime import run_flow_turn

    found = {"m1": _plan(agent_id="m1", agent_name="m1", display_name="M1")}

    async def lookup(ref):
        return found.get(ref)

    done = await run_flow_turn(_plan(workflow=SEQ), question="q", groups=frozenset({"agt-zz-test-users"}),
                               lookup=lookup, **_cb([]))
    assert not done["ok"] and done["node"] == "step_2" and "다시 게시" in done["error"]


async def test_approval_node_fails_closed_and_self_node_runs_own_loop():
    from harness.flow_runtime import run_flow_turn

    wf = {"pattern": "custom", "nodes": [{"id": "start", "kind": "input"}, _agent("me", "self", "{{input}}"),
                                         {"id": "ok", "kind": "approval", "message": "보낼까요?"},
                                         {"id": "finish", "kind": "output", "template": "{{nodes.me.output}}"}],
          "edges": [{"from": "start", "to": "me"}, {"from": "me", "to": "ok"}, {"from": "ok", "to": "finish"}]}
    log = []
    done = await run_flow_turn(_plan(workflow=wf), question="q", groups=frozenset(), **_cb(log))
    assert ("self", "q") in log
    assert not done["ok"] and done["node"] == "ok" and "사람 확인" in done["error"]


async def test_llm_node_and_judge_condition_use_project_model():
    from harness.flow_runtime import run_flow_turn

    wf = {"pattern": "handoff", "nodes": [
        {"id": "start", "kind": "input"},
        {"id": "triage", "kind": "condition", "condition": {"left": "{{input}}", "op": "judge", "judge_prompt": "규정 질문?"}},
        {"id": "a", "kind": "llm", "input": "{{input}}", "instructions": "짧게"},
        _agent("b", "m1", "{{input}}"),
        {"id": "finish", "kind": "output", "template": "{{nodes.a.output}}{{nodes.b.output}}"}],
        "edges": [{"from": "start", "to": "triage"}, {"from": "triage", "to": "a", "branch": "true"},
                  {"from": "triage", "to": "b", "branch": "false"}, {"from": "a", "to": "finish"}, {"from": "b", "to": "finish"}]}
    log = []
    done = await run_flow_turn(_plan(workflow=wf, members=_members()), question="q", groups=frozenset({"agt-zz-test-users"}), **_cb(log))
    assert done["ok"] and done["answer"] == "모델답"
    assert [x[0] for x in log] == ["llm", "llm"]  # judge + 모델 호출, member b skipped


def test_gateway_tags_header_and_model_headers():
    from harness import models
    from harness.runner import gateway_tags

    t = gateway_tags(_plan(agent_id="lead~preview"), "slack")
    assert t["agent_studio_agent"] == "lead-helper" and t["agent_studio_agent_id"] == "lead"
    assert t["agent_studio_version"] == "0.2.0" and t["agent_studio_channel"] == "slack" and t["agent_studio_stage"] == "preview"
    h = models.gateway_headers({**t, "empty": ""})
    body = json.loads(h["Databricks-Ai-Gateway-Request-Tags"])
    assert body["agent_studio_project"] == "zz-test" and "empty" not in body
    assert models.gateway_headers({}) == {}

    from databricks.sdk import WorkspaceClient

    wc = object.__new__(WorkspaceClient)  # an instance without config — no network; only headers are inspected
    m = models.chat_model("c.agt_zz_test.llm", {"max_tokens": 10}, wc, t)
    kw = m._get_client_kwargs()
    assert json.loads(kw["default_headers"]["Databricks-Ai-Gateway-Request-Tags"])["agent_studio_agent"] == "lead-helper"


def test_flow_engine_same_as_shell():
    """The shell preview and the runtime must run the same engine (until the shell imports harness.flow_engine)."""
    def body(p):
        s = p.read_text()
        return s[s.index("from __future__ import annotations"):]
    shell = ROOT / "apps/shell/backend/modules/workflows/engine.py"
    if not shell.exists():
        pytest.skip("shell not in this checkout")
    here = ROOT / "packages/harness/src/harness/flow_engine.py"
    if "harness.flow_engine import" in shell.read_text():
        return  # the shell re-exports the harness engine
    assert body(here) == body(shell)


def test_publish_job_member_copies_pick_newest_active():
    import importlib.util

    spec = importlib.util.spec_from_file_location("pubjob", ROOT / "jobs/agent_publish/main.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    files = {"/v/rt-std-a/m1.json": {"agent_id": "m1", "active": False, "published_at": "2026-12-01", "members": {"x": {}}},
             "/v/agent-bricks-m1-aaaa/m1.json": {"agent_id": "m1", "active": True, "published_at": "2026-12-10",
                                                 "members": {"x": {}}}}
    got = mod.member_copies(files.get, lambda r: ["rt-std-a", "agent-bricks-m1-aaaa", "other"], "/v", "m1", "rt-std-a")
    assert got["published_at"] == "2026-12-10" and got["members"] == {}
    assert mod.member_copies(files.get, lambda r: [], "/v", "nope", "rt-std-a") is None



# ── Gateway MCP 거절 처리 (docs/gateway-tools-mapping.md 4장) ──────────────────
class _Err(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.error = type("E", (), {"code": code, "message": message})()


def _tool(fail):
    from langchain_core.tools import StructuredTool

    calls = {"n": 0}

    async def run(q: str):
        calls["n"] += 1
        f = fail(calls["n"])
        if f:
            raise f
        return ("ok", None)
    t = StructuredTool.from_function(coroutine=run, name="genie_ask", description="d", response_format="content_and_artifact")
    return t, calls


async def test_gateway_429_retries_then_succeeds_or_explains():
    from harness.gateway_errors import guard_tool

    waits = []

    async def sleep(s):
        waits.append(s)
    t, calls = _tool(lambda n: _Err(-32005, "rate limit exceeded") if n < 3 else None)
    guard_tool(t, service="system.ai.genie_one_mcp", host="https://h", sleep=sleep)
    assert await t.coroutine(q="x") == ("ok", None) and calls["n"] == 3 and waits == [1, 2]
    t, calls = _tool(lambda n: _Err(-32005, "rate limit exceeded"))
    guard_tool(t, service="s", host="https://h", sleep=sleep, retries=2)
    text, _ = await t.coroutine(q="x")
    assert text.startswith("[호출 한도]") and calls["n"] == 2


async def test_gateway_policy_block_and_login_are_explained_other_errors_raise():
    from harness.gateway_errors import classify, guard_tool

    t, _ = _tool(lambda n: _Err(-32003, "Tool not allowed by service policy: genie_ask"))
    guard_tool(t, service="c.s.svc", host="https://h")
    text, _ = await t.coroutine(q="x")
    assert text.startswith("[정책 차단]") and "Tool not allowed" in text
    t, _ = _tool(lambda n: _Err(-32006, "login required"))
    guard_tool(t, service="c.s.svc", host="https://h/")
    text, _ = await t.coroutine(q="x")
    assert "https://h/mcp-service-login?name=c.s.svc" in text
    t, _ = _tool(lambda n: ValueError("boom"))
    guard_tool(t, service="c.s.svc", host="https://h")
    with pytest.raises(ValueError):
        await t.coroutine(q="x")
    assert classify(ExceptionGroup("tg", [_Err(-32003, "blocked")]))[0] == "policy_blocked"


def test_request_tags_header_same_as_shell_gateway_tools():
    """F 가 같은 키로 셈 — 하네스 머리글 = 셸 gateway_tools.request_tags_header (같은 이름 · 같은 JSON)."""
    import importlib.util
    import sys

    from harness.models import gateway_headers

    p = ROOT / "apps/shell/backend/modules/gateway_tools.py"
    if not p.exists():
        pytest.skip("shell not in this checkout")
    sys.path.insert(0, str(ROOT / "apps/shell"))
    try:
        from backend.modules.gateway_tools import request_tags_header
    except Exception:  # noqa: BLE001 — shell deps missing in this env
        pytest.skip("shell module not importable")
    tags = {"agent_studio_agent": "a", "agent_studio_version": "1", "x": None, "k": "가" * 300}
    assert gateway_headers(tags) == request_tags_header(tags)
