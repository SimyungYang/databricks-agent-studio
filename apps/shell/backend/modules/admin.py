"""/api/admin — 관리 콘솔 (T190H): 사용자 · 그룹 · 모델 서비스 · 에이전트 앱 · 감사 · 설정 항목 · 예산 사용.

원본은 모두 Databricks 이고, 앱이 직접 가진 것은 설정 항목(공지 · 승인 규칙 · 기본값)뿐이다.

| 화면 | 원본 (native) | 읽는 신원 |
|---|---|---|
| 사용자 · 그룹 | 작업 공간 SCIM (계정 그룹은 IAM 프록시) | 요청자(OBO) 먼저 — 앱 범위에 IAM 이 없으면 셸 SP 가 읽기만 |
| 모델 서비스 | Unity AI Gateway 모델 서비스(과제 스키마) · UC 정책(카탈로그 · 스키마 · 서비스 단위 가드레일) | 요청자 → 셸 SP |
| 에이전트 앱 | Databricks Apps (`agent-bricks-*`) · 게시 기록(앱 이름) | 요청자 → 셸 SP, 시작 · 중지도 같음 |
| 감사 | 앱 감사 `core.audit_events` · `system.access.audit` | 앱 표 / 요청자 SQL → 안 되면 셸 SP 가 플랫폼 자원만 걸러 |
| 공지 · 승인 규칙 · 기본값 | 앱 설정 `core.admin_items` (+ 게시 버전 `core.admin_item_versions`) | 관리자 |
| 예산 사용 | 계정 예산(정책 모듈) + 트랙 F 비용 뷰 | 요청자 |

모든 쓰기는 플랫폼 관리자만, 감사(`core.audit_events`)에 한 줄씩 남긴다. 다른 사람의 Databricks 권한은 바꾸지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, MetaData, Table, Text, and_, desc, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend import repo
from backend.deps import Ctx, ctx, require_admin
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"])

ROLE_ORDER = ("owners", "developers", "users")
ROLE_LABEL = {"owners": "과제 오너", "developers": "만드는 사람", "users": "쓰는 사람"}
GROUP_RE = re.compile(r"^agt-(?P<key>[a-z0-9][a-z0-9-]*?)-(?P<role>owners|developers|users)$")


def _host() -> str:
    import os

    h = os.environ.get("DATABRICKS_HOST", "")
    if not h:
        try:
            from databricks.sdk import WorkspaceClient

            h = WorkspaceClient().config.host or ""
        except Exception:  # noqa: BLE001
            h = ""
    return h if h.startswith("http") or not h else f"https://{h}"


def _clients(x: Ctx):
    """Requester first (OBO), then the shell SP — read-only fallbacks the brief allows (directory · UC listing).
    Clients are built lazily so a bad token (or a local profile clash) falls through to the next one."""
    def user():
        from platform_core.identity import user_client_from

        return user_client_from(x.caller)

    def app():
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient()
    return ([("user", user)] if x.caller.user_token else []) + [("app", app)]


async def _read(x: Ctx, fn, what: str):
    """Run ``fn(w)`` with the requester's client, else the shell SP. Returns (result, source)."""
    last: Exception | None = None
    for src, make in _clients(x):
        try:
            return await asyncio.to_thread(lambda: fn(make())), src
        except Exception as e:  # noqa: BLE001 — scope refusal is expected for IAM on the user token
            last = e
            log.info("admin %s read as %s failed: %s", what, src, type(e).__name__)
    raise Problem(502, "ADMIN_READ_FAILED", f"{what} 읽기에 실패했습니다", f"{type(last).__name__}: {str(last)[:300]}")


# ═══════════════════════════════════════════════════════════════════════════════
# 사용자 · 그룹 — 작업 공간 SCIM (계정 그룹이 작업 공간에 보이는 모습)
# ═══════════════════════════════════════════════════════════════════════════════
def project_roles_of(groups: list[str]) -> list[dict]:
    """``agt-<과제>-<역할>`` group names → one row per project with the highest role (owner > builder > user)."""
    best: dict[str, str] = {}
    for g in groups:
        m = GROUP_RE.match(g or "")
        if not m:
            continue
        k, r = m["key"], m["role"]
        if k not in best or ROLE_ORDER.index(r) < ROLE_ORDER.index(best[k]):
            best[k] = r
    return [{"key": k, "role": r, "role_label": ROLE_LABEL[r]} for k, r in sorted(best.items())]


def scim_user_row(r: dict, admin_group: str) -> dict:
    emails = r.get("emails") or []
    email = next((e.get("value") for e in emails if e.get("primary")), None) or (emails[0].get("value") if emails else None)
    groups = sorted({g.get("display") for g in r.get("groups") or [] if g.get("display")})
    return {"id": str(r.get("id")), "name": r.get("displayName") or r.get("userName"), "email": email or r.get("userName"),
            "user_name": r.get("userName"), "active": bool(r.get("active", True)), "is_admin": admin_group in groups,
            "groups": groups, "projects": project_roles_of(groups)}


def user_filter(q: str, status: str) -> str | None:
    parts = []
    v = (q or "").replace('"', "").strip()
    if v:
        parts.append(f'(userName co "{v}" or displayName co "{v}")')
    if status in ("active", "inactive"):
        parts.append(f"active eq {'true' if status == 'active' else 'false'}")
    return " and ".join(parts) or None


def is_idle(last, days: int, now: datetime | None = None) -> bool:
    """미접속 표시 (사용자 규칙 idle_days) — 앱 감사 마지막 기록 기준, 기록이 없으면 미접속."""
    if last is None:
        return True
    t = last if isinstance(last, datetime) else datetime.fromisoformat(str(last).replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) - t > timedelta(days=days)


def _list_users(w, flt: str | None, start: int, count: int) -> dict:
    q = {"startIndex": start, "count": count, "attributes": "id,userName,displayName,emails,active,groups"}
    if flt:
        q["filter"] = flt
    return w.api_client.do("GET", "/api/2.0/preview/scim/v2/Users", query=q) or {}


async def _last_seen(emails: list[str]) -> dict[str, Any]:
    from platform_core.schema import audit_events

    if not emails:
        return {}
    low = [e.lower() for e in emails if e]
    async with get_state().engine.connect() as conn:
        rs = (await conn.execute(select(func.lower(audit_events.c.actor), func.max(audit_events.c.at))
                                 .where(func.lower(audit_events.c.actor).in_(low))
                                 .group_by(func.lower(audit_events.c.actor)))).all()
    return {a: t for a, t in rs}


@router.get("/users", operation_id="admin_users")
async def users(q: str = "", status: str = "all", page: int = 1, size: int = 20, x: Ctx = Depends(require_admin)):
    st = get_state()
    page, size = max(1, page), max(1, min(size, 100))
    flt = user_filter(q, status)
    r, src = await _read(x, lambda w: _list_users(w, flt, (page - 1) * size + 1, size), "사용자 목록")
    items = [scim_user_row(u, st.settings.admin_group) for u in r.get("Resources") or []]
    seen = await _last_seen([i["email"] for i in items])
    async with st.engine.connect() as conn:
        owned = {}
        for p in await repo.list_projects(conn):
            owned.setdefault(p["owner_email"].lower(), []).append(p["key"])
    idle_days = int((await current_user_rules()).get("idle_days") or 30)
    for i in items:
        i["last_app_activity"] = seen.get((i["email"] or "").lower())
        i["owns_projects"] = owned.get((i["email"] or "").lower(), [])
        i["idle"] = is_idle(i["last_app_activity"], idle_days) if i["active"] else False
    return {"items": items, "idle_days": idle_days, "total": int(r.get("totalResults") or len(items)), "page": page, "size": size,
            "source": "작업 공간 SCIM" + (" (셸 서비스 주체가 읽음)" if src == "app" else ""), "read_as": src,
            "links": {"account_users": "https://accounts.cloud.databricks.com/user-management/users",
                      "workspace_users": f"{_host()}/settings/workspace/identity-and-access/users"}}


@router.get("/users/{uid}", operation_id="admin_user")
async def user(uid: str, x: Ctx = Depends(require_admin)):
    from platform_core.schema import agents, audit_events, projects

    st = get_state()
    if not re.fullmatch(r"[0-9]{1,30}", uid):
        raise not_found("사용자")
    r, src = await _read(x, lambda w: w.api_client.do("GET", f"/api/2.0/preview/scim/v2/Users/{uid}") or {}, "사용자")
    row = scim_user_row(r, st.settings.admin_group)
    email = (row["email"] or "").lower()
    async with st.engine.connect() as conn:
        prj = [p for p in await repo.list_projects(conn) if p["owner_email"].lower() == email]
        ags = repo.rows((await conn.execute(
            select(agents.c.id, agents.c.display_name, agents.c.hub_status, projects.c.key.label("project_key"))
            .join(projects, projects.c.id == agents.c.project_id).where(func.lower(agents.c.created_by) == email))).all())
        ev = repo.rows((await conn.execute(select(audit_events).where(func.lower(audit_events.c.actor) == email)
                                           .order_by(desc(audit_events.c.at)).limit(20))).all())
    row["owns"] = {"projects": [{"key": p["key"], "name": p["name"], "status": p["status"]} for p in prj],
                   "agents": [{"id": str(a["id"]), "name": a["display_name"], "project_key": a["project_key"],
                               "hub_status": a["hub_status"]} for a in ags]}
    row["recent"] = [{"at": e["at"], "action": e["action"], "kind": audit_kind(e["action"]), "target": e["target_id"]}
                     for e in ev]
    row["entitlements"] = [e.get("value") for e in r.get("entitlements") or []]
    row["read_as"] = src
    return row


def group_row(r: dict, admin_group: str) -> dict:
    name = r.get("displayName") or ""
    m = GROUP_RE.match(name)
    kind = "project" if m else "platform" if name == admin_group else "other"
    mem = r.get("members") or []
    rtype = ((r.get("meta") or {}).get("resourceType") or "")
    return {"id": str(r.get("id")), "name": name, "kind": kind, "project_key": m["key"] if m else None,
            "role": m["role"] if m else ("admin" if kind == "platform" else None),
            "role_label": ROLE_LABEL.get(m["role"]) if m else ("관리자" if kind == "platform" else None),
            "members_n": len(mem), "source": "workspace" if rtype == "WorkspaceGroup" else "account"}


def _list_groups(w, flt: str, count: int = 200) -> list[dict]:
    out, start = [], 1
    while True:
        r = w.api_client.do("GET", "/api/2.0/preview/scim/v2/Groups",
                            query={"filter": flt, "startIndex": start, "count": count,
                                   "attributes": "id,displayName,members,meta"}) or {}
        res = r.get("Resources") or []
        out += res
        start += len(res)
        if not res or start > int(r.get("totalResults") or 0) or len(out) >= 2000:
            return out


@router.get("/groups", operation_id="admin_groups")
async def groups(q: str = "", kind: str = "agent", x: Ctx = Depends(require_admin)):
    """kind=agent → 과제 그룹(agt-*) + 플랫폼 관리자 그룹, kind=all → 이름으로 찾은 모든 그룹."""
    st = get_state()
    v = (q or "").replace('"', "").strip()
    flt = (f'displayName co "{v}"' if v else 'displayName sw "agt-"') if kind == "all" or v else 'displayName sw "agt-"'

    def go(w):
        rows = _list_groups(w, flt)
        if not v and kind != "all":
            rows += _list_groups(w, f'displayName eq "{st.settings.admin_group}"')
        return rows
    rows, src = await _read(x, go, "그룹 목록")
    items = [group_row(g, st.settings.admin_group) for g in rows]
    async with st.engine.connect() as conn:
        names = {p["key"]: p for p in await repo.list_projects(conn)}
    for i in items:
        p = names.get(i["project_key"] or "")
        i["project_name"] = p["name"] if p else None
        i["project_status"] = p["status"] if p else None
    order = {"platform": 0, "project": 1, "other": 2}
    items.sort(key=lambda i: (order[i["kind"]], i["project_key"] or "", ROLE_ORDER.index(i["role"]) if i["role"] in ROLE_ORDER else 9, i["name"]))
    return {"items": items, "total": len(items), "read_as": src,
            "source": "계정 그룹 (작업 공간 SCIM)" + (" — 셸 서비스 주체가 읽음" if src == "app" else ""),
            "role_map": {"owners": "agt-<과제>-owners", "developers": "agt-<과제>-developers", "users": "agt-<과제>-users",
                         "admin": st.settings.admin_group},
            "links": {"groups": f"{_host()}/settings/workspace/identity-and-access/groups",
                      "account_groups": "https://accounts.cloud.databricks.com/user-management/groups"}}


def member_rows(r: dict) -> list[dict]:
    out = []
    for m in r.get("members") or []:
        ref = m.get("$ref") or ""
        kind = "group" if "Groups/" in ref else "sp" if "ServicePrincipals/" in ref else "user"
        out.append({"id": str(m.get("value")), "name": m.get("display") or str(m.get("value")), "kind": kind})
    return sorted(out, key=lambda r: (r["kind"] != "user", r["name"].lower()))


