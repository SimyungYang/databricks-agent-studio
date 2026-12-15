"""Server-side reconciliation of submitted Jobs (M2 review).

Job results must not depend on a browser polling: at app start and every ``interval_s`` the shell
re-reads every unfinished ``core.job_runs`` row from the Jobs API and applies its side effects. The same
function backs ``GET /api/core/jobs/{id}`` (on-demand) — idempotent, so double application is harmless.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from backend import repo
from backend.state import AppState
from platform_core import audit

log = logging.getLogger(__name__)


async def apply_result(conn, state: AppState, jr: dict, st) -> None:
    """Apply a terminal job state to the domain tables (one transaction)."""
    result: dict[str, Any] = st.result or {}
    ok = st.state == "succeeded" and result.get("ok", True)
    await repo.update_job_run(conn, jr["id"], state="succeeded" if ok else "failed", result=result or None,
                              error=None if ok else (result.get("error") or st.error or "job failed")[:4000],
                              finished_at=repo.now())
    kind = jr["job_kind"]
    if kind == "provisioner_ws":
        project = await repo.get_project_by_id(conn, jr["subject_id"])
        if ok:
            await repo.upsert_resources(conn, jr["subject_id"], result.get("resources", []))
            await repo.finish_provisioning_run(conn, jr["id"], status="succeeded",
                                               diff={"diff_count": result.get("diff_count", 0)})
            await repo.set_project_status(conn, jr["subject_id"], "active", uc_schema=result.get("schema"))
        else:
            await repo.finish_provisioning_run(conn, jr["id"], status="failed", error=(st.error or "")[:4000])
            await repo.set_project_status(conn, jr["subject_id"], "failed")
        await audit.record(conn, actor="system:reconciler", action=f"project.provision.{'ok' if ok else 'failed'}",
                           target_type="project", target_id=project["key"] if project else jr["subject_id"],
                           project_id=jr["subject_id"], detail={"run_id": jr.get("run_id")})
    elif kind == "agent_publish":
        version = await repo.get_version(conn, jr["subject_id"])
        if version is None:
            return
        if ok:
            # Lakebase (SoT) commits after the job wrote the published copy → status "published" last
            await repo.supersede_others(conn, version["agent_id"], version["id"])
            await repo.set_version_status(conn, version["id"], "published",
                                          compiled={k: result.get(k) for k in
                                                    ("plan_path", "plan_etag", "prompt", "experiment_id",
                                                     "allowed_groups", "spec_hash", "runtime_kind", "runtime_id",
                                                     "app_name", "app_url", "deployment", "memory_store",
                                                     "trace_tables") if k in result})
            await repo.upsert_placement(conn, runtime_id=state.settings.runtime_id, agent_id=version["agent_id"],
                                        version_id=version["id"], allowed_groups=result.get("allowed_groups") or [],
                                        experiment_id=result.get("experiment_id") or "", active=True,
                                        plan_path=result.get("plan_path"))
            await repo.set_agent(conn, version["agent_id"], experiment_id=result.get("experiment_id"),
                                 hub_status="listed")
            await repo.finish_deployment(conn, jr["id"], status="active",
                                         endpoint_url=result.get("app_url") or state.settings.runtime_url)
            if result.get("runtime_kind") == "agent_app":  # its own Databricks App (docs/impl-agent-apps.md)
                await _agent_app_side_effects(conn, jr, version, result)
        else:
            # 다시 게시가 실패해도 이미 서 있는 게시본은 그대로 (D2 보고): 이 버전의 활성 배치가 있으면 published 유지
            live = await _live_placement(conn, version)
            await repo.set_version_status(conn, version["id"], "published" if live else "failed")
            await repo.finish_deployment(conn, jr["id"], status="failed")
        await audit.record(conn, actor="system:reconciler", action=f"agent.publish.{'ok' if ok else 'failed'}",
                           target_type="agent_version", target_id=version["id"], detail={"run_id": jr.get("run_id")})


AGENT_APP_TARGET = "dedicated"


async def _live_placement(conn, version: dict) -> bool:
    """An active placement of THIS version exists (shared runtime or the agent's own app — any runtime_id)."""
    from sqlalchemy import and_, select

    from platform_core.schema import placements

    q = select(placements.c.agent_id).where(and_(placements.c.agent_id == version["agent_id"],
                                                 placements.c.agent_version_id == version["id"],
                                                 placements.c.active.is_(True))).limit(1)
    return (await conn.execute(q)).first() is not None


async def _agent_app_side_effects(conn, jr: dict, version: dict, result: dict) -> None:
    """Deployment row names the agent's app; pooled credentials → minimal Lakebase grants + project mapping (the shell
    owns ``connectors`` tables, so this runs here, not in the Job)."""
    from sqlalchemy import update

    from platform_core.schema import deployments

    # target CHECK (0001_slice) = shared · dedicated · genie · job — the agent's own app is 'dedicated'
    await conn.execute(update(deployments).where(deployments.c.job_run_id == jr["id"])
                       .values(runtime_app=result.get("app_name"), target=AGENT_APP_TARGET))
    pools = result.get("pools") or {}
    if pools.get("role"):
        from agent_app_template.pools import apply_grants

        agent = await repo.get_agent(conn, version["agent_id"])
        await conn.run_sync(lambda c: apply_grants(c, role=pools["role"], project_id=agent["project_id"],
                                                   added_by=jr.get("submitted_by") or "system:reconciler"))


STALE_UNSUBMITTED_S = 3600  # queued without a run id this long → the submit never happened


def run_missing(e: BaseException) -> bool:
    """The Jobs API says the run does not exist (deleted · other workspace · test fake) — it will never finish."""
    return isinstance(e, KeyError) or type(e).__name__ in ("ResourceDoesNotExist", "NotFound") \
        or "does not exist" in str(e)


def _gone(error: str):
    from types import SimpleNamespace

    return SimpleNamespace(state="failed", result=None, error=error)


async def reconcile_one(state: AppState, jr: dict) -> dict:
    if jr["state"] not in ("queued", "running"):
        return jr
    if not jr.get("run_id"):
        age = (repo.now() - jr["submitted_at"]).total_seconds() if jr.get("submitted_at") else 0
        if age < STALE_UNSUBMITTED_S:
            return jr
        st = _gone("Job 제출 기록이 없어 실패로 닫았습니다")  # L-12: never-submitted rows must not hold reconcile slots
    else:
        try:
            st = await asyncio.to_thread(state.jobs.get, int(jr["run_id"]))
        except Exception as e:  # noqa: BLE001
            if not run_missing(e):
                raise
            st = _gone(f"Databricks 실행 {jr['run_id']} 을(를) 찾을 수 없어 실패로 닫았습니다")
    async with state.engine.begin() as conn:
        fresh = await repo.get_job_run(conn, jr["id"], for_update=True)
        if fresh["state"] not in ("queued", "running"):
            return fresh  # another instance / request already applied it
        if st.state in ("succeeded", "failed"):
            await apply_result(conn, state, fresh, st)
        elif st.state != fresh["state"]:
            await repo.update_job_run(conn, jr["id"], state=st.state)
        return await repo.get_job_run(conn, jr["id"])


async def reconcile_once(state: AppState) -> int:
    async with state.engine.connect() as conn:
        pending = await repo.unfinished_job_runs(conn)
    n = 0
    for jr in pending:
        try:
            out = await reconcile_one(state, jr)
            n += out["state"] in ("succeeded", "failed")
        except Exception:  # noqa: BLE001 — keep reconciling the rest
            log.exception("reconcile failed for job_run %s", jr["id"])
    return n


async def reconcile_loop(state: AppState, interval_s: float = 60.0) -> None:
    while True:
        try:
            done = await reconcile_once(state)
            if done:
                log.info("reconciler applied %d finished job runs", done)
        except Exception:  # noqa: BLE001
            log.exception("reconcile loop error")
        await asyncio.sleep(interval_s)
