import io
from types import SimpleNamespace

import pytest

from agent_spec import AgentSpec
from harness.placements import PlacementNotFound, VolumePlacementStore, parse_agent_ref
from harness.plan import PlanPrompt, compile_shared, dumps, placement_path, resolve_harness
from harness.runner import (AgentAccessDenied, PromptResolver, UserInfo, authorize, filter_allowed, mcp_url,
                            scoped_session, system_prompt)

SPEC = {
    "metadata": {"name": "data-helper", "display_name": "데이터 비서", "project": "zz-test",
                 "owner_group": "agt-zz-test-owners"},
    "spec": {
        "model": {"service": "cat.agt_zz_test.llm"},
        "instructions": {"text": "답하라"},
        "skills": [{"ref": "cat.agent_platform.cite-and-clarify"}],
        "tools": [{"kind": "mcp_service", "id": "genie_one", "service": "system.ai.genie_one_mcp",
                   "include_tools": ["genie_ask"]}],
    },
}


def plan(**kw):
    p = compile_shared(AgentSpec.model_validate(SPEC), runtime_id="rt-std-a", agent_id="a1", agent_version_id="v1",
                       experiment_id="123", allowed_groups=["agt-zz-test-users", "agt-zz-test-owners"],
                       prompt=PlanPrompt(uri="prompts:/cat.s.p@production", text_snapshot="snap"),
                       skill_descriptions={"cat.agent_platform.cite-and-clarify": "근거를 밝힌다"})
    return p.model_copy(update=kw)


def test_compile_shared_plan():
    p = plan()
    assert p.ref == "a1@0.1.0" and p.harness["max_steps"] == 25 and p.harness["profile"] == "readonly@1"
    assert p.skills[0].name == "cite-and-clarify" and p.skills[0].schema_ == "agent_platform"
    assert p.tools[0]["include_tools"] == ["genie_ask"]
    assert len(p.etag()) == 16
    assert placement_path("/Volumes/c/s/placements", "rt-std-a", "a1") == "/Volumes/c/s/placements/rt-std-a/a1.json"


def test_resolve_harness_rejects_unknown_override():
    with pytest.raises(ValueError):
        resolve_harness("readonly@1", {"nope": 1})
    assert resolve_harness("readonly@1", {"max_steps": 9})["max_steps"] == 9


class FakeFiles:
    def __init__(self, content: bytes):
        self.content = content
        self.modified = "t1"
        self.missing = False

    def get_metadata(self, path):
        if self.missing:
            raise FileNotFoundError(path)
        return SimpleNamespace(last_modified=self.modified, content_length=len(self.content))

    def download(self, path):
        return SimpleNamespace(contents=io.BytesIO(self.content))


async def test_placement_store_ttl_and_version_check():
    now = {"t": 0.0}
    files = FakeFiles(dumps(plan()))
    store = VolumePlacementStore(files, "/Volumes/c/s/placements", "rt-std-a", ttl_s=30, clock=lambda: now["t"])
    assert (await store.get("a1")).semver == "0.1.0"
    await store.get("a1")
    assert store.downloads == 1 and store.head_checks == 1  # within TTL → no API call at all
    now["t"] = 31
    await store.get("a1")
    assert store.downloads == 1 and store.head_checks == 2  # TTL expired, unchanged → HEAD only
    files.content, files.modified = dumps(plan(semver="0.2.0")), "t2"
    now["t"] = 62
    assert (await store.get("a1")).semver == "0.2.0" and store.downloads == 2


async def test_placement_store_inactive_or_missing():
    store = VolumePlacementStore(FakeFiles(dumps(plan(active=False))), "/V", "rt-std-a")
    with pytest.raises(PlacementNotFound):
        await store.get("a1")
    f = FakeFiles(b"")
    f.missing = True
    with pytest.raises(PlacementNotFound):
        await VolumePlacementStore(f, "/V", "rt-std-a").get("zz")
    other = VolumePlacementStore(FakeFiles(dumps(plan())), "/V", "rt-play")
    with pytest.raises(PlacementNotFound):  # placed for another runtime
        await other.get("a1")


def test_parse_agent_ref():
    assert parse_agent_ref("a1@0.1.0") == ("a1", "0.1.0")
    assert parse_agent_ref("a1") == ("a1", None)
    with pytest.raises(ValueError):
        parse_agent_ref("")


def test_authorize_group_intersection():
    p = plan()
    authorize(p, UserInfo("u@x", frozenset({"agt-zz-test-users"})))
    with pytest.raises(AgentAccessDenied):
        authorize(p, UserInfo("u@x", frozenset({"other"})))