@router.get("/groups/{gid}", operation_id="admin_group")
async def group(gid: str, x: Ctx = Depends(require_admin)):
    st = get_state()
    if not re.fullmatch(r"[0-9]{1,30}", gid):
        raise not_found("그룹")
    r, src = await _read(x, lambda w: w.api_client.do("GET", f"/api/2.0/preview/scim/v2/Groups/{gid}",
                                                      query={"attributes": "id,displayName,members,meta"}) or {}, "그룹")
    row = group_row(r, st.settings.admin_group)
    row["members"] = member_rows(r)
    row["read_as"] = src
    row["change_where"] = ("과제 › 구성원" if row["kind"] == "project" else "계정 콘솔 · 작업 공간 설정")
    return row


# ═══════════════════════════════════════════════════════════════════════════════
# 모델 서비스 — 과제 × 모델 (agt_<과제>.<키>) · 한도 · 대체 · 가드레일 상속
# ═══════════════════════════════════════════════════════════════════════════════
LIMIT_KEY = {"RATE_LIMIT_KEY_USER_DEFAULT": "user", "RATE_LIMIT_KEY_SERVICE": "service", "RATE_LIMIT_KEY_USER": "person",
             "RATE_LIMIT_KEY_USER_GROUP": "group", "RATE_LIMIT_KEY_SERVICE_PRINCIPAL": "sp"}
PERIOD = {"RATE_LIMIT_RENEWAL_PERIOD_MINUTE": "minute", "RATE_LIMIT_RENEWAL_PERIOD_HOUR": "hour",
          "RATE_LIMIT_RENEWAL_PERIOD_DAY": "day"}


def limit_rows(raw: list[dict] | None) -> list[dict]:
    out = []
    for r in raw or []:
        out.append({"scope": LIMIT_KEY.get(r.get("key"), r.get("key")), "principal": r.get("principal"),
                    "period": PERIOD.get(r.get("renewal_period"), r.get("renewal_period")),
                    "requests": int(r["requests"]) if r.get("requests") is not None else None,
                    "tokens": int(r["tokens"]) if r.get("tokens") is not None else None})
    return out


def svc_view(raw: dict, project_key: str | None) -> dict:
    name = (raw.get("name") or "").removeprefix("model-services/")
    cfg = raw.get("config") or {}
    dests = [d for d in (cfg.get("routing") or {}).get("destinations") or [] if not d.get("is_deleted")]

    def model_of(d):
        m = ((d.get("pay_per_token_config") or {}).get("model") or d.get("name") or "")
        return m.removeprefix("models/").replace("system.ai.databricks-", "system.ai.")
    fb = cfg.get("fallback_config") or (cfg.get("routing") or {}).get("fallback_config") or {}
    return {"name": name, "key": name.rsplit(".", 1)[-1], "project_key": project_key, "id": raw.get("id"),
            "model": model_of(dests[0]) if dests else None,
            "destinations": [{"model": model_of(d), "traffic_pct": d.get("traffic_percentage")} for d in dests],
            "traffic_split": len(dests) > 1, "fallback": fb or None,
            "limits": limit_rows(cfg.get("rate_limits")), "owner": raw.get("effective_owner"),
            "created_at": raw.get("create_time"), "updated_at": raw.get("update_time"),
            "made_by": "project" if name.endswith(".llm") else "auto", "comment": raw.get("comment")}


def _policies(w, securable: str, full: str) -> list[dict]:
    from databricks.sdk.errors import NotFound, PermissionDenied, ResourceDoesNotExist

    try:
        r = w.api_client.do("GET", f"/api/2.1/unity-catalog/policies/{securable}/{full}") or {}
    except (NotFound, ResourceDoesNotExist):
        return []
    except PermissionDenied:
        return [{"name": "?", "error": "권한 없음"}]
    return [{"name": p.get("name"), "on": securable, "comment": p.get("comment")} for p in r.get("policies") or []]


def guard_state(catalog_pol: list[dict], schema_pol: list[dict], svc_pol: list[dict], beta_on: bool) -> dict:
    """가드레일 = 상속 기본(카탈로그 · 과제 스키마) + 서비스별 추가 (설계 결정 '가드레일 범위')."""
    inherited = [{**p, "from": "카탈로그" if p["on"] == "CATALOG" else "과제 스키마"} for p in catalog_pol + schema_pol]
    if not beta_on:
        state = "off"
    elif inherited and svc_pol:
        state = "inherited_plus"
    elif inherited:
        state = "inherited"
    elif svc_pol:
        state = "own"
    else:
        state = "none"
    label = {"off": "꺼짐 — 카탈로그 · 스키마 단위 가드레일(미리 보기)이 아직 켜지지 않았습니다",
             "inherited": "상속됨", "inherited_plus": "상속됨 + 이 서비스 추가", "own": "이 서비스에만",
             "none": "걸린 세트 없음"}[state]
    return {"state": state, "label": label, "inherited": inherited, "own": svc_pol}


def _project_services(w, catalog: str, schema: str, key: str) -> dict:
    r = w.api_client.do("GET", "/api/2.1/unity-catalog/model-services",
                        query={"parent": f"schemas/{catalog}.{schema}", "page_size": 100}) or {}
    # 목록은 설정 요약만 줌(routing 빈 값) → 서비스마다 GET 으로 경로 · 한도를 읽음
    full = [w.api_client.do("GET", f"/api/2.1/unity-catalog/{s['name']}") or s for s in r.get("model_services") or []]
    svcs = [svc_view(s, key) for s in full]
    sch = _policies(w, "SCHEMA", f"{catalog}.{schema}")
    for s in svcs:
        s["policies"] = _policies(w, "MODEL_SERVICE", s["name"])
    return {"services": svcs, "schema_policies": sch}


@router.get("/model-services", operation_id="admin_model_services")
async def model_services(x: Ctx = Depends(require_admin)):
    from backend.modules.policy import beta_flags

    st = get_state()
    cat = st.settings.catalog
    async with st.engine.connect() as conn:
        prj = [p for p in await repo.list_projects(conn) if p["status"] == "active"]
    beta = await beta_flags()
    beta_on = bool(beta.get("service_policies"))

    def go(w):
        from concurrent.futures import ThreadPoolExecutor

        from databricks.sdk.errors import NotFound, ResourceDoesNotExist

        cat_pol = _policies(w, "CATALOG", cat)

        def one(p):
            try:
                d = _project_services(w, cat, st.settings.project_schema(p["key"]), p["key"])
            except (NotFound, ResourceDoesNotExist):
                return {"project": p, "services": [], "error": "과제 스키마가 없습니다 — 과제 준비를 다시 돌리세요"}
            except Exception as e:  # noqa: BLE001 — one project failing must not hide the others
                return {"project": p, "services": [], "error": f"{type(e).__name__}: {str(e)[:160]}"}
            for s in d["services"]:
                s["guardrails"] = guard_state(cat_pol, d["schema_policies"], s.pop("policies"), beta_on)
            return {"project": p, **d}
        with ThreadPoolExecutor(max_workers=8) as ex:
            out = list(ex.map(one, prj))
        sysai = w.api_client.do("GET", "/api/2.1/unity-catalog/model-services",
                                query={"parent": "schemas/system.ai", "page_size": 200}) or {}
        return out, cat_pol, len(sysai.get("model_services") or [])
    (rows, cat_pol, n_sys), src = await _read(x, go, "모델 서비스")
    items = []
    for r in rows:
        p = r["project"]
        svcs = r["services"]
        base = next((s for s in svcs if s["key"] == "llm"), svcs[0] if svcs else None)
        items.append({"project_key": p["key"], "project_name": p["name"], "services": svcs, "error": r.get("error"),
                      "base_model": base and base["model"], "count": len(svcs),
                      "auto_count": sum(1 for s in svcs if s["made_by"] == "auto"),
                      "fallback_count": sum(1 for s in svcs if s["fallback"])})
    return {"items": items, "system_ai_models": n_sys, "catalog_policies": cat_pol,
            "guardrail_beta": {"feature": "service_policies", "on": beta_on,
                               "how": "관리 › 미리 보기 기능에서 켜기(리드 승인 필요)"},
            "read_as": src, "source": "Unity AI Gateway 모델 서비스 · UC 정책",
            "links": {"gateway": f"{_host()}/ml/ai-gateway", "catalog": f"{_host()}/explore/data/{cat}"}}


# ═══════════════════════════════════════════════════════════════════════════════
# 에이전트 앱 — Databricks Apps (agent-bricks-*) + 게시 기록
# ═══════════════════════════════════════════════════════════════════════════════
APP_PREFIX = "agent-bricks-"
TEST_APP_RE = re.compile(r"^agent-bricks-(as-sample-|poc-|zz-)")


def _enum(v):
    return getattr(v, "value", v)


def app_status(app_state: str | None, compute_state: str | None) -> str:
    """Apps API states → 화면 상태 하나: running · stopped · starting · deploying · error."""
    c, a = (compute_state or "").upper(), (app_state or "").upper()
    if c in ("ERROR",) or a in ("CRASHED", "UNAVAILABLE"):
        return "error"
    if c in ("STARTING", "UPDATING") or a == "DEPLOYING":
        return "starting" if c == "STARTING" else "deploying"
    if c in ("STOPPED", "STOPPING", "DELETING"):
        return "stopped"
    if c == "ACTIVE" and a in ("RUNNING", ""):
        return "running"
    return "running" if c == "ACTIVE" else "stopped"


def app_kind(name: str, runtime_app: str) -> str:
    if name == runtime_app:
        return "shared_runtime"
    if TEST_APP_RE.match(name):
        return "test"
    return "agent"


def toggle_block(name: str, runtime_app: str) -> str | None:
    if not name.startswith(APP_PREFIX):
        return "에이전트 앱만 여기서 시작 · 중지합니다"
    if name == runtime_app:
        return "공용 실행 서버는 초안 미리보기 · 플레이그라운드가 씁니다 — 실행 서버 화면에서 다시 불러오기만 합니다"
    return None


def app_row(a, runtime_app: str, known: dict[str, dict]) -> dict:
    name = a.name
    cs, ast = _enum(getattr(a.compute_status, "state", None)), _enum(getattr(a.app_status, "state", None))
    dep = a.active_deployment
    k = known.get(name) or {}
    return {"name": name, "url": a.url, "description": a.description or "", "status": app_status(ast, cs),
            "compute_state": cs, "app_state": ast, "message": getattr(a.app_status, "message", None),
            "compute_size": _enum(getattr(a, "compute_size", None)), "kind": app_kind(name, runtime_app),
            "agent": ({"id": str(k["agent_id"]), "name": k["display_name"], "project_key": k["project_key"],
                       "semver": k.get("semver")} if k else None),
            "deployment": None if dep is None else {"state": _enum(getattr(dep.status, "state", None)),
                                                     "at": dep.create_time, "by": getattr(dep, "creator", None)},
            "updated_at": a.update_time, "updated_by": a.updater, "creator": a.creator,
            "toggle_block": toggle_block(name, runtime_app),
            "links": {"app": f"{_host()}/apps/{name}", "logs": f"{_host()}/apps/{name}/logs"}}


async def _known_apps() -> dict[str, dict]:
    try:
        from backend.modules.release import agent_app_rows
    except Exception:  # noqa: BLE001 — release module (track D) missing → names only
        return {}
    async with get_state().engine.connect() as conn:
        rows = await agent_app_rows(conn)
    return {(r.get("compiled") or {}).get("app_name"): r for r in rows if (r.get("compiled") or {}).get("app_name")}


@router.get("/apps", operation_id="admin_apps")
async def apps(x: Ctx = Depends(require_admin)):
    st = get_state()
    known = await _known_apps()

    def go(w):
        return [a for a in w.apps.list() if (a.name or "").startswith(APP_PREFIX)]
    lst, src = await _read(x, go, "에이전트 앱 목록")
    items = sorted((app_row(a, st.settings.runtime_app, known) for a in lst),
                   key=lambda r: ({"shared_runtime": 0, "agent": 1, "test": 2}[r["kind"]], r["name"]))
    counts = {s: sum(1 for i in items if i["status"] == s) for s in ("running", "stopped", "starting", "deploying", "error")}
    return {"items": items, "counts": counts | {"all": len(items)}, "read_as": src,
            "source": "Databricks Apps (agent-bricks-*)", "links": {"apps": f"{_host()}/compute/apps"}}


@router.post("/apps/{name}/{action}", operation_id="admin_app_action")
async def app_action(name: str, action: str, x: Ctx = Depends(require_admin)):
    st = get_state()
    if action not in ("start", "stop"):
        raise not_found("동작")
    why = toggle_block(name, st.settings.runtime_app)
    if why:
        raise Problem(409, "APP_TOGGLE_BLOCKED", "이 앱은 여기서 시작 · 중지하지 않습니다", why)

    def go(w):
        (w.apps.start if action == "start" else w.apps.stop)(name)  # returns a waiter — do not block on it
        return True
    _, src = await _read(x, go, f"앱 {'시작' if action == 'start' else '중지'}")
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action=f"admin.app.{action}", target_type="app", target_id=name,
                           detail={"as": src})
    return {"ok": True, "name": name, "action": action, "as": src}


