"""Part engines in the Spec — engine · model fields are hash-neutral, R23~R28 (engines owner)."""

from __future__ import annotations

import copy

from agent_spec import AgentSpec, validate_spec
from agent_spec import engines as E

SVC = "agent_studio.agt_hr_onboarding.llm"


def base() -> dict:
    return {
        "metadata": {"name": "hr-bot", "display_name": "인사 비서", "project": "hr-onboarding",
                     "owner_group": "agt-hr-onboarding-owners"},
        "spec": {"model": {"service": SVC}, "instructions": {"text": "답하라"},
                 "knowledge": [{"block": "agent_studio.agt_hr_onboarding.kb_regs_idx"}]},
    }


# pinned before the engine fields existed (same canonical JSON) — must never change
OLD_HASH_KEYS = {"knowledge": {"block", "retrieval", "answer", "acl"}, "memory": {"session", "long_term", "retention_days"},
                 "model": {"service", "temperature", "max_tokens"}}


def test_defaults_are_left_out_of_canonical_json():
    d = AgentSpec.model_validate(base()).dump()["spec"]
    assert set(d["knowledge"][0]) == OLD_HASH_KEYS["knowledge"]
    assert set(d["memory"]) == OLD_HASH_KEYS["memory"]
    assert set(d["model"]) == OLD_HASH_KEYS["model"]


def test_explicit_defaults_keep_hash():
    h0 = validate_spec(base()).spec_hash
    d = base()
    d["spec"]["model"].update(mode="project_default", fallbacks=[], endpoint=None, tier=None)
    d["spec"]["knowledge"][0]["engine"] = None
    d["spec"]["memory"] = {"engine": None}
    assert validate_spec(d).spec_hash == h0
    r1 = base()
    r1["spec"]["knowledge"][0]["retrieval"] = {"top_k": 5}
    r2 = copy.deepcopy(r1)
    r2["spec"]["knowledge"][0]["retrieval"]["semantic_weight"] = None
    assert validate_spec(r1).spec_hash == validate_spec(r2).spec_hash
    assert "semantic_weight" not in validate_spec(r1).spec["spec"]["knowledge"][0]["retrieval"]


def test_engine_fields_change_hash_and_round_trip():
    h0 = validate_spec(base()).spec_hash
    d = base()
    d["spec"]["knowledge"][0]["engine"] = "lakebase"
    r = validate_spec(d)
    assert r.ok and r.spec_hash != h0 and r.spec["spec"]["knowledge"][0]["engine"] == "lakebase"
    assert validate_spec(r.spec).spec_hash == r.spec_hash
    bad = base()
    bad["spec"]["knowledge"][0]["engine"] = "elastic"
    assert not validate_spec(bad).ok


def test_model_modes_and_r27():
    d = base()
    d["spec"]["model"].update(mode="fixed")
    r = validate_spec(d)
    assert not r.ok and r.errors[0].rule == "R27"
    d["spec"]["model"]["endpoint"] = "system.ai.claude-haiku-4-5"
    assert validate_spec(d).ok
    d = base()
    d["spec"]["model"].update(mode="auto_tier")
    assert validate_spec(d).errors[0].rule == "R27"
    d["spec"]["model"]["tier"] = "fast"
    assert validate_spec(d).ok
    d["spec"]["model"]["fallbacks"] = ["system.ai.claude-sonnet-5-5", "system.ai.claude-sonnet-5-5"]
    assert validate_spec(d).errors[0].rule == "R27"
    d["spec"]["model"]["fallbacks"] = ["system.ai.a"] * 0 + [f"system.ai.m{i}" for i in range(6)]
    assert not validate_spec(d).ok  # more than 5 fallbacks (Gateway limit)


def test_r24_warning_for_unsupported_settings():
    d = base()
    d["spec"]["knowledge"][0].update(engine="lakebase", retrieval={"rerank": True})
    r = validate_spec(d)
    assert r.ok
    w = [x for x in r.warnings if x.rule == "R24"]
    assert w and "재정렬" in w[0].message and w[0].loc == "spec.knowledge.0.retrieval"
    d["spec"]["knowledge"][0]["engine"] = "ai_search"
    assert not [x for x in validate_spec(d).warnings if x.rule == "R24"]


def test_unsupported_settings_and_locks():
    assert E.unsupported_settings("lakebase", {"rerank": True, "mode": "full_text"}) == ["재정렬"]
    assert E.unsupported_settings("ai_search", {"rerank": True}) == []
    assert "rerank" in E.locks("lakebase") and "대용량 문서 색인" in E.locks("lakebase")["rerank"]
    assert "fusion_weight" in E.locks("ai_search") and "korean_morph" in E.locks("ai_search")