def test_system_prompt_lists_skills_after_instructions():
    text = system_prompt(plan(), "고정 지시")
    assert text.startswith("고정 지시") and "cite-and-clarify: 근거를 밝힌다" in text and "load_skill" in text


def test_prompt_resolver_falls_back_to_snapshot():
    def boom(uri):
        raise RuntimeError("down")

    assert PromptResolver(loader=boom).text(plan()) == "snap"
    calls = []
    r = PromptResolver(loader=lambda u: calls.append(u) or "live")
    assert r.text(plan()) == "live" and r.text(plan()) == "live" and len(calls) == 1


def test_tool_allowlist_and_urls():
    tools = [SimpleNamespace(name="genie_ask"), SimpleNamespace(name="genie_cancel_response")]
    assert [t.name for t in filter_allowed(tools, ["genie_ask"])] == ["genie_ask"]
    assert mcp_url("https://h/", "system.ai.genie_one_mcp") == "https://h/ai-gateway/mcp-services/system.ai.genie_one_mcp"
    assert scoped_session(plan(), "s1") == "a1:s1"


def test_ai_text_drops_reasoning_blocks():
    from harness.runner import ai_text

    m = SimpleNamespace(content=[{"type": "reasoning", "summary": [{"type": "summary_text", "text": "생각"}]},
                                 {"type": "text", "text": "답입니다"}])
    assert ai_text(m) == "답입니다"
    legacy = SimpleNamespace(content='[{"type": "reasoning", "summary": [{"type": "summary_text", "text": "", "signature": "x"}]}]최종 답')
    assert ai_text(legacy) == "최종 답"
    assert ai_text(SimpleNamespace(content="plain")) == "plain"


def test_per_tool_limits_and_middleware():
    from harness.runner import build_middleware, tool_limits

    p = plan()
    lim = tool_limits(p, ["genie_ask", "genie_poll_response", "load_skill"])
    assert lim == {"genie_ask": 5, "genie_poll_response": 10, "load_skill": 5}
    mw = build_middleware(p, list(lim))
    assert len(mw) == 4


def test_recursion_limit_covers_model_call_budget():
    from harness.runner import recursion_limit

    assert recursion_limit(plan()) == 14 * 8 + 10


def test_scope_lines_in_system_prompt():
    p = plan(scope={"allowed": ["예약 조회"], "forbidden": ["개인정보 제공"]})
    text = system_prompt(p, "지시")
    assert "하는 일: 예약 조회" in text and "하지 않는 일: 개인정보 제공" in text


def test_genie_answer_parsing():
    from harness.genie import answer_from_message

    msg = SimpleNamespace(conversation_id="c1", message_id="m1", status=SimpleNamespace(value="COMPLETED"), error=None,
                          attachments=[SimpleNamespace(text=SimpleNamespace(content="Phuket 이 1위"), query=None),
                                       SimpleNamespace(text=None, query=SimpleNamespace(description="도시별 예약", query="SELECT 1"))])
    a = answer_from_message(msg)
    assert a.text == "Phuket 이 1위\n\n도시별 예약" and a.sql == ["SELECT 1"] and a.conversation_id == "c1"
    assert "근거 SQL" in a.as_tool_text()


async def test_build_tools_genie_agent_and_subagent():
    from harness.runner import build_tools

    p = plan(tools=[{"kind": "genie_agent", "id": "sales_genie", "space_id": "sp1", "auth": "user"},
                    {"kind": "a2a", "id": "hr_helper", "agent": "hub://agent-2", "auth": "user"}], skills=[])
    calls = []

    async def sub(agent_id, q):
        calls.append((agent_id, q))
        return "하위 답"

    uc = SimpleNamespace(config=SimpleNamespace(host="https://h"))
    tools = await build_tools(p, uc, skills=None, subagents=sub)
    names = [t.name for t in tools]
    assert names == ["sales_genie", "ask_hr_helper"]
    assert await tools[1].ainvoke({"question": "q"}) == "하위 답" and calls == [("agent-2", "q")]
    assert [t.name for t in await build_tools(p, uc, skills=None, subagents=None)] == ["sales_genie"]  # depth 1


async def test_passthrough_turn_without_model(monkeypatch):
    import harness.genie as g
    from harness.runner import TurnResult, UserInfo, run_passthrough

    async def fake(uc, space, q, conv=None):
        return g.GenieAnswer(text=f"답:{q}", conversation_id="conv-9", sql=["SELECT 1"])

    monkeypatch.setattr(g, "ask_genie", fake)
    p = plan(tools=[{"kind": "genie_agent", "id": "g", "space_id": "sp1"}], skills=[])
    res = TurnResult()
    events = [e async for e in run_passthrough(p, messages=[{"role": "user", "content": "몇 건?"}], session_id="s",
                                               user=UserInfo("u@x", frozenset()), user_client=None, result=res)]
    assert [m for m, _ in events] == ["messages", "updates"] and res.answer.startswith("답:몇 건?") and res.trace_id


