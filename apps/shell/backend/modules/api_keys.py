"""/api/console/projects/{key}/api-keys — 과제 API 키 = 과제 서비스 계정(SP)의 Databricks OAuth 비밀 (native).

The key is never stored by the shell: Databricks issues it (``service_principal_secrets_proxy``), shows it once,
lists only metadata and revokes it. Project SP = ``agt-<key>-api`` (member of the project users group → the same
app CAN_USE as hub users). Creating that SP and letting the shell SP manage it is an admin step
(docs/admin-actions.md 7장); until then the API answers 409 ``PROJECT_SP_MISSING`` with what to do.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/console/projects", tags=["api-keys"])
LIFETIMES = {30, 90, 365}


def project_sp_name(key: str) -> str:
    return f"agt-{key}-api"


def lifetime(days: int) -> str:
    if days not in LIFETIMES:
        raise ValueError("lifetime_days must be 30, 90 or 365")
    return f"{days * 86400}s"


def _w():
    return getattr(get_state().jobs, "w", None)


def find_sp(w, key: str):
    name = project_sp_name(key)
    return next(iter(w.service_principals.list(filter=f'displayName eq "{name}"')), None)


async def _project(key: str, x: Ctx) -> dict:
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    if not project_roles(x, p) & {"owners", "admin"}:
        raise Problem(403, "ACCESS_REQUIRED", "과제 오너 · 관리자만 API 키를 다룰 수 있습니다")
    return p


async def _sp(key: str):
    sp = await asyncio.to_thread(find_sp, _w(), key)
    if sp is None:
        raise Problem(409, "PROJECT_SP_MISSING", "과제 서비스 계정이 아직 없습니다",
                      f"관리자 작업: 서비스 주체 {project_sp_name(key)} 생성 · 셸 SP 에 관리 권한 (docs/admin-actions.md 7장)")
    return sp


def _ts(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


@router.get("/{key}/api-keys", operation_id="console_api_keys")
async def list_keys(key: str, x: Ctx = Depends(ctx)):
    await _project(key, x)
    sp = await _sp(key)
    items = await asyncio.to_thread(lambda: list(_w().service_principal_secrets_proxy.list(sp.id)))
    return {"service_principal": {"name": sp.display_name, "application_id": sp.application_id},
            "items": [{"id": s.id, "name": None, "status": getattr(s.status, "value", s.status),
                       "created_at": _ts(s.create_time), "expires_at": _ts(getattr(s, "expire_time", None)),
                       "secret_hash": s.secret_hash} for s in items]}


class KeyIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    lifetime_days: int = 90


@router.post("/{key}/api-keys", status_code=201, operation_id="console_api_key_create")
async def create_key(key: str, body: KeyIn, x: Ctx = Depends(ctx)):
    p = await _project(key, x)
    try:
        life = lifetime(body.lifetime_days)
    except ValueError as e:
        raise Problem(400, "BAD_LIFETIME", str(e)) from e
    sp = await _sp(key)
    try:
        r = await asyncio.to_thread(lambda: _w().service_principal_secrets_proxy.create(sp.id, lifetime=life))
    except Exception as e:  # noqa: BLE001 — shell SP lacks servicePrincipal.manager on the project SP
        raise Problem(403, "SECRET_CREATE_DENIED", "키를 발급하지 못했습니다 — 관리자 권한 설정이 필요합니다",
                      str(e)[:300]) from e
    async with get_state().engine.begin() as conn:  # audit without the secret value
        await audit.record(conn, actor=x.email, action="project.api_key.create", target_type="project",
                           target_id=key, project_id=p["id"],
                           detail={"secret_id": r.id, "name": body.name, "lifetime_days": body.lifetime_days})
    return {"id": r.id, "name": body.name, "secret": r.secret, "client_id": sp.application_id,
            "expires_at": _ts(getattr(r, "expire_time", None))}


@router.delete("/{key}/api-keys/{secret_id}", operation_id="console_api_key_delete")
async def delete_key(key: str, secret_id: str, x: Ctx = Depends(ctx)):
    p = await _project(key, x)
    sp = await _sp(key)
    await asyncio.to_thread(lambda: _w().service_principal_secrets_proxy.delete(sp.id, secret_id))
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="project.api_key.delete", target_type="project",
                           target_id=key, project_id=p["id"], detail={"secret_id": secret_id})
    return {"ok": True}
