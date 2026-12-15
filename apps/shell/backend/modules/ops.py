"""/api/ops — 운영: 비용 (system.ai_gateway.usage via SQL warehouse, caller's token) · 감사 (core.audit_events)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem
from backend.state import get_state
from platform_core.identity import user_client_from
from platform_core.schema import audit_events, projects

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/audit", operation_id="ops_audit")
async def audit_log(project: str | None = None, action: str | None = None, limit: int = 200, x: Ctx = Depends(ctx)):
    st = get_state()
    q = (select(audit_events, projects.c.key.label("project_key")).outerjoin(projects, projects.c.id == audit_events.c.project_id)
         .order_by(desc(audit_events.c.at)).limit(min(max(limit, 1), 500)))
    if action:
        q = q.where(audit_events.c.action.like(f"{action}%"))
    async with st.engine.connect() as conn:
        rows = repo.rows((await conn.execute(q)).all())
        prj = {p["key"]: p for p in await repo.list_projects(conn)}
    out = []
    for r in rows:
        pk = r.get("project_key")
        if project and pk != project:
            continue
        if x.is_admin or r["actor"].lower() == x.email.lower() or (pk and project_roles(x, prj[pk]) & {"owners"}):
            out.append(r)
    return {"items": out}


def _run_sql(w, warehouse_id: str, sql: str, params: list[dict], timeout_s: float = 110) -> list[dict]:
    """Statement Execution API — waits up to 50 s inline, then polls (large system tables take longer)."""
    import time as _t

    from databricks.sdk.service.sql import StatementParameterListItem

    r = w.statement_execution.execute_statement(
        statement=sql, warehouse_id=warehouse_id, wait_timeout="50s",
        parameters=[StatementParameterListItem(name=p["name"], value=p["value"]) for p in params])
    deadline = _t.monotonic() + timeout_s - 50
    while r.status and r.status.state and r.status.state.value in ("PENDING", "RUNNING") and _t.monotonic() < deadline:
        _t.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    state = r.status.state.value if r.status and r.status.state else "UNKNOWN"
    if state != "SUCCEEDED":
        if state in ("PENDING", "RUNNING"):
            try:
                w.statement_execution.cancel_execution(r.statement_id)
            except Exception:  # noqa: BLE001
                pass
            raise RuntimeError("조회 시간이 초과되었습니다 — 기간을 줄여 다시 시도하세요")
        raise RuntimeError(f"{state}: {getattr(r.status.error, 'message', '')}")
    cols = [c.name for c in (r.manifest.schema.columns or [])] if r.manifest and r.manifest.schema else []
    return [dict(zip(cols, row)) for row in ((r.result.data_array if r.result else None) or [])]


@router.get("/costs", operation_id="ops_costs")
async def costs(days: int = 7, project: str | None = None, x: Ctx = Depends(ctx)):
    """Token usage per project model service from ``system.ai_gateway.usage`` — read with the caller's own
    permissions (OBO `sql`), so a user only sees what system tables already allow them to see."""
    st = get_state()
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    async with st.engine.connect() as conn:
        prj = [p for p in await repo.list_projects(conn) if (x.is_admin or project_roles(x, p) & {"owners", "developers"})
               and p["status"] == "active" and (not project or p["key"] == project)]
    if not prj:
        return {"items": [], "by_day": [], "days": days}
    names = {f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.llm": p["key"] for p in prj}
    in_list = ", ".join(f":n{i}" for i in range(len(names)))
    params = [{"name": f"n{i}", "value": n} for i, n in enumerate(names)] + [{"name": "days", "value": str(max(1, min(days, 90)))}]
    w = user_client_from(x.caller)
    base = f"FROM system.ai_gateway.usage WHERE endpoint_name IN ({in_list}) AND event_time >= current_timestamp() - make_interval(0,0,0,CAST(:days AS INT))"
    try:
        totals, by_day = await asyncio.gather(
            asyncio.to_thread(_run_sql, w, st.settings.warehouse_id,
                              f"SELECT endpoint_name, requester, count(*) AS requests, sum(input_tokens) AS input_tokens, "
                              f"sum(output_tokens) AS output_tokens, sum(total_tokens) AS total_tokens {base} "
                              f"GROUP BY endpoint_name, requester ORDER BY total_tokens DESC LIMIT 200", params),
            asyncio.to_thread(_run_sql, w, st.settings.warehouse_id,
                              f"SELECT endpoint_name, date(event_time) AS day, sum(total_tokens) AS total_tokens, count(*) AS requests "
                              f"{base} GROUP BY endpoint_name, date(event_time) ORDER BY day", params))
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "USAGE_QUERY_FAILED", "사용량을 조회하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    for r in totals + by_day:
        r["project_key"] = names.get(r["endpoint_name"])
    return {"items": totals, "by_day": by_day, "days": days, "source": "system.ai_gateway.usage"}


def _caller_ws(x: Ctx):
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    return user_client_from(x.caller)


def platform_names(st) -> dict:
    import os

    return {"apps": [os.environ.get("DATABRICKS_APP_NAME", "agent-studio-shell"), st.settings.runtime_app],
            "jobs": [j for j in (st.settings.provisioner_job_id, st.settings.publish_job_id) if j]}


@router.get("/billing", operation_id="ops_billing")
async def billing(days: int = 30, x: Ctx = Depends(ctx)):
    """Platform compute cost (DBU) from ``system.billing.usage`` — shell · runtime apps and platform Jobs (tag
    ``agent_studio``), priced with ``system.billing.list_prices``. Read with the caller's own permissions."""
    st = get_state()
    w = _caller_ws(x)
    names = platform_names(st)
    params = [{"name": "days", "value": str(max(1, min(days, 90)))}]
    apps_in = ", ".join(f":a{i}" for i in range(len(names["apps"])))
    params += [{"name": f"a{i}", "value": n} for i, n in enumerate(names["apps"])]
    jobs_in = ", ".join(f":j{i}" for i in range(len(names["jobs"]))) or "''"
    params += [{"name": f"j{i}", "value": str(n)} for i, n in enumerate(names["jobs"])]
    sql = f"""
      SELECT u.usage_date AS day,
             CASE WHEN u.usage_metadata.app_name IS NOT NULL THEN u.usage_metadata.app_name
                  ELSE concat('job ', u.usage_metadata.job_id) END AS resource,
             u.billing_origin_product AS product, sum(u.usage_quantity) AS dbu,
             sum(u.usage_quantity * coalesce(p.pricing.effective_list.default, p.pricing.default, 0)) AS list_cost_usd
      FROM system.billing.usage u
      LEFT JOIN system.billing.list_prices p
        ON u.sku_name = p.sku_name AND u.cloud = p.cloud AND u.usage_start_time >= p.price_start_time
       AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
      WHERE u.usage_date >= current_date() - CAST(:days AS INT)
        AND (u.usage_metadata.app_name IN ({apps_in}) OR u.usage_metadata.job_id IN ({jobs_in})
             OR u.custom_tags['agent_studio'] IS NOT NULL)
      GROUP BY 1, 2, 3 ORDER BY 1, 2"""
    try:
        rows = await asyncio.to_thread(_run_sql, w, st.settings.warehouse_id, sql, params)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "BILLING_QUERY_FAILED", "플랫폼 비용을 조회하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    return {"items": rows, "days": days, "source": "system.billing.usage"}


