"""Request dependencies: caller identity, groups (5-min cache), admin and project-role checks."""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass

from fastapi import Depends, Header

from backend.errors import Problem, forbidden
from backend.state import AppState, get_state
from platform_core.identity import Caller, caller, user_client_from


@dataclass(frozen=True)
class Ctx:
    caller: Caller
    groups: frozenset[str]
    is_admin: bool

    @property
    def email(self) -> str:
        return self.caller.email

    @property
    def is_workspace_admin(self) -> bool:
        """Member of the workspace ``admins`` group (Databricks workspace admin)."""
        return WORKSPACE_ADMINS in self.groups


WORKSPACE_ADMINS = "admins"
# 과제 안 역할 3개 (설계 결정 · 목업 PJ_ROLE) ← 과제 계정 그룹 agt-<과제>-owners|developers|users (provisioner ROLES)
PJ_ROLE_LABEL = {"owner": "과제 오너", "builder": "만드는 사람", "user": "쓰는 사람"}


async def obo_groups(c: Caller) -> frozenset[str]:
    """Default resolver: the caller's own ``current_user.me()`` (default scope iam.current-user:read)."""
    if not c.user_token:
        return frozenset()
    w = user_client_from(c)
    me = await asyncio.to_thread(w.current_user.me)
    return frozenset(g.display for g in (me.groups or []) if g.display)


async def resolve_groups(state: AppState, c: Caller) -> frozenset[str]:
    cached = state.groups.get(c.email)
    if cached is not None:
        return cached
    try:
        groups = await state.group_resolver(c)
    except Exception:  # noqa: BLE001 — identity read failed → no extra rights (fail closed)
        groups = frozenset()
    return state.groups.put(c.email, groups)


def _admin_emails() -> set[str]:
    return {e.strip().lower() for e in os.environ.get("AS_ADMIN_EMAILS", "").split(",") if e.strip()}


async def ctx(c: Caller = Depends(caller), x_forwarded_access_token: str | None = Header(None)) -> Ctx:
    state = get_state()
    groups = await resolve_groups(state, c)
    is_admin = state.settings.admin_group in groups or c.email.lower() in _admin_emails()
    return Ctx(caller=c, groups=groups, is_admin=is_admin)


def require_admin(x: Ctx = Depends(ctx)) -> Ctx:
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 할 수 있습니다")
    return x


def project_roles(x: Ctx, project: dict) -> set[str]:
    key = project["key"]
    roles = {r for r in ("owners", "developers", "users") if f"agt-{key}-{r}" in x.groups}
    if project["owner_email"].lower() == x.email.lower():
        roles |= {"owners", "developers", "users"}
    if x.is_admin:
        roles.add("admin")
    return roles


def project_role(x: Ctx, project: dict) -> str | None:
    """The caller's role in one project — 'owner' · 'builder' · 'user' · None (not a member). Admin is separate
    (``x.is_admin``): an admin who is not in the project's groups has no project role."""
    r = project_roles(x, project)
    return "owner" if "owners" in r else "builder" if "developers" in r else "user" if "users" in r else None


def is_project_owner(x: Ctx, project: dict) -> bool:
    return "owners" in project_roles(x, project)


def require_builder(x: Ctx, project: dict) -> None:
    if not (project_roles(x, project) & {"owners", "developers", "admin"}):
        raise forbidden(f"과제 {project['key']} 의 빌더 권한이 필요합니다")
    if project["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제가 아직 준비되지 않았습니다", f"status={project['status']}")


# ═══════════════════════════════════════════════════════════════════════════════
# 자기 승인 (단독 관리자) — 리드 결정 2026-12-16. 공용 판정 하나를 B(과제 승인) · D(게시 · 공식) · 작업함이 같이 씀.
#   기본 꺼짐 · 관리 › 승인 규칙 `single_admin_self_approve` 로 켬(H2 가 설정 원본을 등록) · 켜져 있고 플랫폼 관리자가
#   실제로 1명일 때만 · 사유 필수 · 감사 detail 에 self_approve='single_admin' (화면 글자 SELF_APPROVE_LABEL)
# ═══════════════════════════════════════════════════════════════════════════════
import logging as _logging
import time as _time
from collections.abc import Awaitable, Callable

_log = _logging.getLogger(__name__)
SELF_APPROVE_KEY = "single_admin_self_approve"
SELF_APPROVE_LABEL = "자기 승인(단독 관리자)"
SELF_APPROVE_AUDIT = {"self_approve": "single_admin", "self_approve_label": SELF_APPROVE_LABEL}

# setting reader: async () -> bool | {kind: bool} | None  (H2 registers the 승인 규칙 source; none = off)
_setting_reader: Callable[[], Awaitable[bool | dict | None]] | None = None
# admin counter: async () -> int | None  (default = members of the platform admin group read as the app SP + AS_ADMIN_EMAILS)
_admin_counter: Callable[[], Awaitable[int | None]] | None = None
_cache: dict[str, tuple[float, object]] = {}
SELF_APPROVE_TTL_S = 60.0


def register_self_approve_setting(fn: Callable[[], Awaitable[bool | dict | None]]) -> None:
    """H2: 관리 › 승인 규칙의 `single_admin_self_approve` 값을 돌려주는 함수 등록 (bool 또는 {종류: bool})."""
    global _setting_reader
    _setting_reader = fn
    _cache.pop("setting", None)


