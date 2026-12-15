"""Pure unit tests for shell backend pieces (no network)."""

import httpx

from backend.modules.builder import next_semver
from backend.modules.console import ProjectIn, validate_project
from backend.modules.hub import harness_view
from backend.runtime_client import RemoteRuntimeClient, parse_sse, text_of_delta
from backend.errors import Problem


def test_parse_sse_and_delta_text():
    ev = parse_sse(["event: delta", 'data: {"type":"delta","content":"안"}', "", "data: {\"type\":\"trace\"}", ""])
    assert ev == [("delta", '{"type":"delta","content":"안"}'), ("message", '{"type":"trace"}')]
    assert text_of_delta("x") == "x" and text_of_delta([{"type": "reasoning"}]) == ""


def test_next_semver():
    assert next_semver([]) == "0.1.0"
    assert next_semver(["0.1.0", "0.3.0", "0.2.0"]) == "0.4.0"


def test_project_validation():
    import pytest

    with pytest.raises(Problem) as e:
        validate_project(ProjectIn(key="Bad Key", name="n", purpose="p"))
    assert e.value.code == "INVALID_KEY"
    with pytest.raises(Problem):
        validate_project(ProjectIn(key="ok-key", name="n", purpose="p", data_class="secret"))
    validate_project(ProjectIn(key="ok-key", name="n", purpose="p"))


def test_harness_view_parts():
    spec = {"spec": {"model": {"service": "c.s.llm", "max_tokens": 2048},
                     "tools": [{"kind": "mcp_service", "id": "genie_one", "include_tools": ["genie_ask"], "auth": "user",
                                "risk": "read", "approval": "ask"}],
                     "skills": [{"ref": "c.agent_platform.cite-and-clarify"}],
                     "harness": {"profile": "readonly@1", "overrides": {"max_steps": 30}}}}
    v = harness_view(spec, "0.1.0", "h", "a1")
    parts = {p["part"]: p for p in v["parts"]}
    assert parts["loop"]["values"]["max_steps"] == 30 and parts["loop"]["values"]["model_call_limit"] == 14
    assert parts["hitl"]["values"]["gated_tools"] == ["genie_ask"]
    assert "cite-and-clarify" in parts["skills"]["summary"] and v["profile"]["label"] == "조회형"
    assert "phase" not in parts["subagents"] and parts["subagents"]["summary"] == "맡기는 에이전트 없음"


async def test_remote_runtime_stream_and_errors():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.content
        if request.url.path == "/api/invocations":
            sse = ('event: delta\ndata: {"type":"delta","content":"안녕"}\n\n'
                   'event: trace\ndata: {"type":"trace","trace_id":"tr-1","status":"completed"}\n\n')
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(403, json={"error": {"code": "AGENT_ACCESS_DENIED", "message": "no"}})

    c = RemoteRuntimeClient("https://rt", transport=httpx.MockTransport(handler))
    evs = [e async for e in c.stream(agent_ref="a@0.1.0", message="hi", session_id="s", user_token="tok")]
    assert [e.type for e in evs] == ["delta", "trace"] and evs[1].data["trace_id"] == "tr-1"
    assert seen["auth"] == "Bearer tok" and b'"agent_ref": "a@0.1.0"' in seen["body"].replace(b'":"', b'": "')
    evs = [e async for e in c.stream(agent_ref="a", message="", session_id="s", user_token="tok",
                                     resume={"decisions": [{"type": "approve"}]})]
    assert b'"resume"' in seen["body"] and b'"messages"' not in seen["body"]
    import pytest

    from backend.runtime_client import RuntimeError_

    with pytest.raises(RuntimeError_) as e:
        await c.feedback(trace_id="t", value=True, comment=None, user_token="tok")
    assert e.value.code == "AGENT_ACCESS_DENIED" and e.value.status == 403


def test_model_limits_body_and_view():
    import pytest

    from backend.modules.model import LimitIn, limits_body, limits_view

    body = limits_body([LimitIn(scope="user_default", requests=60), LimitIn(scope="user", principal="a@x.com", period="hour", tokens=10)])
    assert body == [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 60},
                    {"key": "RATE_LIMIT_KEY_USER", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_HOUR", "principal": "a@x.com", "tokens": 10}]
    assert limits_view(body)[1] == {"scope": "user", "principal": "a@x.com", "period": "hour", "requests": None, "tokens": 10}
    for bad in (LimitIn(scope="user", requests=1), LimitIn(scope="service", principal="x", requests=1), LimitIn(scope="service")):
        with pytest.raises(Problem):
            limits_body([bad])
    assert limits_view(None) == []


def _draft():
    from agent_spec import ProjectContext, build_spec, load_templates
    from backend.app import ROOT

    t = load_templates(ROOT.parents[1] / "templates")["business-data-assistant"]
    return build_spec(t, ProjectContext(key="zz-test", catalog="c", platform_schema="agent_platform"), name="leave-bot",
                      display_name="규정 비서", prompt_text="규정 비서다", skills=["c.agent_platform.cite-and-clarify"])


def test_authoring_locations_and_code_spec():
    from agent_spec import validate_spec
    from backend.modules.authoring import ImportIn, apply_location, code_spec

    d = _draft()
    om = apply_location(d, "omnigent")
    assert validate_spec(om).ok and om["metadata"]["authoring_mode"] == "skill" and om["spec"]["harness"]["mode"] == "passthrough"
    back = apply_location(om, "shared")
    assert validate_spec(back).ok and back["spec"]["tools"] == [] and back["spec"]["harness"]["mode"] == "agent"
    dq = apply_location(d, "data-question", "01ab")
    assert validate_spec(dq).ok and dq["spec"]["tools"][0]["kind"] == "genie_agent"
    import pytest

    with pytest.raises(Problem):
        apply_location(d, "data-question")
    cs = code_spec({"key": "zz-test", "data_class": "internal"},
                   ImportIn(project_key="zz-test", app_name="agent-bricks-poc-mode-code", name="leave-code",
                            display_name="규정 비서 (코드)"), "c", "agt_")
    r = validate_spec(cs)
    assert r.ok and r.spec["metadata"]["authoring_mode"] == "code" and r.spec["spec"]["runtime"]["deployment_name"] == "poc-mode-code"


def test_export_code_overlay_has_skills_allowlist():
    from backend.modules.authoring import export_files

    for fw in ("openai-agents", "langgraph"):
        f = export_files(_draft(), fw)
        assert {"README.md", "agent.toml.snippet", "agent/studio_spec.py", "agent/mcps.py", "AGENTS.md"} <= set(f)
        assert "load_skill" in f["agent/mcps.py"] and "get_skill_files" in f["agent/mcps.py"]
        assert "c.agent_platform" in f["agent/mcps.py"] and "MAX_TURNS = 25" in f["agent/studio_spec.py"]
        compile(f["agent/studio_spec.py"], "studio_spec.py", "exec")
        compile(f["agent/mcps.py"], "mcps.py", "exec")


async def test_code_app_client_replays_answer_and_trace():
    from backend.runtime_client import CodeAppClient

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/invocations" and req.headers["authorization"] == "Bearer u"
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "function_call", "name": "load_skill"},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "연차 16일"}]}],
            "metadata": {"trace_id": "tr-1"}})

    c = CodeAppClient("https://x.databricksapps.com", transport=httpx.MockTransport(handler))
    ev = [e async for e in c.stream(agent_ref="a@0.1.0", message="연차?", session_id="s", user_token="u")]
    assert [(e.type, e.data.get("content") or e.data.get("trace_id")) for e in ev] == [("delta", "연차 16일"), ("trace", "tr-1")]