@router.get("/workspace-audit", operation_id="ops_workspace_audit")
async def workspace_audit(days: int = 1, x: Ctx = Depends(ctx)):
    """Databricks audit log (``system.access.audit``) for the platform's apps · Jobs · project schemas.
    Non-admins see only their own events."""
    st = get_state()
    w = _caller_ws(x)
    names = platform_names(st)
    params = [{"name": "days", "value": str(max(1, min(days, 7)))},
              {"name": "schema_like", "value": f"%{st.settings.catalog}.agt_%"},
              {"name": "me", "value": x.email}]
    apps_in = ", ".join(f":a{i}" for i in range(len(names["apps"])))
    params += [{"name": f"a{i}", "value": n} for i, n in enumerate(names["apps"])]
    jobs_in = ", ".join(f":j{i}" for i in range(len(names["jobs"]))) or "''"
    params += [{"name": f"j{i}", "value": str(n)} for i, n in enumerate(names["jobs"])]
    mine = "" if x.is_admin else "AND user_identity.email = :me"
    sql = f"""
      SELECT event_time, user_identity.email AS actor, service_name, action_name,
             response.status_code AS status_code, to_json(request_params) AS params
      FROM system.access.audit
      WHERE event_date >= current_date() - CAST(:days AS INT) {mine}
        AND action_name NOT RLIKE '^(get|list|authz|operationAuthz|metadata|generateTemporary|check|tokenLogin|search|read)'
        AND ((service_name = 'apps' AND coalesce(request_params['name'], request_params['app_name']) IN ({apps_in}))
             OR (service_name = 'jobs' AND request_params['job_id'] IN ({jobs_in}))
             OR (service_name = 'unityCatalog' AND to_json(request_params) LIKE :schema_like))
      ORDER BY event_time DESC LIMIT 300"""
    try:
        rows = await asyncio.to_thread(_run_sql, w, st.settings.warehouse_id, sql, params)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "AUDIT_QUERY_FAILED", "워크스페이스 감사 기록을 조회하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    return {"items": rows, "days": days, "source": "system.access.audit"}


# ═══════════════════════════════════════════════════════════════════════════════
# 현황 대시보드 — 사용량 · 비용 · 품질 (docs/impl-v3-f.md 1장 계약 · B · H 와 같은 원천)
# 원천 = 셸 SP 소유 동적 뷰 4개 (jobs/quality_dashboard_views) — 사용자 OBO SQL 로 뷰만 읽음, 행 거르기는 뷰가 함
# ═══════════════════════════════════════════════════════════════════════════════
DASH_VIEWS = ("dash_gateway_usage", "dash_model_cost", "dash_traces", "dash_assessments", "dash_guardrail_hits")
CHANNELS = ("hub-chat", "api", "a2a", "teams", "slack", "eval", "preview", "schedule")
DAYS = (7, 30, 90)


def dash_location(st=None) -> str:
    import os

    st = st or get_state()
    return f"{st.settings.catalog}.{os.environ.get('AS_DASH_SCHEMA') or st.settings.platform_schema}"


def clamp_days(days: int) -> int:
    return max(1, min(int(days or 30), 90))


