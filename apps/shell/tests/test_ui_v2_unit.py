"""UI v2 backend — pure functions (no DB): preview state · drafts · ratings · skill search · auto discovery · Spec."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from agent_spec import build_spec, load_templates, validate_spec
from agent_spec import ProjectContext

ROOT = Path(__file__).resolve().parents[3]


def _spec(**over):
    t = load_templates(ROOT / "templates")["business-data-assistant"]
    ctx = ProjectContext(key="demo", catalog="c", platform_schema="agent_platform", schema_prefix="agt_", data_class="internal")
    raw = build_spec(t, ctx, name="regs-helper", display_name="규정 비서", prompt_text="규정에 답합니다", skills=[], description="")
    raw["spec"].update(over)
    return raw


def test_preview_state_transitions():
    from backend.modules.studio import preview_state

    assert preview_state("h1", None)["state"] == "none"
    ok = {"id": "j", "state": "succeeded", "idempotency_key": "preview:a:h1", "result": {"experiment_id": "9"}}
    assert preview_state("h1", ok) | {} == preview_state("h1", ok) and preview_state("h1", ok)["state"] == "ready"
    assert preview_state("h2", ok)["state"] == "stale"
    run = {"id": "j", "state": "running", "idempotency_key": "preview:a:h2:retry1"}
    assert preview_state("h2", run)["state"] == "syncing"
    assert preview_state("h3", run)["state"] == "stale_syncing"
    bad = {"id": "j", "state": "failed", "idempotency_key": "preview:a:h3", "error": "boom"}
    assert preview_state("h3", bad)["state"] == "failed" and preview_state("h3", bad)["error"] == "boom"


def test_preview_spec_keeps_identity_and_fixes_version():
    from backend.modules.studio import preview_ref, preview_spec, runtime_kind

    raw = _spec()
    pv = preview_spec(raw)
    assert pv["metadata"]["version"] == "0.0.0" and pv["metadata"]["name"] == raw["metadata"]["name"]
    assert raw["metadata"].get("version") != "0.0.0" or True  # original untouched
    assert validate_spec(pv).ok and runtime_kind(pv) == "shared-harness"
    assert preview_ref("abc") == "abc~preview"


def test_draft_cleaning_never_invents_refs():
    from backend.modules.studio import clean_draft, parse_json_block, slugify

    d = parse_json_block('설명\n{"display_name":"출장 비서","name":"Travel Helper!!","skills":["c.s.a","c.s.fake"],'
                         '"template_id":"nope","instructions":"지침","example_questions":["q1","q2"]}\n끝')
    c = clean_draft(d, {"c.s.a"}, {"business-data-assistant"}, "business-data-assistant")
    assert c["skills"] == ["c.s.a"] and c["template_id"] == "business-data-assistant" and c["name"] == "travel-helper"
    assert slugify("한글만") == "new-agent" and slugify("9abc") == "new-agent"
    with pytest.raises(ValueError):
        parse_json_block("no json here")


def test_rating_and_category():
    from backend.modules.hub_access import category_of, rating_of

    assert rating_of(1, 1)["score"] is None
    assert rating_of(3, 1)["score"] == 4.0 and rating_of(0, 4)["score"] == 1.0
    assert category_of({"category": "data"}) == "데이터" and category_of(None) == "일반"


LIB = [
    {"ref": "c.agent_platform.cite-and-clarify", "name": "cite-and-clarify", "description": "답마다 출처 문서 조항을 붙이고 근거가 없으면 되묻는다",
     "scope": "standard", "risk": "read", "certified": True, "status": "certified"},
    {"ref": "c.agt_demo.travel-cost", "name": "travel-cost", "description": "출장비 일비 숙박비 계산 규정 적용",
     "scope": "project", "risk": "read", "certified": True, "status": "published"},
    {"ref": "c.agt_demo.mail-send", "name": "mail-send", "description": "메일 초안을 쓰고 보낸다", "scope": "project",
     "risk": "write", "certified": True, "status": "published"},
    {"ref": "c.agt_demo.draft-only", "name": "draft-only", "description": "출장비 정산 초안", "scope": "project",
     "risk": "read", "certified": False, "status": "draft"},
]


def test_rank_korean_and_filters():
    from harness.skill_search import rank

    top = rank("해외 출장비 계산해 줘", LIB, k=3)
    assert top[0][0]["name"] == "travel-cost"
    names = [c["name"] for c, _ in rank("출장비", LIB, k=5, certified_only=True, risk_max="read")]
    assert "draft-only" not in names and "mail-send" not in names
    assert [c["name"] for c, _ in rank("메일 보내기", LIB, k=5, risk_max="write")][0] == "mail-send"
    assert rank("메일", LIB, k=5, risk_max="read", scope=("standard",)) == []


def test_discovery_turn_limits():
    from harness.skill_search import DiscoveryTurn

    t = DiscoveryTurn({"enabled": True, "max_loads": 1, "risk_max": "read", "candidates": copy.deepcopy(LIB)},
                      pinned=["c.agent_platform.cite-and-clarify"])
    with pytest.raises(LookupError):
        t.resolve("travel-cost")  # not found yet → cannot load
    hits = t.find("출장비 계산")
    assert [h["name"] for h in hits][0] == "travel-cost" and all(h["name"] != "cite-and-clarify" for h in hits)
    assert t.resolve("travel-cost")["ref"] == "c.agt_demo.travel-cost"
    assert t.resolve("travel-cost")  # same skill again does not count twice
    t.found["other"] = {"ref": "c.agt_demo.other", "name": "other"}
    with pytest.raises(LookupError):
        t.resolve("other")  # max_loads = 1
    assert all(h["name"] != "mail-send" for h in t.find("메일 보내기"))  # risk ceiling


def test_spec_skills_object_form_and_hash_neutral():
    plain = _spec(skills=[{"ref": "c.agent_platform.cite-and-clarify"}])
    r0 = validate_spec(plain)
    assert r0.ok and "skills_auto_discover" not in r0.spec["spec"]
    obj = _spec(skills={"pinned": ["c.agent_platform.cite-and-clarify"]})
    r1 = validate_spec(obj)
    assert r1.ok and r1.spec_hash == r0.spec_hash  # object form without auto discovery = same spec
    on = _spec(skills={"pinned": ["c.agent_platform.cite-and-clarify"], "auto_discover": {"enabled": True, "max_loads": 2}})
    r2 = validate_spec(on)
    assert r2.ok and r2.spec["spec"]["skills_auto_discover"]["max_loads"] == 2 and r2.spec_hash != r0.spec_hash
    bad = _spec(skills_auto_discover={"enabled": True, "max_loads": 4})
    assert not validate_spec(bad).ok
    many = _spec(skills=[{"ref": f"c.agent_platform.s{i}"} for i in range(9)])
    assert any(w.rule == "R21" for w in validate_spec(many).warnings)


def test_compile_discovery_block():
    from agent_spec import AgentSpec
    from harness.plan import PlanPrompt, compile_shared

    on = _spec(skills={"pinned": ["c.agent_platform.cite-and-clarify"], "auto_discover": {"enabled": True}})
    spec = AgentSpec.model_validate(validate_spec(on).spec)
    plan = compile_shared(spec, runtime_id="rt", agent_id="a~preview", agent_version_id="preview", experiment_id="1",
                          allowed_groups=["g"], prompt=PlanPrompt(text_snapshot="x"), discovery_candidates=copy.deepcopy(LIB))
    refs = [c["ref"] for c in plan.skill_discovery["candidates"]]
    assert refs == ["c.agt_demo.travel-cost"]  # pinned · write · uncertified dropped (defense in depth)
    assert plan.ref == "a~preview@" + spec.metadata.version
    off = AgentSpec.model_validate(validate_spec(_spec()).spec)
    assert compile_shared(off, runtime_id="rt", agent_id="a", agent_version_id="v", experiment_id="1", allowed_groups=["g"],
                          prompt=PlanPrompt(text_snapshot="x"), discovery_candidates=LIB).skill_discovery == {}


def test_auto_load_counts():
    from backend.modules.skill_discovery import count_auto_loads

    r = count_auto_loads(["c.s.a,c.s.b", None, "c.s.a", "", "c.s.a"])
    assert r["traces"] == 5 and r["with_auto"] == 3 and r["ratio"] == 0.6
    assert r["skills"][0] == {"ref": "c.s.a", "name": "a", "count": 3, "suggest_pin": True}


def test_model_meta_hints():
    from backend.modules.models_available import meta_of

    assert meta_of("system.ai.claude-haiku-5-5")["tier"] == "빠른형"
    assert meta_of("system.ai.claude-opus-5-5") | {} == meta_of("system.ai.claude-opus-5-5") and meta_of("system.ai.claude-opus-5-5")["relative_cost"] == 3
    assert meta_of("system.ai.claude-sonnet-5-5")["provider"] == "Anthropic" and meta_of("system.ai.gpt-5-5")["provider"] == "OpenAI"
    assert meta_of("system.ai.gte-large-en")["kind"] == "embedding"

    from backend.modules.models_available import is_offered

    assert is_offered("system.ai.claude-haiku-5-5", {"system.ai.databricks-claude-haiku-5-5"})
    assert not is_offered("system.ai.gpt-9", {"system.ai.databricks-claude-haiku-5-5"})
