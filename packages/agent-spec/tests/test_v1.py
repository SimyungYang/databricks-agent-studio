import copy

import pytest
from pydantic import ValidationError

from agent_spec import AgentSpec, ProjectContext, build_spec, json_schema, load_templates, validate_spec

CTX = ProjectContext(key="hr-onboarding", catalog="agent_studio",
                     platform_schema="agent_platform")


def base() -> dict:
    return {
        "metadata": {"name": "hr-bot", "display_name": "인사 비서", "project": "hr-onboarding",
                     "owner_group": "agt-hr-onboarding-owners"},
        "spec": {
            "model": {"service": "agent_studio.agt_hr_onboarding.llm"},
            "instructions": {"text": "답하라"},
            "skills": [{"ref": "agent_studio.agent_platform.cite-and-clarify"}],
            "tools": [{"kind": "mcp_service", "id": "genie_one", "service": "system.ai.genie_one_mcp",
                       "include_tools": ["genie_ask"]}],
        },
    }


def test_valid_minimal_spec():
    r = validate_spec(base())
    assert r.ok, r.errors
    assert r.spec_hash and len(r.spec_hash) == 64
    assert r.spec["spec"]["runtime"]["kind"] == "shared-harness"


def test_hash_is_stable_and_changes_with_content():
    a = AgentSpec.model_validate(base())
    b = AgentSpec.model_validate(base())
    assert a.spec_hash() == b.spec_hash()
    d = base()
    d["spec"]["instructions"]["text"] = "다르게 답하라"
    assert AgentSpec.model_validate(d).spec_hash() != a.spec_hash()


def test_r01_runtime_framework_combination():
    d = base()
    d["spec"]["runtime"] = {"kind": "shared-harness", "framework": "openai-agents"}
    r = validate_spec(d)
    assert not r.ok and r.errors[0].rule == "R01"


def test_r02_dedicated_needs_deployment_name():
    d = base()
    d["spec"]["runtime"] = {"kind": "agent-runtime", "framework": "langgraph"}
    r = validate_spec(d)
    assert not r.ok and r.errors[0].rule == "R02"


def test_r03_shared_runtime_rejects_app_auth_tools():
    d = base()
    d["spec"]["tools"][0]["auth"] = "app"
    r = validate_spec(d)
    assert not r.ok and r.errors[0].rule == "R03"
    d = base()  # UC function with the caller's identity → managed functions MCP on the shared runtime (allowed)
    d["spec"]["tools"].append({"kind": "uc_function", "id": "lookup", "function": "a.b.c"})
    assert validate_spec(d).ok
    d["spec"]["tools"][-1]["auth"] = "app"
    assert validate_spec(d).errors[0].rule == "R03"
    d = base()
    d["spec"]["tools"].append({"kind": "app_mcp", "id": "erp", "app_name": "erp-mcp"})
    assert validate_spec(d).errors[0].rule == "R03"


def test_r03_dedicated_runtime_allows_app_tools():
    d = base()
    d["spec"]["runtime"] = {"kind": "agent-runtime", "framework": "langgraph", "deployment_name": "hr-bot"}
    d["spec"]["tools"][0]["auth"] = "app"
    assert validate_spec(d).ok


def test_r04_user_tool_with_job_channel_is_error_and_api_is_warning():
    d = base()
    d["spec"]["channels"] = ["hub-chat", "job"]
    r = validate_spec(d)
    assert not r.ok and r.errors[0].rule == "R04"
    d["spec"]["channels"] = ["hub-chat", "api"]
    r = validate_spec(d)
    assert r.ok and [w.rule for w in r.warnings] == ["R04"]


def test_r06_auto_adds_approval_unless_external():
    d = base()
    d["spec"]["tools"][0]["risk"] = "write"
    spec = AgentSpec.model_validate(d)
    assert spec.spec.tools[0].approval == "ask"
    d2 = copy.deepcopy(d)
    d2["metadata"]["external_facing"] = True
    assert validate_spec(d2).errors[0].rule == "R06"


def test_r11_long_term_memory_on_shared_runtime_for_confidential():
    d = base()
    d["metadata"]["data_class"] = "confidential"
    d["spec"]["memory"] = {"long_term": "per_user"}
    assert validate_spec(d).errors[0].rule == "R11"


def test_instructions_required_and_extra_forbidden():
    d = base()
    d["spec"]["instructions"] = {"text": "  "}
    assert not validate_spec(d).ok
    d = base()
    d["spec"]["unknown"] = 1
    r = validate_spec(d)
    assert not r.ok and r.errors[0].rule == "SCHEMA"


def test_mcp_include_tools_must_not_be_empty():
    d = base()
    d["spec"]["tools"][0]["include_tools"] = []
    with pytest.raises(ValidationError):
        AgentSpec.model_validate(d)


def test_json_schema_exports():
    s = json_schema()
    assert "metadata" in s["properties"] and "$defs" in s