def dash_filter(*, days: int, project: str | None = None, agent: str | None = None, model: str | None = None,
                day_col: str = "day", has_agent: bool = True, has_model: bool = False, projects: list[str] | None = None,
                channel: str | None = None, has_channel: bool = False) -> tuple[str, list[dict]]:
    """WHERE clause + named parameters (never string-formatted values).

    ``projects`` = 부서 범위 (그 부서 과제 키들, 빈 목록 = 아무 행도 없음) · ``channel`` = 트레이스 채널 태그 (트레이스 뷰만)."""
    conds = [f"{day_col} >= date_sub(current_date(), CAST(:days AS INT))"]
    params = [{"name": "days", "value": str(clamp_days(days))}]
    if project:
        conds.append("project_key = :project")
        params.append({"name": "project", "value": project})
    if projects is not None:
        if not projects:
            conds.append("false")
        else:
            conds.append("project_key IN (" + ", ".join(f":pk{i}" for i in range(len(projects))) + ")")
            params += [{"name": f"pk{i}", "value": k} for i, k in enumerate(projects)]
    if channel and has_channel:
        conds.append("coalesce(channel, 'unknown') = :channel")
        params.append({"name": "channel", "value": channel})
    if agent and has_agent:
        conds.append("agent = :agent")
        params.append({"name": "agent", "value": agent})
    if model and has_model:
        conds.append("model = :model")
        params.append({"name": "model", "value": model})
    return " AND ".join(conds), params


def num(v, default=0.0) -> float:
    try:
        return float(v) if v is not None else default
    except (TypeError, ValueError):
        return default


def month_forecast(mtd: float, day_of_month: int, days_in_month: int) -> float | None:
    """월말 예상 (추정) = 이번 달 누계 ÷ 지난 날 수 × 이달 날 수."""
    if day_of_month <= 0 or days_in_month <= 0:
        return None
    return round(mtd / day_of_month * days_in_month, 4)


def spikes(rows: list[dict], *, key: str = "project_key", min_cur: float = 0.01, min_pct: float = 20.0) -> list[dict]:
    """[{key, week ('cur'|'prev'), usd}] → 지난주 대비 늘어난 순 (이번 주가 min_cur 이상 · min_pct% 이상)."""
    by: dict[str, dict] = {}
    for r in rows:
        d = by.setdefault(r[key], {key: r[key], "prev_usd": 0.0, "cur_usd": 0.0})
        d["cur_usd" if r["week"] == "cur" else "prev_usd"] += num(r["usd"])
    out = []
    for d in by.values():
        if d["cur_usd"] < min_cur:
            continue
        pct = None if d["prev_usd"] <= 0 else round((d["cur_usd"] - d["prev_usd"]) * 100 / d["prev_usd"], 1)
        if pct is None or pct >= min_pct:
            out.append({**d, "pct": pct})
    return sorted(out, key=lambda d: (d["pct"] is not None, d["pct"] or 0, d["cur_usd"]), reverse=True)


def rate(n_true: float, n: float) -> float | None:
    return round(n_true / n, 4) if n else None


def drops(rows: list[dict], *, min_n: int = 1) -> list[dict]:
    """[{agent, project_key, week, avg, n}] → 지난주보다 판정 평균이 떨어진 에이전트."""
    by: dict[tuple, dict] = {}
    for r in rows:
        d = by.setdefault((r["project_key"], r["agent"]), {"project_key": r["project_key"], "agent": r["agent"]})
        if int(num(r.get("n"))) >= min_n:
            d[r["week"]] = num(r.get("avg"), None)
    out = [{"project_key": d["project_key"], "agent": d["agent"], "prev": d["prev"], "cur": d["cur"]}
           for d in by.values() if d.get("prev") is not None and d.get("cur") is not None and d["cur"] < d["prev"]]
    return sorted(out, key=lambda d: d["cur"] - d["prev"])


async def _dash_sql(x: Ctx, sqls: dict[str, tuple[str, list[dict]]]) -> dict[str, list[dict]]:
    st = get_state()
    w = _caller_ws(x)
    names = list(sqls)
    try:
        res = await asyncio.gather(*[asyncio.to_thread(_run_sql, w, st.settings.warehouse_id, s, p)
                                     for s, p in sqls.values()])
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "TABLE_OR_VIEW_NOT_FOUND" in msg or "does not exist" in msg:
            raise Problem(409, "DASH_VIEWS_MISSING", "현황 대시보드 원천이 아직 준비되지 않았습니다",
                          f"{dash_location(st)} 에 뷰 {', '.join(DASH_VIEWS)} 가 필요합니다 — "
                          "jobs/quality_dashboard_views 로 만듭니다 (셸 SP 소유)") from e
        if "PERMISSION_DENIED" in msg or "INSUFFICIENT_PERMISSIONS" in msg:
            raise Problem(403, "DASH_VIEWS_FORBIDDEN", "현황 대시보드 원천을 볼 권한이 없습니다",
                          f"{dash_location(st)} 뷰 SELECT 가 필요합니다") from e
        raise Problem(502, "DASH_QUERY_FAILED", "현황 숫자를 조회하지 못했습니다", f"{type(e).__name__}: {msg[:300]}") from e
    return dict(zip(names, res))


def _scope(*row_lists: list[dict]) -> list[str]:
    return sorted({r["project_key"] for rows in row_lists for r in rows if r.get("project_key")})


def _and(project: str | None = None, projects: list[str] | None = None, agent: str | None = None,
         channel: str | None = None) -> tuple[str, list[dict]]:
    """Extra AND-conditions without the day window (month · week queries pick their own window)."""
    w_, p_ = dash_filter(days=1, project=project, agent=agent, projects=projects, channel=channel, has_channel=True)
    conds = w_.split(" AND ")[1:]
    return ("".join(f" AND {c}" for c in conds), [p for p in p_ if p["name"] != "days"])


