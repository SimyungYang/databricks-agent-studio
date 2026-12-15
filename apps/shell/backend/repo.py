"""Lakebase CRUD (SQLAlchemy Core, async). Rows are returned as plain dicts (JSON-friendly)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, desc, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from platform_core.schema import (agent_versions, agents, approvals, chat_turns, deployments, job_runs, placements,
                                  projects, provisioned_resources, provisioning_runs)
from platform_core.util import uuid7


def now() -> datetime:
    return datetime.now(timezone.utc)


def row(r) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r._mapping)
    for k, v in d.items():
        if isinstance(v, uuid.UUID):
            d[k] = str(v)
        elif isinstance(v, datetime):
            d[k] = v.isoformat()
    return d


def rows(rs) -> list[dict[str, Any]]:
    return [row(r) for r in rs]


# ── projects · approvals ───────────────────────────────────────────────────────
async def get_project(conn: AsyncConnection, key: str) -> dict | None:
    return row((await conn.execute(select(projects).where(projects.c.key == key))).first())


async def get_project_by_id(conn: AsyncConnection, pid) -> dict | None:
    return row((await conn.execute(select(projects).where(projects.c.id == pid))).first())


async def list_projects(conn: AsyncConnection) -> list[dict]:
    return rows((await conn.execute(select(projects).order_by(desc(projects.c.created_at)))).all())


async def create_project(conn: AsyncConnection, *, key: str, name: str, purpose: str, owner_email: str,
                         data_class: str, created_by: str, approver_group: str) -> dict:
    pid = uuid7()
    await conn.execute(projects.insert().values(id=pid, key=key, name=name, purpose=purpose, owner_email=owner_email,
                                                data_class=data_class, status="pending_approval",
                                                created_by=created_by))
    await conn.execute(approvals.insert().values(id=uuid7(), subject_type="project", subject_id=pid, step=1,
                                                 approver_group=approver_group))
    return await get_project_by_id(conn, pid)


async def set_project_status(conn: AsyncConnection, pid, status: str, **extra) -> None:
    await conn.execute(update(projects).where(projects.c.id == pid).values(status=status, updated_at=now(), **extra))


async def project_approval(conn: AsyncConnection, pid) -> dict | None:
    return row((await conn.execute(select(approvals).where(and_(
        approvals.c.subject_type == "project", approvals.c.subject_id == pid)).order_by(approvals.c.step))).first())


async def get_approval(conn: AsyncConnection, aid) -> dict | None:
    return row((await conn.execute(select(approvals).where(approvals.c.id == aid))).first())


async def pending_approvals(conn: AsyncConnection) -> list[dict]:
    q = (select(approvals, projects.c.key, projects.c.name, projects.c.owner_email, projects.c.data_class,
                projects.c.purpose)
         .join(projects, projects.c.id == approvals.c.subject_id)
         .where(and_(approvals.c.subject_type == "project", approvals.c.decision.is_(None)))
         .order_by(projects.c.created_at))
    return rows((await conn.execute(q)).all())


async def decide_approval(conn: AsyncConnection, aid, *, decision: str, by: str, comment: str | None) -> int:
    r = await conn.execute(update(approvals).where(and_(approvals.c.id == aid, approvals.c.decision.is_(None)))
                           .values(decision=decision, decided_by=by, decided_at=now(), comment=comment))
    return r.rowcount


# ── job runs ────────────────────────────────────────────────────────────────────
async def job_run_by_key(conn: AsyncConnection, key: str) -> dict | None:
    return row((await conn.execute(select(job_runs).where(job_runs.c.idempotency_key == key))).first())


async def create_job_run(conn: AsyncConnection, *, job_kind: str, job_id: int, subject_type: str, subject_id,
                         idempotency_key: str, submitted_by: str) -> dict:
    jid = uuid7()
    await conn.execute(job_runs.insert().values(id=jid, job_kind=job_kind, databricks_job_id=int(job_id),
                                                subject_type=subject_type, subject_id=subject_id,
                                                idempotency_key=idempotency_key, submitted_by=submitted_by))
    return row((await conn.execute(select(job_runs).where(job_runs.c.id == jid))).first())


async def get_job_run(conn: AsyncConnection, jid, *, for_update: bool = False) -> dict | None:
    q = select(job_runs).where(job_runs.c.id == jid)
    if for_update:  # row lock — several shell instances may reconcile the same run
        q = q.with_for_update()
    return row((await conn.execute(q)).first())


async def unfinished_job_runs(conn: AsyncConnection, limit: int = 50) -> list[dict]:
    # newest first (L-12): a backlog of old rows must not starve new ones; dead rows are closed by reconcile_one
    q = (select(job_runs).where(job_runs.c.state.in_(("queued", "running")))
         .order_by(job_runs.c.submitted_at.desc()).limit(limit))
    return rows((await conn.execute(q)).all())


async def update_job_run(conn: AsyncConnection, jid, **values) -> None:
    await conn.execute(update(job_runs).where(job_runs.c.id == jid).values(**values))


async def latest_job_for(conn: AsyncConnection, subject_type: str, subject_id) -> dict | None:
    q = (select(job_runs).where(and_(job_runs.c.subject_type == subject_type, job_runs.c.subject_id == subject_id))
         .order_by(desc(job_runs.c.submitted_at)).limit(1))
    return row((await conn.execute(q)).first())


# ── provisioning ───────────────────────────────────────────────────────────────
async def create_provisioning_run(conn: AsyncConnection, *, project_id, desired: dict, job_run_id) -> None:
    await conn.execute(provisioning_runs.insert().values(id=uuid7(), project_id=project_id, desired_state=desired,
                                                         job_run_id=job_run_id, status="running", started_at=now()))


async def finish_provisioning_run(conn: AsyncConnection, job_run_id, *, status: str, diff=None, error=None) -> None:
    await conn.execute(update(provisioning_runs).where(provisioning_runs.c.job_run_id == job_run_id)
                       .values(status=status, diff=diff, error=error, finished_at=now()))


async def upsert_resources(conn: AsyncConnection, project_id, resources: list[dict]) -> None:
    for r in resources:
        stmt = pg_insert(provisioned_resources).values(
            kind=r["kind"], natural_key=r["natural_key"], project_id=project_id, databricks_id=r.get("databricks_id"),
            spec_hash=r.get("spec_hash", ""), state="present", updated_at=now())
        await conn.execute(stmt.on_conflict_do_update(
            index_elements=["kind", "natural_key"],
            set_={"databricks_id": stmt.excluded.databricks_id, "spec_hash": stmt.excluded.spec_hash,
                  "state": "present", "updated_at": now()}))


async def project_resources(conn: AsyncConnection, project_id) -> list[dict]:
    q = select(provisioned_resources).where(provisioned_resources.c.project_id == project_id).order_by(
        provisioned_resources.c.kind, provisioned_resources.c.natural_key)
    return rows((await conn.execute(q)).all())


async def provisioning_history(conn: AsyncConnection, project_id) -> list[dict]:
    q = select(provisioning_runs).where(provisioning_runs.c.project_id == project_id).order_by(
        desc(provisioning_runs.c.started_at))
    return rows((await conn.execute(q)).all())


# ── agents · versions · placements ─────────────────────────────────────────────
async def create_agent(conn: AsyncConnection, *, project_id, name: str, display_name: str, description: str,
                       template_id: str, users_group: str, draft: dict, created_by: str) -> dict:
    aid = uuid7()
    await conn.execute(agents.insert().values(id=aid, project_id=project_id, name=name, display_name=display_name,
                                              description=description, template_id=template_id,
                                              users_group=users_group, draft_spec=draft, draft_updated_at=now(),
                                              created_by=created_by))
    return await get_agent(conn, aid)


async def get_agent(conn: AsyncConnection, aid) -> dict | None:
    q = (select(agents, projects.c.key.label("project_key"), projects.c.owner_email, projects.c.status.label("project_status"))
         .join(projects, projects.c.id == agents.c.project_id).where(agents.c.id == aid))
    return row((await conn.execute(q)).first())


async def list_agents(conn: AsyncConnection, project_ids: list | None = None) -> list[dict]:
    q = (select(agents, projects.c.key.label("project_key")).join(projects, projects.c.id == agents.c.project_id)
         .order_by(desc(agents.c.created_at)))
    if project_ids is not None:
        q = q.where(agents.c.project_id.in_(project_ids))
    return rows((await conn.execute(q)).all())


async def save_draft(conn: AsyncConnection, aid, draft: dict) -> None:
    await conn.execute(update(agents).where(agents.c.id == aid).values(draft_spec=draft, draft_updated_at=now()))


async def versions(conn: AsyncConnection, aid) -> list[dict]:
    q = select(agent_versions).where(agent_versions.c.agent_id == aid).order_by(desc(agent_versions.c.created_at))
    return rows((await conn.execute(q)).all())


async def get_version(conn: AsyncConnection, vid) -> dict | None:
    return row((await conn.execute(select(agent_versions).where(agent_versions.c.id == vid))).first())


async def create_version(conn: AsyncConnection, *, agent_id, semver: str, spec: dict, spec_hash: str,
                         created_by: str) -> dict:
    vid = uuid7()
    await conn.execute(agent_versions.insert().values(id=vid, agent_id=agent_id, semver=semver, spec=spec,
                                                      spec_hash=spec_hash, status="validated", created_by=created_by))
    return await get_version(conn, vid)


async def set_version_status(conn: AsyncConnection, vid, status: str, **extra) -> None:
    await conn.execute(update(agent_versions).where(agent_versions.c.id == vid).values(status=status, **extra))


async def supersede_others(conn: AsyncConnection, agent_id, keep_vid) -> None:
    await conn.execute(update(agent_versions).where(and_(
        agent_versions.c.agent_id == agent_id, agent_versions.c.id != keep_vid,
        agent_versions.c.status == "published")).values(status="superseded"))


async def upsert_placement(conn: AsyncConnection, *, runtime_id: str, agent_id, version_id, allowed_groups: list[str],
                           experiment_id: str, active: bool, plan_path: str | None = None) -> None:
    stmt = pg_insert(placements).values(runtime_id=runtime_id, agent_id=agent_id, agent_version_id=version_id,
                                        allowed_groups=allowed_groups, experiment_id=experiment_id, active=active,
                                        plan_path=plan_path, updated_at=now())
    await conn.execute(stmt.on_conflict_do_update(
        index_elements=["runtime_id", "agent_id"],
        set_={"agent_version_id": stmt.excluded.agent_version_id, "allowed_groups": stmt.excluded.allowed_groups,
              "experiment_id": stmt.excluded.experiment_id, "active": stmt.excluded.active,
              "plan_path": stmt.excluded.plan_path, "updated_at": now()}))


async def placement(conn: AsyncConnection, runtime_id: str, agent_id) -> dict | None:
    return row((await conn.execute(select(placements).where(and_(
        placements.c.runtime_id == runtime_id, placements.c.agent_id == agent_id)))).first())


async def published_agents(conn: AsyncConnection, runtime_id: str) -> list[dict]:
    q = (select(agents.c.id, agents.c.name, agents.c.display_name, agents.c.description, agents.c.template_id,
                agents.c.experiment_id, agents.c.hub_status, projects.c.key.label("project_key"),
                agent_versions.c.semver, agent_versions.c.id.label("version_id"), placements.c.allowed_groups,
                placements.c.updated_at.label("published_at"))
         .join(placements, and_(placements.c.agent_id == agents.c.id, placements.c.runtime_id == runtime_id))
         .join(agent_versions, agent_versions.c.id == placements.c.agent_version_id)
         .join(projects, projects.c.id == agents.c.project_id)
         .where(placements.c.active.is_(True)).order_by(desc(placements.c.updated_at)))
    return rows((await conn.execute(q)).all())


async def published_agents_any(conn: AsyncConnection, runtime_ids: list[str] | None = None) -> list[dict]:
    """Active placements on any runtime (shared harness + imported code apps ``app:<name>``) — one hub list."""
    q = (select(agents.c.id, agents.c.name, agents.c.display_name, agents.c.description, agents.c.template_id,
                agents.c.experiment_id, agents.c.hub_status, projects.c.key.label("project_key"),
                agent_versions.c.semver, agent_versions.c.id.label("version_id"), placements.c.allowed_groups,
                placements.c.runtime_id, agent_versions.c.spec.label("spec"),
                placements.c.updated_at.label("published_at"))
         .join(placements, placements.c.agent_id == agents.c.id)
         .join(agent_versions, agent_versions.c.id == placements.c.agent_version_id)
         .join(projects, projects.c.id == agents.c.project_id)
         .where(placements.c.active.is_(True)).order_by(desc(placements.c.updated_at)))
    if runtime_ids is not None:
        q = q.where(placements.c.runtime_id.in_(runtime_ids) | placements.c.runtime_id.like("app:%"))
    return rows((await conn.execute(q)).all())


async def any_placement(conn: AsyncConnection, runtime_id: str, agent_id) -> dict | None:
    """The shared-runtime placement if any, else the agent's code-app placement."""
    pl = await placement(conn, runtime_id, agent_id)
    if pl is not None:
        return pl
    return row((await conn.execute(select(placements).where(and_(
        placements.c.agent_id == agent_id, placements.c.runtime_id.like("app:%"))))).first())