# ── authoring modes: omnigent_session pass-through · authoring_mode tags · skills MCP allowlist ──────────────
def _omni_plan():
    spec = {**SPEC, "metadata": {**SPEC["metadata"], "authoring_mode": "skill"},
            "spec": {**SPEC["spec"], "tools": [{"kind": "omnigent_session", "id": "omni"}],
                     "harness": {"profile": "readonly@1", "mode": "passthrough"}}}
    return compile_shared(AgentSpec.model_validate(spec), runtime_id="rt", agent_id="a9", agent_version_id="v9",
                          experiment_id="123", allowed_groups=["g"], prompt=PlanPrompt(text_snapshot="규정 비서다"),
                          skill_descriptions={"cat.agent_platform.cite-and-clarify": "근거를 밝힌다"})


class FakeOmniHttp:
    def __init__(self):
        self.items, self.calls, self.cost = [], [], 0.0

    def post(self, path, files=None, json=None):
        self.calls.append(("POST", path))
        if path.endswith("/sessions"):
            import tarfile as _t
            names = _t.open(fileobj=io.BytesIO(files["bundle"][1]), mode="r:gz").getnames()
            self.bundle_names = names
            return SimpleNamespace(status_code=200, json=lambda: {"session_id": "77"}, text="")
        self.items += [{"type": "function_call", "data": {"name": "Read", "arguments": "{}"}},
                       {"type": "message", "data": {"role": "assistant", "content": [{"type": "output_text", "text": "연차 15일"}]}}]
        self.cost += 0.012
        return SimpleNamespace(status_code=200, json=lambda: {}, text="")

    def get(self, path):
        return SimpleNamespace(json=lambda: {"status": "idle", "items": list(self.items), "total_cost_usd": self.cost,
                                             "harness": "claude-sdk"})


def test_omnigent_bundle_and_turn():
    import asyncio

    from harness.omnigent import OmnigentClient, agents_md, build_bundle

    p = _omni_plan()
    assert p.authoring_mode == "skill" and p.harness["mode"] == "passthrough"
    assert "cite-and-clarify" in agents_md(p) and agents_md(p).startswith("규정 비서다")
    files = lambda sk: {"SKILL.md": b"---\nname: x\n---\nbody", "references/a.md": b"ref"}  # noqa: E731
    http = FakeOmniHttp()
    c = OmnigentClient(None, http=http, poll_s=0)

    async def go():
        b = await build_bundle(p, p.tools[0], files)
        sid = await c.create_session(b, title="t")
        return sid, await c.turn(sid, "연차?", timeout_s=5)

    sid, ans = asyncio.run(go())
    assert sid == "77" and ans.text == "연차 15일" and round(ans.cost_usd, 3) == 0.012
    assert {"config.yaml", "AGENTS.md", "skills/cite-and-clarify/SKILL.md", "skills/cite-and-clarify/references/a.md"} <= set(http.bundle_names)


async def test_passthrough_omnigent_reuses_session(monkeypatch):
    import harness.omnigent as om
    from harness.runner import TurnResult, UserInfo, run_passthrough

    http = FakeOmniHttp()
    monkeypatch.setattr(om.OmnigentClient, "_client", lambda self: http)
    monkeypatch.setattr(om.OmnigentClient, "_close", lambda self, c: None)
    p = _omni_plan()
    for q in ("연차?", "이월은?"):
        res = TurnResult()
        events = [e async for e in run_passthrough(p, messages=[{"role": "user", "content": q}], session_id="s1",
                                                   user=UserInfo("u@x", frozenset()), user_client=None, result=res,
                                                   skill_files=lambda sk: {})]
        assert [m for m, _ in events] == ["messages", "updates"] and res.answer and res.trace_id
    assert sum(1 for m, pth in http.calls if pth.endswith("/sessions")) == 1  # one Omnigent session per hub session


def test_skills_mcp_allowlist_is_read_only():
    import asyncio

    from harness.runner import SKILLS_MCP_ALLOWED, _skills_mcp_call

    assert SKILLS_MCP_ALLOWED == ("load_skill", "get_skill_files")
    with pytest.raises(PermissionError):
        asyncio.run(_skills_mcp_call(None, "c", "s", "delete_skill", {}))