async def dash_usage(x: Ctx, *, days: int = 30, project: str | None = None, agent: str | None = None,
                     model: str | None = None, projects: list[str] | None = None, channel: str | None = None) -> dict:
    loc = dash_location()
    gw_w, gw_p = dash_filter(days=days, project=project, agent=agent, model=model, has_model=True, projects=projects)
    tr_w, tr_p = dash_filter(days=days, project=project, agent=agent, projects=projects, channel=channel, has_channel=True)
    conv = "coalesce(channel, '') NOT IN ('eval')"  # 평가 재생은 대화에서 뺌
    llm = "coalesce(service_type, '') <> 'MCP_SERVICE'"  # 모델 호출 · MCP 도구 호출을 나눔 (MCP 는 예산 금액에 안 잡힘)
    r = await _dash_sql(x, {
        "gw_tiles": (f"SELECT count(DISTINCT CASE WHEN {llm} THEN requester END) AS users, "
                     f"sum(CASE WHEN {llm} THEN requests END) AS requests, sum(total_tokens) AS tokens, "
                     f"sum(CASE WHEN {llm} THEN errors END) AS errors, sum(CASE WHEN {llm} THEN throttled END) AS throttled, "
                     f"sum(tool_calls) AS tool_calls, sum(tool_blocked) AS tool_blocked, sum(tool_limited) AS tool_limited "
                     f"FROM {loc}.dash_gateway_usage WHERE {gw_w}", gw_p),
        "gw_daily": (f"SELECT day, project_key, sum(CASE WHEN {llm} THEN requests ELSE 0 END) AS requests, sum(total_tokens) AS tokens, "
                     f"sum(tool_calls) AS tool_calls FROM {loc}.dash_gateway_usage WHERE {gw_w} GROUP BY ALL ORDER BY day", gw_p),
        "models": (f"SELECT model, sum(requests) AS requests, sum(total_tokens) AS tokens FROM {loc}.dash_gateway_usage "
                   f"WHERE {gw_w} AND {llm} GROUP BY ALL ORDER BY requests DESC LIMIT 20", gw_p),
        "tools": (f"SELECT service_name, sum(tool_calls) AS calls, sum(tool_blocked) AS blocked, sum(tool_limited) AS limited "
                  f"FROM {loc}.dash_gateway_usage WHERE {gw_w} AND service_type = 'MCP_SERVICE' GROUP BY ALL "
                  f"HAVING sum(tool_calls) > 0 ORDER BY calls DESC LIMIT 20", gw_p),
        "tr_daily": (f"SELECT day, project_key, count(*) AS conversations, count(DISTINCT user_id) AS users "
                     f"FROM {loc}.dash_traces WHERE {tr_w} AND {conv} GROUP BY ALL ORDER BY day", tr_p),
        "agents": (f"SELECT project_key, agent, count(*) AS conversations, count(DISTINCT user_id) AS users, "
                   f"max(request_time) AS last_at FROM {loc}.dash_traces WHERE {tr_w} AND {conv} "
                   f"GROUP BY ALL ORDER BY conversations DESC LIMIT 50", tr_p),
        "channels": (f"SELECT coalesce(channel, 'unknown') AS channel, count(*) AS n FROM {loc}.dash_traces "
                     f"WHERE {tr_w} AND {conv} GROUP BY ALL ORDER BY n DESC", tr_p),
    })
    t = (r["gw_tiles"] or [{}])[0]
    convs = sum(int(num(d["conversations"])) for d in r["tr_daily"])
    return {"days": clamp_days(days), "filters": {"project": project, "agent": agent, "model": model, "projects": projects,
                                                  "channel": channel},
            "tiles": {"users": int(num(t.get("users"))), "requests": int(num(t.get("requests"))),
                      "tokens": int(num(t.get("tokens"))), "errors": int(num(t.get("errors"))),
                      "throttled": int(num(t.get("throttled"))), "conversations": convs,
                      "tool_calls": int(num(t.get("tool_calls"))), "tool_blocked": int(num(t.get("tool_blocked"))),
                      "tool_limited": int(num(t.get("tool_limited")))},
            "daily": [{"day": d["day"], "project_key": d["project_key"], "requests": int(num(d["requests"])),
                       "tokens": int(num(d["tokens"]))} for d in r["gw_daily"]],
            "daily_conversations": [{"day": d["day"], "project_key": d["project_key"],
                                     "conversations": int(num(d["conversations"]))} for d in r["tr_daily"]],
            "top_agents": [{**a, "conversations": int(num(a["conversations"])), "users": int(num(a["users"]))}
                           for a in r["agents"]],
            "channels": [{"channel": c["channel"], "n": int(num(c["n"]))} for c in r["channels"]],
            "models": [{"model": m["model"] or "(모델 이름 없음)", "requests": int(num(m["requests"])), "tokens": int(num(m["tokens"]))}
                       for m in r["models"]],
            "tools": [{"service_name": t_["service_name"], "calls": int(num(t_["calls"])), "blocked": int(num(t_["blocked"])),
                       "limited": int(num(t_["limited"]))} for t_ in r["tools"]],  # 호출 수만 — 비용에 더하지 않음
            "channel_applies": ["conversations", "channels", "top_agents"],  # 모델 호출 · 토큰은 채널 태그 전
            "scope": {"projects": _scope(r["gw_daily"], r["tr_daily"])},
            "source": {"requests": f"{loc}.dash_gateway_usage", "conversations": f"{loc}.dash_traces"}}


