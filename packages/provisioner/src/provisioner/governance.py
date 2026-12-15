"""Native enforcement of a project's policy tier · cost attribution · budget (all idempotent, ``Outcome``).

Every setting here is applied by a Databricks feature; nothing is enforced by app code.

| setting                | Databricks feature (원본)                                                   |
|------------------------|-----------------------------------------------------------------------------|
| cost tag · tier tag    | UC entity tag assignments on the project schema · model service (GA). Service |
|                        | tags flow to ``system.billing.usage.custom_tags`` and                        |
|                        | ``system.ai_gateway.usage.service_tags`` (docs: ai-gateway/cost-observability) |
| PII mask / block       | UC service policy, built-in Sensitive Data Detection on the model service    |
|                        | (Beta "Unity Gateway Service Policies" preview)                              |
| Korean PII · banned    | UC service policy, custom Python ``agent_studio_guard`` (Beta "Custom Python |
| words/topics · attacks | Service Policies"); the project's rules live in the policy ``config``        |
| tokens per user        | model service ``config.rate_limits`` ``RATE_LIMIT_KEY_USER_DEFAULT`` (GA)    |
| monthly budget · alert | account budget, resource type Unity Gateway, filter = workspace + service tag |
|                        | (account API — needs account-level credentials, else reported ``pending``)   |
"""

from __future__ import annotations

import os
from typing import Any

from provisioner.ensure import _NOT_FOUND, Outcome

COST_TAG = "agent_studio_project"
TIER_TAG = "agent_studio_tier"
DEPT_TAG = "agent_studio_dept"  # 과제 부서 속성 (T190B)
PII_POLICY = "agent_studio_pii"
PII_CLASSIFIERS = (  # docs: service-policies/detect-sensitive-data — supported categories (global identifiers)
    "email_address", "phone_number", "credit_card", "ip_address", "iban_code", "mac_address", "vin")
PII_ACTIONS = ("MASK", "BLOCK")
USER_KEY = "RATE_LIMIT_KEY_USER_DEFAULT"
MINUTE = "RATE_LIMIT_RENEWAL_PERIOD_MINUTE"
BUDGET_PREFIX = "agent-studio · "


# ── UC tags ───────────────────────────────────────────────────────────────────────
def ensure_entity_tag(w, entity_type: str, full_name: str, key: str, value: str) -> Outcome:
    """``entity_type`` is the plural kebab form (``schemas`` · ``model-services``)."""
    nk = f"{entity_type}:{full_name}:{key}"
    path = f"/api/2.1/unity-catalog/entity-tag-assignments/{entity_type}/{full_name}/tags/{key}"
    try:
        cur = w.api_client.do("GET", path)
        if (cur or {}).get("tag_value") == value:
            return Outcome("tag", nk, None, "exists", {"value": value})
        w.api_client.do("PATCH", path, query={"update_mask": "tag_value"},
                        body={"entity_type": entity_type, "entity_name": full_name, "tag_key": key, "tag_value": value})
        return Outcome("tag", nk, None, "updated", {"value": value, "from": (cur or {}).get("tag_value")})
    except _NOT_FOUND:
        pass
    w.api_client.do("POST", "/api/2.1/unity-catalog/entity-tag-assignments",
                    body={"entity_type": entity_type, "entity_name": full_name, "tag_key": key, "tag_value": value})
    return Outcome("tag", nk, None, "created", {"value": value})


def read_tags(w, entity_type: str, full_name: str) -> dict[str, str]:
    r = w.api_client.do("GET", f"/api/2.1/unity-catalog/entity-tag-assignments/{entity_type}/{full_name}/tags")
    return {t["tag_key"]: t.get("tag_value") or "" for t in (r or {}).get("tag_assignments") or []}


# ── PII guardrail (UC service policy) ─────────────────────────────────────────────
def pii_policy_body(service_full: str, classifiers: list[str], action: str) -> dict[str, Any]:
    if action not in PII_ACTIONS:
        raise ValueError(f"pii action must be one of {PII_ACTIONS}")
    bad = [c for c in classifiers if c not in PII_CLASSIFIERS]
    if bad or not classifiers:
        raise ValueError(f"unknown or empty classifiers: {bad}")
    return {"name": PII_POLICY, "on_securable_type": "MODEL_SERVICE", "on_securable_fullname": service_full,
            "for_securable_type": "MODEL_SERVICE", "policy_type": "POLICY_TYPE_SERVICE",
            "to_principals": ["account users"], "comment": "Agent Studio policy tier — sensitive data",
            "service": {"builtin": {"sensitive_data": {
                "classifiers": [{"classifier_name": f"classifiers/system.data_classification.{c}"}
                                for c in sorted(classifiers)],
                "action": action}},
                "phases": ["PRE_CALL", "POST_CALL"], "mode": "ENFORCE", "rank": 1}}


