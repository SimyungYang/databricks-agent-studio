from types import SimpleNamespace

import pytest

from agent.studio import Services, StudioError, resolve, run_studio_turn
from harness.placements import PlacementNotFound
from harness.plan import PlacementPlan, PlanPrompt
from harness.runner import PromptResolver, TurnResult
from runtime.adapter import _payload
from runtime.feedback import FeedbackError, log_user_feedback


def _plan(**kw):
    base = dict(runtime_id="rt-std-a", agent_id="a1", agent_name="data-helper", display_name="d", project_key="zz-test",
                agent_version_id="v1", semver="0.1.0", spec_hash="h" * 64, allowed_groups=["agt-zz-test-users"],
                experiment_id="1", model={"service": "c.s.llm"}, prompt=PlanPrompt(text_snapshot="p"),
                harness={"max_steps": 15, "model_call_limit": 6, "tool_call_limit": 5})
    base.update(kw)
    return PlacementPlan(**base)


class Store:
    def __init__(self, plans):
        self.plans = plans

    async def get(self, agent_id):
        if agent_id not in self.plans:
            raise PlacementNotFound(agent_id)
        return self.plans[agent_id]


SVC = Services(store=Store({"a1": _plan()}), prompts=PromptResolver(), skills=None, app_client_factory=lambda: None)


async def test_resolve_errors():
    with pytest.raises(StudioError) as e:
        await resolve("", SVC)
    assert e.value.status == 400
    with pytest.raises(StudioError) as e:
        await resolve("nope@0.1.0", SVC)
    assert e.value.code == "AGENT_NOT_PLACED" and e.value.status == 404
    with pytest.raises(StudioError) as e:
        await resolve("a1@9.9.9", SVC)
    assert e.value.code == "AGENT_VERSION_NOT_PLACED"
    assert (await resolve("a1@0.1.0", SVC)).agent_id == "a1"


async def test_group_mismatch_is_denied_before_any_tool_or_model_call():
    me = SimpleNamespace(user_name="u@x.com", groups=[SimpleNamespace(display="other-group")])
    user_client = SimpleNamespace(current_user=SimpleNamespace(me=lambda: me))
    with pytest.raises(StudioError) as e:
        async for _ in run_studio_turn(agent_ref="a1", messages=[{"role": "user", "content": "q"}], session_id="s",
                                       workspace_client_for=lambda mode: user_client, result=TurnResult(), svc=SVC):
            pass
    assert e.value.code == "AGENT_ACCESS_DENIED" and e.value.status == 403


def test_payload_validation():
    from databricks_agentkit.runtime.auth import AuthError

    with pytest.raises(AuthError):
        _payload([{"role": "user"}])
    with pytest.raises(AuthError):
        _payload({"agent_ref": "a1", "messages": []})
    assert _payload({"agent_ref": "a1", "messages": [{"role": "user", "content": "q"}]})["agent_ref"] == "a1"


def _trace(user):
    return SimpleNamespace(info=SimpleNamespace(trace_metadata={"mlflow.trace.user": user}, tags={}))


