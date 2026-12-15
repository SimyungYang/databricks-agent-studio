"""Workspace provisioner for one project (1st slice scope — plan 9.2).

groups ×3 → owner membership → project service principal (member of developers) → UC schema → volumes ×2 → grants
→ project model service → EXECUTE grants → cost tag · department tag (schema · model service) → experiment folder
→ policy tier (tier tag · PII service policy · per-user token cap) → budget.
Model service rate limits are applied when the request carries them (None = keep).
Tier · budget are enforced by Databricks (``provisioner.governance``), never by app code.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from provisioner import ensure, governance, warehouse

log = logging.getLogger(__name__)

ROLES = ("owners", "developers", "users")

SCHEMA_PRIVS = {
    "owners": ["USE_SCHEMA", "CREATE_TABLE", "CREATE_VOLUME", "CREATE_FUNCTION", "SELECT", "MODIFY",
               "READ_VOLUME", "WRITE_VOLUME", "EXECUTE"],
    "developers": ["USE_SCHEMA", "CREATE_TABLE", "SELECT", "MODIFY", "READ_VOLUME", "WRITE_VOLUME", "EXECUTE"],
    "users": ["USE_SCHEMA", "EXECUTE"],  # EXECUTE → model service · prompts
}


# shell app SP on the project schema (T190B3 — 리드 결정 12-16): make model services (CREATE SERVICE needs USE SCHEMA)
SHELL_SCHEMA_PRIVS = ["USE_SCHEMA", "CREATE_SERVICE"]


@dataclass(frozen=True)
class ProjectRequest:
    key: str
    owner_email: str
    data_class: str = "internal"
    model: str = "system.ai.claude-sonnet-5-5"
    catalog: str = "agent_studio"
    schema_prefix: str = "agt_"
    members: tuple[tuple[str, str], ...] = ()  # (email, role) — role ∈ owners · developers · users
    rate_limits: tuple[dict, ...] | None = None  # model service limits; None = keep the current ones
    # policy tier (core.policy_tiers row): {"id", "allowed_models", "pii": {"action","classifiers"}|None,
    # "user_tokens_per_min", "guard": {"function","config","mode"}|None (absent = keep)}; None = leave untouched
    tier: dict | None = None
    # {"monthly_usd", "alert_pct", "action": alert|block, "recipients": [...]}; None = leave the budget untouched
    budget: dict | None = None
    workspace_id: int | None = None
    # project SQL warehouse (T14): id → schema tag + CAN_USE for the users group; None = keep the current
    # setting (tag), default serverless when the project has none
    warehouse_id: str | None = None
    # department attribute (과제 속성) — UC tag ``agent_studio_dept`` on the schema · model service; None = keep
    dept: str | None = None
    # project service principal + experiment folder (T190B) — off only for callers that must not create them
    with_sp: bool = True
    with_folder: bool = True
    # approval values (T190B2) — None = keep. harness profile ref → schema tag; guardrail set → schema service policies
    # ({"id","label","enabled","pii","guard"}); conditions → schema tags (trial end date · no external send tools)
    profile: str | None = None
    guard_set: dict | None = None
    conditions: dict | None = None
    # per-service rate limits · fallback models: {leaf: {"rate_limits": [...] | None, "fallbacks": [...] | None}}
    services: dict | None = None
    # shell app service principal application id → group manager on the three project groups only (사용자 결정 12-15)
    shell_sp: str | None = None

    @property
    def sp_name(self) -> str:
        return f"agt-{self.key}-sp"

    @property
    def folder(self) -> str:
        return f"/Shared/agent-studio/{self.key}"

    @property
    def schema(self) -> str:
        return f"{self.schema_prefix}{self.key.replace('-', '_')}"

    def group(self, role: str) -> str:
        return f"agt-{self.key}-{role}"


def provision(w, req: ProjectRequest, *, mode: str = "apply") -> dict[str, Any]:
    if mode != "apply":
        raise ValueError("only mode=apply is implemented in the slice")
    out: list[ensure.Outcome] = []

    def step(o: ensure.Outcome) -> ensure.Outcome:
        log.info("%s %s %s", o.action, o.kind, o.natural_key)
        out.append(o)
        return o

    # 1 · 2 groups + owner membership (owners · developers · users all include the owner)
    owner_id = ensure.user_id_by_email(w, req.owner_email)
    groups: dict[str, str] = {}
    for role in ROLES:
        g = step(ensure.ensure_account_group(w, req.group(role)))
        groups[role] = g.databricks_id
        step(ensure.ensure_workspace_assignment(w, g.databricks_id, req.group(role)))
        step(ensure.ensure_group_member(w, g.databricks_id, owner_id, f"{req.group(role)}:{req.owner_email}"))
        if req.shell_sp:  # 1a the shell changes membership of these groups (after its own 과제 오너 check)
            step(ensure.ensure_group_manager(w, g.databricks_id, req.group(role), f"servicePrincipals/{req.shell_sp}"))

    # 2a project service principal — runs the project's jobs · tools; member of developers (schema read/write)
    sp = None
    if req.with_sp:
        sp = step(ensure.ensure_service_principal(w, req.sp_name))
        for r in ("developers", "users"):  # same role model as the shell (만드는 사람 = developers + users)
            step(ensure.ensure_group_member(w, groups[r], sp.databricks_id, f"{req.group(r)}:{req.sp_name}"))

    # 2b project members (sub-groups of the IdP are sprint S1) — every member is also in users
    for email, role in req.members:
        if role not in ROLES:
            raise ValueError(f"unknown role {role}")
        uid = ensure.user_id_by_email(w, email)
        for r in {role, "users"}:
            step(ensure.ensure_group_member(w, groups[r], uid, f"{req.group(r)}:{email}"))

    # 5 schema · 6 volumes
    step(ensure.ensure_schema(w, req.catalog, req.schema, comment=f"Agent Studio project {req.key}",
                              properties={"agent_project": req.key, "data_class": req.data_class}))
    for vol in ("knowledge", "artifacts"):
        step(ensure.ensure_volume(w, req.catalog, req.schema, vol, comment=f"{req.key} {vol}"))

    # 7 grants
    for role in ROLES:
        step(ensure.ensure_grants(w, "catalog", req.catalog, req.group(role), ["USE_CATALOG"]))
        step(ensure.ensure_grants(w, "schema", f"{req.catalog}.{req.schema}", req.group(role), SCHEMA_PRIVS[role]))
    step(ensure.ensure_grants(w, "volume", f"{req.catalog}.{req.schema}.knowledge", req.group("users"),
                              ["READ_VOLUME"]))

    # 8 cost attribution — schema tag (catalog view) · service tag below (billing + gateway usage)
    schema_full = f"{req.catalog}.{req.schema}"
    step(governance.ensure_entity_tag(w, "schemas", schema_full, governance.COST_TAG, req.key))

    # 9 model service + EXECUTE for every project group (tier: allowed models · per-user token cap)
    limits = None if req.rate_limits is None else list(req.rate_limits)
    if req.tier is not None:
        allowed = list(req.tier.get("allowed_models") or [])
        if allowed and req.model not in allowed:
            raise ValueError(f"model {req.model} is not allowed by tier {req.tier.get('id')}: {allowed}")
        if req.tier.get("user_tokens_per_min"):
            if limits is None:
                limits = ensure.current_limits(w, f"{schema_full}.llm")
            limits = governance.merge_tier_limits(limits, req.tier["user_tokens_per_min"])
    ms = step(ensure.ensure_model_service(w, schema_full, "llm", req.model, limits))
    for role in ROLES:
        step(ensure.ensure_grants(w, "model_service", ms.natural_key, req.group(role), ["EXECUTE"]))
    # 9a owners MANAGE (고치기 · 권한 — 관리 콘솔 · 과제 › 모델 · 한도), same rule as the services the shell makes (T190B3)
    step(ensure.ensure_grants(w, "model_service", ms.natural_key, req.group("owners"), ["MANAGE"]))
    # 9c the shell makes agt_<과제>.<모델 키> when a builder picks another model → CREATE SERVICE on this schema only
    if req.shell_sp:
        step(ensure.ensure_grants_raw(w, "schema", schema_full, req.shell_sp, SHELL_SCHEMA_PRIVS))
    step(governance.ensure_entity_tag(w, "model-services", ms.natural_key, governance.COST_TAG, req.key))
    if req.dept:  # department attribute → same tag on both (dashboard department chip · cost attribution)
        for et, full in (("schemas", schema_full), ("model-services", ms.natural_key)):
            step(governance.ensure_entity_tag(w, et, full, governance.DEPT_TAG, req.dept))

    # 9b experiment folder — agent_publish creates each agent's MLflow experiment under it
    folder = None
    if req.with_folder:
        folder = step(ensure.ensure_folder(w, req.folder, [(req.group("owners"), "CAN_MANAGE"),
                                                           (req.group("developers"), "CAN_EDIT"),
                                                           (req.group("users"), "CAN_READ")]))

    # 10 policy tier — tier tag on the schema (원본 of "which tier") · PII guardrail on the model service
    if req.tier is not None:
        step(governance.ensure_entity_tag(w, "schemas", schema_full, governance.TIER_TAG, str(req.tier["id"])))
        step(governance.ensure_pii_policy(w, ms.natural_key, req.tier.get("pii")))
        # guardrail: tier default (Korean PII · prompt attacks) + project rules (banned words · topics · refusal)
        if "guard" in req.tier:
            g = req.tier.get("guard")
            if g and "config" not in g:  # shell sends tier default + project rules; the config map is built here
                g = {**g, "config": governance.guard_config(g.get("tier"), g.get("rules"))}
            step(governance.ensure_guard_policy(w, ms.natural_key, g))

    # 10a approval values (T190B2): harness profile · guardrail set (schema policies) · conditions (tags)
    gset = None
    if req.profile:
        step(governance.ensure_entity_tag(w, "schemas", schema_full, governance.PROFILE_TAG, req.profile))
    if req.guard_set is not None:
        gset = [step(o) for o in governance.ensure_guardrail_set(w, schema_full, req.guard_set)]
    for k, tag in (("trial_until", "agent_studio_trial_until"), ("no_external", "agent_studio_no_external")):
        v = (req.conditions or {}).get(k)
        if v:
            step(governance.ensure_entity_tag(w, "schemas", schema_full, tag, "true" if v is True else str(v)))
    # 10c per-service rate limits · fallback models (과제 › 모델 · 한도 규칙 표)
    svc_cfg = {}
    for leaf, c in (req.services or {}).items():
        o = step(ensure.ensure_service_config(w, f"{schema_full}.{leaf}", c.get("rate_limits"), c.get("fallbacks")))
        svc_cfg[leaf] = o.detail

    # 10b SQL warehouse — the setting lives on the schema tag; dbsql MCP calls send it as _meta.warehouse_id
    wh_id = req.warehouse_id or warehouse.project_warehouse(w, schema_full)
    step(warehouse.ensure_project_warehouse(w, schema_full, wh_id))
    step(warehouse.ensure_warehouse_access(w, wh_id, req.group("users")))
    wh = warehouse.describe(w, wh_id)

    # 11 budget — account budget scoped to Unity Gateway + this project's service tag
    budget = None
    if req.budget is not None:
        b = req.budget
        body = governance.budget_body(req.key, int(req.workspace_id or w.get_workspace_id()), float(b["monthly_usd"]),
                                      int(b.get("alert_pct") or 80), b.get("action") or "alert",
                                      list(b.get("recipients") or [req.owner_email]))
        a = governance.account_client_from_env()
        budget = step(governance.ensure_budget(a, req.key, body) if a is not None else ensure.Outcome(
            "budget", governance.budget_name(req.key), None, "pending",
            {**governance._budget_view(body), "reason": "account_credentials_missing"}))

    created = [o for o in out if o.changed]
    return {
        "project_key": req.key,
        "schema": f"{req.catalog}.{req.schema}",
        "model_service": ms.natural_key,
        "rate_limits": ms.detail.get("rate_limits"),
        "tier": None if req.tier is None else req.tier.get("id"),
        "warehouse": wh,
        "budget": None if budget is None else {**budget.detail, "state": budget.action},
        "groups": {r: {"name": req.group(r), "id": groups[r]} for r in ROLES},
        "service_principal": None if sp is None else {"name": req.sp_name, "id": sp.databricks_id,
                                                      "application_id": sp.detail.get("application_id")},
        "folder": None if folder is None else {"path": req.folder, "id": folder.databricks_id},
        "dept": req.dept,
        "profile": req.profile,
        "guard_set": None if gset is None else {"id": (req.guard_set or {}).get("id"),
                                                "state": "pending" if any(o.action == "pending" for o in gset) else "applied",
                                                "policies": [o.natural_key for o in gset if o.kind == "service_policy"
                                                             and (o.detail or {}).get("policy")]},
        "services": svc_cfg or None,
        "shell_schema_grant": None if not req.shell_sp else {"principal": req.shell_sp, "privileges": SHELL_SCHEMA_PRIVS},
        "group_managers": None if not req.shell_sp else {"principal": f"servicePrincipals/{req.shell_sp}",
                                                         "groups": [o.natural_key.split(":")[0] for o in out
                                                                    if o.kind == "group_manager"]},
        "diff_count": len(created),
        "resources": [o.as_dict() for o in out],
    }
