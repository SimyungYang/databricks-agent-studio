"""/api/me — 현재 사용자(신원 · 관리자 여부 · 과제별 역할) + 즐겨찾기(핀).

``GET /api/me`` (T190A) is the one identity read every screen uses (프런트 ``useMe`` · ``useWho`` · ``pjRole``):

- 신원 = 앱 ingress 가 넘긴 이메일(OBO). 표시 이름은 본인 토큰 ``current_user.me()`` (5분 캐시, 실패하면 이메일 앞부분)
- 관리자 = 플랫폼 관리자(``AS_ADMIN_GROUP`` 그룹 · ``AS_ADMIN_EMAILS``) · 워크스페이스 관리자(``admins`` 그룹) 따로
- 과제 역할 = 과제 계정 그룹 ``agt-<과제>-owners|developers|users`` 멤버십(provisioner ROLES 규칙) + 과제 owner_email
  → 'owner'(과제 오너) · 'builder'(만드는 사람) · 'user'(쓰는 사람). 역할 전환 칩은 없음 — 그룹이 원본

Pins: actor = the verified caller email (never a request field). Pins of agents the caller can no longer use stay but
are returned with ``access`` so the sidebar can show a lock instead of a dead link.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, MetaData, Table, Text, and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert

from backend import repo
from backend.deps import PJ_ROLE_LABEL, Ctx, ctx, project_role, project_roles
from backend.state import get_state
from platform_core.identity import user_client_from

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/me", tags=["me"])

# ── 현재 사용자 ───────────────────────────────────────────────────────────────────────────────────
PROFILE_TTL_S = 300.0
_profiles: dict[str, tuple[float, dict]] = {}


def _read_profile(x: Ctx) -> dict:
    me = user_client_from(x.caller).current_user.me()
    return {"display_name": me.display_name or "", "user_id": me.id}


async def profile_of(x: Ctx) -> dict:
    """Display name from the caller's own token (cached 5 min). No token / read failure → email local part."""
    hit = _profiles.get(x.email)
    if hit and time.monotonic() - hit[0] < PROFILE_TTL_S:
        return hit[1]
    prof: dict = {"display_name": "", "user_id": None}
    if x.caller.has_token:
        try:
            prof = await asyncio.to_thread(_read_profile, x)
        except Exception as e:  # noqa: BLE001 — identity read failed → fall back, never 500
            log.info("current_user.me failed: %s", type(e).__name__)
    prof = {**prof, "display_name": prof.get("display_name") or x.email.split("@")[0]}
    _profiles[x.email] = (time.monotonic(), prof)
    return prof


def me_view(x: Ctx, projects: list[dict], admin_group: str, profile: dict) -> dict:
    """Pure: caller + project rows → the /api/me body (unit-tested)."""
    mine = []
    for p in projects:
        raw = sorted(project_roles(x, p) - {"admin"})
        if not raw and not x.is_admin:
            continue
        role = project_role(x, p)
        mine.append({"id": str(p["id"]), "key": p["key"], "name": p["name"], "status": p["status"], "roles": raw,
                     "role": role, "role_label": PJ_ROLE_LABEL.get(role) if role else None,
                     "department": p.get("department")})
    owns = [p["key"] for p in mine if p["role"] == "owner" and p["status"] == "active"]
    return {"email": x.email, "display_name": profile.get("display_name") or x.email.split("@")[0],
            "user_id": profile.get("user_id"),
            "is_admin": x.is_admin, "is_workspace_admin": x.is_workspace_admin, "has_user_token": x.caller.has_token,
            "roles": ["user", *(["owner"] if owns else []), *(["admin"] if x.is_admin else [])],
            "owns_projects": bool(owns), "owner_of": owns,
            "groups": sorted(g for g in x.groups if g.startswith("agt-") or g in (admin_group, "admins")),
            "projects": mine}