def register_admin_counter(fn: Callable[[], Awaitable[int | None]]) -> None:
    global _admin_counter
    _admin_counter = fn
    _cache.pop("admins", None)


def _cached(key: str):
    hit = _cache.get(key)
    return hit[1] if hit and _time.monotonic() - hit[0] < SELF_APPROVE_TTL_S else None


async def _default_admin_count() -> int | None:
    """Real people in the platform admin group (app SP SCIM read) ∪ AS_ADMIN_EMAILS. None = could not count."""
    def read() -> int:
        from databricks.sdk import WorkspaceClient

        w = WorkspaceClient()
        name = get_state().settings.admin_group
        gs = list(w.groups.list(filter=f'displayName eq "{name}"', attributes="id,displayName,members"))
        members = [m for g in gs for m in (g.members or []) if m.value]
        if any(not m.ref for m in members):  # some SCIM views omit $ref — tell people from service principals by id
            sps = {sp.id for sp in w.service_principals.list(attributes="id")}
            ids = {m.value for m in members if (m.ref or "").startswith("Users/") or (not m.ref and m.value not in sps)}
        else:
            ids = {m.value for m in members if (m.ref or "").startswith("Users/")}
        _log.info("platform admins counted: %d people in %s (+%d emails)", len(ids), name, len(_admin_emails()))
        # AS_ADMIN_EMAILS can't be matched to SCIM ids without another read — count them on top (over-count = safe side)
        return len(ids) + len(_admin_emails())

    try:
        return await asyncio.to_thread(read)
    except Exception as e:  # noqa: BLE001 — cannot count → treat as not single (fail closed)
        _log.info("admin count failed: %s", type(e).__name__)
        return None


async def admin_count() -> int | None:
    v = _cached("admins")
    if v is None:
        v = await (_admin_counter or _default_admin_count)()
        if v is not None:
            _cache["admins"] = (_time.monotonic(), v)
    return v  # type: ignore[return-value]


async def _admin_defaults_reader() -> bool | dict | None:
    """기본 원본 = 트랙 H 의 관리 › 기본값 게시본 `single_admin_self_approve` (admin 모듈이 실렸을 때)."""
    from backend.modules.admin import current_defaults

    v = await current_defaults()
    v = (v or {}).get("value", v) if isinstance(v, dict) and "value" in (v or {}) else v
    return bool((v or {}).get(SELF_APPROVE_KEY, False)) if isinstance(v, dict) else False


def _reader():
    if _setting_reader is not None:
        return _setting_reader
    import importlib.util

    try:
        return _admin_defaults_reader if importlib.util.find_spec("backend.modules.admin") else None
    except (ImportError, ValueError):
        return None


async def _setting(kind: str) -> bool:
    reader = _reader()
    if reader is None:
        return False
    v = _cached("setting")
    if v is None:
        try:
            v = await reader()
        except Exception as e:  # noqa: BLE001 — unreadable rule → off
            _log.info("self-approve setting read failed: %s", type(e).__name__)
            v = False
        _cache["setting"] = (_time.monotonic(), v)
    if isinstance(v, dict):
        return bool(v.get(kind, v.get("*", False)))
    return bool(v)


async def self_approve_allowed(x: Ctx, kind: str) -> bool:
    """플랫폼 관리자 본인이 자기 요청을 승인해도 되나 — 규칙 켜짐 + 플랫폼 관리자가 실제로 1명 + 부르는 사람이 그 관리자."""
    if not x.is_admin or not await _setting(kind):
        return False
    return await admin_count() == 1


async def check_self_approve(x: Ctx, kind: str, requested_by: str | None, comment: str | None) -> dict:
    """결정 함수 맨 앞에서 부름. 자기 요청이 아니면 {} · 자기 요청이면 허용될 때 SELF_APPROVE_AUDIT(감사 detail 에 합침),
    아니면 403 SELF_APPROVE_DENIED · 허용인데 사유가 없으면 400 SELF_APPROVE_REASON."""
    if not requested_by or requested_by.lower() != x.email.lower():
        return {}
    if not await self_approve_allowed(x, kind):
        raise Problem(403, "SELF_APPROVE_DENIED", "자기 요청은 다른 과제 오너 · 관리자가 승인합니다", kind)
    if not (comment or "").strip():
        raise Problem(400, "SELF_APPROVE_REASON", "단독 관리자 자기 승인은 사유를 적어야 합니다", kind)
    return dict(SELF_APPROVE_AUDIT)


async def self_approve_state(x: Ctx) -> dict:
    """/api/me 에 싣는 요약 — 화면이 자기 승인 단추 · 배지를 그릴 때."""
    on = False
    if _reader() is not None:
        await _setting("*")  # fills the cache
        v = _cached("setting")
        on = any(v.values()) if isinstance(v, dict) else bool(v)
    n = await admin_count() if x.is_admin else None
    return {"rule_on": bool(on), "single_admin": n == 1, "allowed": bool(x.is_admin and on and n == 1), "label": SELF_APPROVE_LABEL,
            **({"admins": n} if x.is_admin else {})}
