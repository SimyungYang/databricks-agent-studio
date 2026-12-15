"""/api/console — project registration · approvals inbox · provisioning state · traces & feedback."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_admin
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/console", tags=["console"])

KEY_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")
DATA_CLASSES = ("public", "internal", "confidential", "restricted")


class ProjectIn(BaseModel):
    key: str = Field(description="과제 키 — 소문자 · 숫자 · 하이픈 3~32자")
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=2000)
    owner_email: str | None = None
    data_class: str = "internal"


def validate_project(p: ProjectIn) -> None:
    if not KEY_RE.match(p.key):
        raise Problem(400, "INVALID_KEY", "과제 키 형식이 올바르지 않습니다", "소문자로 시작, 소문자 · 숫자 · 하이픈 3~32자")
    if p.data_class not in DATA_CLASSES:
        raise Problem(400, "INVALID_DATA_CLASS", "데이터 등급이 올바르지 않습니다", "/".join(DATA_CLASSES))


@router.get("/projects", operation_id="console_projects")
async def list_projects(x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        ps = await repo.list_projects(conn)
    return {"items": [p | {"roles": sorted(project_roles(x, p))} for p in ps
                      if x.is_admin or project_roles(x, p)]}


@router.post("/projects", status_code=201, operation_id="console_create_project")
async def create_project(body: ProjectIn, x: Ctx = Depends(ctx)):
    validate_project(body)
    owner = (body.owner_email or x.email).strip()
    if owner.lower() != x.email.lower() and not x.is_admin:
        raise forbidden("다른 사람을 오너로 등록하려면 관리자 권한이 필요합니다")
    st = get_state()
    async with st.engine.begin() as conn:
        if await repo.get_project(conn, body.key):
            raise Problem(409, "PROJECT_EXISTS", "같은 키의 과제가 이미 있습니다", body.key)
        p = await repo.create_project(conn, key=body.key, name=body.name, purpose=body.purpose, owner_email=owner,
                                      data_class=body.data_class, created_by=x.email,
                                      approver_group=st.settings.admin_group)
        await audit.record(conn, actor=x.email, action="project.register", target_type="project",
                           target_id=body.key, project_id=p["id"], detail={"data_class": body.data_class})
    return p


@router.get("/projects/{key}", operation_id="console_project")
async def get_project(key: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, key)
        if p is None:
            raise not_found("과제")
        if not (x.is_admin or project_roles(x, p)):
            raise forbidden()
        approval = await repo.project_approval(conn, p["id"])
        job = await repo.latest_job_for(conn, "project", p["id"])
        resources = await repo.project_resources(conn, p["id"])
        history = await repo.provisioning_history(conn, p["id"])
        agents = await repo.list_agents(conn, [p["id"]])
    return {"project": p, "roles": sorted(project_roles(x, p)), "approval": approval,
            "job": job and {k: job[k] for k in ("id", "state", "run_id", "error", "finished_at")},
            "resources": resources, "provisioning_runs": history,
            "agents": [{k: a[k] for k in ("id", "name", "display_name", "hub_status", "experiment_id")} for a in agents]}


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    purpose: str | None = Field(default=None, min_length=1, max_length=2000)


@router.put("/projects/{key}", operation_id="console_update_project")
async def update_project(key: str, body: ProjectPatch, x: Ctx = Depends(ctx)):
    """Display name · purpose (app-owned: Databricks has no project-purpose record — native-audit N01 keeps these)."""
    from sqlalchemy import update

    from platform_core.schema import projects

    vals = {k: v.strip() for k, v in body.model_dump().items() if v is not None and v.strip()}
    if not vals:
        raise Problem(400, "NOTHING_TO_UPDATE", "바꿀 이름이나 목적을 쓰세요")
    st = get_state()
    async with st.engine.begin() as conn:
        p = await repo.get_project(conn, key)
        if p is None:
            raise not_found("과제")
        if not (x.is_admin or project_roles(x, p) & {"owners"}):
            raise forbidden("과제 오너만 바꿀 수 있습니다")
        await conn.execute(update(projects).where(projects.c.id == p["id"]).values(**vals, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="project.update", target_type="project", target_id=key,
                           project_id=p["id"], detail={k: {"from": p.get(k), "to": v} for k, v in vals.items()})
        fresh = await repo.get_project(conn, key)
    return fresh


@router.get("/approvals", operation_id="console_approvals")
async def approvals(x: Ctx = Depends(require_admin)):
    async with get_state().engine.connect() as conn:
        return {"items": await repo.pending_approvals(conn)}


@router.get("/agents/{agent_id}/turns", operation_id="console_agent_turns")
async def agent_turns(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project(conn, a["project_key"])
        if not (x.is_admin or project_roles(x, p) & {"owners", "developers"}):
            raise forbidden("과제 오너 · 개발자만 볼 수 있습니다")
        turns = await repo.agent_turns(conn, agent_id)
        stats = await repo.turn_stats(conn, agent_id)
    return {"agent": {k: a[k] for k in ("id", "name", "display_name", "experiment_id", "project_key")},
            "stats": stats, "items": turns,
            "experiment_url": f"{_host()}/ml/experiments/{a['experiment_id']}/traces" if a.get("experiment_id") else None}


def _host() -> str:
    import os

    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


def summarize_trace(t) -> dict[str, Any]:
    info = t.info
    spans = []
    for s in (getattr(t.data, "spans", None) or [])[:200]:
        dur = None
        if getattr(s, "end_time_ns", None) and getattr(s, "start_time_ns", None):
            dur = round((s.end_time_ns - s.start_time_ns) / 1e6, 1)
        spans.append({"name": s.name, "type": str(getattr(s, "span_type", "")), "ms": dur,
                      "parent": getattr(s, "parent_id", None), "status": str(getattr(getattr(s, "status", None),
                                                                                   "status_code", ""))})
    assessments = []
    for a in getattr(info, "assessments", None) or []:
        fb = getattr(a, "feedback", None)
        src = getattr(a, "source", None)
        assessments.append({"name": a.name, "value": getattr(fb, "value", None) if fb else None,
                            "rationale": getattr(a, "rationale", None),
                            "source_type": str(getattr(src, "source_type", "")),
                            "source_id": getattr(src, "source_id", None)})
    return {"trace_id": info.trace_id, "state": str(getattr(info, "state", "")),
            "execution_ms": getattr(info, "execution_duration", None),
            "tags": {k: v for k, v in (info.tags or {}).items() if k.startswith("agent_studio.")},
            "user": (info.trace_metadata or {}).get("mlflow.trace.user"),
            "session": (info.trace_metadata or {}).get("mlflow.trace.session"),
            "spans": spans, "assessments": assessments}


@router.get("/traces/{trace_id}", operation_id="console_trace")
async def trace(trace_id: str, x: Ctx = Depends(ctx)):
    """Trace + feedback summary read with the shell SP (experiment CAN_READ, granted by agent_publish)."""
    st = get_state()
    async with st.engine.connect() as conn:
        from sqlalchemy import select

        from platform_core.schema import chat_turns

        t_row = repo.row((await conn.execute(select(chat_turns).where(chat_turns.c.trace_id == trace_id))).first())
        if t_row is None:
            raise not_found("트레이스")
        a = await repo.get_agent(conn, t_row["agent_id"])
        p = await repo.get_project(conn, a["project_key"])
    if not (x.is_admin or t_row["user_email"].lower() == x.email.lower()
            or project_roles(x, p) & {"owners", "developers"}):
        raise forbidden()
    if st.trace_reader is None:
        raise Problem(503, "TRACE_READER_OFF", "트레이스 조회가 꺼져 있습니다")
    try:
        t = await asyncio.to_thread(st.trace_reader, trace_id)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "TRACE_READ_FAILED", "트레이스를 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    if t is None:
        raise Problem(404, "TRACE_NOT_READY", "트레이스가 아직 기록되지 않았습니다 — 잠시 후 다시 시도하세요")
    return summarize_trace(t) | {"turn": t_row}


# ═══════════════════════════════════════════════════════════════════════════════
# 과제 › 비용 — read with the caller's own permissions from Databricks system tables (no app copy of costs)
#   spend  = system.billing.usage (service tag agent_studio_project or the project model service) × list_prices
#   tokens = system.ai_gateway.usage (same service; agent = request tag agent_studio_agent when the harness sends it)
#   budget = account budget (live when the shell has account credentials) else the requested budget, unapplied
# ═══════════════════════════════════════════════════════════════════════════════
COST_TAG = "agent_studio_project"

BILLING_SQL = """
  SELECT u.usage_date AS day, u.billing_origin_product AS product,
         sum(u.usage_quantity) AS dbu,
         sum(u.usage_quantity * coalesce(p.pricing.effective_list.default, p.pricing.default, 0)) AS usd
    FROM system.billing.usage u
    LEFT JOIN system.billing.list_prices p
      ON u.sku_name = p.sku_name AND u.cloud = p.cloud AND u.usage_start_time >= p.price_start_time
     AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
   WHERE u.usage_date >= least(current_date() - CAST(:days AS INT), date_trunc('MONTH', current_date()))
     AND (u.custom_tags[:tag] = :key OR u.usage_metadata.ai_gateway.endpoint_name = :svc)
   GROUP BY 1, 2 ORDER BY 1, 2"""

GATEWAY_SQL = """
  SELECT date(event_time) AS day, coalesce(destination_model, destination_name) AS model, requester,
         coalesce(request_tags['agent_studio_agent'], '') AS agent, count(*) AS requests,
         sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, sum(total_tokens) AS total_tokens
    FROM system.ai_gateway.usage
   WHERE event_time >= current_timestamp() - make_interval(0, 0, 0, CAST(:days AS INT))
     AND (endpoint_name = :svc OR service_tags[:tag] = :key)
   GROUP BY 1, 2, 3, 4"""


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def summarize_costs(billing: list[dict], gateway: list[dict], *, days: int, today: str, budget: dict | None) -> dict:
    """Pure: system-table rows → screen shape (unit-tested)."""
    from collections import defaultdict
    from datetime import date, timedelta

    start = (date.fromisoformat(today) - timedelta(days=days)).isoformat()
    month = today[:8] + "01"
    in_win = [r for r in billing if str(r["day"]) >= start]
    by_day: dict[str, float] = defaultdict(float)
    by_product: dict[str, float] = defaultdict(float)
    for r in in_win:
        by_day[str(r["day"])] += _num(r["usd"])
        by_product[r["product"] or "?"] += _num(r["usd"])
    mtd = round(sum(_num(r["usd"]) for r in billing if str(r["day"]) >= month), 4)

    def group(key: str) -> list[dict]:
        acc: dict[str, dict] = defaultdict(lambda: {"requests": 0, "total_tokens": 0, "input_tokens": 0,
                                                    "output_tokens": 0})
        for r in gateway:
            a = acc[r.get(key) or ""]
            for k in a:
                a[k] += int(_num(r.get(k)))
        return sorted(({key: k, **v} for k, v in acc.items()), key=lambda d: -d["total_tokens"])

    tok_day: dict[str, int] = defaultdict(int)
    for r in gateway:
        tok_day[str(r["day"])] += int(_num(r.get("total_tokens")))
    limit = (budget or {}).get("monthly_usd")
    return {"days": days, "total_usd": round(sum(by_day.values()), 4), "month_to_date_usd": mtd,
            "by_day": [{"day": d, "usd": round(by_day.get(d, 0.0), 4), "total_tokens": tok_day.get(d, 0)}
                       for d in sorted(set(by_day) | set(tok_day))],
            "by_product": [{"product": k, "usd": round(v, 4)} for k, v in sorted(by_product.items(), key=lambda kv: -kv[1])],
            "by_model": group("model"), "by_user": group("requester"),
            "by_agent": [a for a in group("agent") if a["agent"]],
            "agent_attribution": any(r.get("agent") for r in gateway),
            "budget": budget and {**budget, "used_pct": round(mtd * 100 / limit, 1) if limit else None}}


@router.get("/projects/{key}/costs", operation_id="console_project_costs")
async def project_costs(key: str, days: int = 30, x: Ctx = Depends(ctx)):
    from datetime import date

    from backend.modules import policy as policy_mod
    from backend.modules.ops import _run_sql
    from platform_core.identity import user_client_from

    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, key)
        if p is None:
            raise not_found("과제")
        if not (x.is_admin or project_roles(x, p) & {"owners", "developers"}):
            raise forbidden("과제 오너 · 개발자만 비용을 볼 수 있습니다")
        desired = await policy_mod._desired(conn, p)
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    days = max(1, min(days, 90))
    svc = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.llm"
    params = [{"name": "days", "value": str(days)}, {"name": "tag", "value": COST_TAG}, {"name": "key", "value": p["key"]},
              {"name": "svc", "value": svc}]
    w = user_client_from(x.caller)
    try:
        billing, gateway = await asyncio.gather(
            asyncio.to_thread(_run_sql, w, st.settings.warehouse_id, BILLING_SQL, params),
            asyncio.to_thread(_run_sql, w, st.settings.warehouse_id, GATEWAY_SQL, params))
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "COST_QUERY_FAILED", "비용을 조회하지 못했습니다 — 시스템 표 조회 권한을 확인하세요",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    try:
        budget = await asyncio.to_thread(policy_mod._account_budget, p["key"])
    except Exception:  # noqa: BLE001
        budget = None
    if budget is None and desired["want"].get("budget"):
        last = (desired["last_result"] or {}).get("budget") or {}
        budget = {**desired["want"]["budget"], "applied": False, "state": last.get("state") or "requested"}
    out = summarize_costs(billing, gateway, days=days, today=date.today().isoformat(), budget=budget)
    return out | {"project_key": p["key"], "service": svc,
                  "sources": ["system.billing.usage", "system.billing.list_prices", "system.ai_gateway.usage"],
                  "note": "시스템 표는 몇 시간 늦게 채워집니다. 예산 차단 · 알림은 Unity Gateway 가 거의 실시간으로 판단합니다",
                  "links": {"gateway_usage": f"{_host()}/ml/ai-gateway",
                            "budgets": "https://accounts.cloud.databricks.com/usage/budgets"}}


# ═══════════════════════════════════════════════════════════════════════════════
# 과제 › 자원 — live state from Databricks (N05). provisioned_resources is the Job's report; this reads the originals.
# ═══════════════════════════════════════════════════════════════════════════════
def live_resources(w, catalog: str, schema: str, key: str) -> list[dict]:
    """Groups (account, via the workspace IAM proxy) · schema · volumes · model service — exists or not, right now."""
    from databricks.sdk.errors import NotFound, PermissionDenied, ResourceDoesNotExist

    out: list[dict] = []

    def probe(kind: str, name: str, fn) -> None:
        try:
            detail = fn() or {}
            out.append({"kind": kind, "name": name, "exists": True, **detail})
        except (NotFound, ResourceDoesNotExist):
            out.append({"kind": kind, "name": name, "exists": False})
        except PermissionDenied as e:
            out.append({"kind": kind, "name": name, "exists": None, "error": f"권한 없음: {str(e)[:120]}"})
        except Exception as e:  # noqa: BLE001
            out.append({"kind": kind, "name": name, "exists": None, "error": f"{type(e).__name__}: {str(e)[:120]}"})

    for role in ("owners", "developers", "users"):
        g = f"agt-{key}-{role}"

        def grp(g=g):
            r = w.api_client.do("GET", "/api/2.0/identity/groups", query={"filter": f'group_name eq "{g}"', "page_size": 50})
            hit = [x for x in (r or {}).get("groups") or [] if x.get("group_name") == g]
            if not hit:
                raise NotFound(g)
            return {"id": str(hit[0]["group_id"])}
        probe("group", g, grp)
    full = f"{catalog}.{schema}"
    probe("schema", full, lambda: {"owner": w.schemas.get(full).owner})
    for v in ("knowledge", "artifacts"):
        probe("volume", f"{full}.{v}", lambda v=v: {"owner": w.volumes.read(f"{full}.{v}").owner})
    probe("model_service", f"{full}.llm",
          lambda: {"owner": (w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}.llm") or {})
                   .get("effective_owner")})
    return out


@router.get("/projects/{key}/resources/live", operation_id="console_project_resources_live")
async def project_resources_live(key: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    if not (x.is_admin or project_roles(x, p)):
        raise forbidden()
    from backend.modules.policy import _reader

    items = await asyncio.to_thread(live_resources, _reader(x), st.settings.catalog, st.settings.project_schema(key), key)
    missing = [i for i in items if i["exists"] is False]
    return {"items": items, "missing": len(missing), "source": "Databricks (IAM · Unity Catalog · Unity Gateway)",
            "hint": "없는 자원이 있으면 과제 › 정책에서 '다시 적용'으로 프로비저너를 다시 돌리세요" if missing else None}