async def dash_cost(x: Ctx, *, days: int = 30, project: str | None = None, model: str | None = None,
                    projects: list[str] | None = None) -> dict:
    from datetime import date
    import calendar

    loc = dash_location()
    w_, p_ = dash_filter(days=days, project=project, has_agent=False, projects=projects)
    pj, pp = _and(project=project, projects=projects)
    svc = "AND service_name LIKE concat('%.', :model)" if model else ""
    mp = [{"name": "model", "value": model}] if model else []
    r = await _dash_sql(x, {
        "month": (f"SELECT sum(CASE WHEN day >= trunc(current_date(), 'MM') THEN effective_usd END) AS eff, "
                  f"sum(CASE WHEN day >= trunc(current_date(), 'MM') THEN list_usd END) AS lst, "
                  f"sum(CASE WHEN day >= add_months(trunc(current_date(), 'MM'), -1) AND day < trunc(current_date(), 'MM') "
                  f"THEN effective_usd END) AS last_eff FROM {loc}.dash_model_cost WHERE day >= add_months(trunc(current_date(), 'MM'), -1) {pj} {svc}",
                  pp + mp),
        "months": (f"SELECT date_format(day, 'yyyy-MM') AS month, sum(effective_usd) AS eff, sum(list_usd) AS lst "
                   f"FROM {loc}.dash_model_cost WHERE day >= add_months(trunc(current_date(), 'MM'), -5) {pj} {svc} GROUP BY 1 ORDER BY 1", pp + mp),
        "daily": (f"SELECT day, project_key, sum(effective_usd) AS eff FROM {loc}.dash_model_cost WHERE {w_} {svc} "
                  f"GROUP BY ALL ORDER BY day", p_ + mp),
        "by_service": (f"SELECT project_key, service_name, sum(effective_usd) AS eff, sum(list_usd) AS lst, sum(dbu) AS dbu "
                       f"FROM {loc}.dash_model_cost WHERE {w_} {svc} GROUP BY ALL ORDER BY eff DESC", p_ + mp),
        "weeks": (f"SELECT project_key, CASE WHEN day > date_sub(current_date(), 7) THEN 'cur' ELSE 'prev' END AS week, "
                  f"sum(effective_usd) AS usd FROM {loc}.dash_model_cost WHERE day > date_sub(current_date(), 14) {pj} {svc} "
                  f"GROUP BY ALL", pp + mp),
    })
    m = (r["month"] or [{}])[0]
    today = date.today()
    dim = calendar.monthrange(today.year, today.month)[1]
    eff = num(m.get("eff"))
    by_project: dict[str, dict] = {}
    by_model: dict[str, float] = {}
    for s in r["by_service"]:
        d = by_project.setdefault(s["project_key"], {"project_key": s["project_key"], "effective_usd": 0.0, "list_usd": 0.0})
        d["effective_usd"] += num(s["eff"])
        d["list_usd"] += num(s["lst"])
        mk = (s["service_name"] or "").rsplit(".", 1)[-1]
        by_model[mk] = by_model.get(mk, 0.0) + num(s["eff"])
    return {"days": clamp_days(days), "currency": "USD", "basis": "effective",
            "filters": {"project": project, "model": model, "projects": projects},
            "month": {"effective_usd": eff, "list_usd": num(m.get("lst")), "last_month_usd": num(m.get("last_eff")),
                      "forecast_usd": month_forecast(eff, today.day, dim), "day_of_month": today.day, "days_in_month": dim},
            "months": [{"month": x_["month"], "effective_usd": num(x_["eff"]), "list_usd": num(x_["lst"])} for x_ in r["months"]],
            "daily": [{"day": d["day"], "project_key": d["project_key"], "effective_usd": num(d["eff"])} for d in r["daily"]],
            "by_project": sorted(by_project.values(), key=lambda d: -d["effective_usd"]),
            "by_model": sorted([{"model": k, "effective_usd": v} for k, v in by_model.items()], key=lambda d: -d["effective_usd"]),
            "by_service": [{"project_key": s["project_key"], "service_name": s["service_name"], "effective_usd": num(s["eff"]),
                            "list_usd": num(s["lst"]), "dbu": num(s["dbu"])} for s in r["by_service"]],
            "spikes": spikes(r["weeks"]),
            "scope": {"projects": _scope(r["by_service"], r["daily"])},
            "source": {"cost": f"{loc}.dash_model_cost"}}


async def _open_issues(x: Ctx, project: str | None, agent: str | None, projects: list[str] | None = None) -> dict[tuple, int]:
    """열린 문제 수 — 앱 문제함(Lakebase quality.issues), 보는 사람이 속한 과제의 에이전트만."""
    from sqlalchemy import func

    from backend.modules import quality as qm
    from platform_core.schema import agents

    st = get_state()
    async with st.engine.connect() as conn:
        prj = {str(p["id"]): p for p in await repo.list_projects(conn)
               if (x.is_admin or project_roles(x, p)) and (not project or p["key"] == project)
               and (projects is None or p["key"] in projects)}
        if not prj:
            return {}
        q = (select(agents.c.project_id, agents.c.name, func.count()).select_from(qm.T_ISSUES)
             .join(agents, agents.c.id == qm.T_ISSUES.c.agent_id)
             .where(qm.T_ISSUES.c.status.in_(("open", "labeled")), agents.c.project_id.in_([p["id"] for p in prj.values()]))
             .group_by(agents.c.project_id, agents.c.name))
        if agent:
            q = q.where(agents.c.name == agent)
        try:
            rows = (await conn.execute(q)).all()
        except Exception:  # noqa: BLE001 — quality schema not migrated in this branch → no inbox numbers
            return {}
    return {(prj[str(pid)]["key"], name): int(n) for pid, name, n in rows if str(pid) in prj}


