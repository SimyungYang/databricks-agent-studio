"""C 혼합: find_skills → load_skill only for what was found, within max_loads; pinned path unchanged."""
import asyncio
from types import SimpleNamespace

from harness.plan import PlacementPlan, PlanPrompt, PlanSkill
from harness.runner import build_tools, system_prompt


class FakeSkills:
    def __init__(self):
        self.loaded = []

    async def load(self, plan, name, user_client, extra=None):
        self.loaded.append((name, extra.ref if extra else None))
        return f"BODY:{name}"

    async def files(self, plan, name, paths, user_client):
        return ""


def _plan(disc):
    return PlacementPlan(runtime_id="rt", agent_id="a", agent_name="a", display_name="A", project_key="p",
                         agent_version_id="v", semver="0.1.0", spec_hash="h", allowed_groups=["g"], experiment_id="1",
                         model={"service": "c.s.llm"}, prompt=PlanPrompt(text_snapshot="지침"),
                         skills=[PlanSkill(name="cite", ref="c.agent_platform.cite", catalog="c", schema_="agent_platform")],
                         harness={"mode": "tools"}, skill_discovery=disc)


DISC = {"enabled": True, "scope": ["project", "standard"], "certified_only": True, "risk_max": "read", "max_loads": 1,
        "candidates": [{"name": "travel-cost", "ref": "c.agt_p.travel-cost", "catalog": "c", "schema_": "agt_p",
                        "description": "출장비 일비 계산", "risk": "read", "scope": "project", "certified": True},
                       {"name": "mail-send", "ref": "c.agt_p.mail-send", "catalog": "c", "schema_": "agt_p",
                        "description": "출장비 메일 보내기", "risk": "write", "scope": "project", "certified": True}]}


def _tools(plan, skills):
    uc = SimpleNamespace(config=SimpleNamespace(host="https://h"))
    return {t.name: t for t in asyncio.run(build_tools(plan, uc, skills))}


def test_find_then_load_within_limits():
    sk = FakeSkills()
    tools = _tools(_plan(DISC), sk)
    assert {"find_skills", "load_skill"} <= set(tools)
    out = asyncio.run(tools["find_skills"].coroutine(query="출장비 계산"))
    assert "travel-cost" in out and "mail-send" not in out  # risk ceiling
    assert "다음 중 하나" in tools["load_skill"].description
    assert asyncio.run(tools["load_skill"].coroutine(name="travel-cost")) == "BODY:c.agt_p.travel-cost"
    assert sk.loaded[-1] == ("c.agt_p.travel-cost", "c.agt_p.travel-cost")
    assert asyncio.run(tools["load_skill"].coroutine(name="cite")) == "BODY:cite"  # pinned path


def test_not_found_or_off():
    sk = FakeSkills()
    tools = _tools(_plan(DISC), sk)
    try:
        asyncio.run(tools["load_skill"].coroutine(name="travel-cost"))
        raise AssertionError("must call find_skills first")
    except LookupError:
        pass
    off = _tools(_plan({}), FakeSkills())
    assert "find_skills" not in off
    assert "스킬 찾기" in system_prompt(_plan(DISC), "지침") and "스킬 찾기" not in system_prompt(_plan({}), "지침")


def test_function_mcp_url_and_rename():
    from harness.runner import function_mcp_url, rename_function_tools

    assert function_mcp_url("https://h/", "c.s.equip_status") == "https://h/api/2.0/mcp/functions/c/s/equip_status"
    t = SimpleNamespace(name="c__s__equip_status", description="raw")
    out = rename_function_tools([t], "equip_status", {"id": "equip_status", "description": "설비 상태 조회"})
    assert out[0].name == "equip_status" and out[0].description == "설비 상태 조회"


def test_trace_destination_modes(monkeypatch):
    from harness import runner

    monkeypatch.delenv("AS_TRACE_EXPERIMENT_ID", raising=False)
    assert runner.root_destination(_plan({})).experiment_id == "1"  # per-agent experiment (current)
    monkeypatch.setenv("AS_TRACE_EXPERIMENT_ID", "999")
    assert runner.uc_trace_mode() and runner.root_destination(_plan({})) is None  # runtime UC location
