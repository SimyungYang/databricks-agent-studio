"""Audit trail — every state-changing request writes one core.audit_events row (plan 6.1)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from platform_core.schema import audit_events
from platform_core.util import uuid7


async def record(conn: AsyncConnection, *, actor: str, action: str, target_type: str, target_id: str,
                 project_id=None, detail: dict[str, Any] | None = None) -> None:
    await conn.execute(audit_events.insert().values(
        id=uuid7(), actor=actor, action=action, target_type=target_type, target_id=str(target_id),
        project_id=project_id, detail=detail or {}))