# ═══════════════════════════════════════════════════════════════════════════════
# 감사 — 앱 이벤트(core.audit_events) · 워크스페이스 감사(system.access.audit)
# ═══════════════════════════════════════════════════════════════════════════════
AUDIT_KINDS = [  # (action prefix, 화면 종류) — 앞에서부터 처음 맞는 것
    ("project.register", "과제 등록"), ("approval.", "승인"), ("project.member", "구성원"), ("project.policy", "정책 변경"),
    ("project.api_key", "API 키"), ("project.", "과제"), ("agent.publish", "게시"), ("release.", "게시"),
    ("hub.access", "접근 요청"), ("hub.chat", "대화"), ("agent.preview", "미리보기"), ("playground", "미리보기"),
    ("agent.workflow", "에이전트 구성"), ("agent.members", "에이전트 구성"), ("agent.", "에이전트 구성"),
    ("coding.", "코드"), ("knowledge.", "데이터"), ("skill", "스킬"), ("connector", "커넥터"), ("policy.", "정책 변경"),
    ("admin.notice", "공지"), ("admin.approval_rule", "승인 규칙"), ("admin.defaults", "기본값"), ("admin.app", "앱 시작 · 중지"),
    ("admin.", "관리 설정"), ("tool", "도구 실행 확인"), ("menu", "메뉴"), ("data", "데이터"), ("memory", "기억"),
    ("quality", "품질"), ("runtime", "실행 서버"),
]


def audit_kind(action: str) -> str:
    a = action or ""
    return next((label for pre, label in AUDIT_KINDS if a.startswith(pre)), "설정")


