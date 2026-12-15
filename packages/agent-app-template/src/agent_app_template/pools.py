"""Credential-pool access for an agent app SP (docs/impl-agent-apps.md 7장, 리드 연동 요청 2026-12-11).

Only when the Spec attaches a pooled credential (a tool with ``pool_id``) does the publish Job give the agent app SP
least privilege on Lakebase ``connectors`` — list from the target-screen owner:

- ``pools`` SELECT · ``pool_accounts`` SELECT + UPDATE(paused, paused_reason, paused_at)
- ``pool_usage`` SELECT · INSERT · UPDATE(status) · schema USAGE
- row security: connectors_0004 RLS = rows of the projects mapped to the role (``connectors.pool_principals``)

The shell SP owns these tables (migrations), so the GRANTs and the mapping run on the shell side after the publish
Job added the Lakebase resource to the app (Apps creates the SP role). The Job itself cannot GRANT (not the owner).
"""

from __future__ import annotations

import re
from typing import Any

SCHEMA = "connectors"
_ROLE_RE = re.compile(r"^[0-9a-f-]{36}$")


def pool_ids(spec: dict) -> list[str]:
    """``pool_id`` values anywhere in the Spec's tools (tool or its credential block)."""
    out: set[str] = set()

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "pool_id" and isinstance(v, str) and v:
                    out.add(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(((spec or {}).get("spec") or {}).get("tools") or [])
    return sorted(out)


def grant_sql(role: str) -> list[str]:
    """GRANT statements for one app SP role (``role`` = SP application id = its Lakebase role). Run by the table
    owner (the shell SP) — row scope comes from ``platform_core.pools.map_principal`` (RLS, connectors_0004)."""
    if not _ROLE_RE.match(role):
        raise ValueError("role must be a service principal application id")
    r = f'"{role}"'
    return [f"GRANT USAGE ON SCHEMA {SCHEMA} TO {r}",
            f"GRANT SELECT ON {SCHEMA}.pools TO {r}",
            f"GRANT SELECT, UPDATE (paused, paused_reason, paused_at) ON {SCHEMA}.pool_accounts TO {r}",
            f"GRANT SELECT, INSERT, UPDATE (status) ON {SCHEMA}.pool_usage TO {r}"]


def apply_grants(conn, *, role: str, project_id, added_by: str) -> list[str]:
    """Shell side (reconciler, table owner): grants + project mapping in the caller's transaction. Idempotent."""
    from sqlalchemy import text

    from platform_core.pools import map_principal

    stmts = grant_sql(role)
    for st in stmts:
        conn.execute(text(st))
    map_principal(conn, principal=role, project_id=project_id, added_by=added_by)
    return stmts


def app_database_resource(branch: str, database: str) -> dict:
    """Apps resource: Lakebase database with CAN_CONNECT_AND_CREATE → Apps creates the SP role and injects PG* env."""
    return {"name": "agent-studio-pools", "postgres": {"branch": branch, "database": database,
                                                       "permission": "CAN_CONNECT_AND_CREATE"}}