@router.get("", operation_id="me")
async def me(x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        projects = await repo.list_projects(conn)
    from backend.deps import self_approve_state

    return me_view(x, projects, st.settings.admin_group, await profile_of(x)) | {
        "workspace_url": workspace_url(), "self_approve": await self_approve_state(x)}


def workspace_url() -> str:
    """Workspace address for Databricks deep links (``DATABRICKS_HOST`` the Apps runtime sets)."""
    h = os.environ.get("DATABRICKS_HOST", "").rstrip("/")
    return h if not h or h.startswith("http") else "https://" + h


_md = MetaData()
pins = Table("pins", _md, Column("user_email", Text, primary_key=True), Column("target_type", Text, primary_key=True),
             Column("target_id", Text, primary_key=True), Column("position", Integer, nullable=False),
             Column("created_at", DateTime(timezone=True), server_default=func.now()), schema="hub")


def target_of(card_id: str) -> tuple[str, str]:
    return ("external", card_id) if card_id.startswith("ext-") else ("agent", card_id)


@router.get("/pins", operation_id="me_pins")
async def list_pins(x: Ctx = Depends(ctx)):
    from backend.modules.hub_access import cards

    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(pins).where(pins.c.user_email == x.email)
                                              .order_by(pins.c.position, pins.c.created_at))).all())
    import inspect

    # pins are mine — every published agent I pinned (not only hub-official ones); older cards() has no scope
    kw = {"scope": "all"} if "scope" in inspect.signature(cards).parameters else {}
    by_id = {c["id"]: c for c in (await cards(None, x, **kw))["items"]}
    out = []
    for r in rows_:
        c = by_id.get(r["target_id"])
        if c is None:  # unpublished / retired → hidden (pin row kept; it comes back on republish)
            continue
        out.append({"id": c["id"], "display_name": c["display_name"], "access": c["access"], "source": c["source"],
                    "position": r["position"]})
    return {"items": out}


class PinIn(BaseModel):
    id: str = Field(min_length=3, max_length=80, description="hub card id (agent id or ext-<id>)")
    position: int = Field(default=0, ge=0, le=999)


@router.post("/pins", status_code=201, operation_id="me_pin")
async def pin(body: PinIn, x: Ctx = Depends(ctx)):
    t, tid = target_of(body.id)
    async with get_state().engine.begin() as conn:
        await conn.execute(insert(pins).values(user_email=x.email, target_type=t, target_id=tid, position=body.position)
                           .on_conflict_do_update(index_elements=["user_email", "target_type", "target_id"],
                                                  set_={"position": body.position}))
    return {"ok": True, "id": body.id}


@router.post("/pins/{card_id}", status_code=201, operation_id="me_pin_one")
async def pin_one(card_id: str, x: Ctx = Depends(ctx)):
    """Pin at the end of my list."""
    t, tid = target_of(card_id)
    async with get_state().engine.begin() as conn:
        last = (await conn.execute(select(func.coalesce(func.max(pins.c.position), -1)).where(pins.c.user_email == x.email))).scalar()
        await conn.execute(insert(pins).values(user_email=x.email, target_type=t, target_id=tid, position=int(last) + 1)
                           .on_conflict_do_nothing())
    return {"ok": True, "id": card_id}


class PinsIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=50)


@router.put("/pins", operation_id="me_pins_replace")
async def replace(body: PinsIn, x: Ctx = Depends(ctx)):
    """Replace my whole pin list; the list order is the sidebar order."""
    seen: list[str] = []
    for i in body.ids:
        if i not in seen:
            seen.append(i)
    async with get_state().engine.begin() as conn:
        await conn.execute(delete(pins).where(pins.c.user_email == x.email))
        for pos, cid in enumerate(seen):
            t, tid = target_of(cid)
            await conn.execute(insert(pins).values(user_email=x.email, target_type=t, target_id=tid, position=pos))
    return {"ok": True, "ids": seen}


@router.delete("/pins/{card_id}", operation_id="me_unpin")
async def unpin(card_id: str, x: Ctx = Depends(ctx)):
    t, tid = target_of(card_id)
    async with get_state().engine.begin() as conn:
        await conn.execute(delete(pins).where(and_(pins.c.user_email == x.email, pins.c.target_type == t,
                                                   pins.c.target_id == tid)))
    return {"ok": True}