@router.get("/audit", operation_id="admin_audit")
async def audit_events_list(days: int = 7, actor: str = "", kind: str = "", project: str = "", q: str = "",
                            page: int = 1, size: int = 50, x: Ctx = Depends(require_admin)):
    from platform_core.schema import audit_events, projects

    st = get_state()
    days, page, size = max(1, min(days, 365)), max(1, page), max(1, min(size, 200))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    cond = [audit_events.c.at >= since]
    if actor:
        cond.append(func.lower(audit_events.c.actor) == actor.strip().lower())
    if project:
        cond.append(projects.c.key == project)
    if q:
        like = f"%{q.strip()}%"
        cond.append(audit_events.c.target_id.ilike(like) | audit_events.c.action.ilike(like))
    if kind:
        pres = [pre for pre, label in AUDIT_KINDS if label == kind]
        if not pres:
            return {"items": [], "total": 0, "page": page, "size": size, "kinds": sorted({k for _, k in AUDIT_KINDS})}
        from sqlalchemy import or_

        cond.append(or_(*[audit_events.c.action.like(f"{p}%") for p in pres]))
    base = (select(audit_events, projects.c.key.label("project_key"), projects.c.name.label("project_name"))
            .outerjoin(projects, projects.c.id == audit_events.c.project_id).where(and_(*cond)))
    async with st.engine.connect() as conn:
        total = (await conn.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0
        rows = repo.rows((await conn.execute(base.order_by(desc(audit_events.c.at)).offset((page - 1) * size).limit(size))).all())
        actors = [a for (a,) in (await conn.execute(select(audit_events.c.actor).where(audit_events.c.at >= since)
                                                    .group_by(audit_events.c.actor).order_by(audit_events.c.actor).limit(200))).all()]
    items = [{"id": str(r["id"]), "at": r["at"], "actor": r["actor"], "action": r["action"], "kind": audit_kind(r["action"]),
              "target_type": r["target_type"], "target": r["target_id"], "project_key": r.get("project_key"),
              "project_name": r.get("project_name"), "detail": r.get("detail") or {}, "source": "app"} for r in rows]
    return {"items": items, "total": total, "page": page, "size": size, "days": days, "actors": actors,
            "kinds": sorted({k for _, k in AUDIT_KINDS}), "source": "앱 감사 표 (Lakebase core.audit_events)"}


WS_AUDIT_SQL = """
  SELECT event_time, user_identity.email AS actor, service_name, action_name,
         response.status_code AS status_code, to_json(request_params) AS params
    FROM system.access.audit
   WHERE event_date >= current_date() - CAST(:days AS INT)
     AND action_name NOT RLIKE '^(get|list|authz|operationAuthz|metadata|generateTemporary|check|tokenLogin|search|read)'
     AND ((service_name = 'apps' AND coalesce(request_params['name'], request_params['app_name']) LIKE 'agent-%')
          OR (service_name = 'apps' AND coalesce(request_params['name'], request_params['app_name']) = :shell)
          OR (service_name = 'unityCatalog' AND to_json(request_params) LIKE :schema_like)
          OR (service_name = 'accounts' AND to_json(request_params) LIKE '%agt-%'))
   ORDER BY event_time DESC LIMIT 300"""


@router.get("/audit/workspace", operation_id="admin_audit_workspace")
async def audit_workspace(days: int = 1, x: Ctx = Depends(require_admin)):
    """system.access.audit — platform resources only. Requester SQL first; without SELECT the shell SP reads the
    same filtered rows (사용자 결정 2026-12-14: 사용자 SELECT 없이 앱이 걸러 보여 줌)."""
    import os

    from backend.modules.ops import _run_sql

    st = get_state()
    params = [{"name": "days", "value": str(max(1, min(days, 7)))},
              {"name": "schema_like", "value": f"%{st.settings.catalog}.agt_%"},
              {"name": "shell", "value": os.environ.get("DATABRICKS_APP_NAME", "agent-studio-shell")}]
    rows, src = await _read(x, lambda w: _run_sql(w, st.settings.warehouse_id, WS_AUDIT_SQL, params), "워크스페이스 감사")
    return {"items": rows, "days": days, "read_as": src,
            "source": "system.access.audit" + (" — 셸 서비스 주체가 플랫폼 자원만 걸러 읽음" if src == "app" else ""),
            "note": "1일 조회 약 20초 · 최대 7일"}


# ═══════════════════════════════════════════════════════════════════════════════
# 설정 항목 — 공지 · 승인 규칙 · 기본값 (Lakebase core.admin_items, 초안 → 게시 → 버전)
# ═══════════════════════════════════════════════════════════════════════════════
_md = MetaData()
T_ITEMS = Table("admin_items", _md, Column("kind", Text, primary_key=True), Column("id", Text, primary_key=True),
                Column("name", Text), Column("status", Text), Column("draft", JSONB), Column("published", JSONB),
                Column("version", Integer), Column("created_by", Text), Column("updated_by", Text),
                Column("created_at", DateTime(timezone=True)), Column("updated_at", DateTime(timezone=True)), schema="core")
T_VERS = Table("admin_item_versions", _md, Column("kind", Text, primary_key=True), Column("id", Text, primary_key=True),
               Column("version", Integer, primary_key=True), Column("body", JSONB), Column("memo", Text),
               Column("published_by", Text), Column("published_at", DateTime(timezone=True)), schema="core")

KINDS = ("notice", "approval_rule", "defaults", "guard_set", "user_rules")
KIND_LABEL = {"notice": "공지", "approval_rule": "승인 규칙", "defaults": "기본값", "guard_set": "가드레일 세트",
              "user_rules": "사용자 규칙"}
SINGLE = {"defaults": "기본값", "user_rules": "사용자 규칙"}  # 하나뿐인 설정 (id = kind) — 새로 만들기 · 보관 · 삭제 없음
NOTICE_KINDS = {"info": "안내", "maintenance": "점검", "urgent": "긴급"}
NOTICE_ROLES = {"user": "사용자", "owner": "과제 오너", "admin": "관리자"}
NOTICE_WHERE = {"band": "위 띠 + 공지 목록", "list": "공지 목록만", "popup": "처음 화면 창"}
APR_TARGETS = {
    "tool_write": "도구 실행 · 쓰기", "tool_external": "도구 실행 · 외부 전송", "tool_code": "도구 실행 · 코드 실행",
    "amount": "결재 · 발주 금액", "agent_publish": "에이전트 게시", "std_skill_cert": "표준 스킬 인증",
    "template_public": "전사 템플릿 공개", "connector": "커넥터 연결", "project_register": "과제 등록",
    "tool_public": "도구 · MCP 전사 공개", "budget_raise": "과제 예산 늘리기", "expected_review": "평가 정답 달기",
    "access": "에이전트 · 표 · 연결 접근", "hub_official": "허브 공식 게시", "scope_widen": "공개 범위 나만 → 과제 · 팀"}
APR_COND = {"always": "항상", "amount": "금액이 기준을 넘을 때", "pii_project": "개인정보 등급 과제일 때", "first_time": "처음 한 번만"}
APR_WHO = {"asker": "질문한 사람", "project_owner": "과제 오너", "admin": "관리자", "group": "지정 그룹"}
APR_EXPIRE = {"reject": "자동 반려", "next": "다음 승인자에게", "notify": "요청자에게 알림"}
CHANNELS = {"inbox": "작업함", "teams": "Teams", "slack": "Slack", "mail": "메일"}
LANGS = {"browser": "브라우저 언어 따름", "ko": "한국어", "en": "English"}
PROFILES = {"lookup": "조회형", "act": "실행형 (확인 받고 실행)", "external": "대외 서비스형", "longrun": "장시간 작업형"}
DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
# 인증 없는 HTTP 연결 허용 도메인 (리드 결정 2026-12-16 — 트랙 E 가 /api/policy/defaults 로 읽음): 'api.x.com' · '*.x.com'
DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
ACCESS = {"all": "모든 직원", "groups": "고른 그룹만"}

# ── 가드레일 세트 (관리 › 정책 › 가드레일 세트) — 과제 스키마에 한 번 거는 Unity Gateway 서비스 정책 묶음 ──────────
# 원본 = core.admin_items(kind guard_set) 게시본. 비어 있으면 아래 기본 세트 3개(트랙 B 의 옛 GUARD_SETS 와 같은 값).
# 읽는 쪽 계약: guard_sets() → [{id, label, desc, pii, guard}] (B 승인 창 · 프로비저너 policy_json 이 같은 모양을 씀).
GS_PII = ["email_address", "phone_number", "credit_card", "ip_address", "iban_code", "mac_address", "vin"]
GS_KR = ["rrn", "frn", "mobile", "account", "passport"]
GS_MODES = {"ENFORCE": "막기", "LOG": "기록만"}
GS_PII_ACTIONS = {"": "쓰지 않음", "MASK": "가리고 계속", "BLOCK": "요청 막기"}
BUILTIN_GSETS = [  # (id, 이름, 설명, 개인정보 동작, 개인정보 종류, 한국 개인정보, 프롬프트 공격)
    ("base", "기본", "프롬프트 공격 막기 · 주민 · 외국인 등록번호가 있으면 막기", "", [], ["rrn", "frn"], True),
    ("pii", "개인정보 강화", "메일 · 전화번호 · 카드 번호 가리기 + 한국 개인정보 5종 막기 + 프롬프트 공격 막기",
     "MASK", ["credit_card", "email_address", "phone_number"], GS_KR, True),
    ("public", "대외 공개용", "개인정보 7종이 보이면 요청 막기 + 한국 개인정보 5종 막기 + 프롬프트 공격 막기",
     "BLOCK", GS_PII, GS_KR, True),
]
GS_MSG = "회사 정책으로 답할 수 없는 요청입니다. 담당 부서에 문의하세요."


def gset_values(desc: str, pii_action: str, pii: list[str], kr: list[str], attack: bool) -> dict:
    return {"desc": desc, "pii_action": pii_action, "pii_classifiers": list(pii), "kr_pii": list(kr),
            "prompt_attack": attack, "mode": "ENFORCE", "msg": GS_MSG}


def gset_contract(gid: str, name: str, v: dict) -> dict:
    """게시 값 → 읽는 쪽 모양 (옛 projects.GUARD_SETS 행과 같음): pii = {action, classifiers} | None, guard = {kr_pii, prompt_attack, mode}."""
    pa = v.get("pii_action") or ""
    return {"id": gid, "label": name, "desc": v.get("desc") or "",
            "pii": {"action": pa, "classifiers": sorted(v.get("pii_classifiers") or [])} if pa else None,
            "guard": {"kr_pii": list(v.get("kr_pii") or []), "prompt_attack": bool(v.get("prompt_attack")),
                      "mode": v.get("mode") or "ENFORCE"},
            "msg": v.get("msg") or GS_MSG}


def builtin_gsets() -> list[dict]:
    return [gset_contract(i, n, gset_values(d, a, p, k, t)) for i, n, d, a, p, k, t in BUILTIN_GSETS]


def today_kst() -> date:
    return (datetime.now(timezone.utc) + timedelta(hours=9)).date()


def blank(kind: str, name: str, *, default_model: str = "") -> dict:
    """새로 만들기 = 종류별 기본값(다른 항목 복제 아님 — 목업 aeBlank): 항목마다 다른 값은 비우고 공통 값만."""
    t = today_kst()
    if kind == "notice":
        return {"title": name, "body": "", "kind": "info", "roles": [], "groups": [], "where": "band", "dismiss": True,
                "when": "now", "starts": f"{t.isoformat()} 09:00", "ends": f"{(t + timedelta(days=7)).isoformat()} 18:00",
                "link": ""}
    if kind == "approval_rule":
        return {"target": "", "scope": ["*"], "cond": "always", "amount": 0, "approver": "project_owner",
                "approver_groups": [], "expire_hours": 24, "on_expire": "reject", "remind_pct": 50, "channels": ["inbox"]}
    if kind == "guard_set":
        return {"desc": "", "pii_action": "", "pii_classifiers": [], "kr_pii": [], "prompt_attack": False, "mode": "LOG",
                "msg": GS_MSG}
    if kind == "user_rules":
        return {"access": "all", "access_groups": [], "rate_qpm": 120, "idle_days": 30}
    return {"lang": "browser", "tz": "Asia/Seoul", "ai_on": True, "ai_model": default_model, "p_model": default_model,
            "p_profile": "lookup", "p_budget_usd": 700, "p_tier": "std", "p_gset": "base", "uc_name_tag": False,
            "krw_per_usd": None, "http_allowed_domains": [], "ai_genie_per_user_day": 50,
            "single_admin_self_approve": _env_on("AS_SINGLE_ADMIN_SELF_APPROVE_DEFAULT")}


def _env_on(name: str) -> bool:
    import os

    return os.environ.get(name, "") in ("1", "true", "on")


def validate(kind: str, v: dict) -> dict[str, str]:
    """필수 칸 · 형식 — {칸: 사람 말 오류}. 비어 있으면 게시 가능."""
    err: dict[str, str] = {}
    if kind == "notice":
        if not (v.get("title") or "").strip():
            err["title"] = "제목을 넣으세요"
        if not (v.get("body") or "").strip():
            err["body"] = "본문을 넣으세요"
        if v.get("kind") not in NOTICE_KINDS:
            err["kind"] = "종류를 고르세요"
        roles = v.get("roles") or []
        if not roles or any(r not in NOTICE_ROLES for r in roles):
            err["roles"] = "대상 역할을 하나 이상 고르세요"
        if v.get("where") not in NOTICE_WHERE:
            err["where"] = "보일 곳을 고르세요"
        for k in ("starts", "ends"):
            if not DT_RE.match(v.get(k) or ""):
                err[k] = "2026-12-20 02:00 형식으로 넣으세요"
        if "starts" not in err and "ends" not in err and v["ends"] <= v["starts"]:
            err["ends"] = "끝이 시작보다 늦어야 합니다"
        if v.get("link") and not re.match(r"^(https://|/)", v["link"]):
            err["link"] = "https 주소나 앱 안 경로(/…)만 넣으세요"
    elif kind == "approval_rule":
        if v.get("target") not in APR_TARGETS:
            err["target"] = "대상을 고르세요"
        sc = v.get("scope") or []
        if not sc:
            err["scope"] = "적용 범위를 하나 이상 고르세요"
        elif "*" in sc and len(sc) > 1:
            err["scope"] = '"모든 과제"와 개별 과제를 함께 고를 수 없습니다'
        if v.get("cond") not in APR_COND:
            err["cond"] = "조건을 고르세요"
        elif v["cond"] == "amount" and not (float(v.get("amount") or 0) > 0):
            err["amount"] = "금액 조건이면 기준 금액을 넣으세요"
        if v.get("approver") not in APR_WHO:
            err["approver"] = "승인자를 고르세요"
        elif v["approver"] == "group" and not v.get("approver_groups"):
            err["approver_groups"] = "승인할 그룹 · 사람을 하나 이상 고르세요"
        elif v.get("target") == "tool_external" and v["approver"] == "asker":
            err["approver"] = "외부 전송은 과제 오너 이상이 승인해야 합니다"
        h = v.get("expire_hours")
        if not isinstance(h, (int, float)) or not 1 <= h <= 336:
            err["expire_hours"] = "1~336 시간"
        if v.get("on_expire") not in APR_EXPIRE:
            err["on_expire"] = "만료 뒤 동작을 고르세요"
        rp = v.get("remind_pct")
        if not isinstance(rp, (int, float)) or not 10 <= rp <= 90:
            err["remind_pct"] = "10~90 %"
        ch = v.get("channels") or []
        if not ch or any(c not in CHANNELS for c in ch):
            err["channels"] = "승인 채널을 하나 이상 고르세요"
    elif kind == "guard_set":
        if not (v.get("desc") or "").strip():
            err["desc"] = "어떤 과제에 쓰는 세트인지 한 줄로 적으세요"
        pa = v.get("pii_action") or ""
        if pa not in GS_PII_ACTIONS:
            err["pii_action"] = "개인정보 처리를 고르세요"
        pc = v.get("pii_classifiers") or []
        if any(c not in GS_PII for c in pc):
            err["pii_classifiers"] = "지원하는 개인정보 종류만 고르세요"
        elif pa and not pc:
            err["pii_classifiers"] = "가리거나 막을 개인정보 종류를 하나 이상 고르세요"
        if any(c not in GS_KR for c in v.get("kr_pii") or []):
            err["kr_pii"] = "지원하는 한국 개인정보 종류만 고르세요"
        if v.get("mode") not in GS_MODES:
            err["mode"] = "걸리면 동작을 고르세요"
        if not (pa or v.get("kr_pii") or v.get("prompt_attack")):
            err["kr_pii"] = "가드레일을 하나 이상 켜세요 (개인정보 · 한국 개인정보 · 프롬프트 공격)"
        if not (v.get("msg") or "").strip():
            err["msg"] = "막을 때 보일 문장을 넣으세요"
    elif kind == "user_rules":
        if v.get("access") not in ACCESS:
            err["access"] = "접근 허용을 고르세요"
        elif v["access"] == "groups" and not v.get("access_groups"):
            err["access_groups"] = "허용할 그룹을 하나 이상 고르세요"
        q = v.get("rate_qpm")
        if not isinstance(q, (int, float)) or not 10 <= q <= 1000:
            err["rate_qpm"] = "10~1,000 회 / 분"
        d = v.get("idle_days")
        if not isinstance(d, (int, float)) or not 30 <= d <= 365:
            err["idle_days"] = "30~365 일"
    else:
        if v.get("lang") not in LANGS:
            err["lang"] = "언어를 고르세요"
        if v.get("tz") not in ("Asia/Seoul", "UTC"):
            err["tz"] = "시간대를 고르세요"
        for k in ("ai_model", "p_model"):
            if not re.match(r"^[a-z0-9_]+\.[a-z0-9_]+\.[A-Za-z0-9_.-]+$", v.get(k) or ""):
                err[k] = "모델을 고르세요"
        if v.get("p_profile") not in PROFILES:
            err["p_profile"] = "하네스 프로필을 고르세요"
        b = v.get("p_budget_usd")
        if not isinstance(b, (int, float)) or b < 1:
            err["p_budget_usd"] = "1 이상(USD)"
        if not (v.get("p_tier") or "").strip():
            err["p_tier"] = "정책 등급을 고르세요"
        fx = v.get("krw_per_usd")
        if fx not in (None, "") and (not isinstance(fx, (int, float)) or not 100 <= fx <= 5000):
            err["krw_per_usd"] = "1 USD 당 원화 100~5,000 (비우면 원화를 보이지 않음)"
        g = v.get("ai_genie_per_user_day")
        if not isinstance(g, (int, float)) or isinstance(g, bool) or not 1 <= g <= 1000:
            err["ai_genie_per_user_day"] = "1~1,000 회 / 하루"
        if not isinstance(v.get("single_admin_self_approve", False), bool):
            err["single_admin_self_approve"] = "켜기 · 끄기만 됩니다"
        gs = v.get("p_gset")
        if gs and not re.match(r"^[a-z0-9][a-z0-9-]{1,40}$", str(gs)):
            err["p_gset"] = "가드레일 세트를 고르세요"
        doms = v.get("http_allowed_domains")
        if doms is not None and not isinstance(doms, list):
            err["http_allowed_domains"] = "도메인 목록이어야 합니다"
        elif doms:
            bad = [d for d in doms if not isinstance(d, str) or not DOMAIN_RE.match(d.strip().lower())]
            if bad:
                err["http_allowed_domains"] = f"도메인 형식이 아닙니다 — {', '.join(map(str, bad[:3]))} (예: api.example.com · *.example.com)"
            elif len(doms) > 50:
                err["http_allowed_domains"] = "50개까지 넣을 수 있습니다"
    return err


def diff(a: dict | None, b: dict | None) -> list[dict]:
    a, b = a or {}, b or {}
    return [{"field": k, "from": a.get(k), "to": b.get(k)} for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]


def item_id(name: str, taken: set[str], kind: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:32].strip("-")
    base = base if len(base) >= 3 else f"{kind.replace('_', '-')}-{datetime.now(timezone.utc).strftime('%m%d%H%M')}"
    i, out = 2, base
    while out in taken:
        out, i = f"{base}-{i}", i + 1
    return out


def item_view(r: dict) -> dict:
    v = r.get("draft") if r.get("draft") is not None else r.get("published")
    return {"kind": r["kind"], "id": r["id"], "name": r["name"], "status": r["status"], "version": r["version"],
            "values": v, "published": r.get("published"), "has_draft": r.get("draft") is not None,
            "changes": diff(r.get("published"), r.get("draft")) if r.get("draft") is not None and r.get("published") else [],
            "errors": validate(r["kind"], v or {}), "updated_by": r["updated_by"], "updated_at": r["updated_at"],
            "created_by": r["created_by"], "created_at": r["created_at"]}


async def _audit(conn, x: Ctx, kind: str, verb: str, iid: str, detail: dict | None = None):
    await audit.record(conn, actor=x.email, action=f"admin.{kind}.{verb}", target_type=kind, target_id=iid,
                       detail=detail or {})


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise not_found("설정 종류")
    return kind


async def get_items(kind: str, *, published_only: bool = False) -> list[dict]:
    async with get_state().engine.connect() as conn:
        q = select(T_ITEMS).where(T_ITEMS.c.kind == kind).order_by(desc(T_ITEMS.c.updated_at))
        if published_only:
            q = q.where(T_ITEMS.c.status == "published")
        return repo.rows((await conn.execute(q)).all())


async def published_values(kind: str) -> list[dict]:
    """다른 모듈 · 트랙이 읽는 게시본 (공지 · 승인 규칙 · 기본값)."""
    return [{"id": r["id"], "name": r["name"], "version": r["version"], **(r["published"] or {})}
            for r in await get_items(kind, published_only=True) if r.get("published")]


def defaults_seed(kind: str = "defaults") -> dict:
    return blank(kind, SINGLE[kind], default_model=get_state().settings.default_model)


def fx_view(row: dict | None) -> dict:
    """원화 참고 환율 (사용자 결정 2026-12-15: 예산 = USD 기준 + 원화 참고). 값이 없으면 화면은 ₩ 을 숨김."""
    pub = (row or {}).get("published") or {}
    fx = pub.get("krw_per_usd")
    ok = isinstance(fx, (int, float)) and fx > 0
    return {"krw_per_usd": float(fx) if ok else None, "basis": "USD",
            "updated_by": (row or {}).get("updated_by") if ok else None,
            "updated_at": (row or {}).get("updated_at") if ok else None, "version": (row or {}).get("version") or 0}


async def current_fx() -> dict:
    rows = [r for r in await get_items("defaults") if r["id"] == "defaults"]
    return fx_view(rows[0] if rows else None)


async def current_single(kind: str) -> dict:
    rows = [r for r in await get_items(kind) if r["id"] == kind]
    if rows and rows[0].get("published"):
        return {**defaults_seed(kind), **rows[0]["published"], "version": rows[0]["version"], "source": "admin"}
    return {**defaults_seed(kind), "version": 0, "source": "seed"}


async def current_defaults() -> dict:
    return await current_single("defaults")


async def current_user_rules() -> dict:
    """사용자 규칙 게시본 — 접근 허용 · 사람 한 명당 기본 한도 · 미접속 표시 (GET /api/policy/user-rules)."""
    return await current_single("user_rules")


async def guard_sets() -> list[dict]:
    """게시된 가드레일 세트 (없으면 기본 3개). 계약: [{id, label, desc, pii, guard, msg}] — docs/impl-v3-h.md 9장."""
    rows = [r for r in await get_items("guard_set", published_only=True) if r.get("published")]
    if not rows:
        return builtin_gsets()
    return sorted((gset_contract(r["id"], r["name"], r["published"]) for r in rows),
                  key=lambda g: ([b[0] for b in BUILTIN_GSETS] + [g["id"]]).index(g["id"]))


@router.get("/items/{kind}", operation_id="admin_items")
async def list_items(kind: str, status: str = "", x: Ctx = Depends(require_admin)):
    _kind(kind)
    rows = await get_items(kind)
    if kind in SINGLE and not rows:
        seed = defaults_seed(kind)
        return {"items": [{"kind": kind, "id": kind, "name": SINGLE[kind], "status": "published", "version": 0,
                           "values": seed, "published": seed, "has_draft": False, "changes": [], "errors": {},
                           "seed": True, "updated_by": None, "updated_at": None, "created_by": None, "created_at": None}],
                "label": KIND_LABEL[kind]}
    items = [item_view(r) for r in rows if not status or r["status"] == status]
    return {"items": items, "label": KIND_LABEL[kind],
            "counts": {s: sum(1 for r in rows if r["status"] == s) for s in ("draft", "published", "archived")}}


class NewItem(BaseModel):
    name: str = Field(min_length=2, max_length=120)


@router.post("/items/{kind}", status_code=201, operation_id="admin_item_create")
async def create_item(kind: str, body: NewItem, x: Ctx = Depends(require_admin)):
    _kind(kind)
    if kind in SINGLE:
        raise Problem(409, "SINGLE_ITEM", f"{SINGLE[kind]}은 하나뿐입니다 — 고쳐서 게시하세요")
    st = get_state()
    async with st.engine.begin() as conn:
        taken = {i for (i,) in (await conn.execute(select(T_ITEMS.c.id).where(T_ITEMS.c.kind == kind))).all()}
        iid = item_id(body.name, taken, kind)
        vals = blank(kind, body.name.strip())
        now = repo.now()
        await conn.execute(T_ITEMS.insert().values(kind=kind, id=iid, name=body.name.strip(), status="draft", draft=vals,
                                                   published=None, version=0, created_by=x.email, updated_by=x.email,
                                                   created_at=now, updated_at=now))
        await _audit(conn, x, kind, "create", iid, {"name": body.name.strip(), "from": "blank"})
        r = repo.row((await conn.execute(select(T_ITEMS).where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid))).first())
    return item_view(r)


