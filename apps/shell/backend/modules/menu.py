"""/api/menu — 왼쪽 메뉴 맞춤 설정 (competitive-gap 5.4 · 5.5, ui-plan-v2 4.9).

메뉴 항목 목록 · 역할별 초기값은 화면(``src/shell/nav.ts``)이 가지고, 여기는 **사람 · 관리자가 바꾼 값만** 읽고 씁니다.
메뉴는 보이기만 바꿉니다 — 실제 권한은 각 API 가 따로 검사하므로 설정 값이 권한을 넓히지 않습니다.

저장 위치 (Databricks 기능 우선 · 앱 DB 표 없음):

| 설정 | 원본 | 읽기 · 쓰기 신원 |
|---|---|---|
| 개인 메뉴 | 워크스페이스 사용자 홈 파일 ``/Workspace/Users/<이메일>/.agent-studio/menu.json`` | 본인 토큰 (``workspace.workspace``) |
| 관리자 메뉴 | UC 볼륨 ``/Volumes/<c>/<platform>/artifacts/standards/menu/v0001.json …`` (버전마다 새 파일) | 쓰기 = 관리자 토큰, 읽기 = 앱 SP(없으면 호출자) |

- 워크스페이스 사이드바를 앱이 맞춤할 native API 는 없지만, 설정 값 자체는 워크스페이스 파일 · UC 볼륨에 둡니다.
  이력 = 볼륨 파일 목록, 되돌리기 = 옛 버전 내용을 새 버전 파일로 씀(파일은 덮어쓰지 않음)
- 앱이 가지는 것은 30초 메모리 캐시뿐(영구 사본 없음)
- 사내 링크는 ``groups`` 가 비면 모두에게, 아니면 그 그룹 소속에게만 내려갑니다(관리자는 모두 봄)
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from backend.deps import Ctx, ctx, require_admin
from backend.errors import Problem
from backend.state import get_state

router = APIRouter(prefix="/api/menu", tags=["menu"])

ROLES = ("user", "builder", "owner", "admin")  # 역할 4개 (설계 결정) — 예전 "developer" 는 builder 로 합쳐 읽음
OLD_ROLES = {"developer": "builder"}
STATES = ("on", "off", "lock")
ID = r"^[a-z][a-z0-9-]{0,40}$"
USER_FILE = ".agent-studio/menu.json"
MAX_SHORTCUTS = 8
TTL_S = 30.0
VERSION_RE = re.compile(r"/v(\d{4,})\.json$")


# ── storage (tests replace ``STORE`` with an in-memory fake) ────────────────────────────────────────
class Store:
    """Workspace files (personal) · UC volume files (platform) through the Databricks SDK."""

    def _client(self, token: str | None):
        from databricks.sdk import WorkspaceClient

        from backend.modules.authoring import _host

        return WorkspaceClient(host=_host(), token=token, auth_type="pat") if token else WorkspaceClient()

    # personal — the caller's own workspace home, caller token only
    def read_user(self, token: str, email: str) -> dict | None:
        try:
            raw = self._client(token).workspace.download(user_path(email)).read()
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ in ("ResourceDoesNotExist", "NotFound") or "doesn't exist" in str(e):
                return None
            raise
        return json.loads(raw.decode("utf-8") or "{}")

    def write_user(self, token: str, email: str, doc: dict) -> None:
        from databricks.sdk.service.workspace import ImportFormat

        w = self._client(token)
        path = user_path(email)
        w.workspace.mkdirs(path.rsplit("/", 1)[0])
        w.workspace.upload(path, json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"),
                           format=ImportFormat.AUTO, overwrite=True)

    # platform — UC volume version files
    def list_versions(self, token: str | None, directory: str) -> list[int]:
        last: Exception | None = None
        for tok in (None, token) if token else (None,):
            try:
                out = []
                for e in self._client(tok).files.list_directory_contents(directory):
                    m = VERSION_RE.search(e.path or "")
                    if m:
                        out.append(int(m.group(1)))
                return sorted(out)
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ == "NotFound" or "not found" in str(e).lower():
                    return []
                last = e
        raise PermissionError(f"menu list failed: {type(last).__name__}: {str(last)[:200]}")

    def read_file(self, token: str | None, path: str) -> dict:
        last: Exception | None = None
        for tok in (None, token) if token else (None,):
            try:
                return json.loads(self._client(tok).files.download(path).contents.read().decode("utf-8"))
            except Exception as e:  # noqa: BLE001
                last = e
        raise PermissionError(f"menu read failed: {type(last).__name__}: {str(last)[:200]}")

    def write_file(self, token: str, path: str, doc: dict) -> None:
        self._client(token).files.upload(path, io.BytesIO(json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")),
                                         overwrite=False)


STORE = Store()
_CACHE: dict[str, tuple[float, object]] = {}


def user_path(email: str) -> str:
    return f"/Workspace/Users/{email}/{USER_FILE}"


def platform_dir() -> str:
    s = get_state().settings
    return f"/Volumes/{s.catalog}/{s.platform_schema}/artifacts/standards/menu"


def version_path(v: int) -> str:
    return f"{platform_dir()}/v{v:04d}.json"


def _cached(key: str):
    hit = _CACHE.get(key)
    return hit[1] if hit and time.monotonic() - hit[0] < TTL_S else None


def _put(key: str, val):
    _CACHE[key] = (time.monotonic(), val)
    return val


def _forget(prefix: str) -> None:
    for k in [k for k in _CACHE if k.startswith(prefix)]:
        _CACHE.pop(k, None)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── models ──────────────────────────────────────────────────────────────────────────────────────────
class LinkIn(BaseModel):
    id: str = Field(pattern=ID)
    label: str = Field(min_length=1, max_length=40)
    url: str = Field(min_length=1, max_length=500)
    new_tab: bool = True
    groups: list[str] = Field(default_factory=list, max_length=20, description="비면 모두에게 보임")

    @field_validator("url")
    @classmethod
    def _safe_url(cls, v: str) -> str:
        v = v.strip()
        if not (v.startswith("https://") or v.startswith("http://") or (v.startswith("/") and not v.startswith("//"))):
            raise ValueError("주소는 https:// 또는 앱 안 주소(/로 시작)만 됩니다")
        return v


class GroupIn(BaseModel):
    label: str | None = Field(default=None, max_length=30)


class PlatformIn(BaseModel):
    """관리자 메뉴 — 역할별 초기값(보임 · 숨김 · 잠금) · 묶음 이름 · 순서 · 사내 링크 · 기능 연동."""
    base_version: int | None = Field(default=None, description="화면이 읽은 버전 — 그새 바뀌었으면 409")
    roles: dict[str, dict[str, str]] = Field(default_factory=dict)
    groups: dict[str, GroupIn] = Field(default_factory=dict)
    group_order: list[str] = Field(default_factory=list, max_length=20)
    item_order: dict[str, list[str]] = Field(default_factory=dict)
    links: list[LinkIn] = Field(default_factory=list, max_length=20)
    split_knowledge: bool = True
    features: dict[str, bool] = Field(default_factory=dict, description="Beta 기능 끔 → 그 기능 메뉴 숨김")
    note: str = Field(default="", max_length=200)

    @field_validator("roles")
    @classmethod
    def _roles(cls, v: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        v = merge_old_roles(v)
        for role, items in v.items():
            if role not in ROLES:
                raise ValueError(f"모르는 역할: {role}")
            for item, state in items.items():
                if not re.match(ID, item) or state not in STATES:
                    raise ValueError(f"{role}.{item} = {state} — 상태는 on · off · lock")
        return v

    @field_validator("groups", "item_order", "features")
    @classmethod
    def _ids(cls, v: dict) -> dict:
        bad = [k for k in v if not re.match(ID, k)]
        if bad:
            raise ValueError(f"이름 형식이 맞지 않습니다: {', '.join(bad)}")
        return v


class ShortcutIn(BaseModel):
    to: str = Field(pattern=r"^/[A-Za-z0-9/_\-.?=&%]{0,300}$")
    label: str = Field(min_length=1, max_length=60)
    kind: str = Field(default="page", pattern=r"^(agent|skill|knowledge|project|connection|page)$")


class GuideIn(BaseModel):
    dismissed: bool = False
    done: list[str] = Field(default_factory=list, max_length=10)


class UserIn(BaseModel):
    """개인 메뉴 — 숨김 · 켠 항목 · 순서 · 접힌 묶음 · 바로가기(최대 8) · 시작 안내 진행."""
    hidden: list[str] = Field(default_factory=list, max_length=60)
    shown: list[str] = Field(default_factory=list, max_length=60, description="역할 기본 숨김 중 본인이 켠 항목")
    group_order: list[str] = Field(default_factory=list, max_length=20)
    item_order: dict[str, list[str]] = Field(default_factory=dict)
    collapsed: list[str] = Field(default_factory=list, max_length=20)
    shortcuts: list[ShortcutIn] = Field(default_factory=list)
    guide: GuideIn = Field(default_factory=GuideIn)

    @field_validator("hidden", "shown", "group_order", "collapsed")
    @classmethod
    def _id_list(cls, v: list[str]) -> list[str]:
        bad = [k for k in v if not re.match(ID, k)]
        if bad:
            raise ValueError(f"이름 형식이 맞지 않습니다: {', '.join(bad)}")
        return list(dict.fromkeys(v))

    @field_validator("shortcuts")
    @classmethod
    def _max(cls, v: list[ShortcutIn]) -> list[ShortcutIn]:
        if len(v) > MAX_SHORTCUTS:
            raise ValueError(f"바로가기는 {MAX_SHORTCUTS}개까지입니다")
        seen, out = set(), []
        for s in v:
            if s.to not in seen:
                seen.add(s.to)
                out.append(s)
        return out


# ── pure helpers (unit-tested) ──────────────────────────────────────────────────────────────────────
def merge_old_roles(roles: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """예전 역할 키(developer) → 지금 역할(builder). 지금 역할에 이미 있는 값이 이깁니다."""
    out = {r: dict(items) for r, items in (roles or {}).items() if r not in OLD_ROLES}
    for old, new in OLD_ROLES.items():
        for item, state in ((roles or {}).get(old) or {}).items():
            out.setdefault(new, {}).setdefault(item, state)
    return out


def visible_links(links: list[dict], groups: frozenset[str], is_admin: bool) -> list[dict]:
    return [ln for ln in links if is_admin or not ln.get("groups") or set(ln["groups"]) & groups]


def for_caller(doc: dict | None, groups: frozenset[str], is_admin: bool) -> dict | None:
    """Platform menu as one caller sees it (links filtered by group)."""
    if not doc:
        return None
    cfg = dict(doc.get("config") or {})
    cfg["roles"] = merge_old_roles(cfg.get("roles") or {})
    cfg["links"] = visible_links(cfg.get("links") or [], groups, is_admin)
    return {"version": doc.get("version"), "config": cfg, "published_by": doc.get("published_by"),
            "published_at": doc.get("published_at")}


def next_version(versions: list[int]) -> int:
    return (max(versions) if versions else 0) + 1


# ── platform reads (cached) ─────────────────────────────────────────────────────────────────────────
async def _versions(token: str | None) -> list[int]:
    hit = _cached("plat:versions")
    if hit is not None:
        return hit  # type: ignore[return-value]
    return _put("plat:versions", await asyncio.to_thread(STORE.list_versions, token, platform_dir()))


async def _version_doc(v: int, token: str | None) -> dict:
    key = f"plat:v{v}"
    hit = _cached(key)
    if hit is None:
        hit = _put(key, await asyncio.to_thread(STORE.read_file, token, version_path(v)))
    cfg = dict(hit.get("config") or {})  # type: ignore[union-attr]
    cfg["roles"] = merge_old_roles(cfg.get("roles") or {})
    return {**hit, "config": cfg, "version": v}  # type: ignore[dict-item]


async def current_platform(token: str | None) -> dict | None:
    vs = await _versions(token)
    return await _version_doc(vs[-1], token) if vs else None


# ── API ─────────────────────────────────────────────────────────────────────────────────────────────
@router.get("", operation_id="menu_get")
async def get_menu(x: Ctx = Depends(ctx)):
    """사이드바가 한 번에 읽는 값: 관리자 메뉴(내 그룹 기준 사내 링크) + 내 메뉴. 읽기 실패는 경고로만 —
    화면은 역할 기본값으로 그립니다."""
    warnings: list[str] = []
    platform = None
    try:
        platform = for_caller(await current_platform(x.caller.user_token), x.groups, x.is_admin)
    except Exception:  # noqa: BLE001
        warnings.append("관리자 메뉴 설정을 읽지 못해 역할 기본 메뉴로 보입니다")
    me = None
    if x.caller.user_token:
        key = f"user:{x.email}"
        hit = _cached(key)
        try:
            doc = hit if hit is not None else _put(key, await asyncio.to_thread(STORE.read_user, x.caller.user_token, x.email) or {})
            me = {"config": doc.get("config") or {}, "updated_at": doc.get("updated_at")} if doc else None
        except Exception:  # noqa: BLE001
            warnings.append("내 메뉴 설정을 읽지 못해 역할 기본 메뉴로 보입니다")
    return {"platform": platform, "me": me, "warnings": warnings,
            "where": {"me": user_path(x.email), "platform": platform_dir()}}


@router.put("/me", operation_id="menu_put_me")
async def put_my_menu(body: UserIn, x: Ctx = Depends(ctx)):
    """내 메뉴 저장 — 내 워크스페이스 홈 파일을 내 토큰으로 덮어씀. 빈 값 = 역할 기본값으로."""
    if not x.caller.user_token:
        raise Problem(403, "NO_USER_TOKEN", "내 권한으로 저장할 수 없습니다 — 앱 사용자 권한 설정이 필요합니다")
    doc = {"config": body.model_dump(), "updated_at": _now()}
    try:
        await asyncio.to_thread(STORE.write_user, x.caller.user_token, x.email, doc)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MENU_SAVE_FAILED", "내 메뉴를 저장하지 못했습니다", str(e)[:200]) from e
    _put(f"user:{x.email}", doc)
    return {"ok": True, "config": doc["config"], "updated_at": doc["updated_at"], "where": user_path(x.email)}


@router.get("/admin", operation_id="menu_admin_get")
async def admin_menu(x: Ctx = Depends(require_admin)):
    token = x.caller.user_token
    try:
        vs = await _versions(token)
        cur = await _version_doc(vs[-1], token) if vs else None
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MENU_READ_FAILED", "메뉴 설정 원본을 읽지 못했습니다", str(e)[:200]) from e
    hist = []
    for v in reversed(vs[-20:]):
        try:
            d = await _version_doc(v, token)
            hist.append({"version": v, "published_by": d.get("published_by"), "published_at": d.get("published_at"),
                         "note": d.get("note") or ""})
        except Exception:  # noqa: BLE001
            hist.append({"version": v, "published_by": None, "published_at": None, "note": "읽기 실패"})
    return {"current": cur, "versions": hist, "where": platform_dir()}


async def _publish(x: Ctx, config: dict, note: str, base: int | None) -> dict:
    token = x.caller.user_token
    if not token:
        raise Problem(403, "NO_USER_TOKEN", "관리자 본인 권한으로 저장해야 합니다 — 앱 사용자 권한 설정이 필요합니다")
    _forget("plat:versions")
    vs = await asyncio.to_thread(STORE.list_versions, token, platform_dir())
    latest = max(vs) if vs else 0
    if base is not None and base != latest:
        raise Problem(409, "MENU_STALE", "그새 다른 관리자가 메뉴를 바꿨습니다 — 새로 고친 뒤 다시 게시하세요",
                      f"읽은 버전 {base} · 지금 버전 {latest}")
    v = next_version(vs)
    doc = {"config": config, "published_by": x.email, "published_at": _now(), "note": note}
    try:
        await asyncio.to_thread(STORE.write_file, token, version_path(v), doc)
    except Exception as e:  # noqa: BLE001
        s = str(e).lower()
        if "already exists" in s or "409" in s:
            raise Problem(409, "MENU_STALE", "같은 버전이 방금 게시됐습니다 — 새로 고친 뒤 다시 게시하세요") from e
        if any(k in s for k in ("permission", "forbidden", "403", "401", "scope")):
            raise Problem(403, "VOLUME_WRITE_DENIED", "메뉴 설정 볼륨에 쓸 권한이 없습니다", str(e)[:200]) from e
        raise Problem(502, "MENU_SAVE_FAILED", "메뉴 설정을 게시하지 못했습니다", str(e)[:200]) from e
    _forget("plat:")
    _put(f"plat:v{v}", doc)
    return {"version": v, **doc}


@router.put("/admin", operation_id="menu_admin_put")
async def put_admin_menu(body: PlatformIn, x: Ctx = Depends(require_admin)):
    """관리자 메뉴 게시 = 새 버전 파일. 사용자 화면에는 30초 안에 반영."""
    cfg = body.model_dump(exclude={"base_version", "note"})
    return await _publish(x, cfg, body.note, body.base_version)


@router.get("/admin/versions/{version}", operation_id="menu_admin_version")
async def admin_version(version: int, x: Ctx = Depends(require_admin)):
    try:
        return await _version_doc(version, x.caller.user_token)
    except Exception as e:  # noqa: BLE001
        raise Problem(404, "NOT_FOUND", "그 버전의 메뉴 설정이 없습니다", str(e)[:200]) from e


@router.post("/admin/versions/{version}/restore", operation_id="menu_admin_restore")
async def admin_restore(version: int, x: Ctx = Depends(require_admin)):
    """되돌리기 = 그 버전 내용을 새 버전으로 게시(옛 파일은 그대로)."""
    old = await admin_version(version, x)
    return await _publish(x, old.get("config") or {}, f"v{version} 로 되돌림", None)
