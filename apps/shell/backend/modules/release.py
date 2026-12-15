"""/api/release — 게시 · 배포: deployments (Lakeflow Jobs runs) · republish (e.g. after moving a prompt alias)."""

from __future__ import annotations

import asyncio
import os
from itertools import islice

from fastapi import APIRouter, Depends, Header
from sqlalchemy import desc, select

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.modules.runtime import app_info
from backend.modules.builder import PublishIn, publish
from backend.state import get_state
from platform_core.schema import agent_versions, agents, deployments, job_runs, projects

router = APIRouter(prefix="/api/release", tags=["release"])


def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


@router.get("/deployments", operation_id="release_deployments")
async def list_deployments(project: str | None = None, x: Ctx = Depends(ctx)):
    st = get_state()
    q = (select(deployments.c.id, deployments.c.status, deployments.c.target, deployments.c.runtime_app,
                deployments.c.created_at, agent_versions.c.semver, agent_versions.c.id.label("version_id"),
                agent_versions.c.status.label("version_status"), agents.c.id.label("agent_id"), agents.c.display_name,
                projects.c.key.label("project_key"), projects.c.owner_email, job_runs.c.state.label("job_state"),
                job_runs.c.run_id, job_runs.c.databricks_job_id, job_runs.c.submitted_by, job_runs.c.finished_at,
                job_runs.c.error)
         .join(agent_versions, agent_versions.c.id == deployments.c.agent_version_id)
         .join(agents, agents.c.id == agent_versions.c.agent_id)
         .join(projects, projects.c.id == agents.c.project_id)
         .outerjoin(job_runs, job_runs.c.id == deployments.c.job_run_id)
         .order_by(desc(deployments.c.created_at)).limit(200))
    async with st.engine.connect() as conn:
        rows = repo.rows((await conn.execute(q)).all())
    out = []
    for r in rows:
        p = {"key": r["project_key"], "owner_email": r["owner_email"]}
        if (project and r["project_key"] != project) or not (x.is_admin or project_roles(x, p)):
            continue
        if r.get("run_id"):
            r["run_url"] = f"{_host()}/jobs/{r['databricks_job_id']}/runs/{r['run_id']}"
        out.append(r)
    return {"items": out, "jobs_url": f"{_host()}/jobs"}


@router.post("/agents/{agent_id}/republish", status_code=202, operation_id="release_republish")
async def republish(agent_id: str, x: Ctx = Depends(ctx), idempotency_key: str | None = Header(None)):
    """Re-run the publish Job for the current published version — picks up a moved Prompt Registry alias
    (the runtime serves the publish-time snapshot; see implementation notes) without an app redeploy."""
    async with get_state().engine.connect() as conn:
        vs = await repo.versions(conn, agent_id)
    v = next((v for v in vs if v["status"] == "published"), vs[0] if vs else None)
    key = idempotency_key or f"republish:{v['id'] if v else agent_id}:{int(repo.now().timestamp())}"
    return await publish(agent_id, PublishIn(version_id=v["id"] if v else None), x=x, idempotency_key=key)


def _ms(v) -> int | None:
    return int(v) if v else None


def platform_jobs(w, known: dict[int, str]) -> list[dict]:
    """Lakeflow Jobs of the platform bundle (tag ``agent_studio``) the app SP can see, each with its last runs."""
    from platform_core.jobs import _map_state

    out = []
    seen = set()
    for j in w.jobs.list():
        tags = (j.settings.tags or {}) if j.settings else {}
        if "agent_studio" not in tags and int(j.job_id) not in known:
            continue
        seen.add(int(j.job_id))
        runs = []
        for r in islice(w.jobs.list_runs(job_id=j.job_id, limit=5), 5):
            runs.append({"run_id": r.run_id, "state": _map_state(r), "started_at": _ms(r.start_time),
                         "ended_at": _ms(r.end_time), "url": r.run_page_url,
                         "trigger": getattr(r.trigger, "value", None)})
        out.append({"job_id": j.job_id, "name": j.settings.name if j.settings else known.get(int(j.job_id)),
                    "role": known.get(int(j.job_id)), "tags": tags, "created_by": j.creator_user_name,
                    "url": f"{_host()}/jobs/{j.job_id}", "runs": runs})
    for jid, role in known.items():  # submitted by the shell but not listable (permissions) → link only
        if jid not in seen:
            out.append({"job_id": jid, "name": None, "role": role, "tags": {}, "url": f"{_host()}/jobs/{jid}", "runs": []})
    return sorted(out, key=lambda d: (d["role"] is None, d["name"] or ""))


@router.get("/jobs", operation_id="release_jobs")
async def jobs(x: Ctx = Depends(ctx)):
    """배포: platform Jobs (bundle) and the apps they deploy to — read through the Jobs · Apps APIs."""
    st = get_state()
    known = {}
    for jid, role in ((st.settings.provisioner_job_id, "과제 준비"), (st.settings.publish_job_id, "에이전트 게시")):
        if jid:
            known[int(jid)] = role
    try:
        items = await asyncio.to_thread(platform_jobs, getattr(st.jobs, "w", None), known)
        err = None
    except Exception as e:  # noqa: BLE001
        items, err = [{"job_id": k, "name": None, "role": v, "url": f"{_host()}/jobs/{k}", "runs": []} for k, v in known.items()], type(e).__name__
    shell_app = os.environ.get("DATABRICKS_APP_NAME", "agent-studio-shell")
    apps = await asyncio.gather(asyncio.to_thread(app_info, getattr(st.jobs, "w", None), shell_app),
                                asyncio.to_thread(app_info, getattr(st.jobs, "w", None), st.settings.runtime_app))
    return {"jobs": items, "error": err, "apps": [{**apps[0], "role": "셸 앱"}, {**apps[1], "role": "공용 실행 서버"}],
            "bundle": {"name": "agent-studio", "target": os.environ.get("AS_BUNDLE_TARGET", "dev"),
                       "workspace_url": f"{_host()}/browse"}}


# ── 에이전트 앱 (docs/impl-agent-apps.md 3 · 5 · 9장) ─────────────────────────────────────────────────────────
# Source of truth: Databricks Apps (state · instances · ACL) and the publish Job result; the shell keeps no copy.
# The cost policy is the latest audit event ``agent_apps.policy`` (no extra table).
from datetime import datetime, timezone  # noqa: E402

from fastapi import Body  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from sqlalchemy import and_, func  # noqa: E402

from backend.deps import require_admin  # noqa: E402
from backend.errors import Problem, not_found  # noqa: E402
from platform_core import audit  # noqa: E402
from platform_core.schema import audit_events, chat_turns  # noqa: E402

POLICY_ACTION = "agent_apps.policy"
STAGES = ("draft", "trial", "general")  # 초안 · 시험 공개 · 정식 공개 — derived from the app ACL


def _w():
    return getattr(get_state().jobs, "w", None)