async def dash_quality(x: Ctx, *, days: int = 30, project: str | None = None, agent: str | None = None,
                       projects: list[str] | None = None, channel: str | None = None) -> dict:
    loc = dash_location()
    w_, p_ = dash_filter(days=days, project=project, agent=agent, projects=projects, channel=channel, has_channel=True)
    pj, pp = _and(project=project, projects=projects, agent=agent, channel=channel)
    judge = "source_type IN ('LLM_JUDGE', 'CODE')"
    human = "source_type = 'HUMAN' AND name = 'user_feedback'"
    score = "coalesce(CAST(value_bool AS INT), value_num)"
    r, issues = await asyncio.gather(_dash_sql(x, {
        "tiles": (f"SELECT count_if({human} AND value_bool IS NOT NULL) AS fb_n, count_if({human} AND value_bool) AS fb_up, "
                  f"count_if({judge} AND {score} IS NOT NULL) AS j_n, avg(CASE WHEN {judge} THEN {score} END) AS j_avg "
                  f"FROM {loc}.dash_assessments WHERE {w_}", p_),
        "weekly": (f"SELECT date_trunc('week', day) AS week, avg(CASE WHEN {judge} THEN {score} END) AS j_avg, "
                   f"avg(CASE WHEN {human} THEN CAST(value_bool AS INT) END) AS sat FROM {loc}.dash_assessments "
                   f"WHERE {w_} GROUP BY 1 ORDER BY 1", p_),
        "agents": (f"SELECT project_key, agent, CASE WHEN day > date_sub(current_date(), 7) THEN 'cur' ELSE 'prev' END AS week, "
                   f"avg({score}) AS avg, count(*) AS n FROM {loc}.dash_assessments WHERE {judge} "
                   f"AND day > date_sub(current_date(), 14) {pj} GROUP BY ALL", pp),
        "names": (f"SELECT name, source_type, count(*) AS n, avg({score}) AS avg FROM {loc}.dash_assessments WHERE {w_} "
                  f"GROUP BY ALL ORDER BY n DESC LIMIT 30", p_),
    }), _open_issues(x, project, agent, projects))
    t = (r["tiles"] or [{}])[0]
    dr = drops(r["agents"])
    for d in dr:
        d["open_issues"] = issues.get((d["project_key"], d["agent"]), 0)
    return {"days": clamp_days(days), "filters": {"project": project, "agent": agent, "projects": projects, "channel": channel},
            "tiles": {"satisfaction": rate(num(t.get("fb_up")), num(t.get("fb_n"))), "feedback_n": int(num(t.get("fb_n"))),
                      "judge_avg": None if t.get("j_avg") is None else round(num(t.get("j_avg")), 4),
                      "judge_n": int(num(t.get("j_n"))), "open_issues": sum(issues.values())},
            "weekly": [{"week": w["week"], "judge_avg": None if w["j_avg"] is None else round(num(w["j_avg"]), 4),
                        "satisfaction": None if w["sat"] is None else round(num(w["sat"]), 4)} for w in r["weekly"]],
            "drops": dr,
            "by_name": [{"name": n["name"], "source_type": n["source_type"], "n": int(num(n["n"])),
                         "avg": None if n["avg"] is None else round(num(n["avg"]), 4)} for n in r["names"]],
            "open_issues_by_agent": [{"project_key": k[0], "agent": k[1], "n": v} for k, v in sorted(issues.items())],
            "scope": {"projects": _scope(r["agents"])},
            "source": {"assessments": f"{loc}.dash_assessments", "issues": "앱 문제함"}}


GUARD_DECISION = {"deny": "막음", "transformed": "가림 · 바꿈", "failed": "검사 실패"}


def guard_tiles(rows: list[dict]) -> dict:
    """[{decision, n}] → {hits, denied, transformed, failed} (pure)."""
    by = {r["decision"]: int(num(r["n"])) for r in rows}
    return {"hits": sum(by.values()), "denied": by.get("deny", 0), "transformed": by.get("transformed", 0),
            "failed": by.get("failed", 0)}