def test_policy_defaults_and_lock_reasons():
    p = E.EnginePolicy.defaults()
    assert p.allowed("knowledge", "ai_search") and p.allowed("knowledge", "lakebase")
    assert not p.allowed("knowledge", "ai_search_fn") and "Beta" in p.lock_reason("knowledge", "ai_search_fn") or \
        "2차" in p.lock_reason("knowledge", "ai_search_fn")
    assert p.default_of("knowledge") == "ai_search" and p.default_of("model") == "project_default"
    q = E.EnginePolicy.from_rows([{"part": "knowledge", "engine": "lakebase", "allow": "admin"}])
    assert not q.allowed("knowledge", "lakebase") and "승인" in q.lock_reason("knowledge", "lakebase")
    q = E.EnginePolicy.from_rows([{"part": "knowledge", "engine": "lakebase", "allow": "admin"}],
                                 [{"part": "knowledge", "engine": "lakebase", "allow": "on"}])
    assert q.allowed("knowledge", "lakebase") and q.lock_reason("knowledge", "lakebase") is None
    q = E.EnginePolicy.from_rows([], [{"part": "knowledge", "engine": "ai_search", "allow": "off"}])  # narrow only
    assert not q.allowed("knowledge", "ai_search") and q.default_of("knowledge") == "lakebase"


def test_compile_r23_r25_r26_r28():
    spec = AgentSpec.model_validate(base()).dump()
    p = E.EnginePolicy.defaults()
    assert E.compile_issues(spec, p, allowed_models=[]) == []
    s2 = copy.deepcopy(spec)
    s2["spec"]["knowledge"][0]["engine"] = "lakebase"
    off = E.EnginePolicy.from_rows([{"part": "knowledge", "engine": "lakebase", "allow": "off"}])
    assert [i["rule"] for i in E.compile_issues(s2, off)] == ["R23"]
    s3 = copy.deepcopy(spec)  # an engine without permission filtering on a block with document permissions
    s3["spec"]["knowledge"] = [{"block": "kb-public", "engine": "ai_search_fn"}]
    on = E.EnginePolicy.from_rows([{"part": "knowledge", "engine": "ai_search_fn", "allow": "on"}])
    rules = [i["rule"] for i in E.compile_issues(s3, on, block_meta={"kb-public": {"acl": True}})]
    assert "R25" in rules
    assert "R25" not in [i["rule"] for i in E.compile_issues(s3, on, block_meta={"kb-public": {"acl": False}})]
    s4 = copy.deepcopy(spec)
    s4["spec"]["memory"] = {"long_term": "per_user"}
    no_beta = E.EnginePolicy.from_rows([{"part": "memory", "engine": "agent_memory", "allow": "off"}])
    assert [i["rule"] for i in E.compile_issues(s4, no_beta)] == ["R26"]
    s5 = copy.deepcopy(spec)
    s5["spec"]["model"].update(mode="fixed", endpoint="system.ai.gpt-x", fallbacks=["system.ai.claude-haiku-4-5"])
    got = E.compile_issues(s5, p, allowed_models=["system.ai.claude-haiku-4-5"])
    assert [(i["rule"], i["loc"]) for i in got] == [("R28", "spec.model.endpoint")]
    s6 = copy.deepcopy(spec)
    s6["spec"]["model"].update(mode="auto_tier", tier="power")
    assert [i["rule"] for i in E.compile_issues(s6, p, allowed_models=["system.ai.claude-haiku-4-5"])] == ["R28"]


def test_model_chain_and_tiers():
    allowed = ["system.ai.claude-opus-5", "system.ai.claude-haiku-4-5", "system.ai.claude-sonnet-5-5",
               "system.ai.gemini-3-flash", "system.ai.qwen3-embedding-0-6b"]
    assert E.tier_candidates("fast", allowed) == ["system.ai.claude-haiku-4-5", "system.ai.gemini-3-flash",
                                                  "system.ai.claude-sonnet-5-5", "system.ai.claude-opus-5"]
    assert E.tier_candidates("power", allowed) == ["system.ai.claude-opus-5"]
    assert E.model_chain({"service": SVC}) == [SVC]
    assert E.model_chain({"service": SVC, "fallbacks": ["system.ai.claude-haiku-4-5"]}) == [SVC, "system.ai.claude-haiku-4-5"]
    assert E.model_chain({"service": SVC, "mode": "fixed", "endpoint": "system.ai.claude-opus-5",
                          "fallbacks": ["system.ai.claude-opus-5", SVC]}) == ["system.ai.claude-opus-5", SVC]
    chain = E.model_chain({"service": SVC, "mode": "auto_tier", "tier": "balanced"}, allowed)
    assert chain == ["system.ai.claude-sonnet-5-5", "system.ai.claude-opus-5", SVC]
    assert E.model_chain({"service": SVC, "chain": ["a.b.c", "a.b.c", "d.e.f"]}) == ["a.b.c", "d.e.f"]


def test_policy_view_shape():
    rows = E.policy_view(E.EnginePolicy.defaults())
    keys = {"part", "part_label", "engine", "label", "feature", "status", "beta", "allow", "allowed", "default",
            "conditions", "available", "note"}
    assert rows and all(set(r) == keys for r in rows)
    ks = [r for r in rows if r["part"] == "knowledge"]
    assert [r["engine"] for r in ks if r["default"]] == ["ai_search"]