async def create_deployment(conn: AsyncConnection, *, version_id, runtime_app: str, job_run_id) -> None:
    await conn.execute(deployments.insert().values(id=uuid7(), agent_version_id=version_id, target="shared",
                                                   runtime_app=runtime_app, status="publishing",
                                                   job_run_id=job_run_id))


async def finish_deployment(conn: AsyncConnection, job_run_id, *, status: str, endpoint_url: str | None = None) -> None:
    await conn.execute(update(deployments).where(deployments.c.job_run_id == job_run_id)
                       .values(status=status, endpoint_url=endpoint_url))


async def set_agent(conn: AsyncConnection, aid, **values) -> None:
    await conn.execute(update(agents).where(agents.c.id == aid).values(**values))


# ── hub ─────────────────────────────────────────────────────────────────────────
async def create_turn(conn: AsyncConnection, **values) -> dict:
    tid = uuid7()
    await conn.execute(chat_turns.insert().values(id=tid, **values))
    return row((await conn.execute(select(chat_turns).where(chat_turns.c.id == tid))).first())


async def get_turn(conn: AsyncConnection, tid) -> dict | None:
    return row((await conn.execute(select(chat_turns).where(chat_turns.c.id == tid))).first())


async def update_turn(conn: AsyncConnection, tid, **values) -> None:
    await conn.execute(update(chat_turns).where(chat_turns.c.id == tid).values(**values))


async def agent_turns(conn: AsyncConnection, agent_id, limit: int = 50) -> list[dict]:
    q = select(chat_turns).where(chat_turns.c.agent_id == agent_id).order_by(desc(chat_turns.c.created_at)).limit(limit)
    return rows((await conn.execute(q)).all())


async def turn_stats(conn: AsyncConnection, agent_id) -> dict:
    q = select(func.count(), func.count().filter(chat_turns.c.feedback_value.is_(True)),
               func.count().filter(chat_turns.c.feedback_value.is_(False))).where(chat_turns.c.agent_id == agent_id)
    total, up, down = (await conn.execute(q)).one()
    return {"turns": total, "thumbs_up": up, "thumbs_down": down}