async def _get(conn, kind: str, iid: str, *, lock: bool = False) -> dict:
    q = select(T_ITEMS).where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid)
    r = repo.row((await conn.execute(q.with_for_update() if lock else q)).first())
    if r is None:
        if kind in SINGLE and iid == kind:
            seed = defaults_seed(kind)
            now = repo.now()
            await conn.execute(pg_insert(T_ITEMS).values(kind=kind, id=iid, name=SINGLE[kind], status="published", draft=None,
                                                         published=seed, version=0, created_by="seed", updated_by="seed",
                                                         created_at=now, updated_at=now).on_conflict_do_nothing())
            return repo.row((await conn.execute(q)).first())
        raise not_found(KIND_LABEL[kind])
    return r


# 기본 승인 규칙 (목업 APR_ITEMS · 설계 결정 '도구 붙이기 승인') — 비어 있을 때 관리자가 한 번에 불러옴
SEED_RULES = [  # (id, 이름, 대상, 승인자, 만료 시간, 만료 뒤)
    ("r-write", "쓰기 도구 실행 전 확인", "tool_write", "asker", 24, "reject"),
    ("r-ext", "외부 전송 도구 승인", "tool_external", "project_owner", 1, "reject"),
    ("r-code", "코드 실행 도구 승인", "tool_code", "project_owner", 24, "reject"),
    ("r-pub", "에이전트 게시", "agent_publish", "project_owner", 72, "notify"),
    ("r-skill", "표준 스킬 인증", "std_skill_cert", "admin", 120, "notify"),
    ("r-tpl", "전사 템플릿 공개", "template_public", "admin", 120, "notify"),
    ("r-conn", "커넥터 연결", "connector", "admin", 72, "notify"),
    ("r-pjreg", "과제 등록", "project_register", "admin", 72, "notify"),
    ("r-toolpub", "도구 · MCP 전사 공개", "tool_public", "admin", 120, "notify"),
    ("r-bud", "예산 변경", "budget_raise", "admin", 72, "notify"),
    ("r-exp", "정답 검토", "expected_review", "project_owner", 168, "notify"),
    ("r-acc", "접근 요청 (에이전트 · 표 · 연결)", "access", "project_owner", 72, "reject"),
    ("r-off", "허브 공식 게시", "hub_official", "admin", 120, "notify"),
    ("r-wide", "공개 범위 넓히기", "scope_widen", "project_owner", 72, "notify"),
]


@router.post("/items/approval_rule/seed", operation_id="admin_rules_seed")
async def seed_rules(x: Ctx = Depends(require_admin)):
    """빠진 기본 규칙만 게시본(v1)으로 넣음 — 이미 있는 id 는 건드리지 않음."""
    made = []
    async with get_state().engine.begin() as conn:
        have = {i for (i,) in (await conn.execute(select(T_ITEMS.c.id).where(T_ITEMS.c.kind == "approval_rule"))).all()}
        for rid, name, tgt, who, h, act in SEED_RULES:
            if rid in have:
                continue
            vals = {**blank("approval_rule", name), "target": tgt, "approver": who, "expire_hours": h, "on_expire": act}
            now = repo.now()
            await conn.execute(T_ITEMS.insert().values(kind="approval_rule", id=rid, name=name, status="published", draft=None,
                                                       published=vals, version=1, created_by=x.email, updated_by=x.email,
                                                       created_at=now, updated_at=now))
            await conn.execute(T_VERS.insert().values(kind="approval_rule", id=rid, version=1, body=vals, memo="기본 규칙",
                                                      published_by=x.email, published_at=now))
            made.append(rid)
        if made:
            await _audit(conn, x, "approval_rule", "seed", "*", {"ids": made})
    return {"created": made, "count": len(made)}


def gset_of_desired(d: dict | None) -> str | None:
    g = (d or {}).get("guard_set")
    if isinstance(g, dict):
        return g.get("id")
    return g if isinstance(g, str) and g else None


async def gset_uses() -> dict[str, list[dict]]:
    """세트 id → 그 세트를 고른 사용 중 과제 [{key, name}] (마지막 준비 요청 값 — 과제 스키마 태그와 같은 값)."""
    from platform_core.schema import provisioning_runs as T_PR

    out: dict[str, list[dict]] = {}
    async with get_state().engine.connect() as conn:
        act = [p for p in await repo.list_projects(conn) if p["status"] == "active"]
        prj = {str(p["id"]): p for p in act}
        if not prj:
            return out
        rs = (await conn.execute(select(T_PR.c.project_id, T_PR.c.desired_state).where(T_PR.c.project_id.in_([p["id"] for p in act]))
                                 .order_by(T_PR.c.project_id, desc(T_PR.c.started_at)))).all()
    seen: set = set()
    for pid, d in rs:
        pid = str(pid)
        if pid in seen or pid not in prj:
            continue
        gid = gset_of_desired(d)
        if gid:
            seen.add(pid)
            out.setdefault(gid, []).append({"key": prj[pid]["key"], "name": prj[pid]["name"]})
    return out


async def _gset_in_use(iid: str) -> None:
    uses = (await gset_uses()).get(iid) or []
    if (await current_defaults()).get("p_gset") == iid:
        raise Problem(409, "GSET_DEFAULT", "과제 기본 가드레일 세트입니다 — 관리 › 기본값에서 다른 세트로 바꾼 뒤 보관하세요")
    if uses:
        raise Problem(409, "GSET_IN_USE", f"과제 {len(uses)}개가 쓰는 세트입니다 — 그 과제의 세트를 먼저 바꾸세요",
                      " · ".join(u["key"] for u in uses[:10]))


@router.post("/items/guard_set/seed", operation_id="admin_gsets_seed")
async def seed_gsets(x: Ctx = Depends(require_admin)):
    """기본 세트 3개(base · pii · public) 중 빠진 것만 v1 게시 — 과제 승인 창 · 프로비저너가 쓰던 값 그대로."""
    made = []
    async with get_state().engine.begin() as conn:
        have = {i for (i,) in (await conn.execute(select(T_ITEMS.c.id).where(T_ITEMS.c.kind == "guard_set"))).all()}
        for gid, name, d, a, pii, kr, atk in BUILTIN_GSETS:
            if gid in have:
                continue
            vals = gset_values(d, a, pii, kr, atk)
            now = repo.now()
            await conn.execute(T_ITEMS.insert().values(kind="guard_set", id=gid, name=name, status="published", draft=None,
                                                       published=vals, version=1, created_by=x.email, updated_by=x.email,
                                                       created_at=now, updated_at=now))
            await conn.execute(T_VERS.insert().values(kind="guard_set", id=gid, version=1, body=vals, memo="기본 세트",
                                                      published_by=x.email, published_at=now))
            made.append(gid)
        if made:
            await _audit(conn, x, "guard_set", "seed", "*", {"ids": made})
    return {"created": made, "count": len(made)}


@router.get("/guard-sets/uses", operation_id="admin_gsets_uses")
async def gsets_uses(x: Ctx = Depends(require_admin)):
    return {"uses": await gset_uses(), "default": (await current_defaults()).get("p_gset")}


@router.get("/items/{kind}/{iid}", operation_id="admin_item")
async def get_item(kind: str, iid: str, x: Ctx = Depends(require_admin)):
    _kind(kind)
    async with get_state().engine.begin() as conn:
        r = await _get(conn, kind, iid)
        vers = repo.rows((await conn.execute(select(T_VERS).where(T_VERS.c.kind == kind, T_VERS.c.id == iid)
                                             .order_by(desc(T_VERS.c.version)))).all())
        from platform_core.schema import audit_events

        ev = repo.rows((await conn.execute(select(audit_events).where(audit_events.c.target_type == kind,
                                                                      audit_events.c.target_id == iid)
                                           .order_by(desc(audit_events.c.at)).limit(50))).all())
    return item_view(r) | {"versions": [{"version": v["version"], "by": v["published_by"], "at": v["published_at"],
                                         "memo": v["memo"]} for v in vers],
                           "audit": [{"at": e["at"], "actor": e["actor"], "action": e["action"].rsplit(".", 1)[-1],
                                      "detail": e["detail"]} for e in ev]}


@router.put("/items/{kind}/{iid}", operation_id="admin_item_save")
async def save_item(kind: str, iid: str, values: dict = Body(...), x: Ctx = Depends(require_admin)):
    """초안 저장 — 오류가 있어도 저장은 되고(빨간 칸 표시), 게시만 막힌다."""
    _kind(kind)
    async with get_state().engine.begin() as conn:
        r = await _get(conn, kind, iid, lock=True)
        if r["status"] == "archived":
            raise Problem(409, "ARCHIVED", "보관된 항목입니다 — 되살린 뒤 고치세요")
        base = r.get("draft") if r.get("draft") is not None else (r.get("published") or {})
        known = set(blank(kind, r["name"], default_model=get_state().settings.default_model))
        vals = {**base, **{k: v for k, v in values.items() if k in known}}
        if kind == "defaults" and isinstance(vals.get("http_allowed_domains"), list):
            vals["http_allowed_domains"] = list(dict.fromkeys(
                d.strip().lower() for d in vals["http_allowed_domains"] if isinstance(d, str) and d.strip()))
        name = (vals.get("title") or r["name"]) if kind == "notice" else r["name"]
        await conn.execute(T_ITEMS.update().where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid)
                           .values(draft=vals, name=name, updated_by=x.email, updated_at=repo.now()))
        await _audit(conn, x, kind, "save", iid, {"changes": diff(base, vals)[:20]})
        r = await _get(conn, kind, iid)
    return item_view(r)


class PublishIn(BaseModel):
    memo: str = Field(default="", max_length=300)


@router.post("/items/{kind}/{iid}/publish", operation_id="admin_item_publish")
async def publish_item(kind: str, iid: str, body: PublishIn = PublishIn(), x: Ctx = Depends(require_admin)):
    _kind(kind)
    async with get_state().engine.begin() as conn:
        r = await _get(conn, kind, iid, lock=True)
        vals = r.get("draft") if r.get("draft") is not None else r.get("published")
        if vals is None:
            raise Problem(409, "NOTHING_TO_PUBLISH", "게시할 내용이 없습니다")
        err = validate(kind, vals)
        if err:
            raise Problem(400, "INVALID_VALUES", "채워야 게시할 수 있습니다", " · ".join(err.values()), errors=err)
        n = (r["version"] or 0) + 1
        await conn.execute(T_VERS.insert().values(kind=kind, id=iid, version=n, body=vals, memo=body.memo,
                                                  published_by=x.email, published_at=repo.now()))
        await conn.execute(T_ITEMS.update().where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid)
                           .values(published=vals, draft=None, status="published", version=n, updated_by=x.email,
                                   updated_at=repo.now()))
        await _audit(conn, x, kind, "publish", iid, {"version": n, "memo": body.memo, "changes": diff(r.get("published"), vals)[:20]})
        r = await _get(conn, kind, iid)
    return item_view(r)


@router.post("/items/{kind}/{iid}/{verb}", operation_id="admin_item_state")
async def item_state(kind: str, iid: str, verb: str, x: Ctx = Depends(require_admin)):
    """archive · restore · discard(초안 버리기) · rollback?version=n 은 아래 별도."""
    _kind(kind)
    if verb not in ("archive", "restore", "discard"):
        raise not_found("동작")
    if kind in SINGLE and verb == "archive":
        raise Problem(409, "SINGLE_ITEM", f"{SINGLE[kind]}은 보관하지 않습니다")
    if kind == "guard_set" and verb == "archive":
        await _gset_in_use(iid)
    async with get_state().engine.begin() as conn:
        r = await _get(conn, kind, iid, lock=True)
        if verb == "archive":
            vals = {"status": "archived"}
        elif verb == "restore":
            vals = {"status": "published" if r.get("published") else "draft"}
        else:
            if not r.get("published"):
                raise Problem(409, "NO_PUBLISHED", "게시본이 없어 초안을 버릴 수 없습니다 — 대신 삭제하세요")
            vals = {"draft": None}
        await conn.execute(T_ITEMS.update().where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid)
                           .values(**vals, updated_by=x.email, updated_at=repo.now()))
        await _audit(conn, x, kind, verb, iid)
        r = await _get(conn, kind, iid)
    return item_view(r)


