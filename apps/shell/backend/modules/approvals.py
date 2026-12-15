"""/api/approvals — 사람 승인: tool calls waiting for a human decision (harness interrupted → resume)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import desc, select

from agent_spec.profiles import resolve
from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.modules.hub import harness_view
from backend.state import get_state
from platform_core.schema import agents, chat_turns

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


@router.get("/pending", operation_id="approvals_pending")
async def pending(x: Ctx = Depends(ctx)):
    """My waiting tool calls. A decision resumes the same session with my fresh token (POC-10 · M4 OBO test)."""
    q = (select(chat_turns, agents.c.display_name.label("agent_display_name"))
         .join(agents, agents.c.id == chat_turns.c.agent_id)
         .where(chat_turns.c.user_email == x.email, chat_turns.c.status == "interrupted")
         .order_by(desc(chat_turns.c.created_at)).limit(50))
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(q)).all())
    for t in items:
        reqs = ((t.get("interrupt") or {}).get("value") or {}).get("action_requests") or []
        t["requests"] = [{"name": r.get("name"), "args": r.get("args")} for r in reqs]
    return {"items": items}


@router.get("/policies", operation_id="approvals_policies")
async def policies(x: Ctx = Depends(ctx)):
    """Which published agents gate which tools (from the same resolver the runtime uses)."""
    st = get_state()
    out = []
    async with st.engine.connect() as conn:
        projects = {p["key"]: p for p in await repo.list_projects(conn)}
        for a in await repo.published_agents(conn, st.settings.runtime_id):
            p = projects.get(a["project_key"])
            if not p or not (x.is_admin or project_roles(x, p)):
                continue
            v = await repo.get_version(conn, a["version_id"])
            hv = harness_view(v["spec"], v["semver"], v["spec_hash"], a["id"])
            hitl = next(pp for pp in hv["parts"] if pp["part"] == "hitl")
            out.append({"agent_id": a["id"], "agent": a["display_name"], "project_key": a["project_key"],
                        "policy": hitl["values"]["policy"], "gated_tools": hitl["values"]["gated_tools"],
                        "expires_min": resolve(hv["profile"]["id"], hv["profile"]["overrides"]).get("hitl_expires_min")})
    return {"items": out}