async def dash_guardrails(x: Ctx, *, days: int = 7, project: str | None = None, agent: str | None = None,
                          projects: list[str] | None = None) -> dict:
    """가드레일 걸림 — Unity AI Gateway 가 막거나 바꾼 요청 (동적 뷰 dash_guardrail_hits, 보는 사람의 과제만).

    에이전트 범위: 요청 태그 ``agent_studio_agent`` 가 붙은 요청만 그 에이전트로 셈 → ``agent_tagged`` 로 따로 돌려주고,
    태그가 없으면 과제 모델 서비스 전체 숫자(``tiles``)를 씀 (화면에 '과제 모델 서비스 기준' 표시)."""
    loc = dash_location()
    w_, p_ = dash_filter(days=days, project=project, projects=projects, has_agent=False)
    sqls = {
        "tiles": (f"SELECT decision, count(*) AS n FROM {loc}.dash_guardrail_hits WHERE {w_} GROUP BY ALL", p_),
        "by_policy": (f"SELECT policy, phase, decision, count(*) AS n, max(event_time) AS last_at FROM {loc}.dash_guardrail_hits "
                      f"WHERE {w_} GROUP BY ALL ORDER BY n DESC LIMIT 30", p_),
        "by_project": (f"SELECT project_key, count(*) AS n FROM {loc}.dash_guardrail_hits WHERE {w_} GROUP BY ALL ORDER BY n DESC", p_),
        "recent": (f"SELECT event_time, project_key, service_name, agent, requester, policy, phase, decision, reason "
                   f"FROM {loc}.dash_guardrail_hits WHERE {w_} ORDER BY event_time DESC LIMIT 30", p_),
    }
    if agent:
        aw, ap = dash_filter(days=days, project=project, agent=agent, projects=projects)
        sqls["agent"] = (f"SELECT decision, count(*) AS n FROM {loc}.dash_guardrail_hits WHERE {aw} GROUP BY ALL", ap)
    r = await _dash_sql(x, sqls)
    return {"days": clamp_days(days), "filters": {"project": project, "agent": agent, "projects": projects},
            "tiles": guard_tiles(r["tiles"]), "agent_tagged": guard_tiles(r["agent"]) if agent else None,
            "by_policy": [{**p, "n": int(num(p["n"])), "decision_label": GUARD_DECISION.get(p["decision"], p["decision"])}
                          for p in r["by_policy"]],
            "by_project": [{"project_key": p["project_key"], "n": int(num(p["n"]))} for p in r["by_project"]],
            "recent": [{**e, "decision_label": GUARD_DECISION.get(e["decision"], e["decision"])} for e in r["recent"]],
            "decisions": GUARD_DECISION, "scope": {"projects": _scope(r["by_project"])},
            "source": {"guardrails": f"{loc}.dash_guardrail_hits", "origin": "system.ai_gateway.usage 가드레일 판정"}}


async def _visible_projects(x: Ctx) -> list[dict]:
    """보는 사람이 속한 과제(사용 중) + 부서 (트랙 B 과제 설정 core.project_attrs.dept)."""
    from backend.modules.projects import T_ATTRS

    st = get_state()
    async with st.engine.connect() as conn:
        prj = [p for p in await repo.list_projects(conn) if (x.is_admin or project_roles(x, p)) and p["status"] == "active"]
        try:
            dept = {str(r.project_id): (r.dept or "").strip() for r in
                    (await conn.execute(select(T_ATTRS.c.project_id, T_ATTRS.c.dept))).all()}
        except Exception:  # noqa: BLE001 — projects_0001 not migrated on this branch
            dept = {}
    return [{**p, "dept": dept.get(str(p["id"])) or ""} for p in prj]


def dept_groups(prj: list[dict]) -> list[dict]:
    """과제 목록 → [{dept, projects[]}] (부서 없는 과제는 빠짐, 이름 순 — pure)."""
    by: dict[str, list[str]] = {}
    for p in prj:
        if p.get("dept"):
            by.setdefault(p["dept"], []).append(p["key"])
    return [{"dept": d, "projects": sorted(ks)} for d, ks in sorted(by.items())]


async def dept_projects(x: Ctx, dept: str | None) -> list[str] | None:
    if not dept:
        return None
    return next((g["projects"] for g in dept_groups(await _visible_projects(x)) if g["dept"] == dept), [])


@router.get("/dash/meta", operation_id="ops_dash_meta")
async def dash_meta(x: Ctx = Depends(ctx)):
    """범위 칩에 쓸 과제 · 에이전트 · 부서 · 채널 목록(보는 사람이 속한 것만) + 원천 뷰 위치."""
    import os

    st = get_state()
    prj = await _visible_projects(x)
    async with st.engine.connect() as conn:
        ags = await repo.list_agents(conn, [p["id"] for p in prj]) if prj else []
    by_id = {str(p["id"]): p for p in prj}
    loc = dash_location(st)
    return {"location": loc, "views": [f"{loc}.{v}" for v in DASH_VIEWS], "days": list(DAYS),
            "projects": [{"key": p["key"], "name": p["name"], "roles": sorted(project_roles(x, p)), "dept": p["dept"] or None}
                         for p in prj],
            "departments": dept_groups(prj), "channels": list(CHANNELS),
            "agents": [{"id": str(a["id"]), "name": a["name"], "display_name": a.get("display_name") or a["name"],
                        "project_key": by_id[str(a["project_id"])]["key"]} for a in ags if str(a["project_id"]) in by_id],
            "genie_space_id": os.environ.get("AS_DASH_GENIE_SPACE_ID") or None,
            "dashboard_id": os.environ.get("AS_DASH_DASHBOARD_ID") or None,
            "host": (os.environ.get("DATABRICKS_HOST") or "").rstrip("/"),
            "sources": {"usage": "system.ai_gateway.usage · UC 트레이스 표", "cost": "system.billing.usage · system.billing.cost",
                        "quality": "UC 트레이스 표 assessments · 앱 문제함",
                        "guardrails": "system.ai_gateway.usage 가드레일 판정 (Unity AI Gateway)"}}


