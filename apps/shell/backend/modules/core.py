"""/api/core — me · job status · approval decisions (plan 6.2)."""

from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel

from backend import reconcile, repo
from backend.deps import Ctx, ctx, project_roles, require_admin
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/core", tags=["core"])


@router.get("/health", operation_id="core_health")
async def health():
    st = get_state()
    async with st.engine.connect() as conn:  # DB round-trip (plan R5: health includes the database)
        await conn.exec_driver_sql("SELECT 1")
    return {"ok": True, "migration": st.started.get("migration"), "runtime_mode": st.settings.runtime_mode}


@router.get("/me", operation_id="core_me")
async def me(x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        projects = await repo.list_projects(conn)
    mine = []
    for p in projects:
        roles = sorted(project_roles(x, p) - {"admin"})
        if roles or x.is_admin:
            mine.append({"key": p["key"], "name": p["name"], "status": p["status"], "roles": roles})
    return {"email": x.email, "is_admin": x.is_admin, "has_user_token": x.caller.has_token,
            "groups": sorted(g for g in x.groups if g.startswith("agt-") or g == st.settings.admin_group),
            "projects": mine}


@router.get("/jobs/{job_run_id}", operation_id="core_job")
async def job(job_run_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        jr = await repo.get_job_run(conn, job_run_id)
    if jr is None:
        raise not_found("작업")
    if jr["state"] in ("queued", "running"):
        jr = await reconcile.reconcile_one(st, jr)
    return {k: jr.get(k) for k in ("id", "job_kind", "state", "run_id", "error", "submitted_at", "finished_at",
                                   "subject_type", "subject_id")} | {"result": jr.get("result")}


class Decision(BaseModel):
    decision: str  # approved | rejected
    comment: str | None = None


KEY_SAFE = re.compile(r"^[a-zA-Z0-9-]{8,80}$")


@router.post("/approvals/{approval_id}/decide", status_code=202, operation_id="core_decide")
async def decide(approval_id: str, body: Decision, x: Ctx = Depends(require_admin),
                 idempotency_key: str | None = Header(None)):
    """Admin 1-click approval → provisioner_ws job (plan 9.2 slice: single step)."""
    if body.decision not in ("approved", "rejected"):
        raise Problem(400, "INVALID_DECISION", "decision 은 approved 또는 rejected")
    st = get_state()
    key = idempotency_key if idempotency_key and KEY_SAFE.match(idempotency_key) else f"approve:{approval_id}"
    async with st.engine.begin() as conn:
        ap = await repo.get_approval(conn, approval_id)
        if ap is None:
            raise not_found("승인")
        project = await repo.get_project_by_id(conn, ap["subject_id"])
        existing = await repo.job_run_by_key(conn, key)
        if existing:
            return {"job_run": existing["id"], "project": project["key"], "status": project["status"]}
        if ap["decision"] is not None:
            raise Problem(409, "ALREADY_DECIDED", "이미 처리된 승인입니다", ap["decision"])
        await repo.decide_approval(conn, approval_id, decision=body.decision, by=x.email, comment=body.comment)
        await audit.record(conn, actor=x.email, action=f"project.{body.decision}", target_type="project",
                           target_id=project["key"], project_id=project["id"], detail={"comment": body.comment})
        if body.decision == "rejected":
            await repo.set_project_status(conn, project["id"], "rejected")
            return {"job_run": None, "project": project["key"], "status": "rejected"}
        jr = await repo.create_job_run(conn, job_kind="provisioner_ws", job_id=int(st.settings.provisioner_job_id),
                                       subject_type="project", subject_id=project["id"], idempotency_key=key,
                                       submitted_by=x.email)
        desired = {"key": project["key"], "owner_email": project["owner_email"], "data_class": project["data_class"],
                   "model": st.settings.default_model, "catalog": st.settings.catalog}
        await repo.create_provisioning_run(conn, project_id=project["id"], desired=desired, job_run_id=jr["id"])
        await repo.set_project_status(conn, project["id"], "provisioning")
    # submit after the Lakebase commit; idempotency_token makes a retried submit return the same run
    params = {"project_key": project["key"], "owner_email": project["owner_email"],
              "data_class": project["data_class"], "model": st.settings.default_model}
    try:  # default policy tier by data class (대외비 · 제한 = 엄격) — policy module, if integrated
        import json as _json

        from backend.modules.policy import default_policy_for

        pol = await default_policy_for(project)
        if pol:
            params["policy_json"] = _json.dumps(pol, ensure_ascii=False)
    except Exception:  # noqa: BLE001 — no policy module / tiers unreadable → provision without a tier
        pol = None
    try:
        run_id = await asyncio.to_thread(
            st.jobs.run_now, int(st.settings.provisioner_job_id), params,
            jr["id"].replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
            await repo.set_project_status(conn, project["id"], "failed")
        raise Problem(502, "JOB_SUBMIT_FAILED", "프로비저너 Job 제출에 실패했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return {"job_run": jr["id"], "project": project["key"], "status": "provisioning", "run_id": run_id}
