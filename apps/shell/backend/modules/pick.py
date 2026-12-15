"""/api/pick — 고르기 API (T190E): "그 인물이 쓸 수 있는 것만" 스킬 · 도구 목록.

에이전트 구성 화면(트랙 C) · 플레이그라운드(I) · 여러 에이전트 디자이너(J) · 코딩 에이전트(K) 가 같은 목록을 씁니다.
범위 = 내가 구성원인 과제(역할 무관) + 표준 + 기본 제공, Databricks 호출은 모두 요청 사용자 권한(OBO, 목록만 셸 SP 대행).
항목마다 ``spec`` = Agent Spec 에 그대로 넣는 조각 (``spec.skills[]`` · ``spec.tools[]``) 과 ``rule`` = 도구 붙이기 승인 규칙.
계약 = docs/impl-v3-e.md 3장.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends

from backend import repo
from backend.deps import Ctx, ctx, project_role, project_roles
from backend.errors import Problem
from backend.modules import gateway_tools as gt
from backend.modules import skills as sk
from backend.modules import tools as tl
from backend.state import get_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/pick", tags=["pick"])

TOOL_KINDS = ("fn", "http", "mcp", "agent")


def page_of(items: list, page: int, size: int) -> tuple[list, int]:
    size = max(1, min(size, 200))
    page = max(1, page)
    return items[(page - 1) * size: page * size], len(items)


def match(q: str | None, *texts: str | None) -> bool:
    if not q:
        return True
    ql = q.strip().lower()
    return ql in " ".join(t or "" for t in texts).lower()


def skill_pick_item(i: dict, titles: dict[str, str]) -> dict:
    """Library row → picker row. ``spec`` = the ``spec.skills[]`` entry (ref only — the Spec keeps UC names)."""
    return {"ref": i["ref"], "name": i["name"], "title": titles.get(i["name"]) if i.get("scope") == "standard" else None,
            "description": i.get("description") or "", "kind": "standard" if i.get("scope") == "standard" else "project",
            "project_key": i.get("project_key"), "category": i.get("category"), "risk": i.get("risk") or "read",
            "risk_label": tl.RISK_WORD.get(i.get("risk") or "read"), "version": i.get("version"),
            "certified": bool(i.get("certified")), "used_by": i.get("used_by", 0),
            "requires_tools": i.get("requires_tools") or [], "id": i.get("id"), "spec": {"ref": i["ref"]}}


@router.get("/skills", operation_id="pick_skills")
async def pick_skills(project: str | None = None, q: str | None = None, category: str | None = None,
                      kind: str | None = None, page: int = 1, size: int = 50, x: Ctx = Depends(ctx)):
    """붙일 수 있는 스킬 = UC 에 게시된 것 중 내가 볼 수 있는 것 (표준 전부 + 내가 구성원인 과제의 과제 스킬).
    ``project`` 를 주면 그 과제 스킬 + 표준만 (다른 과제 스킬은 그 에이전트에 붙이지 않음)."""
    from backend.modules.skill_hub import std_titles

    items = [i for i in await sk.build_library(x, project) if i.get("in_uc") and not i.get("archived")
             and i.get("status") in ("certified", "published")]
    try:
        from backend.modules.skill_discovery import usage_counts

        used = await usage_counts()
        for i in items:
            i["used_by"] = used.get(i["ref"], 0)
    except Exception:  # noqa: BLE001 — counts are a hint only
        pass
    titles = std_titles()
    rows = [skill_pick_item(i, titles) for i in items]
    rows = [r for r in rows if match(q, r["name"], r["title"], r["description"], r["category"])
            and (not category or r["category"] == category) and (not kind or r["kind"] == kind)]
    rows.sort(key=lambda r: (-r["used_by"], r["kind"] != "project", r["title"] or r["name"]))
    cats: dict[str, int] = {}
    for r in rows:
        if r["category"]:
            cats[r["category"]] = cats.get(r["category"], 0) + 1
    part, total = page_of(rows, page, size)
    return {"items": part, "total": total, "page": page, "size": size,
            "categories": [{"id": k, "count": v} for k, v in sorted(cats.items(), key=lambda kv: -kv[1])]}


def fn_item(f: dict, risk: str, project_key: str, taken: set[str]) -> dict:
    tid = tl.tool_id_of(f["name"], taken)
    taken.add(tid)
    rule = tl.attach_rule(risk)
    return {"gateway": gt.route_of({"kind": "uc_function"}), "kind": "fn", "kind_label": "UC 함수", "key": f["full_name"], "name": f["name"],
            "description": f.get("description") or "", "project_key": project_key, "owner": f.get("uc_owner"),
            "params": f.get("params") or [], "risk": risk, "risk_label": tl.RISK_WORD[risk], "rule": rule,
            "spec": {"kind": "uc_function", "id": tid, "function": f["full_name"], "auth": "user", "risk": risk,
                     "approval": rule["approval"], **({"description": f["description"][:300]} if f.get("description") else {})}}


def mcp_item(s: dict, risk: str | None, taken: set[str]) -> dict:
    """``risk`` = UC tag (None = not tagged → decided per tool when the picker chooses include_tools)."""
    tid = tl.tool_id_of(s["name"], taken)
    taken.add(tid)
    shown = risk
    risk = risk or "read"
    rule = tl.attach_rule(risk)
    return {"gateway": gt.route_of({"kind": "mcp_service", "service": s["full_name"]}), "kind": "mcp", "kind_label": "MCP 서버", "key": s["full_name"], "name": s["name"],
            "description": s.get("description") or "", "source": s["source"],
            "source_label": "Databricks 기본 제공" if s["source"] == "managed" else "과제 MCP",
            "project_key": s.get("project_key"), "user_login": bool(s.get("user_login")), "login_url": s.get("login_url"),
            "risk": shown, "risk_label": tl.RISK_WORD[shown] if shown else None, "rule": rule,
            "external": bool(s.get("url")),  # third-party server → writing tools are 외부 전송
            "tools_url": f"/api/tools/mcp/{s['full_name']}/tools",
            # include_tools must be chosen (empty allowlist is a Spec error — HRN-TOOL-01): the picker reads tools_url
            "spec": {"kind": "mcp_service", "id": tid, "service": s["full_name"], "include_tools": [], "auth": "user",
                     "risk": risk, "approval": rule["approval"]}}


def http_item(c: dict) -> dict:
    """HTTP 연결 — 에이전트는 함수 도구로 부름. 이미 감싼 함수가 있으면 그 함수, 없으면 '도구로 만들기'."""
    return {"gateway": gt.route_of({"kind": "http"}), "kind": "http", "kind_label": "HTTP 연결", "key": c["name"], "name": c["display_name"],
            "description": c.get("comment") or c.get("host") or "", "project_key": c.get("project_key"),
            "host": c.get("host"), "auth_label": c.get("auth_label"), "functions": c.get("functions") or [],
            "risk": None, "spec": None, "make_url": "/api/tools/http-functions",
            "hint": "이 연결로 부를 기능(경로 · 매개변수)을 정하면 함수 도구가 됩니다" if not c.get("functions")
            else "아래 함수 도구를 붙이세요"}


def agent_item(a: dict, taken: set[str], *, source: str) -> dict:
    name = a.get("display_name") or a.get("name") or ""
    tid = tl.tool_id_of("ask_" + (a.get("name") or "agent"), taken)
    taken.add(tid)
    ref = f"hub://{a['id']}"
    return {"kind": "agent", "kind_label": "에이전트", "key": ref, "name": name,
            "description": a.get("description") or "", "project_key": a.get("project_key"), "source": source,
            "source_label": {"hub": "게시된 에이전트", "external": "외부 에이전트", "genie": "Genie 에이전트"}[source],
            "risk": "read", "risk_label": "조회", "rule": tl.attach_rule("read"),
            "spec": {"kind": "a2a", "id": tid, "agent": ref, "auth": "user", "risk": "read", "approval": "none",
                     **({"description": name} if name else {})}}


async def _agents(x: Ctx, project: str | None, exclude: str | None, taken: set[str]) -> list[dict]:
    from backend.modules.hub import _published, can_use

    out = []
    for a in await _published(x):
        if str(a["id"]) == (exclude or "") or not can_use(x, a.get("allowed_groups")):
            continue
        out.append(agent_item(a, taken, source="hub"))
    try:
        from sqlalchemy import select

        from backend.modules.hub_access import external_agents

        async with get_state().engine.connect() as conn:
            ext = repo.rows((await conn.execute(select(external_agents).where(external_agents.c.status == "active"))).all())
        for e in ext:
            if e["allowed_groups"] and not can_use(x, e["allowed_groups"]):
                continue
            it = agent_item({**e, "id": f"ext-{e['id']}"}, taken, source="external")
            it["spec"]["agent"] = e["card_url"]
            it["key"] = e["card_url"]
            out.append(it)
    except Exception:  # noqa: BLE001 — external list is optional
        log.info("external agents unavailable for pick")
    return out


async def _genie(x: Ctx, taken: set[str]) -> list[dict]:
    try:
        d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", "/api/2.0/genie/spaces",
                                    query={"page_size": 100})
    except Exception as e:  # noqa: BLE001 — user cannot list Genie → none (no SP fallback: 권한 = 사용자)
        log.info("genie list failed: %s", type(e).__name__)
        return []
    out = []
    for s in (d or {}).get("spaces", []):
        tid = tl.tool_id_of("genie_" + (s.get("title") or "space"), taken)
        taken.add(tid)
        out.append({"kind": "agent", "kind_label": "에이전트", "key": f"genie:{s['space_id']}", "name": s.get("title") or "",
                    "description": s.get("description") or "", "source": "genie", "source_label": "Genie 에이전트",
                    "risk": "read", "risk_label": "조회", "rule": tl.attach_rule("read"),
                    "spec": {"kind": "genie_agent", "id": tid, "space_id": s["space_id"], "auth": "user", "risk": "read",
                             "approval": "none", **({"description": s["title"][:300]} if s.get("title") else {})}})
    return out


@router.get("/tools", operation_id="pick_tools")
async def pick_tools(project: str | None = None, kind: str = "all", q: str | None = None, agent: str | None = None,
                     page: int = 1, size: int = 50, x: Ctx = Depends(ctx)):
    """도구 추가 창 탭 4개 (UC 함수 · HTTP 연결 · MCP 서버 · 에이전트) — 내가 쓸 수 있는 것만.

    - fn: 그 과제 스키마의 UC 함수 (사용자 권한 목록 — 보이는 것 = 쓸 수 있는 것), 위험도 = UC tag
    - http: 그 과제 UC HTTP 연결 (MCP 아님) — 붙이려면 함수 도구로 감쌈 (``make_url``)
    - mcp: Databricks 기본 제공(system.ai) + 그 과제 MCP 서비스, 기능 고르기는 ``tools_url``
    - agent: 허브에 게시된 것 중 내가 쓸 수 있는 것 + 외부 A2A + Genie 에이전트, ``agent`` = 붙이는 에이전트(제외)
    """
    st = get_state()
    if kind != "all" and kind not in TOOL_KINDS:
        raise Problem(400, "INVALID_KIND", "kind = all · fn · http · mcp · agent")
    want = set(TOOL_KINDS) if kind == "all" else {kind}
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, project) if project else None
    if project and (p is None or not (x.is_admin or project_roles(x, p))):
        raise Problem(403, "NOT_MEMBER", "그 과제 구성원만 과제 도구를 고릅니다")
    taken: set[str] = set()
    items: list[dict] = []
    sch = st.settings.project_schema(p["key"]) if p else None
    tasks: dict[str, object] = {}
    if "mcp" in want:
        tasks["mcp_m"] = tl._list_mcp(x, "system.ai", "managed")
        if p:
            tasks["mcp_p"] = tl._list_mcp(x, f"{st.settings.catalog}.{sch}", "project")
    if "fn" in want and p:
        tasks["fn"] = tl._list_functions(x, st.settings.catalog, sch)
    if "http" in want and p:
        tasks["http"] = tl.list_connections(x, p["key"])
    if "agent" in want:
        tasks["agent"] = _agents(x, project, agent, taken)
        tasks["genie"] = _genie(x, taken)
    res = dict(zip(tasks, await asyncio.gather(*tasks.values(), return_exceptions=True)))
    for k, v in res.items():
        if isinstance(v, Exception):
            log.warning("pick %s failed: %s", k, v)
            res[k] = []
    fns = res.get("fn") or []
    fn_risks = await asyncio.gather(*(tl._uc_risk(x, "uc_function", f["full_name"]) for f in fns))
    for f, r in zip(fns, fn_risks):
        items.append(fn_item(f, r or tl.infer_tool_risk(f["name"], f.get("description") or ""), p["key"], taken))
    for c in res.get("http") or []:
        if c["kind"] == "http":
            items.append(http_item(c))
    svcs = [*(res.get("mcp_m") or []), *(res.get("mcp_p") or [])]
    svc_risks = await asyncio.gather(*(tl._uc_risk(x, "mcp_service", s["full_name"]) if s["source"] != "managed"
                                       else asyncio.sleep(0, result=None) for s in svcs))
    for s, r in zip(svcs, svc_risks):
        if s["source"] == "project":
            s["project_key"] = p["key"]
        if s.get("connection") and s.get("user_login"):
            s["login_url"] = sk.workspace_url(f"/explore/connections/{s['connection']}")
        items.append(mcp_item(s, r, taken))
    items += [*(res.get("agent") or []), *(res.get("genie") or [])]
    items = [i for i in items if match(q, i["name"], i["description"], i.get("key"))]
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in TOOL_KINDS}
    part, total = page_of(items, page, size)
    return {"items": part, "total": total, "page": page, "size": size, "counts": counts,
            "project": p["key"] if p else None, "my_role": project_role(x, p) if p else None,
            "rule_text": "쓰기 · 외부 전송 도구도 '나만' 초안에 바로 붙여 시험 — 부를 때 확인 카드(쓰기 = 질문한 사람 · "
                         "외부 전송 = 과제 오너) · 과제 · 팀 공개 · 게시 때 과제 오너 승인 · 도구 · MCP 전사 공개만 관리자 승인"}


# ── 자산 쪽에서 에이전트에 붙이기 (스킬 상세 · 연결 상세의 "에이전트에 붙이기") ─────────────────────
def can_edit_agent(x: Ctx, a: dict, p: dict) -> bool:
    """초안을 고칠 수 있는 사람 = 과제 오너 · 만드는 사람 · 관리자, 또는 '나만' 초안을 만든 본인(쓰는 사람 포함)."""
    roles = project_roles(x, p)
    if roles & {"owners", "developers", "admin"}:
        return True
    return bool(roles) and (a.get("created_by") or "").lower() == x.email.lower() and a.get("hub_status") == "private"


@router.get("/agents", operation_id="pick_agents")
async def pick_agents(q: str | None = None, project: str | None = None, x: Ctx = Depends(ctx)):
    """붙일 대상 에이전트 = 내가 초안을 고칠 수 있는 것만."""
    async with get_state().engine.connect() as conn:
        ps = {p["id"]: p for p in await repo.list_projects(conn) if p["status"] == "active"}
        ags = await repo.list_agents(conn)
    out = []
    for a in ags:
        p = ps.get(a["project_id"])
        if not p or (project and p["key"] != project) or a.get("hub_status") == "retired" or not can_edit_agent(x, a, p):
            continue
        if not match(q, a["display_name"], a["name"], p["name"]):
            continue
        sp = (a.get("draft_spec") or {}).get("spec") or {}
        out.append({"id": str(a["id"]), "name": a["name"], "display_name": a["display_name"], "project_key": p["key"],
                    "project_name": p["name"], "hub_status": a.get("hub_status"),
                    "skills": [s.get("ref") for s in sp.get("skills") or []],
                    "tools": [t.get("service") or t.get("function") or t.get("agent") or t.get("space_id")
                              for t in sp.get("tools") or []]})
    return {"items": out[:200], "total": len(out)}


def attach_to_spec(spec: dict, *, skill: str | None = None, tool: dict | None = None) -> tuple[dict, bool]:
    """Pure: add one skill ref or one tool entry to the draft (no duplicates). → (new spec, changed)."""
    import copy

    s = copy.deepcopy(spec or {})
    body = s.setdefault("spec", {})
    if skill:
        skills = body.setdefault("skills", [])
        if any(i.get("ref") == skill for i in skills):
            return s, False
        skills.append({"ref": skill})
        return s, True
    if tool:
        tools = body.setdefault("tools", [])
        key = lambda t: (t.get("kind"), t.get("service") or t.get("function") or t.get("agent") or t.get("space_id"))  # noqa: E731
        if any(key(t) == key(tool) for t in tools):
            return s, False
        t = dict(tool)
        t["id"] = tl.tool_id_of(t.get("id") or "tool", {x_.get("id") for x_ in tools})
        tools.append(t)
        return s, True
    raise Problem(400, "NOTHING_TO_ATTACH", "스킬 또는 도구를 고르세요")


from pydantic import BaseModel  # noqa: E402


class AttachIn(BaseModel):
    skill: str | None = None  # UC skill full name
    tool: dict | None = None  # a pick item's ``spec``


@router.post("/agents/{agent_id}/attach", operation_id="pick_attach")
async def attach(agent_id: str, body: AttachIn, x: Ctx = Depends(ctx)):
    """스킬 · 도구를 에이전트 초안에 바로 붙임 ('나만' 초안 = 승인 없이, 공개 · 게시 때 과제 오너가 위험 도구 승인)."""
    from agent_spec import validate_spec

    from platform_core import audit

    st = get_state()
    async with st.engine.begin() as conn:
        try:
            a = await repo.get_agent(conn, agent_id)
        except Exception as e:  # noqa: BLE001
            raise Problem(404, "NOT_FOUND", "에이전트를 찾을 수 없습니다") from e
        if a is None:
            raise Problem(404, "NOT_FOUND", "에이전트를 찾을 수 없습니다")
        p = await repo.get_project(conn, a["project_key"])
        if not can_edit_agent(x, a, p):
            raise Problem(403, "FORBIDDEN", "이 에이전트 초안을 고칠 권한이 없습니다")
        if body.tool and body.tool.get("kind") == "mcp_service" and not body.tool.get("include_tools"):
            raise Problem(400, "EMPTY_ALLOWLIST", "MCP 서버는 쓸 기능을 하나 이상 고르세요")
        before = a.get("draft_spec") or {}
        spec, changed = attach_to_spec(before, skill=body.skill, tool=body.tool)
        if changed:
            bad = tl.new_spec_errors(before, spec)
            if bad:
                raise Problem(422, "SPEC_INVALID", "이 에이전트에 붙일 수 없습니다", bad[0].message,
                              errors=[e.model_dump() for e in bad])
            await repo.save_draft(conn, agent_id, spec)
            await audit.record(conn, actor=x.email, action="agent.attach", target_type="agent", target_id=agent_id,
                               project_id=p["id"], detail={"skill": body.skill, "tool": body.tool})
    risk = (body.tool or {}).get("risk") or "read"
    return {"changed": changed, "agent_id": agent_id, "rule": tl.attach_rule(risk),
            "validation": validate_spec(spec).model_dump() if spec.get("spec") else None,
            "build_url": f"/agents/{agent_id}/build"}