async def agent_app_rows(conn) -> list[dict]:
    """Published versions that run on their own app (compiled.runtime_kind = agent_app) + last chat time."""
    q = (select(agents.c.id.label("agent_id"), agents.c.name, agents.c.display_name, projects.c.key.label("project_key"),
                projects.c.id.label("project_id"), projects.c.owner_email, agent_versions.c.id.label("version_id"),
                agent_versions.c.semver, agent_versions.c.compiled, agent_versions.c.spec, agent_versions.c.created_at)
         .join(agents, agents.c.id == agent_versions.c.agent_id).join(projects, projects.c.id == agents.c.project_id)
         .where(agent_versions.c.status == "published"))
    rows = [r for r in repo.rows((await conn.execute(q)).all())
            if ((r.get("compiled") or {}).get("runtime_kind")) == "agent_app"]
    if rows:
        last = dict((await conn.execute(select(chat_turns.c.agent_id, func.max(chat_turns.c.created_at))
                                        .where(chat_turns.c.agent_id.in_([r["agent_id"] for r in rows]))
                                        .group_by(chat_turns.c.agent_id))).all())
        for r in rows:
            r["last_used_at"] = last.get(r["agent_id"])
    return rows


async def current_policy(conn) -> dict:
    from agent_app_template.apps import CostPolicy

    row = (await conn.execute(select(audit_events.c.detail).where(audit_events.c.action == POLICY_ACTION)
                              .order_by(desc(audit_events.c.at)).limit(1))).first()
    return CostPolicy.from_dict(row[0] if row else None).as_dict()


def stage_of(acl: list[dict], project_key: str) -> str:
    """Native ACL → stage: no app = draft, project builders only = trial, project users or wider = general."""
    groups = {a.get("group_name") for a in acl if a.get("group_name")}
    builders = {f"agt-{project_key}-owners", f"agt-{project_key}-developers"}
    return "general" if groups - builders else "trial"


def _app_acl(w, app: str) -> list[dict]:
    try:
        p = w.apps.get_permissions(app)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for a in p.access_control_list or []:
        levels = [x.permission_level.value for x in (a.all_permissions or []) if x.permission_level]
        out.append({"group_name": a.group_name, "user_name": a.user_name,
                    "service_principal_name": a.service_principal_name, "levels": levels})
    return out


def _view(r: dict, info: dict, acl: list[dict] | None = None) -> dict:
    from backend.modules.runtime import wake_state

    c = r.get("compiled") or {}
    mem = ((r.get("spec") or {}).get("spec") or {}).get("memory") or {}
    out = {"agent_id": r["agent_id"], "display_name": r["display_name"], "project_key": r["project_key"],
           "semver": r["semver"], "app_name": c.get("app_name"), "app_url": c.get("app_url") or info.get("url"),
           "memory_on": (mem.get("long_term") or "off") != "off", "memory_store": c.get("memory_store"),
           "trace_tables": c.get("trace_tables") or [], "experiment_id": c.get("experiment_id"),
           "last_used_at": r.get("last_used_at"), "deployed_at": r.get("created_at"),
           "app_state": info.get("app_state"), "compute_state": info.get("compute_state"),
           "instances": info.get("instances"), "compute_size": info.get("compute_size"), "links": info.get("links"),
           **wake_state(info.get("app_state"), info.get("compute_state"))}
    if acl is not None:
        out["stage"] = stage_of([a for a in acl if "CAN_USE" in a["levels"]], r["project_key"])
        out["acl"] = acl
    return out


def _visible(x: Ctx, r: dict) -> bool:
    return x.is_admin or bool(project_roles(x, {"key": r["project_key"], "owner_email": r["owner_email"]}))


async def _row(agent_id: str, x: Ctx, need: set[str] | None = None) -> dict:
    async with get_state().engine.connect() as conn:
        r = next((r for r in await agent_app_rows(conn) if str(r["agent_id"]) == agent_id), None)
    if r is None:
        raise not_found("에이전트 앱")
    roles = project_roles(x, {"key": r["project_key"], "owner_email": r["owner_email"]})
    if need and not (roles & (need | {"admin"})):
        raise Problem(403, "ACCESS_REQUIRED", "과제 오너만 할 수 있습니다")
    if not roles:
        raise Problem(403, "ACCESS_REQUIRED", "이 과제의 구성원이 아닙니다")
    return r


@router.get("/agent-apps", operation_id="release_agent_apps")
async def agent_apps(project: str | None = None, x: Ctx = Depends(ctx)):
    """관리 콘솔 › 실행 서버 › 에이전트 앱 — count · state · instances · memory · trace tables · last use."""
    async with get_state().engine.connect() as conn:
        rows = [r for r in await agent_app_rows(conn) if _visible(x, r) and (not project or r["project_key"] == project)]
        policy = await current_policy(conn)
    infos = await asyncio.gather(*[asyncio.to_thread(app_info, _w(), (r.get("compiled") or {}).get("app_name"))
                                   for r in rows])
    items = [_view(r, i) for r, i in zip(rows, infos)]
    running = sum(1 for i in items if i["state"] in ("ready", "waking"))
    return {"items": items, "summary": {"apps": len(items), "running": running, "stopped": len(items) - running},
            "policy": policy, "cost": {"source": "system.billing.usage", "sql": COST_SQL, "url": f"{_host()}/sql/editor"}}


COST_SQL = ("SELECT usage_metadata.app_name AS app, sum(usage_quantity) AS dbu, sum(usage_quantity * p.pricing.default) AS "
            "list_cost FROM system.billing.usage u LEFT JOIN system.billing.list_prices p ON u.sku_name = p.sku_name AND "
            "u.usage_start_time >= p.price_start_time AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time) "
            "WHERE u.billing_origin_product = 'APPS' AND usage_metadata.app_name LIKE 'agent-bricks-%' AND "
            "u.usage_date >= current_date() - INTERVAL 30 DAYS GROUP BY 1 ORDER BY 3 DESC")


@router.get("/agent-apps/policy", operation_id="release_agent_apps_policy")
async def get_policy(x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        return await current_policy(conn)


class PolicyIn(BaseModel):
    idle_stop: bool = True
    idle_minutes: int = Field(default=120, ge=15, le=10080)
    min_instances: int = Field(default=1, ge=1, le=5)
    max_instances: int = Field(default=1, ge=1, le=5)
    always_on: list[str] = []
    scale_to_zero: bool = False  # Apps scale to zero — switch on when the platform supports min 0


@router.put("/agent-apps/policy", operation_id="release_agent_apps_policy_put")
async def put_policy(body: PolicyIn, x: Ctx = Depends(require_admin)):
    from agent_app_template.apps import CostPolicy

    p = CostPolicy.from_dict(body.model_dump()).as_dict()
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action=POLICY_ACTION, target_type="platform", target_id="agent-apps",
                           detail=p)
    return p