@router.post("/items/{kind}/{iid}/rollback/{version}", operation_id="admin_item_rollback")
async def rollback_item(kind: str, iid: str, version: int, x: Ctx = Depends(require_admin)):
    """옛 버전 값을 초안으로 불러옴 — 게시는 따로."""
    _kind(kind)
    async with get_state().engine.begin() as conn:
        await _get(conn, kind, iid, lock=True)
        v = repo.row((await conn.execute(select(T_VERS).where(T_VERS.c.kind == kind, T_VERS.c.id == iid,
                                                              T_VERS.c.version == version))).first())
        if v is None:
            raise not_found("버전")
        await conn.execute(T_ITEMS.update().where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid)
                           .values(draft=v["body"], updated_by=x.email, updated_at=repo.now()))
        await _audit(conn, x, kind, "rollback", iid, {"version": version})
        r = await _get(conn, kind, iid)
    return item_view(r)


@router.delete("/items/{kind}/{iid}", operation_id="admin_item_delete")
async def delete_item(kind: str, iid: str, confirm: str = "", x: Ctx = Depends(require_admin)):
    _kind(kind)
    if kind in SINGLE:
        raise Problem(409, "SINGLE_ITEM", f"{SINGLE[kind]}은 지우지 않습니다")
    if kind == "guard_set":
        await _gset_in_use(iid)
    async with get_state().engine.begin() as conn:
        r = await _get(conn, kind, iid, lock=True)
        if confirm.strip() != r["name"]:
            raise Problem(400, "CONFIRM_NAME", "이름을 그대로 넣어야 지웁니다", r["name"])
        await conn.execute(T_VERS.delete().where(T_VERS.c.kind == kind, T_VERS.c.id == iid))
        await conn.execute(T_ITEMS.delete().where(T_ITEMS.c.kind == kind, T_ITEMS.c.id == iid))
        await _audit(conn, x, kind, "delete", iid, {"name": r["name"], "version": r["version"]})
    return {"ok": True}


@router.get("/options", operation_id="admin_options")
async def options(x: Ctx = Depends(ctx)):
    """화면 고르기 칸의 선택지(코드 → 사람 말) — 공지 · 승인 규칙 · 기본값 화면이 같은 원본을 씀."""
    from backend.modules.policy import KR_PII_LABELS as KR_LABEL, PII_LABELS as PII_LABEL

    return {"notice": {"kind": NOTICE_KINDS, "roles": NOTICE_ROLES, "where": NOTICE_WHERE},
            "approval_rule": {"target": APR_TARGETS, "cond": APR_COND, "approver": APR_WHO, "on_expire": APR_EXPIRE,
                              "channels": CHANNELS},
            "defaults": {"lang": LANGS, "profile": PROFILES},
            "guard_set": {"pii_action": GS_PII_ACTIONS, "pii_classifiers": {k: PII_LABEL[k] for k in GS_PII},
                          "kr_pii": KR_LABEL, "mode": GS_MODES},
            "user_rules": {"access": ACCESS},
            "links": {"host": _host(), "gateway": f"{_host()}/ml/ai-gateway"}}


# ═══════════════════════════════════════════════════════════════════════════════
# 예산 사용 — 예산(정책 모듈 · 계정 예산) × 이번 달 쓴 금액(트랙 F 비용 뷰)
# ═══════════════════════════════════════════════════════════════════════════════
def budget_usage(budget: dict | None, month: dict | None) -> dict:
    """used_pct 는 목록가(list_usd) 기준 — 예산 기준값이 목록가 USD 이기 때문 (docs/impl-v3-h.md 1장)."""
    lim = (budget or {}).get("monthly_usd")
    lst = (month or {}).get("list_usd")
    pct = round(float(lst) * 100 / float(lim), 1) if lim and lst is not None else None
    state = ("none" if not budget else "over" if pct is not None and pct >= 100
             else "alert" if pct is not None and budget.get("alert_pct") and pct >= budget["alert_pct"] else "ok")
    return {"used_pct": pct, "list_usd": lst, "effective_usd": (month or {}).get("effective_usd"), "state": state,
            "blocked": bool(state == "over" and (budget or {}).get("blocks") and (budget or {}).get("state") == "applied")}


@router.get("/budgets/usage", operation_id="admin_budgets_usage")
async def budgets_usage(x: Ctx = Depends(require_admin)):
    from backend.modules import policy

    st = get_state()
    async with st.engine.connect() as conn:
        prj = [p for p in await repo.list_projects(conn) if p["status"] == "active"]
    budgets = await policy.project_budgets(x, prj)
    by_proj: dict[str, dict] = {}
    cost_err = None
    try:
        from backend.modules import ops

        dash = getattr(ops, "dash_cost", None)
        if dash is None:
            cost_err = "비용 뷰 연결 대기 (트랙 F)"
        else:
            c = await dash(x, days=31)
            c = c if isinstance(c, dict) else c.model_dump()
            for r in c.get("by_project") or []:
                by_proj[r["project_key"]] = r
    except Problem as e:
        cost_err = e.title
    except Exception as e:  # noqa: BLE001
        cost_err = f"{type(e).__name__}: {str(e)[:160]}"
    items = []
    for p, b in zip(prj, budgets):
        m = by_proj.get(p["key"])
        items.append({"project_key": p["key"], "project_name": p["name"], "budget": b, **budget_usage(b, m)})
    return {"items": items, "cost_error": cost_err, "account_linked": policy.account_linked(),
            "currency": "USD", "basis": "예산 = 목록가 · 화면 금액 = 할인 반영",
            "links": {"budgets": "https://accounts.cloud.databricks.com/usage/budgets", "gateway": f"{_host()}/ml/ai-gateway"}}



# ═══════════════════════════════════════════════════════════════════════════════
# T190H2 — 개인 한도 (Unity AI Gateway 사람 규칙) · 모델 서비스 쓰는 에이전트 · 사용액
# ═══════════════════════════════════════════════════════════════════════════════
def merge_person_limit(rules: list[dict], email: str, requests: int | None, period: str = "minute") -> list[dict]:
    """과제 › 모델 · 한도 규칙 표(B rule_rows 모양) 에서 이 사람 · 이 주기 규칙만 바꿈. requests None = 규칙 빼기(기본 따름)."""
    e = email.strip().lower()
    out = [r for r in rules if not (r.get("scope") == "user" and (r.get("principal") or "").lower() == e
                                    and (r.get("period") or "minute") == period)]
    if requests is not None:
        out.append({"scope": "user", "principal": email.strip(), "period": period, "requests": int(requests), "tokens": None})
    return out


def person_limits(svc: dict, email: str) -> dict:
    """서비스 하나에서 이 사람에게 걸리는 한도 — 사람 규칙이 있으면 그것, 없으면 사람마다 기본."""
    e = email.lower()
    own = [l for l in svc.get("limits") or [] if l["scope"] == "person" and (l.get("principal") or "").lower() == e]
    dflt = [l for l in svc.get("limits") or [] if l["scope"] == "user"]
    return {"service": svc["name"], "key": svc["key"], "model": svc.get("model"), "own": own, "default": dflt,
            "applies": "own" if own else "default" if dflt else "none"}


@router.get("/users/{uid}/limits", operation_id="admin_user_limits")
async def user_limits(uid: str, x: Ctx = Depends(require_admin)):
    """이 사람이 속한 과제의 모델 서비스마다 걸리는 한도 (Gateway 사람 규칙 · 사람마다 기본) + 사용자 규칙 기본값."""
    st = get_state()
    if not re.fullmatch(r"[0-9]{1,30}", uid):
        raise not_found("사용자")
    r, _ = await _read(x, lambda w: w.api_client.do("GET", f"/api/2.0/preview/scim/v2/Users/{uid}") or {}, "사용자")
    row = scim_user_row(r, st.settings.admin_group)
    async with st.engine.connect() as conn:
        active = {p["key"]: p for p in await repo.list_projects(conn) if p["status"] == "active"}
    keys = [p["key"] for p in row["projects"] if p["key"] in active]

    def go(w):
        out = []
        for k in keys:
            try:
                d = _project_services(w, st.settings.catalog, st.settings.project_schema(k), k)
            except Exception as e:  # noqa: BLE001
                out.append({"project_key": k, "error": f"{type(e).__name__}"})
                continue
            out.append({"project_key": k, "services": [person_limits(s, row["email"] or "") for s in d["services"]]})
        return out
    items, src = await _read(x, go, "개인 한도")
    for i in items:
        i["project_name"] = active[i["project_key"]]["name"]
        i["role"] = next((p["role_label"] for p in row["projects"] if p["key"] == i["project_key"]), None)
    rules = await current_user_rules()
    return {"email": row["email"], "items": items, "rule_default_qpm": rules.get("rate_qpm"), "read_as": src,
            "how": "Unity AI Gateway 모델 서비스의 사람 규칙 — 과제 › 모델 · 한도와 같은 원본"}


class PersonLimitIn(BaseModel):
    project_key: str = Field(min_length=2, max_length=60)
    leaf: str = Field(pattern=r"^[a-z0-9_-]{1,64}$")
    requests: int | None = Field(default=None, ge=1, le=100_000)
    period: str = Field(default="minute", pattern=r"^(minute|hour)$")


@router.put("/users/{uid}/limits", status_code=202, operation_id="admin_user_limit_set")
async def set_user_limit(uid: str, body: PersonLimitIn, x: Ctx = Depends(require_admin)):
    """사람 한 명 · 서비스 하나의 한도 — 규칙 표를 읽어 이 사람 줄만 바꾸고 과제 › 모델 · 한도 쓰기(프로비저너 Job)로 적용."""
    from backend.modules import projects as pj

    st = get_state()
    if not re.fullmatch(r"[0-9]{1,30}", uid):
        raise not_found("사용자")
    r, _ = await _read(x, lambda w: w.api_client.do("GET", f"/api/2.0/preview/scim/v2/Users/{uid}") or {}, "사용자")
    email = scim_user_row(r, st.settings.admin_group)["email"]
    if not email:
        raise Problem(409, "NO_EMAIL", "메일이 없는 사용자입니다")
    full = f"{st.settings.catalog}.{st.settings.project_schema(body.project_key)}.{body.leaf}"
    raw, _ = await _read(x, lambda w: w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}") or {}, "모델 서비스")
    cfg = raw.get("config") or {}
    rules = merge_person_limit(pj.rule_rows(cfg.get("rate_limits")), email, body.requests, body.period)
    fb = pj.service_view(raw)["fallbacks"]
    out = await pj.model_rules(body.project_key, body.leaf, pj.RulesIn(rules=[pj.RuleIn(**i) for i in rules], fallbacks=fb), x)
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="admin.user.limit", target_type="user", target_id=email,
                           detail={"service": full, "requests": body.requests, "period": body.period})
    return out | {"email": email}


def spec_service(spec: dict | None, base: str) -> str:
    m = (spec or {}).get("model") or {}
    return m.get("endpoint") if m.get("mode") == "fixed" and m.get("endpoint") else base


@router.get("/model-services/usage", operation_id="admin_model_services_usage")
async def model_services_usage(x: Ctx = Depends(require_admin)):
    """서비스마다 쓰는 에이전트(Spec 모델 = 그 서비스 · 과제 기본 = .llm) + 최근 30일 사용액(트랙 F 비용 뷰)."""
    from platform_core.schema import agent_versions, agents, projects as T_P

    st = get_state()
    async with st.engine.connect() as conn:
        ags = repo.rows((await conn.execute(
            select(agents.c.id, agents.c.display_name, agents.c.draft_spec, T_P.c.key.label("project_key"))
            .join(T_P, T_P.c.id == agents.c.project_id).where(T_P.c.status == "active"))).all())
        pub = {str(a): s for a, s in (await conn.execute(
            select(agent_versions.c.agent_id, agent_versions.c.spec).where(agent_versions.c.status == "published"))).all()}
    by: dict[str, list[dict]] = {}
    for a in ags:
        base = f"{st.settings.catalog}.{st.settings.project_schema(a['project_key'])}.llm"
        svc = {spec_service(a.get("draft_spec"), base)}
        if str(a["id"]) in pub:
            svc.add(spec_service(pub[str(a["id"])], base))
        for s in svc:
            by.setdefault(s, []).append({"id": str(a["id"]), "name": a["display_name"], "published": str(a["id"]) in pub})
    cost: dict[str, dict] = {}
    err = None
    try:
        from backend.modules import ops

        c = await ops.dash_cost(x, days=30)
        c = c if isinstance(c, dict) else c.model_dump()
        for r in c.get("by_service") or []:
            cost[r["service_name"]] = {"effective_usd": r.get("effective_usd"), "list_usd": r.get("list_usd")}
    except Problem as e:
        err = e.title
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {str(e)[:160]}"
    return {"agents": by, "cost": cost, "cost_error": err, "days": 30,
            "basis": "쓰는 에이전트 = 초안 · 게시본 Spec 의 모델 서비스 · 사용액 = 할인 반영 USD (현황 대시보드와 같은 뷰)"}


# ═══════════════════════════════════════════════════════════════════════════════
# 에이전트 앱 — 30일 비용 (system.billing.usage APPS) · 한 앱 자세히 (오류 원인)
# ═══════════════════════════════════════════════════════════════════════════════
APP_COST_SQL = """
  SELECT u.usage_metadata.app_name AS app, sum(u.usage_quantity) AS dbu,
         sum(u.usage_quantity * p.pricing.default) AS list_usd
    FROM system.billing.usage u
    LEFT JOIN system.billing.list_prices p ON u.sku_name = p.sku_name AND u.usage_start_time >= p.price_start_time
         AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
   WHERE u.billing_origin_product = 'APPS' AND u.usage_metadata.app_name LIKE 'agent-bricks-%'
     AND u.usage_date >= current_date() - CAST(:days AS INT)
   GROUP BY 1"""


