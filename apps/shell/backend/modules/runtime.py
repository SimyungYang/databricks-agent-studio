"""/api/runtime — 실행 서버: shared harness runtime status · placements · cache reload (Databricks Apps)."""

from __future__ import annotations

import os
import time

import httpx
from fastapi import APIRouter, Depends

import asyncio

from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_admin
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.schema import audit_events

router = APIRouter(prefix="/api/runtime", tags=["runtime"])


def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


async def _call(method: str, path: str, token: str, **kw):
    base = get_state().started.get("runtime_url") or get_state().settings.runtime_url
    async with httpx.AsyncClient(base_url=base, timeout=30, headers={"Authorization": f"Bearer {token}"}) as c:
        t0 = time.monotonic()
        r = await c.request(method, path, **kw)
        return r, int((time.monotonic() - t0) * 1000)


def _enum(v):
    return getattr(v, "value", v)


def wake_state(app_state: str | None, compute_state: str | None) -> dict:
    """Same rule as agent_app_template.apps.wake_state (that package is not shipped in the shell image):
    ``ready`` · ``waking`` (start requested / starting) · ``stopped`` · ``error``."""
    if compute_state == "ACTIVE" and app_state == "RUNNING":
        return {"state": "ready"}
    if compute_state in ("STOPPED", "STOPPING", None):
        return {"state": "stopped"}
    if compute_state in ("STARTING", "UPDATING") or app_state in ("DEPLOYING", "STARTING", "UNAVAILABLE"):
        return {"state": "waking"}
    return {"state": "error", "detail": f"{app_state}/{compute_state}"}


def app_info(w, name: str) -> dict:
    """Databricks Apps API view of one app (state · instances · active deployment). Fails soft → link only."""
    try:
        a = w.apps.get(name=name)
    except Exception as e:  # noqa: BLE001 — the app SP may lack CAN_VIEW on another app
        return {"name": name, "readable": False, "error": type(e).__name__,
                "links": {"app": f"{_host()}/apps/{name}", "logs": f"{_host()}/apps/{name}/logs"}}
    dep = a.active_deployment
    return {"name": name, "readable": True, "url": a.url,
            "app_state": _enum(getattr(a.app_status, "state", None)), "app_message": getattr(a.app_status, "message", None),
            "compute_state": _enum(getattr(a.compute_status, "state", None)),
            "instances": getattr(a.compute_status, "active_instances", None),
            "compute_size": _enum(getattr(a, "compute_size", None)),
            "sp_name": getattr(a, "service_principal_name", None), "sp_client_id": getattr(a, "service_principal_client_id", None),
            "user_api_scopes": list(getattr(a, "user_api_scopes", None) or []), "creator": getattr(a, "creator", None),
            "deployment": None if dep is None else {
                "id": dep.deployment_id, "state": _enum(getattr(dep.status, "state", None)),
                "created_at": dep.create_time, "by": getattr(dep, "creator", None)},
            "updated_at": a.update_time, "updated_by": a.updater,
            "links": {"app": f"{_host()}/apps/{name}", "logs": f"{_host()}/apps/{name}/logs"}}


@router.get("/status", operation_id="runtime_status")
async def status(x: Ctx = Depends(ctx)):
    st = get_state()
    health = {"ok": False}
    if x.caller.user_token:
        try:
            r, ms = await _call("GET", "/whoami", x.caller.user_token)
            health = {"ok": r.status_code == 200, "status": r.status_code, "latency_ms": ms,
                      "identity_forwarded": r.status_code == 200 and r.json().get("has_user_token", False)}
        except Exception as e:  # noqa: BLE001
            health = {"ok": False, "error": type(e).__name__}
    async with st.engine.connect() as conn:
        placed = await repo.published_agents(conn, st.settings.runtime_id)
    app = st.settings.runtime_app
    info = await asyncio.to_thread(app_info, getattr(st.jobs, "w", None), app)
    return {"runtime_id": st.settings.runtime_id, "app": app, "url": st.started.get("runtime_url"), "kind": "shared-harness",
            "health": health, "instance": info, "placements": [{k: a[k] for k in ("id", "display_name", "project_key", "semver", "published_at")}
                                             for a in placed],
            "links": {"app": f"{_host()}/apps/{app}", "logs": f"{_host()}/apps/{app}/logs",
                      "agent": f"{_host()}/ml/agents/details/{app}"}}


@router.get("/cache", operation_id="runtime_cache")
async def cache(x: Ctx = Depends(require_admin)):
    r, _ = await _call("GET", "/admin/placements", x.caller.user_token or "")
    if r.status_code != 200:
        raise Problem(r.status_code, "RUNTIME_ERROR", "실행 서버 캐시를 읽지 못했습니다", r.text[:200])
    return r.json()


@router.post("/reload", operation_id="runtime_reload")
async def reload(x: Ctx = Depends(require_admin)):
    r, ms = await _call("POST", "/admin/reload", x.caller.user_token or "", json={})
    if r.status_code != 200:
        raise Problem(r.status_code, "RUNTIME_ERROR", "실행 서버 캐시를 새로 고치지 못했습니다", r.text[:200])
    return {"ok": True, "latency_ms": ms}


class PromoteIn(BaseModel):
    agent_id: str
    reason: str = Field(min_length=2, max_length=1000)
    expected_qps: int | None = Field(default=None, ge=1, le=10000)


@router.post("/dedicated-requests", status_code=201, operation_id="runtime_request_dedicated")
async def request_dedicated(body: PromoteIn, x: Ctx = Depends(ctx)):
    """Ask to move an agent from the shared runtime to its own runtime app (platform admins deploy it)."""
    st = get_state()
    async with st.engine.begin() as conn:
        a = await repo.get_agent(conn, body.agent_id)
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project_by_id(conn, a["project_id"])
        if not project_roles(x, p) & {"owners", "admin"}:
            raise Problem(403, "ACCESS_REQUIRED", "과제 오너만 요청할 수 있습니다")
        await audit.record(conn, actor=x.email, action="runtime.dedicated.request", target_type="agent",
                           target_id=a["id"], project_id=p["id"],
                           detail={"agent": a["display_name"], "reason": body.reason, "expected_qps": body.expected_qps,
                                   "from_runtime": st.settings.runtime_id})
    return {"ok": True}


@router.get("/dedicated-requests", operation_id="runtime_dedicated_requests")
async def dedicated_requests(x: Ctx = Depends(ctx)):
    q = (select(audit_events).where(audit_events.c.action == "runtime.dedicated.request")
         .order_by(desc(audit_events.c.at)).limit(100))
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(q)).all())
    return {"items": [i for i in items if x.is_admin or i["actor"].lower() == x.email.lower()]}
