"""/api/instructions — 지침: each agent's system prompt (Prompt Registry name · published version · draft)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.state import get_state

router = APIRouter(prefix="/api/instructions", tags=["instructions"])


@router.get("/prompts", operation_id="instructions_prompts")
async def prompts(project: str | None = None, x: Ctx = Depends(ctx)):
    st = get_state()
    out = []
    async with st.engine.connect() as conn:
        projects = {p["id"]: p for p in await repo.list_projects(conn)}
        for a in await repo.list_agents(conn):
            p = projects.get(a["project_id"])
            if not p or (project and p["key"] != project) or not (x.is_admin or project_roles(x, p) & {"owners", "developers"}):
                continue
            vs = await repo.versions(conn, a["id"])
            pub = next((v for v in vs if v["status"] == "published"), None)
            prompt = ((pub or {}).get("compiled") or {}).get("prompt") or {}
            draft = ((a.get("draft_spec") or {}).get("spec") or {}).get("instructions") or {}
            pub_text = (((pub or {}).get("spec") or {}).get("spec") or {}).get("instructions", {}).get("text")
            scope = ((a.get("draft_spec") or {}).get("metadata") or {}).get("scope") or {}
            out.append({"agent_id": a["id"], "agent": a["display_name"], "name": a["name"], "project_key": p["key"],
                        "registry_name": prompt.get("name"), "registry_uri": prompt.get("uri"),
                        "published_version": prompt.get("version"), "published_semver": (pub or {}).get("semver"),
                        "draft_text": draft.get("text") or "", "published_text": pub_text or "",
                        "changed_since_publish": bool(pub_text is not None and (draft.get("text") or "") != pub_text),
                        "scope": scope})
    return {"items": out}