@router.get("/agent-apps/{agent_id}", operation_id="release_agent_app")
async def agent_app(agent_id: str, x: Ctx = Depends(ctx)):
    """Hub · chat: app state before a turn (``state`` ready · waking · stopped · error) + stage · ACL."""
    r = await _row(agent_id, x)
    app = (r.get("compiled") or {}).get("app_name")
    info, acl = await asyncio.gather(asyncio.to_thread(app_info, _w(), app), asyncio.to_thread(_app_acl, _w(), app))
    out = _view(r, info, acl)
    out["wake_estimate_s"] = WAKE_ESTIMATE_S
    return out


WAKE_ESTIMATE_S = 180  # measured start time is recorded in docs/impl-agent-apps.md 3장; the hub shows "약 N분"


@router.post("/agent-apps/{agent_id}/wake", status_code=202, operation_id="release_agent_app_wake")
async def wake(agent_id: str, x: Ctx = Depends(ctx)):
    """Any user who may chat: start a stopped app (idle stop) — the hub polls GET /agent-apps/{id} until ready."""
    r = await _row(agent_id, x)
    app = (r.get("compiled") or {}).get("app_name")
    info = await asyncio.to_thread(app_info, _w(), app)
    view = _view(r, info)
    if view["state"] == "stopped":
        await asyncio.to_thread(lambda: _w().apps.start(app))
        async with get_state().engine.begin() as conn:
            await audit.record(conn, actor=x.email, action="agent_app.wake", target_type="agent", target_id=agent_id,
                               project_id=r["project_id"], detail={"app": app})
        view["state"] = "waking"
    return {"state": view["state"], "wake_estimate_s": WAKE_ESTIMATE_S, "app_name": app}


@router.post("/agent-apps/{agent_id}/{action}", operation_id="release_agent_app_action")
async def start_stop(agent_id: str, action: str, x: Ctx = Depends(ctx)):
    if action not in ("start", "stop"):
        raise not_found("동작")
    r = await _row(agent_id, x, need={"owners"})
    app = (r.get("compiled") or {}).get("app_name")
    await asyncio.to_thread(lambda: getattr(_w().apps, action)(app))
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action=f"agent_app.{action}", target_type="agent", target_id=agent_id,
                           project_id=r["project_id"], detail={"app": app})
    return {"ok": True, "app_name": app, "action": action}


async def sweep_idle(now: datetime | None = None) -> list[str]:
    """Stop running agent apps without a chat for ``idle_minutes`` (shell reconciler calls this every 10 min)."""
    from agent_app_template.apps import CostPolicy, idle_candidates

    async with get_state().engine.connect() as conn:
        rows = await agent_app_rows(conn)
        policy = CostPolicy.from_dict(await current_policy(conn))
    infos = await asyncio.gather(*[asyncio.to_thread(app_info, _w(), (r.get("compiled") or {}).get("app_name"))
                                   for r in rows])
    cand = [{"agent_id": str(r["agent_id"]), "app_name": (r.get("compiled") or {}).get("app_name"),
             "compute_state": i.get("compute_state"), "deployed_at": r.get("created_at"), "project_id": r["project_id"]}
            for r, i in zip(rows, infos)]
    last = {str(r["agent_id"]): r.get("last_used_at") for r in rows}
    stopped = []
    for c in idle_candidates(cand, last, policy, now or datetime.now(timezone.utc)):
        try:
            await asyncio.to_thread(lambda n=c["app_name"]: _w().apps.stop(n))
            stopped.append(c["app_name"])
        except Exception:  # noqa: BLE001 — keep sweeping the rest
            continue
    if stopped:
        async with get_state().engine.begin() as conn:
            await audit.record(conn, actor="system:idle-sweep", action="agent_app.idle_stop", target_type="platform",
                               target_id="agent-apps", detail={"apps": stopped, "idle_minutes": policy.idle_minutes})
    return stopped


@router.post("/agent-apps/sweep", operation_id="release_agent_apps_sweep")
async def sweep(x: Ctx = Depends(require_admin)):
    return {"stopped": await sweep_idle()}


class StageIn(BaseModel):
    stage: str = Field(pattern="^(trial|general)$")
    testers: list[str] = []  # extra groups for trial


@router.put("/agent-apps/{agent_id}/stage", operation_id="release_agent_app_stage")
async def set_stage(agent_id: str, body: StageIn, x: Ctx = Depends(ctx)):
    """시험 공개 = 과제 빌더(+시험 그룹)만 CAN_USE, 정식 공개 = 과제 users 그룹까지 — the app ACL is the source."""
    from databricks.sdk.service.apps import AppAccessControlRequest, AppPermissionLevel

    r = await _row(agent_id, x, need={"owners"})
    k, app = r["project_key"], (r.get("compiled") or {}).get("app_name")
    groups = [f"agt-{k}-owners", f"agt-{k}-developers", *body.testers]
    if body.stage == "general":
        groups.append(f"agt-{k}-users")
    shell_sp = os.environ.get("DATABRICKS_CLIENT_ID")
    acl = [AppAccessControlRequest(group_name=g, permission_level=AppPermissionLevel.CAN_USE) for g in sorted(set(groups))]
    keep = [a for a in await asyncio.to_thread(_app_acl, _w(), app)
            if "CAN_MANAGE" in a["levels"] and not a.get("group_name")]  # owner · shell SP stay
    acl += [AppAccessControlRequest(user_name=a.get("user_name"), service_principal_name=a.get("service_principal_name"),
                                    permission_level=AppPermissionLevel.CAN_MANAGE) for a in keep]
    if shell_sp and not any(a.get("service_principal_name") == shell_sp for a in keep):
        acl.append(AppAccessControlRequest(service_principal_name=shell_sp, permission_level=AppPermissionLevel.CAN_MANAGE))
    await asyncio.to_thread(lambda: _w().apps.set_permissions(app, access_control_list=acl))  # replace
    from platform_core.schema import placements

    async with get_state().engine.begin() as conn:  # hub listing follows the same groups
        await conn.execute(placements.update().where(placements.c.agent_id == r["agent_id"])
                           .values(allowed_groups=sorted(set(groups))))
        await audit.record(conn, actor=x.email, action="agent_app.stage", target_type="agent", target_id=agent_id,
                           project_id=r["project_id"], detail={"stage": body.stage, "groups": sorted(set(groups))})
    return {"stage": body.stage, "groups": sorted(set(groups))}


@router.delete("/agent-apps/{agent_id}/memory", operation_id="release_agent_app_memory_delete")
async def delete_memory(agent_id: str, confirm: str = Body(..., embed=True), x: Ctx = Depends(ctx)):
    """Delete the agent's own memory store — only after memory was turned off and published, with the agent name typed."""
    r = await _row(agent_id, x, need={"owners"})
    c = r.get("compiled") or {}
    if confirm != r["name"]:
        raise Problem(400, "CONFIRM_REQUIRED", "확인을 위해 에이전트 이름을 그대로 입력하세요")
    mem = ((r.get("spec") or {}).get("spec") or {}).get("memory") or {}
    if (mem.get("long_term") or "off") != "off":
        raise Problem(409, "MEMORY_ON", "장기 기억을 끄고 게시한 뒤에 지울 수 있습니다")
    store = f"memory-stores/{c.get('deployment')}-memory"
    try:
        await asyncio.to_thread(lambda: _w().agent_kit.delete_memory_store(store))
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MEMORY_DELETE_FAILED", "기억 저장소를 지우지 못했습니다", str(e)[:300]) from e
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent_app.memory.delete", target_type="agent", target_id=agent_id,
                           project_id=r["project_id"], detail={"store": store})
    return {"ok": True, "store": store}


