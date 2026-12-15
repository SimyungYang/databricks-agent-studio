"""Policy tiers enforced by Unity Gateway — pure rules + live read of zz-test (skipped without a profile)."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from backend.modules import policy as P

STRICT = {"id": "strict", "label": "엄격", "description": "", "allowed_models": ["system.ai.claude-sonnet-5-5"],
          "pii_action": "MASK", "pii_classifiers": ["phone_number", "email_address"], "user_tokens_per_min": 20000}
STD = {"id": "std", "label": "표준", "allowed_models": [], "pii_action": None, "pii_classifiers": [],
       "user_tokens_per_min": None}
ON, OFF = {"service_policies": True}, {"service_policies": False}


def test_default_tier_by_data_class():
    assert P.default_tier_for("restricted") == "strict" and P.default_tier_for("confidential") == "strict"
    assert P.default_tier_for("internal") == "std"


def test_tier_view_has_no_dead_settings():
    v = P.tier_view(STRICT)
    assert not {"redact_traces", "domestic_only", "max_tokens_cap"} & set(v)
    assert v["pii"]["labels"] == ["전화번호", "메일 주소"] and v["pii"]["action_label"] == "가리고 계속"
    assert P.tier_view(STD)["pii"] is None


def test_tier_payload_drops_unapproved_beta_guardrail():
    assert P.tier_payload(STRICT, ON)["pii"] == {"action": "MASK", "classifiers": ["email_address", "phone_number"]}
    off = P.tier_payload(STRICT, OFF)
    assert off["pii"] is None and off["user_tokens_per_min"] == 20000  # GA parts still applied


def test_compliance_rows():
    live = {"model": "system.ai.claude-sonnet-5-5", "pii": {"action": "MASK", "classifiers": ["email_address",
                                                                                             "phone_number"]},
            "user_tokens_per_min": 5000}
    assert all(r["ok"] for r in P.compliance(STRICT, live, ON))
    bad = {r["setting"]: r for r in P.compliance(STRICT, {"model": "system.ai.gpt-5-5", "pii": None,
                                                           "user_tokens_per_min": None}, ON)}
    assert not bad["allowed_models"]["ok"] and not bad["pii"]["ok"] and not bad["user_tokens_per_min"]["ok"]
    beta_off = {r["setting"]: r for r in P.compliance(STRICT, live, OFF)}
    assert beta_off["pii"]["ok"] is False and "Beta" in beta_off["pii"]["note"]


def test_pii_of_policy_and_token_limit():
    raw = {"service": {"builtin": {"sensitive_data": {"action": "BLOCK", "classifiers": [
        {"classifier_name": "classifiers/system.data_classification.credit_card"}]}}}}
    assert P.pii_of_policy(raw) == {"action": "BLOCK", "classifiers": ["credit_card"]}
    assert P.pii_of_policy(None) is None
    m = "RATE_LIMIT_RENEWAL_PERIOD_MINUTE"
    assert P.user_token_limit([{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": m, "requests": 5},
                               {"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": m, "tokens": "700"}]) == 700


def test_budget_recipients():
    assert P.budget_recipients({"owner_email": "O@x.com"}, ["o@x.com", "b@x.com", "bad"]) == ["b@x.com", "o@x.com"]


def test_read_live_with_fake_client():
    from databricks.sdk.errors import NotFound

    svc = "c.agt_demo.llm"

    def do(method, path, query=None, body=None):
        if path.endswith("/schemas/c.agt_demo/tags"):
            return {"tag_assignments": [{"tag_key": "agent_studio_tier", "tag_value": "strict"},
                                        {"tag_key": "agent_studio_project", "tag_value": "demo"}]}
        if path.endswith(f"/model-services/{svc}"):
            return {"config": {"routing": {"destinations": [{"pay_per_token_config": {
                "model": "models/system.ai.databricks-claude-sonnet-5-5"}}]}, "rate_limits": [
                {"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE",
                 "tokens": "20000"}]}}
        raise NotFound("no")

    live = P._read_live(SimpleNamespace(api_client=SimpleNamespace(do=do)), "c.agt_demo")
    assert live["tier_tag"] == "strict" and live["cost_tag"] == "demo" and live["pii"] is None
    assert live["destination"] == "system.ai.databricks-claude-sonnet-5-5" and live["user_tokens_per_min"] == 20000


@pytest.mark.skipif(not os.environ.get("AS_LIVE"), reason="AS_LIVE=1 reads zz-test from the workspace")
def test_read_live_zz_test():
    from databricks.sdk import WorkspaceClient

    live = P._read_live(WorkspaceClient(profile=os.environ.get("AS_PROFILE", "DEFAULT")),
                        "agent_studio.agt_zz_test")
    assert live["cost_tag"] == "zz-test" and live["destination"] and not live["errors"]
    assert isinstance(live["rate_limits"], list)


# ── guardrails (custom Python service policy) ───────────────────────────────────────
G_STRICT = {**STRICT, "guardrails": {"kr_pii": ["rrn", "frn", "mobile"], "prompt_attack": True, "mode": "ENFORCE"}}
BOTH = {"service_policies": True, "python_policies": True}


def test_tier_payload_guard_merges_project_rules():
    rules = {"banned_words": ["경쟁사A"], "banned_topics": {"인사": ["연봉"]}, "refusal": ""}
    out = P.tier_payload(G_STRICT, BOTH, rules=rules, function="c.p.agent_studio_guard")
    assert out["guard"] == {"function": "c.p.agent_studio_guard", "mode": "ENFORCE",
                            "tier": {"kr_pii": ["rrn", "frn", "mobile"], "prompt_attack": True},
                            "rules": {"banned_words": ["경쟁사A"], "banned_topics": {"인사": ["연봉"]}}}
    assert P.tier_payload(G_STRICT, {"service_policies": True}, function="f")["guard"] is None  # Python Beta off
    assert P.tier_payload(STD, BOTH, function="f")["guard"] is None  # nothing to check → no policy
    assert "guard" not in P.tier_payload(G_STRICT, BOTH)  # no function → leave the policy untouched


def test_guard_of_policy_reads_rules_from_uc_config():
    raw = {"service": {"mode": "ENFORCE", "custom": {"python_function": {
        "function_name": "functions/c.p.agent_studio_guard",
        "config": {"kr_pii": "frn,rrn", "prompt_attack": "on", "banned_words": "a|b",
                   "banned_topics": '{"인사": ["연봉"]}', "refusal": "안 됩니다"}}}}}
    g = P.guard_of_policy(raw)
    assert g == {"function": "c.p.agent_studio_guard", "mode": "ENFORCE", "kr_pii": ["frn", "rrn"], "prompt_attack": True,
                 "rules": {"banned_words": ["a", "b"], "banned_topics": {"인사": ["연봉"]}, "refusal": "안 됩니다"}}
    assert P.guard_of_policy(None) is None
    live = {"model": "system.ai.claude-sonnet-5-5", "pii": {"action": "MASK", "classifiers": ["email_address", "phone_number"]},
            "user_tokens_per_min": 100, "guard": {**g, "kr_pii": ["rrn", "frn", "mobile"]}}
    rows = {r["setting"]: r for r in P.compliance(G_STRICT, live, BOTH)}
    assert rows["guardrails"]["ok"] is True
    assert P.tier_view(G_STRICT)["guardrails"]["kr_pii_labels"] == ["주민등록번호", "외국인등록번호", "휴대폰 번호"]
