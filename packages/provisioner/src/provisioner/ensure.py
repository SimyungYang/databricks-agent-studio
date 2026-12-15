"""Idempotent "find, create if missing" functions (plan 7.3).

Every function returns an ``Outcome`` so a run can report what it created (diff) vs. what already
existed. Running twice must produce zero creations on the second run.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from databricks.sdk.errors import AlreadyExists, NotFound, ResourceAlreadyExists, ResourceDoesNotExist
from databricks.sdk.service import catalog as uc

_NOT_FOUND = (NotFound, ResourceDoesNotExist)
_EXISTS = (AlreadyExists, ResourceAlreadyExists)


@dataclass
class Outcome:
    kind: str
    natural_key: str
    databricks_id: str | None
    action: str  # created | exists | updated
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return self.action in ("created", "updated")

    def spec_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.detail, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["spec_hash"] = self.spec_hash()
        return d


# ── groups (account groups through the workspace IAM v2 proxy) ──────────────────
def find_account_group(w, name: str) -> str | None:
    """Exact-name lookup. The proxy filter matches loosely, so we re-check the name."""
    resp = w.api_client.do("GET", "/api/2.0/identity/groups",
                           query={"filter": f'group_name eq "{name}"', "page_size": 100})
    for g in resp.get("groups", []) or []:
        if g.get("group_name") == name:
            return str(g["group_id"])
    return None


GROUP_MANAGER = "roles/group.manager"
RULE_SETS = "/api/2.0/preview/accounts/access-control/rule-sets"


def ensure_group_manager(w, group_id: str, group_name: str, principal: str) -> Outcome:
    """Give ``principal`` (``servicePrincipals/<application id>``) the group manager role on ONE account group —
    the account access-control rule set of that group (read → add → write with the etag). Other rules are kept.

    Used for the shell app's own service principal on the three project groups only (사용자 결정 2026-12-15):
    the shell then changes project membership after it checked 과제 오너 · 관리자. No other role is given."""
    nk = f"{group_name}:{GROUP_MANAGER}:{principal}"
    acct = (w.api_client.do("GET", f"/api/2.0/identity/groups/{group_id}") or {}).get("account_id")
    if not acct:
        raise ValueError(f"account id of group {group_name} is unknown")
    name = f"accounts/{acct}/groups/{group_id}/ruleSets/default"
    rs = w.api_client.do("GET", RULE_SETS, query={"name": name, "etag": ""}) or {}
    rules = [dict(r) for r in rs.get("grant_rules") or []]
    mgr = next((r for r in rules if r.get("role") == GROUP_MANAGER), None)
    if mgr and principal in (mgr.get("principals") or []):
        return Outcome("group_manager", nk, group_id, "exists", {"principal": principal})
    if mgr:
        mgr["principals"] = sorted({*(mgr.get("principals") or []), principal})
    else:
        rules.append({"role": GROUP_MANAGER, "principals": [principal]})
    w.api_client.do("PUT", RULE_SETS, body={"name": name, "rule_set": {"name": name, "etag": rs.get("etag"),
                                                                        "grant_rules": rules}})
    return Outcome("group_manager", nk, group_id, "created", {"principal": principal})


def ensure_account_group(w, name: str) -> Outcome:
    gid = find_account_group(w, name)
    if gid:
        return Outcome("group", name, gid, "exists")
    g = w.api_client.do("POST", "/api/2.0/identity/groups", body={"group_name": name})
    return Outcome("group", name, str(g["group_id"]), "created")


def ensure_workspace_assignment(w, principal_id: str, label: str,
                                entitlements: tuple[str, ...] = ("WORKSPACE_CONSUME",)) -> Outcome:
    key = f"{label}"
    try:
        w.api_client.do("GET", f"/api/2.0/identity/workspace-assignments/{principal_id}")
        return Outcome("workspace_assignment", key, principal_id, "exists")
    except _NOT_FOUND:
        pass
    try:  # GET can lag right after creation → treat "already assigned" as exists
        w.api_client.do("POST", "/api/2.0/identity/workspace-assignments",
                        body={"principal_id": int(principal_id), "entitlements": list(entitlements)})
    except _EXISTS:
        return Outcome("workspace_assignment", key, principal_id, "exists")
    return Outcome("workspace_assignment", key, principal_id, "created", {"entitlements": list(entitlements)})


def ensure_group_member(w, group_id: str, principal_id: str, label: str) -> Outcome:
    key = f"{label}"
    try:
        w.api_client.do("GET", f"/api/2.0/identity/groups/{group_id}/direct-members/{principal_id}")
        return Outcome("group_member", key, principal_id, "exists")
    except _NOT_FOUND:
        pass
    try:
        w.api_client.do("POST", f"/api/2.0/identity/groups/{group_id}/direct-members",
                        body={"principal_id": int(principal_id)})
    except _EXISTS:
        return Outcome("group_member", key, principal_id, "exists")
    return Outcome("group_member", key, principal_id, "created")


def user_id_by_email(w, email: str) -> str:
    found = list(w.users.list(filter=f'userName eq "{email}"', attributes="id,userName"))
    if not found:
        raise LookupError(f"user not found in workspace: {email}")
    return str(found[0].id)


# ── Unity Catalog ─────────────────────────────────────────────────────────────────
def ensure_schema(w, catalog: str, schema: str, comment: str, properties: dict[str, str] | None = None) -> Outcome:
    full = f"{catalog}.{schema}"
    try:
        s = w.schemas.get(full)
        return Outcome("schema", full, s.schema_id or full, "exists")
    except _NOT_FOUND:
        s = w.schemas.create(name=schema, catalog_name=catalog, comment=comment, properties=properties)
        return Outcome("schema", full, s.schema_id or full, "created", {"properties": properties or {}})


def ensure_volume(w, catalog: str, schema: str, name: str, comment: str = "") -> Outcome:
    full = f"{catalog}.{schema}.{name}"
    try:
        v = w.volumes.read(full)
        return Outcome("volume", full, v.volume_id or full, "exists")
    except _NOT_FOUND:
        v = w.volumes.create(catalog_name=catalog, schema_name=schema, name=name,
                             volume_type=uc.VolumeType.MANAGED, comment=comment)
        return Outcome("volume", full, v.volume_id or full, "created")


def _current_privileges(w, securable_type: str, full_name: str, principal: str) -> set[str]:
    resp = w.grants.get(securable_type, full_name, principal=principal)
    out: set[str] = set()
    for pa in resp.privilege_assignments or []:
        if pa.principal == principal:
            out |= {p.value if hasattr(p, "value") else str(p) for p in (pa.privileges or [])}
    return out


def ensure_grants(w, securable_type: str, full_name: str, principal: str, privileges: list[str]) -> Outcome:
    """Additive and idempotent — only missing privileges are added (ALL_PRIVILEGES counts as all)."""
    have = _current_privileges(w, securable_type, full_name, principal)
    missing = [] if "ALL_PRIVILEGES" in have else [p for p in privileges if p not in have]
    key = f"{securable_type}:{full_name}:{principal}"
    if not missing:
        return Outcome("grant", key, None, "exists", {"privileges": sorted(privileges)})
    w.grants.update(securable_type, full_name,
                    changes=[uc.PermissionsChange(principal=principal, add=[uc.Privilege(p) for p in missing])])
    return Outcome("grant", key, None, "updated", {"privileges": sorted(privileges), "added": missing})


# ── Unity AI Gateway model service ────────────────────────────────────────────────
def _known_privilege(p: str) -> bool:
    try:
        uc.Privilege(p)
        return True
    except ValueError:
        return False


def ensure_grants_raw(w, securable_type: str, full_name: str, principal: str, privileges: list[str]) -> Outcome:
    """Same as ``ensure_grants`` through the Permissions REST API — for privileges the SDK enum does not know yet
    (``CREATE_SERVICE`` on a schema for Unity AI Gateway model services, docs: ai-gateway/create-model-services).
    The SDK drops unknown enum values when it reads grants, so reading must also be raw (else never idempotent)."""
    path = f"/api/2.1/unity-catalog/permissions/{securable_type}/{full_name}"
    resp = w.api_client.do("GET", path, query={"principal": principal}) or {}
    have: set[str] = set()
    for pa in resp.get("privilege_assignments") or []:
        if pa.get("principal") == principal:
            have |= {str(x) for x in pa.get("privileges") or []}
    missing = [] if "ALL_PRIVILEGES" in have else [p for p in privileges if p not in have]
    key = f"{securable_type}:{full_name}:{principal}"
    if not missing:
        return Outcome("grant", key, None, "exists", {"privileges": sorted(privileges)})
    w.api_client.do("PATCH", path, body={"changes": [{"principal": principal, "add": missing}]})
    return Outcome("grant", key, None, "updated", {"privileges": sorted(privileges), "added": missing})


def foundation_model_of(w, system_service: str) -> str:
    """``system.ai.claude-sonnet-5-5`` → ``system.ai.databricks-claude-sonnet-5-5`` (read from its route)."""
    raw = w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{system_service}")
    dests = ((raw.get("config") or {}).get("routing") or {}).get("destinations") or []
    model = (dests[0].get("pay_per_token_config") or {}).get("model") if dests else None
    if model:
        return model.removeprefix("models/")
    leaf = system_service.split(".")[-1]
    return f"system.ai.databricks-{leaf}"


def _route(target: str) -> dict:
    return {"routing": {"destinations": [{
        "name": target,
        "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
        "pay_per_token_config": {"model": f"models/{target}"},
        "traffic_percentage": 100}]}}


def _dest(d: dict) -> dict:
    """A destination as a write body (drops read-only ``is_deleted``)."""
    return {k: v for k, v in d.items() if k != "is_deleted"}


def fallback_models(raw: dict) -> list[str]:
    """Fallback destinations of a model service, in order (``models/`` prefix removed)."""
    fb = ((((raw or {}).get("config") or {}).get("routing") or {}).get("fallback") or {}).get("destinations") or []
    return [((d.get("pay_per_token_config") or {}).get("model") or d.get("name") or "").removeprefix("models/") for d in fb]


def ensure_service_config(w, full: str, rate_limits: list[dict] | None, fallbacks: list[str] | None) -> Outcome:
    """Desired rate limits · fallback models of one existing model service (T190B2 — 과제 › 모델 · 한도 규칙 표).

    ``None`` keeps that part. ``fallbacks`` are system model service names (``system.ai.<model>``, ≤ 5, tried in order).
    Uses the granular update masks so routing destinations are never touched."""
    if fallbacks is not None and len(fallbacks) > 5:
        raise ValueError("at most 5 fallback models")
    r = w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}")
    have_l, have_f = limits_of(r), fallback_models(r)
    want_l = None if rate_limits is None else limits_of({"config": {"rate_limits": rate_limits}})
    want_f = None if fallbacks is None else [foundation_model_of(w, m) for m in fallbacks]
    mask, cfg = [], {}
    if want_l is not None and want_l != have_l:
        mask.append("config.rate_limits")
        cfg["rate_limits"] = want_l
    if want_f is not None and want_f != have_f:
        mask.append("config.routing.fallback.destinations")
        cfg["routing"] = {"fallback": {"destinations": [{
            "name": t, "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
            "pay_per_token_config": {"model": f"models/{t}"}} for t in want_f]}}
    now = {"rate_limits": want_l if want_l is not None else have_l, "fallbacks": want_f if want_f is not None else have_f}
    if not mask:
        return Outcome("model_service_config", full, r.get("id"), "exists", now)
    w.api_client.do("PATCH", f"/api/2.1/unity-catalog/model-services/{full}", query={"update_mask": ",".join(mask)},
                    body={"config": cfg})
    return Outcome("model_service_config", full, r.get("id"), "updated",
                   {**now, "from": {"rate_limits": have_l, "fallbacks": have_f}, "mask": mask})


def current_destination(raw: dict) -> str | None:
    dests = ((raw.get("config") or {}).get("routing") or {}).get("destinations") or []
    live = [d for d in dests if not d.get("is_deleted")]
    model = ((live or dests)[0].get("pay_per_token_config") or {}).get("model") if (live or dests) else None
    return model.removeprefix("models/") if model else None


def limits_of(raw: dict) -> list[dict]:
    """Current ``config.rate_limits`` in a canonical, comparable form."""
    out = []
    for r in ((raw.get("config") or {}).get("rate_limits") or []):
        d = {"key": r.get("key"), "renewal_period": r.get("renewal_period")}
        for k in ("principal", "requests", "tokens"):
            if r.get(k) is not None:
                d[k] = int(r[k]) if k != "principal" else r[k]
        out.append(d)
    return sorted(out, key=lambda d: json.dumps(d, sort_keys=True))


def current_limits(w, full: str) -> list[dict]:
    """Rate limits the model service has now (``[]`` when it does not exist yet)."""
    try:
        return limits_of(w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}"))
    except _NOT_FOUND:
        return []


def ensure_model_service(w, schema_full: str, leaf: str, system_service: str,
                         rate_limits: list[dict] | None = None) -> Outcome:
    """Find → create; if it exists but routes to another model, repoint it (desired state = the project's model).

    ``rate_limits=None`` keeps whatever limits the service has; a list (possibly empty) is the desired set.
    A PATCH always sends the full config (routing + limits) so changing one never drops the other."""
    full = f"{schema_full}.{leaf}"
    target = foundation_model_of(w, system_service)
    want_limits = None if rate_limits is None else limits_of({"config": {"rate_limits": rate_limits}})
    try:
        r = w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}")
        cur = current_destination(r)
        have_limits = limits_of(r)
        route_changed = bool(cur and cur != target)
        limits_changed = want_limits is not None and want_limits != have_limits
        if route_changed or limits_changed:
            cfg = _route(target if route_changed else cur or target)
            cfg["rate_limits"] = want_limits if want_limits is not None else have_limits
            fb = (((r.get("config") or {}).get("routing") or {}).get("fallback") or {}).get("destinations")
            if fb:  # update_mask=config replaces the whole config — keep the fallback list the service has (T190B2)
                cfg["routing"]["fallback"] = {"destinations": [_dest(d) for d in fb]}
            w.api_client.do("PATCH", f"/api/2.1/unity-catalog/model-services/{full}",
                            query={"update_mask": "config"}, body={"config": cfg})
            return Outcome("model_service", full, r.get("id"), "updated",
                           {"from": cur, "destination": target, "rate_limits": cfg["rate_limits"]})
        return Outcome("model_service", full, r.get("id"), "exists", {"destination": cur, "rate_limits": have_limits})
    except _NOT_FOUND:
        pass
    cfg = _route(target)
    if want_limits:
        cfg["rate_limits"] = want_limits
    body = {"config": cfg, "comment": f"Agent Studio project model service → {system_service}"}
    r = w.api_client.do("POST", "/api/2.1/unity-catalog/model-services",
                        query={"parent": f"schemas/{schema_full}", "model_service_id": leaf}, body=body)
    return Outcome("model_service", full, r.get("id"), "created", {"destination": target, "rate_limits": want_limits or []})


# ── project service principal (workspace SCIM — identity federation makes it an account SP too) ─────────────
def ensure_service_principal(w, display_name: str) -> Outcome:
    """Exact display-name lookup → create if missing. The id is the same principal id the group APIs use."""
    hits = [s for s in w.service_principals.list(filter=f'displayName eq "{display_name}"',
                                                  attributes="id,displayName,applicationId")
            if (s.display_name or "") == display_name]
    if hits:
        s = hits[0]
        return Outcome("service_principal", display_name, str(s.id), "exists", {"application_id": s.application_id})
    s = w.service_principals.create(display_name=display_name, active=True)
    return Outcome("service_principal", display_name, str(s.id), "created", {"application_id": s.application_id})


# ── workspace folder (MLflow experiments of the project's agents live under it) ─────────────────────────────
def ensure_folder(w, path: str, acl: list[tuple[str, str]]) -> Outcome:
    """mkdirs (idempotent) + direct (not inherited) group permissions — only missing entries are added."""
    from databricks.sdk.errors import NotFound as _NF

    try:
        st = w.workspace.get_status(path)
        action = "exists"
    except (_NF, ResourceDoesNotExist):
        w.workspace.mkdirs(path)
        st = w.workspace.get_status(path)
        action = "created"
    oid = str(st.object_id)
    cur = (w.api_client.do("GET", f"/api/2.0/permissions/directories/{oid}") or {}).get("access_control_list") or []
    have = {(a.get("group_name"), p.get("permission_level")) for a in cur
            for p in a.get("all_permissions") or [] if not p.get("inherited")}
    missing = [{"group_name": g, "permission_level": lv} for g, lv in acl if (g, lv) not in have]
    if missing:
        w.api_client.do("PATCH", f"/api/2.0/permissions/directories/{oid}", body={"access_control_list": missing})
        if action == "exists":
            action = "updated"
    return Outcome("folder", path, oid, action, {"acl": [list(x) for x in acl], "added": [m["group_name"] for m in missing]})