# ── 게시 요청 · 허브 공식 (T190D · 설계 결정 "허브 = 공식 에이전트" · "공유 · 자기 승인") ─────────────────────────
# 공개 범위 3단계: 나만(게시본 없음 · 미리보기) → 과제 · 팀(게시 요청 → 과제 오너 승인 → 게시 Job 이 에이전트 앱을 만들고
# 과제 그룹에 CAN_USE) → 허브 공식(기준 자동 점검 → 과제 오너 → 관리자 → 허브 목록 · 앱 CAN_USE 에 전사 그룹).
# 자기 요청은 다른 과제 오너 · 관리자가 승인. 요청 · 공식 목록 = hub.publish_requests · hub.official_agents (native 없음 —
# 근거는 migration hub_access_0002), 실제 공개는 native(Apps 권한 · 게시 Job).
import uuid as _uuid  # noqa: E402
from datetime import date  # noqa: E402

from sqlalchemy import update as _update  # noqa: E402
from sqlalchemy.dialects.postgresql import insert as pg_insert  # noqa: E402

from backend.deps import require_builder  # noqa: E402
from backend.errors import forbidden  # noqa: E402
from backend.modules.hub_access import examples_of, official_agents as T_OFF, publish_requests as T_REQ, scope_of  # noqa: E402

OFFICIAL_CRITERIA = {"min_quality": 85, "guardrail_pass": True, "min_intro_chars": 40, "min_example_questions": 3,
                     "owner_required": True, "term_months": 6}
ALL_USERS_GROUP = os.environ.get("AS_ALL_USERS_GROUP", "users")  # 허브 공식 = 전사 계정 그룹 CAN_USE
OPEN = ("pending_owner", "pending_admin")
STATUS_LABEL = {"pending_owner": "과제 오너 승인 대기", "pending_admin": "관리자 승인 대기", "approved": "승인됨",
                "rejected": "반려", "cancelled": "취소"}
GUARD_WORDS = ("safety", "guard", "안전", "가드")


def official_checks(*, crit: dict, score: int | None, gate: dict | None, description: str | None, examples: list[str],
                    team: str | None, contact: str | None, published: bool) -> list[dict]:
    """허브 공식 기준 자동 점검 (목업 offChecks 순서) — 품질 점수 · 필수 채점 기준 · 가드레일 · 소개 · 예시 질문 · 담당자.
    원본: 품질 = MLflow 평가(quality 모듈 게이트), 소개 · 예시 = 게시본 Spec, 담당 = 요청 입력."""
    c = {**OFFICIAL_CRITERIA, **(crit or {})}
    g = gate or {}
    sc = [k for k in (g.get("checks") or []) if str(k.get("check", "")).startswith("scorer:")]
    guard = [k for k in sc if any(w in str(k.get("check", "")).lower() for w in GUARD_WORDS)]
    pct = lambda v: "—" if v is None else f"{round(float(v) * 100)}%"  # noqa: E731
    out = [
        {"id": "published", "label": "과제 · 팀 게시본", "ok": published,
         "detail": "게시본이 있음" if published else "먼저 과제 · 팀으로 게시하세요"},
        {"id": "quality", "label": "품질 점수", "ok": score is not None and score >= c["min_quality"],
         "detail": f"{score}점 · 기준 {c['min_quality']}점 이상 (MLflow 평가)" if score is not None else "평가 전 — 품질 탭 6단계에서 평가를 실행합니다"},
        {"id": "required", "label": "필수 채점 기준", "ok": bool(g.get("evaluated")) and bool(g.get("passed")),
         "detail": (" · ".join(f"{k['check'][7:]} {pct(k.get('value'))}" for k in sc) or "채점 기준 없음") + (" — 통과" if g.get("passed") else " — 미달")
         if g.get("evaluated") else (g.get("reason") or "평가 전")},
        {"id": "guardrail", "label": "가드레일 시험 통과",
         "ok": (not c["guardrail_pass"]) or (bool(guard) and all(k.get("ok") for k in guard)),
         "detail": "기준에서 꺼짐" if not c["guardrail_pass"] else
         (" · ".join(f"{k['check'][7:]} {pct(k.get('value'))}" for k in guard) + (" 모두 통과" if all(k.get("ok") for k in guard) else " — 미달"))
         if guard else "가드레일 시험 기록 없음 — 안전 채점 기준으로 평가하세요"},
        {"id": "intro", "label": "소개 작성", "ok": len((description or "").strip()) >= c["min_intro_chars"],
         "detail": f"{len((description or '').strip())}자 · 기준 {c['min_intro_chars']}자 이상"},
        {"id": "examples", "label": "예시 질문 작성", "ok": len(examples) >= c["min_example_questions"],
         "detail": f"{len(examples)}개 · 기준 {c['min_example_questions']}개 이상"},
        {"id": "owner", "label": "담당자 지정", "ok": (not c["owner_required"]) or bool((team or "").strip() and (contact or "").strip()),
         "detail": f"{team} · {contact}" if (team and contact) else "담당 팀 · 담당자를 지정하세요"},
    ]
    return out


def gate_checks(g: dict | None) -> list[dict]:
    """게시 요청에 남기는 게시 기준 결과 (목업 '게시 기준 결과') — 채점 기준마다 값 · 기준, 회귀 수. 평가 전 = 한 줄."""
    if not g or not g.get("evaluated"):
        return [{"id": "gate", "label": "게시 기준", "ok": True,
                 "detail": (g or {}).get("reason") or "평가 전 — 첫 게시는 평가 없이, 다음 버전부터 평가 결과로 판정"}]
    pct = lambda v: "—" if v is None else f"{round(float(v) * 100)}%"  # noqa: E731
    out = []
    for k in g.get("checks") or []:
        name = str(k.get("check", ""))
        if name.startswith("scorer:"):
            out.append({"id": name, "label": name[7:], "ok": bool(k.get("ok")), "detail": f"{pct(k.get('value'))} (≥{pct(k.get('limit'))})"})
        elif name == "regressions":
            out.append({"id": name, "label": "나빠진 문제", "ok": bool(k.get("ok")), "detail": f"{k.get('value')}개 (≤{k.get('limit')})"})
        else:
            out.append({"id": name, "label": "평가 실행", "ok": bool(k.get("ok")), "detail": str(k.get("value"))})
    return out or [{"id": "gate", "label": "게시 기준", "ok": bool(g.get("passed")), "detail": g.get("reason") or ""}]