def _pii_of(raw: dict | None) -> dict | None:
    sd = (((raw or {}).get("service") or {}).get("builtin") or {}).get("sensitive_data") or {}
    if not sd:
        return None
    cls = sorted(c["classifier_name"].rsplit(".", 1)[-1] for c in sd.get("classifiers") or [])
    return {"action": sd.get("action"), "classifiers": cls}


def read_pii_policy(w, service_full: str) -> dict | None:
    try:
        return _pii_of(w.api_client.do("GET", f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{service_full}/{PII_POLICY}"))
    except _NOT_FOUND:
        return None


def ensure_pii_policy(w, service_full: str, pii: dict | None) -> Outcome:
    """Desired state: ``pii={"action","classifiers"}`` → policy exists with exactly that; ``None`` → no policy."""
    nk = f"MODEL_SERVICE:{service_full}:{PII_POLICY}"
    path = f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{service_full}/{PII_POLICY}"
    try:
        cur = _pii_of(w.api_client.do("GET", path))
        exists = True
    except _NOT_FOUND:
        cur, exists = None, False
    if pii is None:
        if not exists:
            return Outcome("service_policy", nk, None, "exists", {"pii": None})
        w.api_client.do("DELETE", path)
        return Outcome("service_policy", nk, None, "updated", {"pii": None, "from": cur})
    body = pii_policy_body(service_full, list(pii.get("classifiers") or []), pii.get("action") or "MASK")
    want = _pii_of(body)
    if exists and cur == want:
        return Outcome("service_policy", nk, None, "exists", {"pii": want})
    if exists:
        w.api_client.do("PATCH", path, query={"update_mask": "service"}, body=body)
        return Outcome("service_policy", nk, None, "updated", {"pii": want, "from": cur})
    w.api_client.do("POST", "/api/2.1/unity-catalog/policies", body=body)
    return Outcome("service_policy", nk, None, "created", {"pii": want})


# ── guardrail (custom Python service policy) ─────────────────────────────────────────
GUARD_POLICY = "agent_studio_guard"
GUARD_FUNCTION = "agent_studio_guard"


def guard_config(tier_guard: dict | None, rules: dict | None) -> dict[str, str]:
    """Tier default + project rules → the policy ``config`` map (string values, ≤ 32 keys · 8 KiB)."""
    import json as _json

    g, r = tier_guard or {}, rules or {}
    cfg: dict[str, str] = {}
    if g.get("kr_pii"):
        cfg["kr_pii"] = ",".join(sorted(set(g["kr_pii"])))
    if g.get("prompt_attack"):
        cfg["prompt_attack"] = "on"
    words = [w.strip() for w in r.get("banned_words") or [] if w and w.strip()]
    if words:
        cfg["banned_words"] = "|".join(dict.fromkeys(words))
    topics = {str(k).strip(): [str(x).strip() for x in v if str(x).strip()]
              for k, v in (r.get("banned_topics") or {}).items() if str(k).strip()}
    topics = {k: v for k, v in topics.items() if v}
    if topics:
        cfg["banned_topics"] = _json.dumps(topics, ensure_ascii=False, sort_keys=True)
    if (r.get("refusal") or "").strip():
        cfg["refusal"] = r["refusal"].strip()
    if len(_json.dumps(cfg, ensure_ascii=False).encode()) > 8192:
        raise ValueError("guardrail config is over 8 KiB — shorten banned words / topics")
    return cfg


def guard_policy_body(service_full: str, function_full: str, config: dict[str, str], mode: str) -> dict[str, Any]:
    if mode not in ("ENFORCE", "LOG"):
        raise ValueError("mode must be ENFORCE or LOG")
    return {"name": GUARD_POLICY, "on_securable_type": "MODEL_SERVICE", "on_securable_fullname": service_full,
            "for_securable_type": "MODEL_SERVICE", "policy_type": "POLICY_TYPE_SERVICE",
            "to_principals": ["account users"], "comment": "Agent Studio guardrail — tier + project rules",
            "service": {"custom": {"python_function": {"function_name": f"functions/{function_full}", "config": config}},
                        "phases": ["PRE_CALL", "POST_CALL"], "mode": mode, "rank": 2}}


def _guard_of(raw: dict | None) -> dict | None:
    svc = (raw or {}).get("service") or {}
    fn = ((svc.get("custom") or {}).get("python_function") or {})
    if not fn:
        return None
    return {"function": (fn.get("function_name") or "").removeprefix("functions/"), "config": fn.get("config") or {},
            "mode": svc.get("mode")}


def read_guard_policy(w, service_full: str) -> dict | None:
    try:
        return _guard_of(w.api_client.do("GET", f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{service_full}/{GUARD_POLICY}"))
    except _NOT_FOUND:
        return None


def ensure_guard_policy(w, service_full: str, guard: dict | None) -> Outcome:
    """``guard={"function","config","mode"}`` → policy with exactly that; ``None`` or empty config → no policy."""
    nk = f"MODEL_SERVICE:{service_full}:{GUARD_POLICY}"
    path = f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{service_full}/{GUARD_POLICY}"
    try:
        cur = _guard_of(w.api_client.do("GET", path))
        exists = True
    except _NOT_FOUND:
        cur, exists = None, False
    if not guard or not guard.get("config"):
        if not exists:
            return Outcome("service_policy", nk, None, "exists", {"guard": None})
        w.api_client.do("DELETE", path)
        return Outcome("service_policy", nk, None, "updated", {"guard": None, "from": cur})
    body = guard_policy_body(service_full, guard["function"], guard["config"], guard.get("mode") or "ENFORCE")
    want = _guard_of(body)
    if exists and cur == want:
        return Outcome("service_policy", nk, None, "exists", {"guard": want})
    if exists:
        w.api_client.do("PATCH", path, query={"update_mask": "service"}, body=body)
        return Outcome("service_policy", nk, None, "updated", {"guard": want, "from": cur})
    w.api_client.do("POST", "/api/2.1/unity-catalog/policies", body=body)
    return Outcome("service_policy", nk, None, "created", {"guard": want})


# ── guardrail set — service policies on the project SCHEMA (T190B2) ─────────────────
# A set is chosen at approval; its policies sit once on ``agt_<키>`` and every model service in the schema
# (the default ``llm`` and the ones made per model later) inherits them. Service-level policies above stay as the
# per-service addition (설계 결정 "가드레일 = 상속 기본 + 서비스별 추가").
SET_TAG = "agent_studio_guard_set"
PROFILE_TAG = "agent_studio_profile"
SET_PII_POLICY = "agent_studio_set_pii"
SET_GUARD_POLICY = "agent_studio_set_guard"


def _schema_policy(schema_full: str, name: str, comment: str, service: dict) -> dict[str, Any]:
    return {"name": name, "on_securable_type": "SCHEMA", "on_securable_fullname": schema_full,
            "for_securable_type": "MODEL_SERVICE", "policy_type": "POLICY_TYPE_SERVICE",
            "to_principals": ["account users"], "comment": comment, "service": service}


def guardrail_set_bodies(schema_full: str, gs: dict) -> dict[str, dict | None]:
    """Set → the two schema policies (``None`` = the set has no such part → no policy)."""
    label = gs.get("label") or gs.get("id") or ""
    out: dict[str, dict | None] = {SET_PII_POLICY: None, SET_GUARD_POLICY: None}
    pii = gs.get("pii")
    if pii and pii.get("classifiers"):
        b = pii_policy_body("x", list(pii["classifiers"]), pii.get("action") or "MASK")  # validates
        out[SET_PII_POLICY] = _schema_policy(schema_full, SET_PII_POLICY, f"Agent Studio guardrail set {label} — sensitive data",
                                             {**b["service"], "rank": 3})
    g = gs.get("guard")
    if g and g.get("function"):
        cfg = g.get("config") or guard_config(g.get("tier"), g.get("rules"))
        if cfg:
            b = guard_policy_body("x", g["function"], cfg, g.get("mode") or "ENFORCE")
            out[SET_GUARD_POLICY] = _schema_policy(schema_full, SET_GUARD_POLICY, f"Agent Studio guardrail set {label}",
                                                   {**b["service"], "rank": 4})
    return out


def _policy_view(raw: dict | None) -> dict | None:
    """Comparable form — what the policy enforces (rank · comment are not compared)."""
    if not raw:
        return None
    return _pii_of(raw) or _guard_of(raw) or {}


def _ensure_schema_policy(w, schema_full: str, name: str, body: dict | None) -> Outcome:
    nk = f"SCHEMA:{schema_full}:{name}"
    path = f"/api/2.1/unity-catalog/policies/SCHEMA/{schema_full}/{name}"
    try:
        cur = _policy_view(w.api_client.do("GET", path))
        exists = True
    except _NOT_FOUND:
        cur, exists = None, False
    if body is None:
        if not exists:
            return Outcome("service_policy", nk, None, "exists", {"policy": None})
        w.api_client.do("DELETE", path)
        return Outcome("service_policy", nk, None, "updated", {"policy": None, "from": cur})
    want = _policy_view(body)
    if exists and cur == want:
        return Outcome("service_policy", nk, None, "exists", {"policy": want})
    if exists:
        w.api_client.do("PATCH", path, query={"update_mask": "service"}, body=body)
        return Outcome("service_policy", nk, None, "updated", {"policy": want, "from": cur})
    w.api_client.do("POST", "/api/2.1/unity-catalog/policies", body=body)
    return Outcome("service_policy", nk, None, "created", {"policy": want})


def ensure_guardrail_set(w, schema_full: str, gs: dict) -> list[Outcome]:
    """``gs={"id","label","enabled","pii","guard"}``. ``enabled=False`` (Unity Gateway Service Policies not approved
    by the platform admin) → nothing is written, one ``pending`` outcome records the choice."""
    out = [ensure_entity_tag(w, "schemas", schema_full, SET_TAG, str(gs.get("id") or ""))]
    if not gs.get("enabled"):
        out.append(Outcome("guardrail_set", f"SCHEMA:{schema_full}", None, "pending",
                           {"set": gs.get("id"), "reason": "preview_off"}))
        return out
    for name, body in guardrail_set_bodies(schema_full, gs).items():
        out.append(_ensure_schema_policy(w, schema_full, name, body))
    return out


def read_guardrail_set(w, schema_full: str) -> dict:
    """Live: which set the schema is tagged with + which of its policies exist (for the shell's screens)."""
    tags = read_tags(w, "schemas", schema_full)
    live = {}
    for name in (SET_PII_POLICY, SET_GUARD_POLICY):
        try:
            live[name] = _policy_view(w.api_client.do("GET", f"/api/2.1/unity-catalog/policies/SCHEMA/{schema_full}/{name}"))
        except _NOT_FOUND:
            live[name] = None
    return {"set": tags.get(SET_TAG), "profile": tags.get(PROFILE_TAG), "policies": live}


# ── rate limits ───────────────────────────────────────────────────────────────────
def merge_tier_limits(limits: list[dict], user_tokens_per_min: int | None) -> list[dict]:
    """Tier cap on tokens per user per minute. A lower per-user token limit the project already set is kept."""
    if not user_tokens_per_min:
        return list(limits)
    keep, have = [], None
    for r in limits:
        if r.get("key") == USER_KEY and r.get("tokens") is not None and r.get("renewal_period") == MINUTE:
            have = int(r["tokens"])
            continue
        keep.append(r)
    cap = min(have, int(user_tokens_per_min)) if have else int(user_tokens_per_min)
    return keep + [{"key": USER_KEY, "renewal_period": MINUTE, "tokens": cap}]


# ── account budget (Unity Gateway scope, service tag filter) ──────────────────────
def budget_name(project_key: str) -> str:
    return f"{BUDGET_PREFIX}{project_key}"


def budget_body(project_key: str, workspace_id: int, monthly_usd: float, alert_pct: int, action: str,
                recipients: list[str]) -> dict[str, Any]:
    """Two shared monthly thresholds: ``alert_pct`` % → email; 100 % → email (+ block when ``action=block``).
    Only the highest shared threshold may block (docs: ai-gateway/budgets)."""
    if monthly_usd <= 0 or not 1 <= alert_pct < 100 or action not in ("alert", "block"):
        raise ValueError("monthly_usd > 0, 1 <= alert_pct < 100, action ∈ alert · block")
    mails = sorted({r.strip().lower() for r in recipients if r and "@" in r})
    if not mails:
        raise ValueError("at least one recipient email")

    def threshold(amount: float, block: bool) -> dict:
        acts = [{"action_type": "EMAIL_NOTIFICATION", "target": m} for m in mails]
        if block:
            acts.append({"action_type": "BLOCK_USAGE"})
        return {"time_period": "MONTH", "trigger_type": "CUMULATIVE_SPENDING_EXCEEDED",
                "quantity_type": "LIST_PRICE_DOLLARS_USD", "scope_type": "ALERT_CONFIGURATION_SCOPE_TYPE_SHARED",
                "quantity_threshold": f"{amount:.2f}", "action_configurations": acts}

    return {"display_name": budget_name(project_key), "resource_type": "BUDGET_RESOURCE_TYPE_UNITY_AI_GATEWAY",
            "filter": {"workspace_id": {"operator": "IN", "values": [int(workspace_id)]},
                       "tags": [{"key": COST_TAG, "value": {"operator": "IN", "values": [project_key]}}]},
            "alert_configurations": [threshold(monthly_usd * alert_pct / 100, False), threshold(monthly_usd, action == "block")]}


def _budget_view(b: dict | None) -> dict | None:
    if not b:
        return None
    th = sorted((float(a.get("quantity_threshold") or 0), a) for a in b.get("alert_configurations") or [])
    if not th:
        return {"id": b.get("budget_configuration_id"), "monthly_usd": None}
    top = th[-1][1]
    acts = top.get("action_configurations") or []
    return {"id": b.get("budget_configuration_id"), "monthly_usd": th[-1][0],
            "alert_pct": round(th[0][0] * 100 / th[-1][0]) if len(th) > 1 and th[-1][0] else None,
            "action": "block" if any(x.get("action_type") == "BLOCK_USAGE" for x in acts) else "alert",
            "recipients": sorted({x["target"] for x in acts if x.get("action_type") == "EMAIL_NOTIFICATION" and x.get("target")})}


def find_budget(a, project_key: str) -> dict | None:
    name, token = budget_name(project_key), None
    while True:
        r = a.api_client.do("GET", f"/api/2.1/accounts/{a.config.account_id}/budgets",
                            query={"page_token": token} if token else None)
        for b in (r or {}).get("budgets") or []:
            if b.get("display_name") == name:
                return b
        token = (r or {}).get("next_page_token")
        if not token:
            return None


def ensure_budget(a, project_key: str, body: dict) -> Outcome:
    nk = budget_name(project_key)
    cur = find_budget(a, project_key)
    want = _budget_view(body)
    if cur is None:
        r = a.api_client.do("POST", f"/api/2.1/accounts/{a.config.account_id}/budgets", body={"budget": body})
        bid = ((r or {}).get("budget") or {}).get("budget_configuration_id")
        return Outcome("budget", nk, bid, "created", {**want, "id": bid})
    have = _budget_view(cur)
    bid = cur.get("budget_configuration_id")
    if {k: v for k, v in have.items() if k != "id"} == {k: v for k, v in want.items() if k != "id"}:
        return Outcome("budget", nk, bid, "exists", have)
    a.api_client.do("PUT", f"/api/2.1/accounts/{a.config.account_id}/budgets/{bid}",
                    body={"budget": {**body, "budget_configuration_id": bid}})
    return Outcome("budget", nk, bid, "updated", {**want, "id": bid, "from": have})


ACCOUNT_ENV = ("AS_ACCOUNT_HOST", "AS_ACCOUNT_ID", "AS_ACCOUNT_CLIENT_ID", "AS_ACCOUNT_CLIENT_SECRET")


def account_client_from_env():
    """Account-level client for budgets (M2M OAuth of an identity with budget rights). ``None`` when not set up —
    the provisioner then reports the budget as ``pending`` instead of failing the run."""
    vals = [os.environ.get(k, "") for k in ACCOUNT_ENV]
    if not all(vals):
        return None
    from databricks.sdk import AccountClient

    host, account_id, cid, secret = vals
    return AccountClient(host=host, account_id=account_id, client_id=cid, client_secret=secret)