def test_template_builds_valid_spec():
    tpls = load_templates()
    t = tpls["business-data-assistant"]
    raw = build_spec(t, CTX, name="data-helper", display_name="데이터 비서", prompt_text=t["default_prompt"],
                     skills=t["default_skills"])
    r = validate_spec(raw)
    assert r.ok, r.errors
    s = r.spec["spec"]
    assert s["model"]["service"] == "agent_studio.agt_hr_onboarding.llm"
    assert s["skills"][0]["ref"] == "agent_studio.agent_platform.cite-and-clarify"
    assert s["tools"][0]["include_tools"][0] == "genie_ask"
    assert r.spec["metadata"]["owner_group"] == "agt-hr-onboarding-owners"


def test_project_context_names():
    assert CTX.schema == "agt_hr_onboarding"
    assert CTX.group("users") == "agt-hr-onboarding-users"


def test_dump_roundtrip_with_explicit_nulls():
    """Jobs receive model_dump() JSON with explicit nulls — must re-validate (pydantic 2.10 on serverless)."""
    import json

    r = validate_spec(base())
    again = validate_spec(json.loads(json.dumps(r.spec)))
    assert again.ok and again.spec_hash == r.spec_hash
    assert r.spec["spec"]["model"]["temperature"] is None


def test_r15_harness_overrides_checked_against_profile():
    d = base()
    d["spec"]["harness"] = {"profile": "readonly@1", "overrides": {"max_steps": 30}}
    assert validate_spec(d).ok
    for bad in ({"nope": 1}, {"max_steps": 999}, {"max_steps": "10"}, {"subagents": True},
                {"hitl_policy": "sometimes"}):
        d["spec"]["harness"]["overrides"] = bad
        r = validate_spec(d)
        assert not r.ok and r.errors[0].rule == "R15", bad
    d["spec"]["harness"] = {"profile": "unknown@9"}
    assert validate_spec(d).errors[0].rule == "R15"


def test_retrieval_rerank_default_off():
    from agent_spec.v1 import Retrieval

    assert Retrieval().rerank is False and Retrieval().mode == "hybrid"


def test_scope_and_code_match_fields_roundtrip():
    import json

    from agent_spec.v1 import Retrieval

    d = base()
    d["metadata"]["scope"] = {"allowed": ["예약 통계 조회"], "forbidden": ["개인 연락처 제공"]}
    r = validate_spec(d)
    assert r.ok and r.spec["metadata"]["scope"]["forbidden"] == ["개인 연락처 제공"]
    assert validate_spec(json.loads(json.dumps(r.spec))).spec_hash == r.spec_hash
    rt = Retrieval()
    import re

    assert rt.code_match is True and re.search(rt.code_pattern, "규정 HR-WK-010 알려줘")


def test_r16_passthrough_and_r17_subagent_refs():
    d = base()
    d["spec"]["harness"] = {"profile": "readonly@1", "mode": "passthrough"}
    assert validate_spec(d).errors[0].rule == "R16"
    d["spec"]["tools"] = [{"kind": "genie_agent", "id": "sales_genie", "space_id": "01ab"}]
    assert validate_spec(d).ok
    d = base()
    d["spec"]["tools"].append({"kind": "a2a", "id": "hr_helper", "agent": "agent-2"})
    assert validate_spec(d).errors[0].rule == "R17"
    d["spec"]["tools"][-1]["agent"] = "hub://agent-2"
    assert validate_spec(d).ok


def test_authoring_mode_and_omnigent_rules():
    from agent_spec import AgentSpec

    assert AgentSpec.model_validate(base()).metadata.authoring_mode == "nocode"  # backward compatible default
    d = base()
    d["metadata"]["authoring_mode"] = "skill"
    d["spec"]["tools"] = [{"kind": "omnigent_session", "id": "omni"}]
    assert validate_spec(d).errors[0].rule == "R18"  # omnigent only as pass-through
    d["spec"]["harness"] = {"profile": "readonly@1", "mode": "passthrough"}
    assert validate_spec(d).ok
    d["spec"]["tools"][0]["harness"] = "codex"
    assert validate_spec(d).errors[0].rule == "R19"  # claude-sdk only in the 1st release
    d["metadata"]["authoring_mode"] = "lowcode"
    assert not validate_spec(d).ok


def test_omnigent_runtime_sp_exception_r03_r20():
    d = base()
    d["metadata"]["authoring_mode"] = "skill"
    d["spec"]["tools"] = [{"kind": "omnigent_session", "id": "omni"}]
    d["spec"]["harness"] = {"profile": "readonly@1", "mode": "passthrough"}
    r = validate_spec(d)
    assert r.ok and r.spec["spec"]["tools"][0]["auth"] == "app"  # R03 exception: runtime SP opens the session
    d["spec"]["knowledge"] = [{"block": "c.s.kb_idx"}]
    assert validate_spec(d).errors[0].rule in ("R20", "SCHEMA")


def test_workflow_field_is_hash_neutral_and_accepted():
    d = base()
    h0 = validate_spec(d).spec_hash
    d["spec"]["workflow"] = None
    assert validate_spec(d).spec_hash == h0 and "workflow" not in validate_spec(d).spec["spec"]