INBOX_KIND = {"publish": "publish", "official": "official_publish"}  # 작업함 종류 id (트랙 A 3.3)


async def self_approve_ok(x, kind: str) -> bool:
    """자기 승인 예외 — 공용 판정 ``backend.deps.self_approve_allowed(x, kind)`` (트랙 A: 관리 › 기본값 규칙 켜짐 +
    플랫폼 관리자가 실제로 1명 + 그 관리자 본인). 함수가 없거나 실패하면 막음(기본 = 자기 요청은 다른 사람이 승인)."""
    try:
        from backend.deps import self_approve_allowed
    except ImportError:
        return False
    try:
        return bool(await self_approve_allowed(x, INBOX_KIND.get(kind, kind)))
    except Exception:  # noqa: BLE001 — fail closed
        return False


def approve_block(step: str, *, email: str, is_admin: bool, is_owner: bool, requester: str,
                  self_ok: bool = False) -> str | None:
    """Who may decide this step — None = allowed, else the reason (shown on the disabled button).
    owner 단계: 과제 오너 · 관리자, 자기 요청은 다른 사람. admin 단계: 관리자, 자기 요청은 다른 관리자.
    ``self_ok`` = 공용 자기 승인 예외가 켜짐(단독 관리자 · 사유 필수 — decide 가 사유를 받음)."""
    self_req = email.lower() == (requester or "").lower() and not self_ok
    if step == "pending_owner":
        if not (is_owner or is_admin):
            return "과제 오너 · 관리자가 승인합니다"
        if self_req:
            return "자기 요청은 다른 과제 오너 · 관리자가 승인합니다"
        return None
    if step == "pending_admin":
        if not is_admin:
            return "플랫폼 관리자가 승인합니다"
        if self_req:
            return "자기 요청은 다른 관리자가 승인합니다"
        return None
    return "이미 처리한 요청입니다"


def next_status(kind: str, status: str) -> str:
    """Approve one step: publish = owner → approved, official = owner → admin → approved."""
    if kind == "official" and status == "pending_owner":
        return "pending_admin"
    return "approved"


def approver_text(project: dict, requester: str) -> str:
    owner = project.get("owner_email") or "과제 오너"
    if owner.lower() == (requester or "").lower():
        return "다른 과제 오너 또는 관리자"
    return f"과제 오너 {owner} 님 또는 관리자"


def official_until(since: date, months: int) -> date:
    """Same day ``months`` calendar months later (end of month clamps: 08-31 + 6 → 02-28)."""
    import calendar

    y, m = divmod(since.month - 1 + months, 12)
    y, m = since.year + y, m + 1
    return date(y, m, min(since.day, calendar.monthrange(y, m)[1]))


async def with_self_approve(views: list[dict], x: Ctx, project: dict) -> list[dict]:
    """자기 요청 줄만 공용 자기 승인 규칙으로 다시 판정 — 허용되면 막힘을 풀고 ``self_approve`` (화면: 사유 칸 필수)."""
    roles = project_roles(x, project)
    for v in views:
        if v.pop("is_self", False) and v.get("status") in OPEN and await self_approve_ok(x, v.get("kind") or ""):
            v["block"] = approve_block(v["status"], email=x.email, is_admin=x.is_admin, is_owner="owners" in roles,
                                       requester=v.get("requester") or "", self_ok=True)
            v["self_approve"] = True
    return views


def _req_view(r: dict, x: Ctx | None = None, project: dict | None = None, job: dict | None = None) -> dict:
    out = {k: r.get(k) for k in ("id", "agent_id", "project_key", "kind", "version_id", "semver", "requester", "memo",
                                 "status", "checks", "meta", "owner_by", "owner_at", "admin_by", "admin_at", "decided_by",
                                 "decided_at", "comment", "job_run_id", "created_at")}
    out = {k: (str(v) if isinstance(v, _uuid.UUID) else v) for k, v in out.items()}
    out["status_label"] = STATUS_LABEL.get(r["status"], r["status"])
    if job:
        out["job"] = {"id": str(job["id"]), "state": job.get("state"), "run_id": job.get("run_id"), "error": job.get("error"),
                      "run_url": f"{_host()}/jobs/{job['databricks_job_id']}/runs/{job['run_id']}" if job.get("run_id") else None}
    if x is not None and project is not None and r["status"] in OPEN:
        roles = project_roles(x, project)
        out["block"] = approve_block(r["status"], email=x.email, is_admin=x.is_admin, is_owner="owners" in roles,
                                     requester=r["requester"])
        out["is_self"] = x.email.lower() == (r["requester"] or "").lower()
        out["can_cancel"] = x.email.lower() == r["requester"].lower() or "owners" in roles or x.is_admin
    return out


async def _agent_project(conn, agent_id: str) -> tuple[dict, dict]:
    try:
        a = await repo.get_agent(conn, agent_id)
    except Exception as e:  # noqa: BLE001 — not a uuid
        raise not_found("에이전트") from e
    if a is None:
        raise not_found("에이전트")
    return a, await repo.get_project(conn, a["project_key"])


async def _published_version(conn, agent_id: str) -> dict | None:
    return next((v for v in await repo.versions(conn, agent_id) if v["status"] == "published"), None)


async def _official_inputs(a: dict, pub: dict | None, x: Ctx) -> dict:
    """Score · gate (quality module) + description · example questions of the published spec."""
    score, gate = None, None
    if pub is not None:  # 게시본이 없으면 평가도 없음 (평가는 게시본을 다시 돌림) — 품질 조회를 건너뜀
        try:
            from backend.modules import quality as Q

            gate, ev = await asyncio.gather(Q.gate(str(a["id"]), version_id=None, x=x), Q.evals(str(a["id"]), x=x))
            last = ((ev or {}).get("items") or [None])[0] if isinstance(ev, dict) else None
            from backend.modules.quality_summary import overall_rate

            pr = overall_rate(last) if last else None  # same number as 품질 요약 · 대시보드 (metrics 에 pass_rate 키는 없음)
            score = round(pr * 100) if isinstance(pr, (int, float)) else None
        except Exception:  # noqa: BLE001 — quality module unreadable → "평가 전"
            pass
    spec = (pub or {}).get("spec") or a.get("draft_spec") or {}
    return {"score": score, "gate": gate, "description": a.get("description") or (spec.get("metadata") or {}).get("description"),
            "examples": examples_of(spec, get_state().templates, a.get("template_id"))}


async def _requests_of(conn, agent_id) -> list[dict]:
    return repo.rows((await conn.execute(select(T_REQ).where(T_REQ.c.agent_id == _uuid.UUID(str(agent_id)))
                                         .order_by(desc(T_REQ.c.created_at)).limit(20))).all())


async def _job(conn, jid) -> dict | None:
    return await repo.get_job_run(conn, jid) if jid else None


