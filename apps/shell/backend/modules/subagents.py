"""/api/subagents — 하위 에이전트: other placed agents (or Genie Agents) used as tools of an agent."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend import repo
from backend.deps import Ctx, ctx
from backend.modules.hub import can_use
from backend.state import get_state

router = APIRouter(prefix="/api/subagents", tags=["subagents"])


@router.get("/candidates", operation_id="subagents_candidates")
async def candidates(agent_id: str | None = None, x: Ctx = Depends(ctx)):
    """Published agents the caller may use — selectable as `kind: a2a, agent: hub://<id>` tools."""
    st = get_state()
    async with st.engine.connect() as conn:
        items = await repo.published_agents(conn, st.settings.runtime_id)
    return {"items": [{"id": a["id"], "display_name": a["display_name"], "project_key": a["project_key"],
                       "semver": a["semver"], "description": a.get("description"), "ref": f"hub://{a['id']}"}
                      for a in items if a["id"] != agent_id and can_use(x, a.get("allowed_groups"))]}


@router.get("/links", operation_id="subagents_links")
async def links(x: Ctx = Depends(ctx)):
    """Who calls whom (draft specs of agents the caller can build) — the sub-agent map."""
    st = get_state()
    async with st.engine.connect() as conn:
        agents = await repo.list_agents(conn)
    names = {a["id"]: a["display_name"] for a in agents}
    out = []
    for a in agents:
        for t in ((a.get("draft_spec") or {}).get("spec") or {}).get("tools", []):
            if t.get("kind") in ("a2a", "genie_agent"):
                target = t.get("agent", "").removeprefix("hub://") if t["kind"] == "a2a" else t.get("space_id")
                out.append({"agent_id": a["id"], "agent": a["display_name"], "project_key": a["project_key"],
                            "tool_id": t["id"], "kind": t["kind"], "target": target,
                            "target_name": names.get(target, target)})
    return {"items": out}