@router.get("/apps/cost", operation_id="admin_apps_cost")
async def apps_cost(days: int = 30, x: Ctx = Depends(require_admin)):
    from backend.modules.ops import _run_sql

    st = get_state()
    d = max(1, min(days, 90))
    rows, src = await _read(x, lambda w: _run_sql(w, st.settings.warehouse_id, APP_COST_SQL, [{"name": "days", "value": str(d)}]),
                            "앱 비용")
    items = {r["app"]: {"dbu": float(r["dbu"] or 0), "list_usd": float(r["list_usd"] or 0)} for r in rows if r.get("app")}
    return {"items": items, "days": d, "read_as": src, "basis": "목록가 USD (system.billing.usage · list_prices)",
            "total_usd": round(sum(i["list_usd"] for i in items.values()), 2)}


def app_detail(a) -> dict:
    def dep(d):
        if d is None:
            return None
        return {"id": d.deployment_id, "state": _enum(getattr(d.status, "state", None)),
                "message": getattr(d.status, "message", None), "at": d.create_time, "by": getattr(d, "creator", None),
                "source": getattr(d, "source_code_path", None)}
    return {"name": a.name, "app_state": _enum(getattr(a.app_status, "state", None)),
            "app_message": getattr(a.app_status, "message", None),
            "compute_state": _enum(getattr(a.compute_status, "state", None)),
            "compute_message": getattr(a.compute_status, "message", None),
            "active": dep(a.active_deployment), "pending": dep(a.pending_deployment),
            "service_principal": getattr(a, "service_principal_name", None), "url": a.url}


@router.get("/apps/{name}", operation_id="admin_app")
async def app_one(name: str, x: Ctx = Depends(require_admin)):
    if not name.startswith(APP_PREFIX) or not re.fullmatch(r"[a-z0-9-]{3,64}", name):
        raise not_found("앱")
    a, src = await _read(x, lambda w: w.apps.get(name), "앱")
    known = await _known_apps()
    k = known.get(name) or {}
    return app_detail(a) | {"read_as": src, "agent": {"id": str(k["agent_id"]), "name": k["display_name"],
                                                       "project_key": k["project_key"]} if k else None,
                            "links": {"app": f"{_host()}/apps/{name}", "logs": f"{_host()}/apps/{name}/logs"}}


# ═══════════════════════════════════════════════════════════════════════════════
# 감사 — 가드레일 판정 (system.ai_gateway.usage 서비스 정책 결과) · 내보내기 (CSV)
# ═══════════════════════════════════════════════════════════════════════════════
GUARD_SQL = """
  SELECT event_time, requester, service_name, status_code, sp.name AS policy, sp.phase AS phase,
         sp.decision AS decision, sp.reason AS reason, request_tags['agent_studio_agent'] AS agent
    FROM system.ai_gateway.usage
    LATERAL VIEW explode(coalesce(model_metadata.gateway_feature_results.service_policies, array())) t AS sp
   WHERE event_time >= current_timestamp() - make_interval(0, 0, 0, CAST(:days AS INT))
     AND service_name LIKE :svc_like
     AND (:decision = '' OR lower(sp.decision) = :decision OR (:decision = 'not_allow' AND lower(sp.decision) <> 'allow'))
   ORDER BY event_time DESC LIMIT 500"""
DECISION_LABEL = {"allow": "통과", "deny": "막음", "block": "막음", "mask": "가림", "log": "기록만", "flag": "기록만"}
PHASE_LABEL = {"pre_call": "요청", "post_call": "답변"}


def guard_row(r: dict, catalog: str) -> dict:
    svc = r.get("service_name") or ""
    m = re.match(rf"^{re.escape(catalog)}\.agt_([a-z0-9_]+)\.", svc)
    d = (r.get("decision") or "").lower()
    return {"at": r.get("event_time"), "requester": r.get("requester"), "service": svc,
            "project_schema": m and f"agt_{m.group(1)}", "policy": r.get("policy"), "phase": r.get("phase"),
            "phase_label": PHASE_LABEL.get(r.get("phase") or "", r.get("phase")), "decision": d,
            "decision_label": DECISION_LABEL.get(d, d or "—"), "reason": r.get("reason"), "agent": r.get("agent"),
            "status_code": r.get("status_code")}


@router.get("/audit/guardrails", operation_id="admin_audit_guardrails")
async def audit_guardrails(days: int = 7, decision: str = "", project: str = "", x: Ctx = Depends(require_admin)):
    """가드레일 판정 = Unity AI Gateway 가 요청마다 남기는 서비스 정책 결과 (과제 모델 서비스만)."""
    from backend.modules.ops import _run_sql

    st = get_state()
    dec = decision.strip().lower()
    if dec and dec not in ("allow", "deny", "block", "mask", "not_allow"):
        raise Problem(400, "BAD_DECISION", "판정은 allow · deny · mask · not_allow 중 하나입니다")
    schema = st.settings.project_schema(project) if project else "agt_%"
    params = [{"name": "days", "value": str(max(1, min(days, 30)))}, {"name": "decision", "value": dec},
              {"name": "svc_like", "value": f"{st.settings.catalog}.{schema}.%"}]
    rows, src = await _read(x, lambda w: _run_sql(w, st.settings.warehouse_id, GUARD_SQL, params), "가드레일 판정")
    items = [guard_row(r, st.settings.catalog) for r in rows]
    async with st.engine.connect() as conn:
        by_schema = {st.settings.project_schema(p["key"]): p for p in await repo.list_projects(conn)}
    for i in items:
        p = by_schema.get(i["project_schema"] or "")
        i["project_key"], i["project_name"] = (p["key"], p["name"]) if p else (None, None)
    counts: dict[str, int] = {}
    for i in items:
        counts[i["decision"] or "?"] = counts.get(i["decision"] or "?", 0) + 1
    return {"items": items, "counts": counts, "days": days, "read_as": src,
            "source": "system.ai_gateway.usage — 서비스 정책 판정" + (" (셸 서비스 주체가 읽음)" if src == "app" else ""),
            "note": "요청 · 답변마다 정책 하나에 한 줄 · 시스템 표는 몇 분 늦게 채워집니다"}


def csv_text(rows: list[dict], cols: list[tuple[str, str]]) -> str:
    import csv
    import io
    import json as _json

    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow([h for _, h in cols])
    for r in rows:
        wr.writerow([_json.dumps(r.get(k), ensure_ascii=False, default=str) if isinstance(r.get(k), (dict, list))
                     else ("" if r.get(k) is None else str(r.get(k))) for k, _ in cols])
    return "﻿" + buf.getvalue()  # BOM — 엑셀에서 한글이 깨지지 않게


@router.get("/audit/export", operation_id="admin_audit_export")
async def audit_export(source: str = "app", days: int = 7, actor: str = "", kind: str = "", project: str = "", q: str = "",
                       decision: str = "", x: Ctx = Depends(require_admin)):
    """보이는 조건 그대로 CSV (앱 이벤트 최대 5,000줄 · 가드레일 판정 최대 500줄). 내보내기도 감사에 남김."""
    from fastapi.responses import Response

    if source == "guardrails":
        r = await audit_guardrails(days=days, decision=decision, project=project, x=x)
        body = csv_text(r["items"], [("at", "언제"), ("requester", "누가"), ("project_key", "과제"), ("service", "모델 서비스"),
                                     ("agent", "에이전트"), ("policy", "정책"), ("phase_label", "검사 위치"),
                                     ("decision_label", "판정"), ("reason", "이유")])
    elif source == "app":
        r = await audit_events_list(days=days, actor=actor, kind=kind, project=project, q=q, page=1, size=200, x=x)
        rows = list(r["items"])
        pages = min(25, (r["total"] + 199) // 200)
        for pg in range(2, pages + 1):
            rows += (await audit_events_list(days=days, actor=actor, kind=kind, project=project, q=q, page=pg, size=200, x=x))["items"]
        body = csv_text(rows, [("at", "언제"), ("actor", "누가"), ("kind", "무엇을"), ("action", "동작"), ("project_key", "과제"),
                               ("target_type", "대상 종류"), ("target", "대상"), ("detail", "자세히")])
    else:
        raise Problem(400, "BAD_SOURCE", "원본은 app · guardrails 중 하나입니다")
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="admin.audit.export", target_type="audit", target_id=source,
                           detail={"days": days, "actor": actor, "kind": kind, "project": project, "q": q, "decision": decision})
    name = f"agent-studio-audit-{source}-{today_kst().isoformat()}.csv"
    return Response(content=body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ═══════════════════════════════════════════════════════════════════════════════
# 승인 내역 — 사람이 처리한 승인 · 반려 (앱 감사 표의 결정 기록 한 원본)
# ═══════════════════════════════════════════════════════════════════════════════
DECISION_PATTERNS = ["project.approved", "project.rejected", "release.%.approve", "release.%.reject", "release.%.cancel",
                     "hub.access.approve", "hub.access.reject", "skill.certify.approved", "skill.certify.rejected",
                     "connector.request.approved", "connector.request.rejected", "connector.request.done",
                     "tool.scope.approve", "tool.scope.reject", "tool.scope.approved", "tool.scope.rejected",
                     "credential.pool.approved", "credential.pool.rejected", "budget.request.approved",
                     "budget.request.rejected", "agent.workflow.decide"]


def decision_target(action: str) -> str:
    """감사 동작 → 승인 규칙 대상 id (관리 › 승인 규칙 APR_TARGETS 와 같은 낱말)."""
    a = action or ""
    if a.startswith("project."):
        return "project_register"
    if a.startswith("release."):
        k = a.split(".")[1] if a.count(".") >= 2 else ""
        return {"official": "hub_official", "scope": "scope_widen", "scope_widen": "scope_widen"}.get(k, "agent_publish")
    for pre, t in (("hub.access", "access"), ("skill.certify", "std_skill_cert"), ("connector.", "connector"),
                   ("credential.pool", "connector"), ("tool.scope", "tool_public"), ("budget.request", "budget_raise"),
                   ("agent.workflow", "tool_write")):
        if a.startswith(pre):
            return t
    return "other"


def decision_of(action: str, detail: dict | None) -> str:
    last = (action or "").rsplit(".", 1)[-1]
    if last == "decide":
        last = str((detail or {}).get("decision") or (detail or {}).get("action") or "")
    return {"approve": "approved", "approved": "approved", "reject": "rejected", "rejected": "rejected",
            "cancel": "canceled", "done": "done"}.get(last, last or "?")


@router.get("/approvals/log", operation_id="admin_approvals_log")
async def approvals_log(days: int = 30, target: str = "", decision: str = "", page: int = 1, size: int = 50,
                        x: Ctx = Depends(require_admin)):
    from sqlalchemy import or_

    from platform_core.schema import audit_events, projects

    st = get_state()
    days, page, size = max(1, min(days, 365)), max(1, page), max(1, min(size, 200))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = (select(audit_events, projects.c.key.label("project_key"), projects.c.name.label("project_name"))
            .outerjoin(projects, projects.c.id == audit_events.c.project_id)
            .where(audit_events.c.at >= since, or_(*[audit_events.c.action.like(p) for p in DECISION_PATTERNS]))
            .order_by(desc(audit_events.c.at)).limit(3000))
    async with st.engine.connect() as conn:
        rows = repo.rows((await conn.execute(base)).all())
    items = []
    for r in rows:
        t = decision_target(r["action"])
        d = decision_of(r["action"], r.get("detail"))
        items.append({"id": str(r["id"]), "at": r["at"], "by": r["actor"], "target": t, "target_label": APR_TARGETS.get(t, "기타"),
                      "decision": d, "subject": r["target_id"], "subject_type": r["target_type"],
                      "project_key": r.get("project_key"), "project_name": r.get("project_name"),
                      "comment": (r.get("detail") or {}).get("comment") or (r.get("detail") or {}).get("reason"),
                      "action": r["action"]})
    counts = {"all": len(items), "approved": sum(i["decision"] == "approved" for i in items),
              "rejected": sum(i["decision"] == "rejected" for i in items)}
    by_target: dict[str, int] = {}
    for i in items:
        by_target[i["target"]] = by_target.get(i["target"], 0) + 1
    sel = [i for i in items if (not target or i["target"] == target) and (not decision or i["decision"] == decision)]
    return {"items": sel[(page - 1) * size: page * size], "total": len(sel), "page": page, "size": size, "days": days,
            "counts": counts, "by_target": by_target, "targets": APR_TARGETS,
            "source": "앱 감사 표의 결정 기록 (작업함 · 각 화면에서 누른 승인 · 반려)"}


# ═══════════════════════════════════════════════════════════════════════════════
# 서비스 주체 · API — 과제 서비스 주체 (agt-<과제>-sp 실행 신원 · agt-<과제>-api 바깥 호출) + OAuth 비밀
# ═══════════════════════════════════════════════════════════════════════════════
SP_RE = re.compile(r"^agt-(?P<key>[a-z0-9][a-z0-9-]*?)-(?P<kind>sp|api)$")
SP_KIND = {"sp": "과제 실행 신원 (Job · 게시 · 준비)", "api": "바깥 시스템이 에이전트를 부르는 신원 (OAuth M2M)"}


def sp_row(r: dict) -> dict:
    name = r.get("displayName") or ""
    m = SP_RE.match(name)
    return {"id": str(r.get("id")), "name": name, "application_id": r.get("applicationId"), "active": bool(r.get("active", True)),
            "project_key": m["key"] if m else None, "kind": m["kind"] if m else "other",
            "kind_label": SP_KIND.get(m["kind"]) if m else "기타",
            "groups": sorted({g.get("display") for g in r.get("groups") or [] if g.get("display")})}


def secret_rows(secrets) -> list[dict]:
    now = datetime.now(timezone.utc)
    out = []
    for s in secrets or []:
        exp = getattr(s, "expire_time", None)
        try:
            e = datetime.fromisoformat(str(exp).replace("Z", "+00:00")) if exp else None
        except ValueError:
            e = None
        out.append({"id": s.id, "status": getattr(s.status, "value", s.status), "created_at": str(s.create_time) if s.create_time else None,
                    "expires_at": str(exp) if exp else None, "days_left": (e - now).days if e else None})
    return out


@router.get("/service-principals", operation_id="admin_service_principals")
async def service_principals(x: Ctx = Depends(require_admin)):
    st = get_state()

    def go(w):
        r = w.api_client.do("GET", "/api/2.0/preview/scim/v2/ServicePrincipals",
                            query={"filter": 'displayName sw "agt-"', "count": 200,
                                   "attributes": "id,displayName,applicationId,active,groups"}) or {}
        rows = [sp_row(s) for s in r.get("Resources") or []]
        for s in rows:
            try:
                s["secrets"] = secret_rows(w.service_principal_secrets_proxy.list(int(s["id"])))
            except Exception as e:  # noqa: BLE001 — not a manager of this SP → metadata unknown
                s["secrets"], s["secrets_error"] = None, type(e).__name__
        return rows
    rows, src = await _read(x, go, "서비스 주체")
    async with st.engine.connect() as conn:
        prj = {p["key"]: p for p in await repo.list_projects(conn)}
    for s in rows:
        p = prj.get(s["project_key"] or "")
        s["project_name"] = p["name"] if p else None
        live = [z for z in s.get("secrets") or [] if (z["status"] or "").upper() == "ACTIVE"]
        s["live_secrets"] = len(live) if s.get("secrets") is not None else None
        s["soonest_days"] = min((z["days_left"] for z in live if z["days_left"] is not None), default=None)
    rows.sort(key=lambda s: (s["project_key"] or "~", s["kind"]))
    missing = sorted(k for k, p in prj.items() if p["status"] == "active" and not any(s["project_key"] == k and s["kind"] == "api" for s in rows))
    return {"items": rows, "read_as": src, "api_missing": missing,
            "source": "작업 공간 서비스 주체 (SCIM) · OAuth 비밀 (Databricks 가 발급 · 앱은 값을 저장하지 않음)",
            "links": {"sps": f"{_host()}/settings/workspace/identity-and-access/service-principals",
                      "account_sps": "https://accounts.cloud.databricks.com/user-management/serviceprincipals"}}


# ═══════════════════════════════════════════════════════════════════════════════
# 예산 변경 요청 (작업함 budget_change) — 과제 오너가 요청 → 관리자가 승인하면 계정 예산 적용 요청
# 원본: core.admin_items kind = budget_req (draft = 요청 값). 새 표 · 마이그레이션 없음.
# ═══════════════════════════════════════════════════════════════════════════════
BREQ = "budget_req"
BREQ_STATE = {"pending": "대기", "approved": "승인됨", "rejected": "반려", "canceled": "취소"}


class BudgetReqIn(BaseModel):
    project_key: str = Field(min_length=2, max_length=60)
    monthly_usd: float = Field(gt=0, le=10_000_000)
    reason: str = Field(min_length=2, max_length=500)


def breq_view(r: dict) -> dict:
    v = r.get("draft") or {}
    return {"id": r["id"], "project_key": v.get("project_key"), "project_name": v.get("project_name"),
            "current_usd": v.get("current_usd"), "monthly_usd": v.get("monthly_usd"), "reason": v.get("reason"),
            "status": r["status"], "status_label": BREQ_STATE.get(r["status"], r["status"]),
            "requested_by": r["created_by"], "requested_at": r["created_at"], "decided_by": v.get("decided_by"),
            "decided_at": v.get("decided_at"), "comment": v.get("comment"), "job_run": v.get("job_run")}


def _self_ok() -> bool:
    import os

    return os.environ.get("AS_ALLOW_SELF_APPROVE") == "1"


@router.post("/budget-requests", status_code=201, operation_id="admin_budget_request")
async def budget_request_create(body: BudgetReqIn, x: Ctx = Depends(ctx)):
    """과제 오너(또는 관리자) → 예산 올리기 · 바꾸기 요청. 과제마다 대기 1건."""
    from backend.deps import project_roles
    from backend.modules import policy

    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key)
    if p is None:
        raise not_found("과제")
    if not (x.is_admin or project_roles(x, p) & {"owners", "admin"}):
        raise Problem(403, "FORBIDDEN", "과제 오너만 예산 변경을 요청할 수 있습니다")
    cur = await policy.project_budget(x, p)
    async with st.engine.begin() as conn:
        dup = (await conn.execute(select(T_ITEMS.c.id).where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.name == p["key"],
                                                             T_ITEMS.c.status == "pending"))).first()
        if dup:
            raise Problem(409, "BUDGET_REQUEST_PENDING", "이 과제의 예산 변경 요청이 이미 대기 중입니다", dup[0])
        rid = f"b-{datetime.now(timezone.utc).strftime('%y%m%d%H%M%S')}-{p['key'][:20]}"
        now = repo.now()
        vals = {"project_key": p["key"], "project_name": p["name"], "monthly_usd": body.monthly_usd, "reason": body.reason.strip(),
                "current_usd": (cur or {}).get("monthly_usd"), "alert_pct": (cur or {}).get("alert_pct") or 80,
                "on_reach": (cur or {}).get("on_reach") or "alert"}
        await conn.execute(T_ITEMS.insert().values(kind=BREQ, id=rid, name=p["key"], status="pending", draft=vals, published=None,
                                                   version=0, created_by=x.email, updated_by=x.email, created_at=now, updated_at=now))
        await audit.record(conn, actor=x.email, action="budget.request.create", target_type="project", target_id=p["key"],
                           project_id=p["id"], detail={"id": rid, "monthly_usd": body.monthly_usd, "from": vals["current_usd"],
                                                       "reason": vals["reason"]})
        r = repo.row((await conn.execute(select(T_ITEMS).where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.id == rid))).first())
    return breq_view(r)