@router.get("/agents/{agent_id}/publish-state", operation_id="release_publish_state")
async def publish_state(agent_id: str, x: Ctx = Depends(ctx)):
    """게시 탭 한 번에: 공개 범위 · 게시본 · 열린 요청(게시 · 공식) · 공식 기준 점검 · 승인할 사람 · 앱 상태."""
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _agent_project(conn, agent_id)
        roles = project_roles(x, p)
        if not roles:
            raise forbidden("이 과제의 구성원만 게시 상태를 봅니다")
        pub = await _published_version(conn, agent_id)
        reqs = await _requests_of(conn, agent_id)
        off = repo.row((await conn.execute(select(T_OFF).where(T_OFF.c.agent_id == _uuid.UUID(agent_id)))).first())
        jobs = {str(r["job_run_id"]): await _job(conn, r["job_run_id"]) for r in reqs[:5] if r.get("job_run_id")}
    live_off = off if off and off["status"] == "official" else None
    inp = await _official_inputs(a, pub, x)
    meta = (next((r for r in reqs if r["kind"] == "official"), None) or {}).get("meta") or {}
    checks = official_checks(crit={}, score=inp["score"], gate=inp["gate"], description=inp["description"],
                             examples=inp["examples"], team=(live_off or {}).get("team") or meta.get("team"),
                             contact=(live_off or {}).get("contact") or meta.get("contact"), published=bool(pub))
    from backend.modules.hub_access import app_state_of

    is_owner, is_builder = "owners" in roles, bool(roles & {"owners", "developers", "admin"})
    comp = (pub or {}).get("compiled") or {}
    views = await with_self_approve([_req_view(r, x, p, jobs.get(str(r.get("job_run_id")))) for r in reqs], x, p)
    return {"agent_id": agent_id, "project_key": p["key"], "scope": scope_of(bool(pub), live_off),
            "published": {"version_id": str(pub["id"]), "semver": pub["semver"], "at": pub.get("created_at"),
                          "compiled": {k: (pub.get("compiled") or {}).get(k) for k in ("app_name", "app_url", "runtime_kind", "experiment_id")}}
            if pub else None,
            "official": live_off, "official_history": off if off and off["status"] != "official" else None,
            "open_publish": next((v for v in views if v["kind"] == "publish" and v["status"] in OPEN), None),
            "open_official": next((v for v in views if v["kind"] == "official" and v["status"] in OPEN), None),
            "requests": views[:10], "criteria": OFFICIAL_CRITERIA, "checks": checks, "score": inp["score"],
            "gate": inp["gate"], "approver": approver_text(p, x.email), "my_role": sorted(roles),
            "can": {"request_publish": None if is_builder else "만드는 사람 이상이 게시를 요청합니다",
                    "request_official": None if (is_owner or x.is_admin) else "공식 요청 · 갱신 · 내리기는 과제 오너가 합니다",
                    "retire_official": None if (is_owner or x.is_admin) else "과제 오너 · 관리자가 내립니다"},
            "app": await app_state_of(comp) if pub else None,
            "app_acl": await asyncio.to_thread(_app_acl, _w(), comp["app_name"])
            if comp.get("runtime_kind") == "agent_app" and comp.get("app_name") and _w() is not None else []}


class PubReqIn(BaseModel):
    kind: str = Field(pattern="^(publish|official)$")
    version_id: str | None = None
    memo: str | None = Field(default=None, max_length=1000)
    team: str | None = Field(default=None, max_length=80)
    contact: str | None = Field(default=None, max_length=200)
    months: int = Field(default=6, ge=1, le=24)
    emergency: bool = False


@router.post("/agents/{agent_id}/requests", status_code=201, operation_id="release_request")
async def create_request(agent_id: str, body: PubReqIn, x: Ctx = Depends(ctx)):
    """게시 요청(과제 · 팀 공개 / 새 버전) · 허브 공식 요청. 공식 요청은 기준을 모두 통과해야 보낼 수 있음."""
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _agent_project(conn, agent_id)
        roles = project_roles(x, p)
        vs = await repo.versions(conn, agent_id)
        pub = next((v for v in vs if v["status"] == "published"), None)
        open_ = [r for r in await _requests_of(conn, agent_id) if r["kind"] == body.kind and r["status"] in OPEN]
        off = repo.row((await conn.execute(select(T_OFF).where(T_OFF.c.agent_id == _uuid.UUID(agent_id)))).first())
    if open_:
        raise Problem(409, "REQUEST_OPEN", "이미 승인을 기다리는 요청이 있습니다", request=_req_view(open_[0]))
    checks: list[dict] = []
    meta: dict = {}
    v = None
    if body.kind == "publish":
        require_builder(x, p)
        v = next((v for v in vs if v["id"] == body.version_id), None) if body.version_id else (vs[0] if vs else None)
        if v is None:
            raise Problem(409, "NO_VERSION", "먼저 버전을 만드세요", "게시 탭 › 지금 초안으로 버전 만들기")
        if v["status"] == "published":
            raise Problem(409, "ALREADY_PUBLISHED", f"{v['semver']} 는 이미 게시본입니다")
        from backend.modules.builder import quality_gate

        g = await quality_gate(agent_id, v["id"], x)
        if g and g.get("evaluated") and not g.get("passed") and not body.emergency:
            raise Problem(409, "QUALITY_GATE", "게시 기준 미달 — 품질 탭에서 고친 뒤 요청하세요", g.get("reason") or "", gate=g)
        checks = gate_checks(g)
        meta = {"emergency": body.emergency, "scope_from": scope_of(bool(pub), off if off and off["status"] == "official" else None)}
    else:
        if not ("owners" in roles or x.is_admin):
            raise forbidden("공식 요청은 과제 오너가 합니다")
        if off and off["status"] == "official":
            raise Problem(409, "ALREADY_OFFICIAL", "이미 허브 공식 에이전트입니다")
        if not pub:
            raise Problem(409, "NOT_PUBLISHED", "먼저 과제 · 팀으로 게시하세요")
        v = pub
        inp = await _official_inputs(a, pub, x)
        checks = official_checks(crit={}, score=inp["score"], gate=inp["gate"], description=inp["description"],
                                 examples=inp["examples"], team=body.team, contact=body.contact, published=True)
        bad = [c for c in checks if not c["ok"]]
        if bad:
            raise Problem(409, "OFFICIAL_CRITERIA", "공식 기준을 모두 통과해야 요청할 수 있습니다",
                          " · ".join(f"{c['label']}: {c['detail']}" for c in bad), checks=checks)
        meta = {"team": body.team, "contact": body.contact, "months": body.months}
    rid = _uuid.uuid4()
    async with st.engine.begin() as conn:
        await conn.execute(T_REQ.insert().values(
            id=rid, agent_id=_uuid.UUID(agent_id), project_key=p["key"], kind=body.kind,
            version_id=_uuid.UUID(str(v["id"])) if v else None, semver=v["semver"] if v else None, requester=x.email,
            memo=body.memo, status="pending_admin" if body.emergency else "pending_owner", checks=checks, meta=meta))
        await audit.record(conn, actor=x.email, action=f"release.request.{body.kind}", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"request_id": str(rid), "semver": v["semver"] if v else None,
                                                       "emergency": body.emergency})
        r = repo.row((await conn.execute(select(T_REQ).where(T_REQ.c.id == rid))).first())
    return {"request": _req_view(r, x, p), "approver": approver_text(p, x.email)}


