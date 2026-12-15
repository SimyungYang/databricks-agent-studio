"""/api/quality/summary — 품질 "지금 할 일" 요약 (머리 품질 배지 · 품질 탭 첫 화면 · 과제 · 관리 개요).

Reads the quality module's own views (issues · gate · evals) per agent — no new store. Each agent is read
independently; a failing agent becomes ``error`` on its row (the summary still answers).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.state import get_state

router = APIRouter(tags=["quality-summary"])


def overall_rate(e: dict) -> float | None:
    """품질 점수 = 마지막 평가의 채점 기준별 통과율 평균 (metrics.pass_rate 가 있으면 그 값)."""
    pr = (e.get("metrics") or {}).get("pass_rate")
    if isinstance(pr, (int, float)):
        return float(pr)
    rates = [r.get("rate") for r in (e.get("pass_rates") or {}).values() if isinstance(r, dict) and r.get("rate") is not None]
    return round(sum(rates) / len(rates), 4) if rates else None


async def agent_summary(agent_id: str, x: Ctx) -> dict:
    from backend.modules import quality as Q

    out: dict = {"agent_id": agent_id}
    try:
        iss = await Q.issues(agent_id, status=None, kind=None, x=x)
        rows = iss.get("items", []) if isinstance(iss, dict) else []
        out["new_issues"] = sum(1 for r in rows if r.get("status") in ("new", "open"))
        g = await Q.gate(agent_id, version_id=None, x=x)
        out["gate"] = {"evaluated": g.get("evaluated"), "passed": g.get("passed"), "reason": g.get("reason")}
        ev = await Q.evals(agent_id, x=x)
        evs = ev.get("items", []) if isinstance(ev, dict) else []
        last = evs[0] if evs else None
        out["last_eval"] = {"status": last.get("status"), "created_at": last.get("created_at"),
                            "version": last.get("version_label"), "pass_rate": overall_rate(last)} if last else None
        out["score"] = round(out["last_eval"]["pass_rate"] * 100) if out.get("last_eval") and isinstance(out["last_eval"].get("pass_rate"), (int, float)) else None
        out["todo"] = [t for t in (
            f"새 문제 {out['new_issues']}건" if out["new_issues"] else None,
            "평가하지 않은 버전" if not g.get("evaluated") else None,
            "게시 기준 미달" if g.get("evaluated") and not g.get("passed") else None) if t]
    except Exception as e:  # noqa: BLE001 — e.g. not published yet (no experiment)
        out["error"] = type(e).__name__
        out["todo"] = []
    return out


def row_of(agent_id: str, open_n: int, runs: list[dict], rates) -> dict:
    """Stored state only (Lakebase) → one summary row — same fields as ``agent_summary`` (pure; rates = run_rates)."""
    out: dict = {"agent_id": agent_id, "new_issues": open_n}
    last = runs[0] if runs else None
    ok = next((r for r in runs if r["status"] == "succeeded"), None)
    pending = next((r for r in runs if r["status"] in ("queued", "running")), None)
    g = ok.get("gate") if ok else None
    out["gate"] = ({"evaluated": True, "passed": bool(g.get("passed")), "reason": g.get("reason")} if g else
                   {"evaluated": False, "passed": False, "reason": "평가 진행 중" if pending else "평가 기록이 없습니다"})
    if last:
        pr = overall_rate({"metrics": last.get("metrics"), "pass_rates": rates(last)})
        out["last_eval"] = {"status": last["status"], "created_at": last.get("created_at"), "version": last.get("version_label"),
                            "pass_rate": pr}
        out["score"] = round(pr * 100) if isinstance(pr, (int, float)) else None
    else:
        out["last_eval"], out["score"] = None, None
    gt = out["gate"]
    out["todo"] = [t for t in (f"새 문제 {open_n}건" if open_n else None,
                               "평가하지 않은 버전" if not gt["evaluated"] else None,
                               "게시 기준 미달" if gt["evaluated"] and not gt["passed"] else None) if t]
    return out


@router.get("/api/quality/summary", operation_id="quality_summary")
async def summary(agent: str | None = None, project: str | None = None, limit: int = 50, offset: int = 0,
                  x: Ctx = Depends(ctx)):
    """목록 = 보는 사람 과제의 게시 에이전트, 쪽 단위 · Lakebase 에 저장된 상태만 두 번에 읽음 (L-08: 175개 151초 →
    MLflow · Jobs 호출 없음). 문제 찾기 · 평가 마무리는 그 에이전트 품질 탭을 열 때 갱신됩니다."""
    from sqlalchemy import desc, func, select

    from backend.modules import quality as Q

    st = get_state()
    if agent:
        return await agent_summary(agent, x)
    limit, offset = max(1, min(int(limit or 50), 200)), max(0, int(offset or 0))
    async with st.engine.connect() as conn:
        ps = [p for p in await repo.list_projects(conn) if (project is None or p["key"] == project)
              and (x.is_admin or project_roles(x, p) & {"owners", "developers"})]
        agents = [a for a in (await repo.list_agents(conn, [p["id"] for p in ps]) if ps else []) if a.get("hub_status") == "listed"]
        page = agents[offset:offset + limit]
        ids = [a["id"] for a in page]
        opens: dict[str, int] = {}
        runs: dict[str, list[dict]] = {}
        if ids:
            try:
                opens = {str(aid): int(n) for aid, n in (await conn.execute(
                    select(Q.T_ISSUES.c.agent_id, func.count()).where(Q.T_ISSUES.c.agent_id.in_(ids),
                                                                       Q.T_ISSUES.c.status.in_(("new", "open")))
                    .group_by(Q.T_ISSUES.c.agent_id))).all()}
                rn = func.row_number().over(partition_by=Q.T_EVALS.c.agent_id, order_by=desc(Q.T_EVALS.c.created_at)).label("rn")
                sub = select(Q.T_EVALS, rn).where(Q.T_EVALS.c.agent_id.in_(ids)).subquery()
                for r in repo.rows((await conn.execute(select(sub).where(sub.c.rn <= 5).order_by(sub.c.created_at.desc()))).all()):
                    runs.setdefault(str(r["agent_id"]), []).append(r)
            except Exception:  # noqa: BLE001 — quality schema not migrated on this branch
                opens, runs = {}, {}
    rows = [row_of(str(a["id"]), opens.get(str(a["id"]), 0), runs.get(str(a["id"]), []), Q.run_rates)
            | {"display_name": a["display_name"], "project_key": a["project_key"]} for a in page]
    return {"items": rows, "total": len(agents), "limit": limit, "offset": offset,
            "totals": {"agents": len(rows), "new_issues": sum(r.get("new_issues") or 0 for r in rows),
                       "failing": sum(1 for r in rows if (r.get("gate") or {}).get("evaluated") and not (r.get("gate") or {}).get("passed"))}}