@router.get("/dash/usage", operation_id="ops_dash_usage")
async def dash_usage_api(days: int = 30, project: str | None = None, agent: str | None = None, model: str | None = None,
                         dept: str | None = None, channel: str | None = None, x: Ctx = Depends(ctx)):
    return await dash_usage(x, days=days, project=project, agent=agent, model=model,
                            projects=await dept_projects(x, dept), channel=channel)


@router.get("/dash/cost", operation_id="ops_dash_cost")
async def dash_cost_api(days: int = 30, project: str | None = None, model: str | None = None, dept: str | None = None,
                        x: Ctx = Depends(ctx)):
    return await dash_cost(x, days=days, project=project, model=model, projects=await dept_projects(x, dept))


@router.get("/dash/quality", operation_id="ops_dash_quality")
async def dash_quality_api(days: int = 30, project: str | None = None, agent: str | None = None, dept: str | None = None,
                           channel: str | None = None, x: Ctx = Depends(ctx)):
    return await dash_quality(x, days=days, project=project, agent=agent, projects=await dept_projects(x, dept),
                              channel=channel)


@router.get("/dash/guardrails", operation_id="ops_dash_guardrails")
async def dash_guardrails_api(days: int = 7, project: str | None = None, agent: str | None = None, dept: str | None = None,
                              x: Ctx = Depends(ctx)):
    return await dash_guardrails(x, days=days, project=project, agent=agent, projects=await dept_projects(x, dept))


# ── 요약 · 이유 = Genie (리드 결정) — 동적 뷰 위 Genie 공간 AS_DASH_GENIE_SPACE_ID, 보는 사람 권한(OBO)으로 묻기 ─────
class GenieAskIn(BaseModel):
    question: str = Field(min_length=2, max_length=500)


def genie_question(scope_label: str, days: int, question: str | None = None) -> str:
    """요약 버튼의 기본 질문 — 범위 · 기간을 글로 붙임 (pure)."""
    q = (question or "").strip() or "이번 달 모델 비용 · 사용량 · 품질을 세 줄로 요약하고, 크게 바뀐 것이 있으면 이유를 짚어 줘"
    return f"{q} (범위: {scope_label} · 최근 {clamp_days(days)}일)"


def genie_view(m: dict) -> dict:
    """Genie message → 화면 (글 · SQL · 상태). 결과는 물을 때마다 조금 다를 수 있음 (pure)."""
    out = {"status": m.get("status"), "conversation_id": m.get("conversation_id"), "message_id": m.get("message_id") or m.get("id"),
           "text": None, "sql": None, "attachment_id": None, "error": (m.get("error") or {}).get("error") if isinstance(m.get("error"), dict) else m.get("error")}
    for a in m.get("attachments") or []:
        if a.get("text") and not out["text"]:
            out["text"] = (a["text"].get("content") or "")[:4000]
        if a.get("query") and not out["sql"]:
            out["sql"] = (a["query"].get("query") or "")[:4000]
            out["sql_description"] = a["query"].get("description")
            out["attachment_id"] = a.get("attachment_id")
    out["done"] = out["status"] in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED")
    return out


def _genie_space() -> str:
    import os

    sid = os.environ.get("AS_DASH_GENIE_SPACE_ID")
    if not sid:
        raise Problem(409, "DASH_GENIE_MISSING", "요약 Genie 가 아직 준비되지 않았습니다",
                      "jobs/quality_dashboard_views --genie_title 로 만들고 AS_DASH_GENIE_SPACE_ID 를 설정합니다")
    return sid


@router.post("/dash/genie", status_code=202, operation_id="ops_dash_genie_ask")
async def dash_genie_ask(body: GenieAskIn, x: Ctx = Depends(ctx)):
    sid = _genie_space()
    w = _caller_ws(x)
    try:
        m = await asyncio.to_thread(w.api_client.do, "POST", f"/api/2.0/genie/spaces/{sid}/start-conversation",
                                    body={"content": body.question})
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DASH_GENIE_FAILED", "Genie 에게 묻지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    return genie_view(m) | {"space_id": sid}


@router.get("/dash/genie/{conversation_id}/{message_id}", operation_id="ops_dash_genie_poll")
async def dash_genie_poll(conversation_id: str, message_id: str, x: Ctx = Depends(ctx)):
    import re

    sid = _genie_space()
    if not re.match(r"^[A-Za-z0-9_-]{1,80}$", conversation_id) or not re.match(r"^[A-Za-z0-9_-]{1,80}$", message_id):
        raise Problem(400, "BAD_ID", "대화 ID 가 올바르지 않습니다")
    w = _caller_ws(x)
    try:
        m = await asyncio.to_thread(w.api_client.do, "GET",
                                    f"/api/2.0/genie/spaces/{sid}/conversations/{conversation_id}/messages/{message_id}")
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DASH_GENIE_FAILED", "Genie 답을 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    v = genie_view(m)
    if v["done"] and v["attachment_id"]:
        try:
            qr = await asyncio.to_thread(w.api_client.do, "GET",
                                         f"/api/2.0/genie/spaces/{sid}/conversations/{conversation_id}/messages/{message_id}"
                                         f"/attachments/{v['attachment_id']}/query-result")
            sr = qr.get("statement_response") or {}
            cols = [c.get("name") for c in ((sr.get("manifest") or {}).get("schema") or {}).get("columns") or []]
            v["columns"], v["rows"] = cols, ((sr.get("result") or {}).get("data_array") or [])[:20]
        except Exception as e:  # noqa: BLE001
            v["rows_error"] = str(e)[:200]
    return v | {"space_id": sid}