async def _load_req(conn, rid: str) -> dict:
    try:
        r = repo.row((await conn.execute(select(T_REQ).where(T_REQ.c.id == _uuid.UUID(rid)))).first())
    except ValueError as e:
        raise not_found("게시 요청") from e
    if r is None:
        raise not_found("게시 요청")
    return r


@router.get("/requests/{rid}", operation_id="release_request_get")
async def get_request(rid: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        r = await _load_req(conn, rid)
        p = await repo.get_project(conn, r["project_key"])
        job = await _job(conn, r.get("job_run_id"))
    if not (project_roles(x, p) or x.email.lower() == r["requester"].lower()):
        raise forbidden()
    return (await with_self_approve([_req_view(r, x, p, job)], x, p))[0]


class PubDecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=1000)


def _set_official_acl(app: str | None, groups: list[str], add_all: bool) -> dict:
    """허브 공식 = 앱 CAN_USE 에 전사 그룹 더하기 / 내리기 = 빼기 (Apps 권한 API, 셸 SP 가 앱 CAN_MANAGE).
    ``AS_OFFICIAL_ACL=0`` (로컬 시험) → skipped and reported."""
    if not app:
        return {"applied": False, "reason": "no app"}
    if os.environ.get("AS_OFFICIAL_ACL", "1") == "0":
        return {"applied": False, "reason": "AS_OFFICIAL_ACL=0", "groups": groups, "all_users": add_all}
    from databricks.sdk.service.apps import AppAccessControlRequest, AppPermissionLevel

    w = _w()
    if add_all:  # PATCH = additive (the publish Job also only adds) — nothing else on the ACL changes
        w.apps.update_permissions(app, access_control_list=[
            AppAccessControlRequest(group_name=ALL_USERS_GROUP, permission_level=AppPermissionLevel.CAN_USE)])
        return {"applied": True, "all_users": True}
    cur = _app_acl(w, app)  # remove = replace the direct ACL without the all-users group
    acl = []
    for a in cur:
        if a.get("group_name") == ALL_USERS_GROUP:
            continue
        lvl = "CAN_MANAGE" if "CAN_MANAGE" in a["levels"] else "CAN_USE" if "CAN_USE" in a["levels"] else None
        if lvl:
            acl.append(AppAccessControlRequest(group_name=a.get("group_name"), user_name=a.get("user_name"),
                                               service_principal_name=a.get("service_principal_name"),
                                               permission_level=AppPermissionLevel(lvl)))
    w.apps.set_permissions(app, access_control_list=acl)
    return {"applied": True, "all_users": add_all}