async def budget_requests_of(x: Ctx, *, status: str = "pending", mine: bool = False) -> list[dict]:
    q = select(T_ITEMS).where(T_ITEMS.c.kind == BREQ).order_by(desc(T_ITEMS.c.created_at)).limit(200)
    if status != "all":
        q = q.where(T_ITEMS.c.status == status)
    if mine or not x.is_admin:
        q = q.where(func.lower(T_ITEMS.c.created_by) == x.email.lower())
    async with get_state().engine.connect() as conn:
        return [breq_view(r) for r in repo.rows((await conn.execute(q)).all())]


@router.get("/budget-requests", operation_id="admin_budget_requests")
async def budget_requests(status: str = "pending", x: Ctx = Depends(ctx)):
    if status not in ("pending", "all", *BREQ_STATE):
        raise Problem(400, "BAD_STATUS", "상태는 pending · approved · rejected · canceled · all")
    return {"items": await budget_requests_of(x, status=status), "scope": "all" if x.is_admin else "mine"}


class BudgetDecideIn(BaseModel):
    decision: str = Field(pattern=r"^(approved|rejected)$")
    comment: str | None = Field(default=None, max_length=500)


async def decide_budget_request(rid: str, body: BudgetDecideIn, x: Ctx) -> dict:
    from backend.modules import policy

    st = get_state()
    if not x.is_admin:
        raise Problem(403, "FORBIDDEN", "플랫폼 관리자만 예산 변경을 처리합니다")
    if body.decision == "rejected" and not (body.comment or "").strip():
        raise Problem(400, "REASON_REQUIRED", "반려 사유를 적어 주세요")
    async with st.engine.begin() as conn:
        r = repo.row((await conn.execute(select(T_ITEMS).where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.id == rid).with_for_update())).first())
        if r is None:
            raise not_found("예산 변경 요청")
        if r["status"] != "pending":
            raise Problem(409, "ALREADY_DECIDED", f"이미 처리된 요청입니다 — {BREQ_STATE.get(r['status'], r['status'])}")
        if r["created_by"].lower() == x.email.lower() and not _self_ok():
            raise Problem(403, "SELF_APPROVAL", "자기 요청은 다른 관리자가 처리합니다")
        p = await repo.get_project(conn, (r["draft"] or {}).get("project_key"))
    if p is None:
        raise not_found("과제")
    v = dict(r["draft"] or {})
    job = None
    if body.decision == "approved":
        req = policy.budget_request(policy.BudgetSetIn(monthly_usd=float(v["monthly_usd"]), alert_pct=int(v.get("alert_pct") or 80),
                                                       on_reach=v.get("on_reach") or "alert"), p)
        job = await policy._submit_policy(st, x, p, tier=None, budget=req, reason="budget.raise")
    v.update({"decided_by": x.email, "decided_at": repo.now().isoformat(), "comment": (body.comment or "").strip() or None,
              "job_run": str((job or {}).get("job_run")) if job else None})
    async with st.engine.begin() as conn:
        await conn.execute(T_ITEMS.update().where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.id == rid)
                           .values(status=body.decision, draft=v, updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action=f"budget.request.{body.decision}", target_type="project",
                           target_id=p["key"], project_id=p["id"],
                           detail={"id": rid, "monthly_usd": v["monthly_usd"], "from": v.get("current_usd"),
                                   "comment": v["comment"], "requested_by": r["created_by"]})
        r = repo.row((await conn.execute(select(T_ITEMS).where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.id == rid))).first())
    return breq_view(r) | ({"job": job} if job else {})


@router.post("/budget-requests/{rid}/decide", operation_id="admin_budget_request_decide")
async def budget_request_decide(rid: str, body: BudgetDecideIn, x: Ctx = Depends(ctx)):
    return await decide_budget_request(rid, body, x)


@router.post("/budget-requests/{rid}/cancel", operation_id="admin_budget_request_cancel")
async def budget_request_cancel(rid: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.begin() as conn:
        r = repo.row((await conn.execute(select(T_ITEMS).where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.id == rid).with_for_update())).first())
        if r is None:
            raise not_found("예산 변경 요청")
        if r["created_by"].lower() != x.email.lower():
            raise Problem(403, "FORBIDDEN", "요청한 사람만 취소합니다")
        if r["status"] != "pending":
            raise Problem(409, "ALREADY_DECIDED", "이미 처리된 요청입니다")
        await conn.execute(T_ITEMS.update().where(T_ITEMS.c.kind == BREQ, T_ITEMS.c.id == rid)
                           .values(status="canceled", updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="budget.request.cancel", target_type="project",
                           target_id=r["name"], detail={"id": rid})
    return {"ok": True}


def _breq_rows(i: dict) -> list[list[str]]:
    cur = i.get("current_usd")
    return [["지금 예산", f"US${cur:,.0f}" if cur else "없음"], ["바꿀 예산", f"US${i['monthly_usd']:,.0f}"],
            ["이유", i.get("reason") or "—"]]


async def _inbox_budget_todo(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    if not x.is_admin:
        return []
    return [item("budget_change", i["id"], f"\"{i['project_name']}\" 예산 변경 요청", "/admin/cost",
                 sub=f"US${(i.get('current_usd') or 0):,.0f} → US${i['monthly_usd']:,.0f}", at=i["requested_at"], icon="cost",
                 by=i["requested_by"], project={"key": i["project_key"], "name": i["project_name"]}, rows=_breq_rows(i))
            for i in await budget_requests_of(x)]


async def _inbox_budget_mine(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    return [item("budget_change", i["id"], f"\"{i['project_name']}\" 예산 변경 요청", f"/projects/{i['project_key']}/cost",
                 sub=f"US${i['monthly_usd']:,.0f}", at=i["requested_at"], icon="cost", by=i["requested_by"],
                 project={"key": i["project_key"], "name": i["project_name"]}, status=i["status"], status_label=i["status_label"],
                 rows=_breq_rows(i) + [["처리한 사람", i.get("decided_by") or "—"], ["메모", i.get("comment") or "—"]])
            for i in (await budget_requests_of(x, status="all", mine=True))[:20]]


async def _inbox_budget_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    return await decide_budget_request(ref, BudgetDecideIn(decision=action, comment=comment), x)


try:  # 작업함 등록 (규약: docs/impl-v3-a.md 3장 — kind budget_change · 관리자 · 규칙 r-bud)
    from backend.modules.inbox import APPROVE, InboxKind, register

    register(InboxKind("budget_change", "예산 변경", "todo", _inbox_budget_todo, _inbox_budget_decide, APPROVE,
                       approver="admin", rule="r-bud", order=60, module="admin"))
    register(InboxKind("budget_change", "예산 변경", "mine", _inbox_budget_mine, module="admin"))
except ImportError:  # inbox module not shipped — the budget-requests API still works
    pass