def test_feedback_owner_check_and_logging():
    logged = {}

    def log_feedback(**kw):
        logged.update(kw)
        return SimpleNamespace(assessment_id="as-1")

    r = log_user_feedback({"trace_id": "tr-1", "value": True, "comment": "좋아요"}, "u@x.com",
                          get_trace=lambda t: _trace("u@x.com"), log_feedback=log_feedback)
    assert r["ok"] and r["assessment_id"] == "as-1" and logged["name"] == "user_feedback"
    assert logged["source"].source_id == "u@x.com" and logged["value"] is True
    with pytest.raises(FeedbackError) as e:
        log_user_feedback({"trace_id": "tr-1", "value": False}, "other@x.com",
                          get_trace=lambda t: _trace("u@x.com"), log_feedback=log_feedback)
    assert e.value.status == 403
    with pytest.raises(FeedbackError):
        log_user_feedback({"trace_id": "tr-1", "value": "yes"}, "u@x.com", get_trace=lambda t: None,
                          log_feedback=log_feedback)
    calls = {"n": 0}

    def late(t):  # trace becomes visible on the 3rd read (async export)
        calls["n"] += 1
        return _trace("u@x.com") if calls["n"] >= 3 else None

    r = log_user_feedback({"trace_id": "tr-2", "value": False}, "u@x.com", get_trace=late, log_feedback=log_feedback,
                          attempts=5, wait_s=0)
    assert r["ok"] and calls["n"] == 3
    with pytest.raises(FeedbackError) as e:
        log_user_feedback({"trace_id": "tr-3", "value": True}, "u@x.com", get_trace=lambda t: None,
                          log_feedback=log_feedback, attempts=2, wait_s=0)
    assert e.value.status == 404
    with pytest.raises(FeedbackError) as e:
        log_user_feedback({"trace_id": "tr-1", "value": True}, None, get_trace=lambda t: None, log_feedback=log_feedback)
    assert e.value.status == 401


def test_server_routes_registered(monkeypatch):
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    from runtime.main import app

    paths = {r.path for r in app.routes}
    assert {"/api/invocations", "/feedback", "/whoami", "/admin/placements", "/admin/reload"} <= paths


def test_payload_accepts_resume_without_messages():
    p = _payload({"agent_ref": "a1", "resume": {"decisions": [{"type": "approve"}]}})
    assert p["messages"] == [] and p["resume"]["decisions"][0]["type"] == "approve"


def test_approval_tools_from_plan():
    from harness.runner import approval_tools

    p = _plan(tools=[{"kind": "mcp_service", "id": "genie_one", "approval": "ask",
                      "include_tools": ["genie_ask", "genie_poll_response"]},
                     {"kind": "mcp_service", "id": "other", "approval": "none", "include_tools": ["x"]}])
    assert approval_tools(p) == ["genie_ask", "genie_poll_response"]


async def test_published_flow_runs_in_the_runtime_with_gateway_tags(monkeypatch):
    """T190D2 — a non-감독형 flow runs through harness.flow_runtime; the model call carries the Gateway request tags."""
    from harness import models

    seen = {}

    class FakeModel:
        async def ainvoke(self, msgs):
            return SimpleNamespace(content="정리된 답")

    def chat_model(endpoint, plan_model, user_client, tags=None):
        seen.update(endpoint=endpoint, tags=tags)
        return FakeModel()

    monkeypatch.setattr(models, "chat_model", chat_model)
    wf = {"pattern": "sequential", "nodes": [{"id": "start", "kind": "input"},
                                              {"id": "s1", "kind": "llm", "input": "{{input}}", "instructions": "짧게"},
                                              {"id": "finish", "kind": "output", "template": "답: {{nodes.s1.output}}"}],
          "edges": [{"from": "start", "to": "s1"}, {"from": "s1", "to": "finish"}]}
    svc = Services(store=Store({"a1": _plan(workflow=wf)}), prompts=PromptResolver(), skills=None, app_client_factory=lambda: None)
    me = SimpleNamespace(user_name="u@x.com", groups=[SimpleNamespace(display="agt-zz-test-users")])
    user_client = SimpleNamespace(current_user=SimpleNamespace(me=lambda: me))
    res, evs = TurnResult(), []
    async for ev in run_studio_turn(agent_ref="a1@0.1.0", messages=[{"role": "user", "content": "q"}], session_id="s",
                                    workspace_client_for=lambda mode: user_client, channel="slack", result=res, svc=svc):
        evs.append(ev)
    assert res.answer == "답: 정리된 답" and res.status == "completed" and res.trace_id
    assert seen["endpoint"] == "c.s.llm" and seen["tags"]["agent_studio_channel"] == "slack"
    assert seen["tags"]["agent_studio_agent"] == "data-helper" and seen["tags"]["agent_studio_version"] == "0.1.0"
    assert evs[0][0] == "messages"