async def _apply_official(conn, r: dict, p: dict, approver: str, *, on: bool, reason: str | None = None) -> dict:
    """공식 켜기 · 끄기: official_agents 행 + 허브 배치 allowed_groups(전사 그룹) + 에이전트 앱 CAN_USE."""
    from platform_core.schema import placements

    aid = _uuid.UUID(str(r["agent_id"]))
    groups = [f"agt-{p['key']}-{k}" for k in ("owners", "developers", "users")]
    if on:
        meta = r.get("meta") or {}
        since = date.today()
        stmt = pg_insert(T_OFF).values(agent_id=aid, status="official", team=meta.get("team") or p["name"],
                                       contact=meta.get("contact"), since=since,
                                       until=official_until(since, int(meta.get("months") or OFFICIAL_CRITERIA["term_months"])),
                                       request_id=_uuid.UUID(str(r["id"])), approved_by=approver, updated_at=repo.now())
        await conn.execute(stmt.on_conflict_do_update(index_elements=["agent_id"], set_={
            "status": "official", "team": stmt.excluded.team, "contact": stmt.excluded.contact, "since": since,
            "until": stmt.excluded.until, "request_id": stmt.excluded.request_id, "approved_by": approver,
            "retired_by": None, "retired_at": None, "retire_reason": None, "updated_at": repo.now()}))
    else:
        await conn.execute(_update(T_OFF).where(T_OFF.c.agent_id == aid).values(
            status="retired", retired_by=approver, retired_at=repo.now(), retire_reason=reason, updated_at=repo.now()))
    await conn.execute(_update(placements).where(placements.c.agent_id == aid)
                       .values(allowed_groups=groups + ([ALL_USERS_GROUP] if on else [])))
    pub = await _published_version(conn, str(aid))
    app = ((pub or {}).get("compiled") or {}).get("app_name") if pub and (pub.get("compiled") or {}).get("runtime_kind") == "agent_app" else None
    try:
        acl = await asyncio.to_thread(_set_official_acl, app, groups, on)
    except Exception as e:  # noqa: BLE001 — row stays; the ACL step is retried by 다시 게시 / reported
        acl = {"applied": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    return acl



@router.post("/requests/{rid}/decide", operation_id="release_request_decide")
async def decide_request(rid: str, body: PubDecideIn, x: Ctx = Depends(ctx)):
    """승인 · 반려. 게시 요청 승인 = 게시 Job 실행(에이전트 앱 생성 · 갱신, 멱등 키 = 요청 id).
    공식 요청 = 과제 오너 승인 → 관리자 승인 → 공식 목록 · 앱 CAN_USE 전사."""
    st = get_state()
    async with st.engine.connect() as conn:
        r = await _load_req(conn, rid)
        p = await repo.get_project(conn, r["project_key"])
    roles = project_roles(x, p)
    if r["status"] not in OPEN:
        raise Problem(409, "ALREADY_DECIDED", "이미 처리한 요청입니다", current=r["status"])
    is_self = x.email.lower() == (r["requester"] or "").lower()
    self_ok = is_self and await self_approve_ok(x, r["kind"])
    why = approve_block(r["status"], email=x.email, is_admin=x.is_admin, is_owner="owners" in roles, requester=r["requester"],
                        self_ok=self_ok)
    if why:
        raise forbidden(why)
    self_audit: dict = {}
    if self_ok:  # 사유 필수 · 감사 표시 = 공용 함수 (400 SELF_APPROVE_REASON)
        from backend.deps import check_self_approve

        self_audit = await check_self_approve(x, INBOX_KIND.get(r["kind"], r["kind"]), r["requester"], body.comment)
    step = "owner" if r["status"] == "pending_owner" else "admin"
    stamp = {f"{step}_by": x.email, f"{step}_at": repo.now(), "updated_at": repo.now()}
    if body.decision == "reject":
        if not (body.comment or "").strip():
            raise Problem(400, "REASON_REQUIRED", "반려 사유를 적어 주세요")
        async with st.engine.begin() as conn:
            await conn.execute(_update(T_REQ).where(T_REQ.c.id == _uuid.UUID(rid)).values(
                status="rejected", decided_by=x.email, decided_at=repo.now(), comment=body.comment, **stamp))
            await audit.record(conn, actor=x.email, action=f"release.{r['kind']}.reject", target_type="agent",
                               target_id=str(r["agent_id"]), project_id=p["id"], detail={"request_id": rid, "step": step})
        async with st.engine.connect() as conn:
            return (await with_self_approve([_req_view(await _load_req(conn, rid), x, p)], x, p))[0]
    nxt = next_status(r["kind"], r["status"])
    extra: dict = {}
    if nxt == "approved" and r["kind"] == "publish":
        from backend.modules.builder import PublishIn, publish as b_publish

        res = await b_publish(str(r["agent_id"]), PublishIn(version_id=str(r["version_id"]) if r.get("version_id") else None,
                                                            override_gate=bool((r.get("meta") or {}).get("emergency")) and x.is_admin),
                              x=x, idempotency_key=f"pubreq:{rid}")
        extra = {"job_run_id": _uuid.UUID(str(res["job_run"]))}
    async with st.engine.begin() as conn:
        await conn.execute(_update(T_REQ).where(T_REQ.c.id == _uuid.UUID(rid)).values(
            status=nxt, comment=body.comment, **({"decided_by": x.email, "decided_at": repo.now()} if nxt == "approved" else {}),
            **stamp, **extra))
        acl = None
        if nxt == "approved" and r["kind"] == "official":
            acl = await _apply_official(conn, r, p, x.email, on=True)
        await audit.record(conn, actor=x.email, action=f"release.{r['kind']}.approve", target_type="agent",
                           target_id=str(r["agent_id"]), project_id=p["id"], detail={"request_id": rid, "step": step,
                                                                                      "next": nxt, "acl": acl,
                                                                                      **self_audit})
    async with st.engine.connect() as conn:
        out = (await with_self_approve([_req_view(await _load_req(conn, rid), x, p, await _job(conn, extra.get("job_run_id")))], x, p))[0]
    out["acl"] = acl
    return out


@router.post("/requests/{rid}/cancel", operation_id="release_request_cancel")
async def cancel_request(rid: str, x: Ctx = Depends(ctx)):
    """요청한 사람 · 과제 오너 · 관리자가 열린 요청을 취소 (초안 · 게시본은 그대로)."""
    st = get_state()
    async with st.engine.connect() as conn:
        r = await _load_req(conn, rid)
        p = await repo.get_project(conn, r["project_key"])
    if r["status"] not in OPEN:
        raise Problem(409, "ALREADY_DECIDED", "이미 처리한 요청입니다", current=r["status"])
    if not (x.email.lower() == r["requester"].lower() or "owners" in project_roles(x, p) or x.is_admin):
        raise forbidden("요청한 사람 · 과제 오너만 취소합니다")
    async with st.engine.begin() as conn:
        await conn.execute(_update(T_REQ).where(T_REQ.c.id == _uuid.UUID(rid)).values(
            status="cancelled", decided_by=x.email, decided_at=repo.now(), updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action=f"release.{r['kind']}.cancel", target_type="agent",
                           target_id=str(r["agent_id"]), project_id=p["id"], detail={"request_id": rid})
    return {"ok": True, "status": "cancelled"}


class RetireIn(BaseModel):
    reason: str = Field(min_length=2, max_length=500)


@router.post("/agents/{agent_id}/official/retire", operation_id="release_official_retire")
async def retire_official(agent_id: str, body: RetireIn, x: Ctx = Depends(ctx)):
    """공식 내리기 — 관리자 · 과제 오너. 허브에서 빠지고 과제 · 팀 범위(과제 그룹 CAN_USE)로 남음."""
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _agent_project(conn, agent_id)
        off = repo.row((await conn.execute(select(T_OFF).where(T_OFF.c.agent_id == _uuid.UUID(agent_id)))).first())
    if not ("owners" in project_roles(x, p) or x.is_admin):
        raise forbidden("과제 오너 · 관리자가 내립니다")
    if not off or off["status"] != "official":
        raise Problem(409, "NOT_OFFICIAL", "허브 공식 에이전트가 아닙니다")
    async with st.engine.begin() as conn:
        acl = await _apply_official(conn, {"agent_id": agent_id, "id": off.get("request_id")}, p, x.email, on=False,
                                    reason=body.reason)
        await audit.record(conn, actor=x.email, action="release.official.retire", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"reason": body.reason, "acl": acl})
    return {"ok": True, "scope": "team", "acl": acl}


@router.get("/official", operation_id="release_official_list")
async def official_list(x: Ctx = Depends(ctx)):
    """허브 공식 에이전트 목록 (관리 콘솔 › 공식 에이전트 · 허브) — 담당 · 기간 · 승인자."""
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(T_OFF).order_by(desc(T_OFF.c.updated_at)))).all())
        names = {}
        for r in rows_:
            ag = await repo.get_agent(conn, r["agent_id"])
            names[str(r["agent_id"])] = (ag or {}).get("display_name")
    return {"items": [r | {"display_name": names.get(str(r["agent_id"]))} for r in rows_], "criteria": OFFICIAL_CRITERIA}


async def requests_for_inbox(x: Ctx, *, mine: bool) -> list[dict]:
    """작업함 연결점 (트랙 A inbox.py): mine=False → 내가 결정할 수 있는 열린 요청, mine=True → 내가 보낸 요청."""
    st = get_state()
    q = select(T_REQ).order_by(desc(T_REQ.c.created_at)).limit(200)
    q = q.where(T_REQ.c.requester == x.email) if mine else q.where(T_REQ.c.status.in_(OPEN))
    async with st.engine.connect() as conn:
        rs = repo.rows((await conn.execute(q)).all())
        projects_ = {p["key"]: p for p in await repo.list_projects(conn)}
        names = {}
        for r in rs:
            if str(r["agent_id"]) not in names:
                ag = await repo.get_agent(conn, r["agent_id"])
                names[str(r["agent_id"])] = (ag or {}).get("display_name") or "에이전트"
    out = []
    for r in rs:
        p = projects_.get(r["project_key"])
        if p is None:
            continue
        v = (await with_self_approve([_req_view(r, x, p)], x, p))[0]
        if not mine and v.get("block"):
            continue
        sub = "approve" if r["kind"] == "publish" else "official"
        out.append(v | {"agent_display_name": names[str(r["agent_id"])], "project_name": p.get("name"),
                        "kind_label": "게시 승인" if r["kind"] == "publish" else "공식 게시 승인",
                        "to": f"/agents/{r['agent_id']}/publish/{sub}"})
    return out[:30]


@router.get("/requests", operation_id="release_requests")
async def list_requests_api(scope: str = "todo", x: Ctx = Depends(ctx)):
    return {"items": await requests_for_inbox(x, mine=scope == "mine")}
