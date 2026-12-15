"""Project SQL warehouse (T14) — which Databricks SQL warehouse runs a project's SQL (dbsql MCP · Genie · jobs).

Native sources only:
| what | where |
|---|---|
| the setting | UC entity tag ``agent_studio_warehouse`` on the project schema (same place as the tier tag) |
| existence · name · serverless | ``GET /api/2.0/sql/warehouses/{id}`` |
| who may use it | warehouse permissions ``CAN_USE`` (``/api/2.0/permissions/warehouses/{id}``) |
| how a call picks it | managed dbsql MCP ``tools/call`` → ``params._meta.warehouse_id`` (docs: agents/mcp-tools/databricks-sql) |

Without ``_meta`` the managed server picks a warehouse by itself (test workspace 12-11: MLflow Managed Warehouse), so the
harness always sends the project's warehouse explicitly (``harness.dbsql_warehouse``).
"""

from __future__ import annotations

import re

from databricks.sdk.errors import NotFound, ResourceDoesNotExist

from provisioner.ensure import Outcome

DEFAULT_WAREHOUSE_ID = "0123456789abcdef"  # test workspace "Serverless Starter Warehouse" (serverless PRO)
WAREHOUSE_TAG = "agent_studio_warehouse"
_ID = re.compile(r"^[0-9a-f]{16}$")
_NOT_FOUND = (NotFound, ResourceDoesNotExist)
_USE_LEVELS = ("CAN_USE", "CAN_MONITOR", "CAN_MANAGE", "IS_OWNER")  # each includes "run queries"


def valid_id(warehouse_id: str) -> bool:
    return bool(_ID.match(warehouse_id or ""))


def describe(w, warehouse_id: str) -> dict:
    """Existence check + the fields the screens show. Raises ``ValueError`` for an unknown id."""
    if not valid_id(warehouse_id):
        raise ValueError(f"invalid SQL warehouse id: {warehouse_id!r}")
    try:
        d = w.api_client.do("GET", f"/api/2.0/sql/warehouses/{warehouse_id}") or {}
    except _NOT_FOUND as e:
        raise ValueError(f"SQL warehouse {warehouse_id} does not exist") from e
    return {"id": warehouse_id, "name": d.get("name") or "", "serverless": bool(d.get("enable_serverless_compute")),
            "type": d.get("warehouse_type") or "", "state": d.get("state") or "",
            "default": warehouse_id == DEFAULT_WAREHOUSE_ID}


def _tag_path(schema_full: str) -> str:
    return f"/api/2.1/unity-catalog/entity-tag-assignments/schemas/{schema_full}/tags/{WAREHOUSE_TAG}"


def project_warehouse(w, schema_full: str) -> str:
    """The project's warehouse id (schema tag), default serverless when the tag is absent."""
    try:
        v = (w.api_client.do("GET", _tag_path(schema_full)) or {}).get("tag_value") or ""
    except _NOT_FOUND:
        v = ""
    return v if valid_id(v) else DEFAULT_WAREHOUSE_ID


def ensure_project_warehouse(w, schema_full: str, warehouse_id: str) -> Outcome:
    """Record the setting on the schema (idempotent create · update of the tag)."""
    from provisioner.governance import ensure_entity_tag

    describe(w, warehouse_id)
    return ensure_entity_tag(w, "schemas", schema_full, WAREHOUSE_TAG, warehouse_id)


def ensure_warehouse_access(w, warehouse_id: str, group: str) -> Outcome:
    """Project users group may run queries on the warehouse. Already covered (group itself or the workspace
    ``users`` group with a use level) → no change; otherwise add ``CAN_USE`` for the group only."""
    nk = f"warehouse:{warehouse_id}:{group}"
    acl = (w.api_client.do("GET", f"/api/2.0/permissions/warehouses/{warehouse_id}") or {}).get(
        "access_control_list") or []
    for a in acl:
        if a.get("group_name") in (group, "users") and any(
                p.get("permission_level") in _USE_LEVELS for p in a.get("all_permissions") or []):
            return Outcome("warehouse_permission", nk, warehouse_id, "exists", {"via": a.get("group_name")})
    w.api_client.do("PATCH", f"/api/2.0/permissions/warehouses/{warehouse_id}",
                    body={"access_control_list": [{"group_name": group, "permission_level": "CAN_USE"}]})
    return Outcome("warehouse_permission", nk, warehouse_id, "created", {"permission_level": "CAN_USE"})
