"""/api/announcements — 공지 (관리 콘솔 › 공지 → 사용자 화면 위 띠 · 공지 목록 · 처음 화면 창).

원본 = 관리 설정 항목 ``core.admin_items`` (kind=notice, 게시본만) — 목업 "앱 설정(Lakebase 공지 표)".
관리자는 관리 › 공지에서 초안 → 게시(`/api/admin/items/notice/*`), 사람들은 대상 역할 · 그룹 · 기간에 맞는 게시본만 읽는다.
admin 모듈이 아직 실리지 않은 배포에서는 옛 원본(플랫폼 UC 볼륨 파일 하나, 읽기만)으로 동작한다.

대상 역할 판정 (과제마다 역할)
| 역할 | 보이는 사람 |
|---|---|
| user · 사용자 | 모든 사람 |
| owner · 과제 오너 | 어느 과제든 ``agt-<과제>-owners`` 그룹이거나 과제 등록 오너 |
| admin · 관리자 | 플랫폼 관리자 |
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends

from backend import repo
from backend.deps import Ctx, ctx
from backend.errors import Problem, forbidden
from backend.state import get_state

router = APIRouter(prefix="/api/announcements", tags=["announcements"])
AUDIENCE_OF_ROLE = {"user": "all", "owner": "builder", "admin": "admin"}  # 옛 응답 열 audience 호환


def path() -> str:
    s = get_state().settings
    return f"/Volumes/{s.catalog}/{s.platform_schema}/artifacts/announcements/announcements.json"


def now_kst() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d %H:%M")


def caller_roles(x: Ctx, owned_projects: int = 0) -> set[str]:
    roles = {"user"}
    if owned_projects or any(g.startswith("agt-") and g.endswith("-owners") for g in x.groups):
        roles.add("owner")
    if x.is_admin:
        roles |= {"owner", "admin"}  # 관리자는 오너 대상 공지도 봄 (관리 콘솔 운영)
    return roles


def visible(n: dict, now: str, roles: set[str], groups: frozenset[str] | set[str]) -> bool:
    """게시본 하나가 지금 이 사람에게 보이나 — 기간 · 대상 역할 · 대상 그룹(비우면 모두)."""
    if not ((n.get("starts") or "") <= now <= (n.get("ends") or "9999")):
        return False
    if not set(n.get("roles") or []) & roles:
        return False
    gs = [g for g in n.get("groups") or [] if g]
    return not gs or bool(set(gs) & set(groups))


def feed_item(n: dict) -> dict:
    roles = n.get("roles") or []
    aud = next((AUDIENCE_OF_ROLE[r] for r in ("user", "owner", "admin") if r in roles), "admin")
    return {"id": n["id"], "title": n.get("title") or n.get("name"), "body": n.get("body") or "",
            "kind": n.get("kind") or "info", "where": n.get("where") or "band", "dismiss": bool(n.get("dismiss", True)),
            "link": n.get("link") or None, "starts": n.get("starts"), "ends": n.get("ends"), "roles": roles,
            "audience": aud, "pinned": n.get("kind") == "urgent", "version": n.get("version")}


def order(items: list[dict]) -> list[dict]:
    items = sorted(items, key=lambda i: i.get("starts") or "", reverse=True)  # 새것 먼저 …
    return sorted(items, key=lambda i: not i.get("pinned"))[:20]             # … 긴급이 맨 위


def active(items: list[dict], today: str, audience: set[str]) -> list[dict]:
    """옛 볼륨 파일 형식(날짜 · audience) — admin 모듈이 없는 배포의 읽기 경로."""
    return order([i for i in items if (not i.get("starts") or i["starts"] <= today)
                  and (not i.get("ends") or today <= i["ends"]) and i.get("audience", "all") in audience])


def _read_volume(token: str | None) -> list[dict]:
    from backend.modules import data_connect

    def go(w):
        try:
            r = w.files.download(path())
        except Exception as e:  # noqa: BLE001
            if "not found" in str(e).lower() or "does not exist" in str(e).lower() or "404" in str(e):
                return []
            raise
        return json.loads(r.contents.read().decode("utf-8") or "[]")
    try:
        return go(data_connect.DBX.user(token))
    except Exception:  # noqa: BLE001 — reading platform notices only: the app SP may read on the user's behalf
        return go(data_connect.DBX.sp())


async def _owned(x: Ctx) -> int:
    async with get_state().engine.connect() as conn:
        return sum(1 for p in await repo.list_projects(conn) if p["owner_email"].lower() == x.email.lower())


@router.get("", operation_id="announcements")
async def announcements(all: bool = False, x: Ctx = Depends(ctx)):
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001 — admin module not shipped: legacy volume file (read-only)
        admin_mod = None
    if admin_mod is None:
        items = await asyncio.to_thread(_read_volume, x.caller.user_token)
        today = now_kst()[:10]
        aud = {"all"} | ({"builder"} if x.is_admin or any(g.endswith(("-owners", "-developers")) for g in x.groups)
                         else set()) | ({"admin"} if x.is_admin else set())
        return {"items": active(items, today, aud), "source": "volume"}
    pub = await admin_mod.published_values("notice")
    if all:
        if not x.is_admin:
            raise forbidden("모든 공지는 관리자만 봅니다")
        return {"items": [feed_item(n) for n in pub], "source": "admin_items"}
    roles = caller_roles(x, await _owned(x))
    now = now_kst()
    return {"items": order([feed_item(n) for n in pub if visible(n, now, roles, x.groups)]), "now": now,
            "source": "admin_items"}


@router.put("", operation_id="announcements_save")
async def save(x: Ctx = Depends(ctx)):
    """옛 쓰기 경로 — 공지는 관리 › 공지(초안 → 게시)로 옮겼습니다."""
    raise Problem(410, "MOVED", "공지는 관리 › 공지에서 만들고 게시합니다", "POST /api/admin/items/notice")
