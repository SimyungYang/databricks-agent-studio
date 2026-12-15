"""/api/hub (UI v2) — 허브 카드(접근 상태 · 분류 · 평점) · 접근 요청 · 외부 A2A 에이전트 (ui-plan-v2 5.2 · 5.3 · 6.3).

- 카드: published agents the caller can use AND the ones they cannot (locked, "접근 요청"), with a 👍👎 rating,
  user count and the caller's pending request. Locked cards expose only what the hub card already shows.
- 접근 요청: requester → owners of the agent's project decide. Approval re-uses the members API path
  (provisioner Job adds the requester to ``agt-<key>-users``); rejection only records the decision.
- 외부 A2A: owners · admins register an agent card URL; the shell reads the card once (name · skills · url).

Native 근거 (R30):
- hub.access_requests — native 없음: 에이전트 사용 승인은 "과제 사용자 그룹에 넣기"라 UC 접근 요청(securable 단위)으로
  표현되지 않음. 승인 결과는 native(계정 그룹 · 프로비저너 Job)로 적용되고, 표에는 요청 · 결정 흐름만 남김.
  데이터 권한 요청은 이 표를 쓰지 않음 — UC Request for Access(딥링크 · 요청 내용 미리 채우기, 대상 화면 담당).
- hub.external_agents — 원본 이전 예정: UC agent services(Beta, 관리자 승인 방식) — A2A 담당.
- hub.pins — native 없음: 사용자 즐겨찾기 순서. 메뉴 설정처럼 워크스페이스 홈 파일로 옮기는 안을 메뉴 담당과 검토.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import (Column, Date, DateTime, Integer, MetaData, Table, Text, and_, desc, func, select, update)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.schema import chat_turns

router = APIRouter(prefix="/api/hub", tags=["hub-access"])

_md = MetaData()
access_requests = Table(
    "access_requests", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("agent_id", UUID(as_uuid=True), nullable=False),
    Column("project_key", Text, nullable=False), Column("requester", Text, nullable=False),
    Column("reason", Text, nullable=False), Column("period_days", Integer), Column("status", Text, nullable=False),
    Column("decided_by", Text), Column("decided_at", DateTime(timezone=True)), Column("comment", Text),
    Column("job_run_id", UUID(as_uuid=True)), Column("created_at", DateTime(timezone=True), server_default=func.now()),
    schema="hub")
external_agents = Table(
    "external_agents", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("name", Text, nullable=False),
    Column("display_name", Text, nullable=False), Column("description", Text, nullable=False),
    Column("provider", Text, nullable=False), Column("card_url", Text, nullable=False), Column("card", JSONB),
    Column("project_key", Text), Column("category", Text), Column("allowed_groups", ARRAY(Text), nullable=False),
    Column("status", Text, nullable=False), Column("created_by", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now()), schema="hub")
# 게시 요청 · 허브 공식 (migration hub_access_0002 — routes in release.py)
publish_requests = Table(
    "publish_requests", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("agent_id", UUID(as_uuid=True), nullable=False),
    Column("project_key", Text, nullable=False), Column("kind", Text, nullable=False),
    Column("version_id", UUID(as_uuid=True)), Column("semver", Text), Column("requester", Text, nullable=False),
    Column("memo", Text), Column("status", Text, nullable=False), Column("checks", JSONB), Column("meta", JSONB),
    Column("owner_by", Text), Column("owner_at", DateTime(timezone=True)), Column("admin_by", Text),
    Column("admin_at", DateTime(timezone=True)), Column("decided_by", Text), Column("decided_at", DateTime(timezone=True)),
    Column("comment", Text), Column("job_run_id", UUID(as_uuid=True)),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()), schema="hub")
official_agents = Table(
    "official_agents", _md,
    Column("agent_id", UUID(as_uuid=True), primary_key=True), Column("status", Text, nullable=False),
    Column("team", Text, nullable=False), Column("contact", Text), Column("since", Date), Column("until", Date),
    Column("request_id", UUID(as_uuid=True)), Column("approved_by", Text), Column("retired_by", Text),
    Column("retired_at", DateTime(timezone=True)), Column("retire_reason", Text),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()), schema="hub")


async def official_map(conn) -> dict[str, dict]:
    """agent id → live official row (status = official). Missing table (migration not applied) → {}."""
    try:
        rs = repo.rows((await conn.execute(select(official_agents).where(official_agents.c.status == "official"))).all())
    except Exception:  # noqa: BLE001 — before hub_access_0002 the hub shows no official agents
        return {}
    return {str(r["agent_id"]): r for r in rs}


def scope_of(published: bool, official: dict | None) -> str:
    """공개 범위 3단계: 나만(private — 게시본 없음, 미리보기만) · 과제 · 팀(team — 게시본, 과제 그룹) · 허브 공식(official)."""
    if official and official.get("status") == "official":
        return "official"
    return "team" if published else "private"


def can_use(x: Ctx, allowed_groups: list[str] | None) -> bool:
    return x.is_admin or bool(set(allowed_groups or []) & set(x.groups))


def rating_of(up: int, down: int) -> dict[str, Any]:
    """👍👎 → 5-point score (1차 평점 = 의견 집계, spec 7.2). None until 3 votes."""
    n = up + down
    if n < 3:
        return {"score": None, "votes": n, "up": up, "down": down}
    return {"score": round(1 + 4 * up / n, 1), "votes": n, "up": up, "down": down}


CATEGORY_LABEL = {"data": "데이터", "docs": "문서", "task": "업무 처리", "router": "분류 · 배정", "report": "보고서",
                  "qa": "문서", "hr": "인사", "finance": "재무", "sales": "영업", "general": "일반"}


def examples_of(spec: dict | None, templates: dict | None = None, row_template: str | None = None) -> list[str]:
    """1 게시본 metadata.example_questions → 2 metadata.template 의 템플릿 → 3 행 template_id 의 템플릿."""
    md = (spec or {}).get("metadata") or {}
    if md.get("example_questions"):
        return list(md["example_questions"])[:5]
    for tid in (md.get("template"), row_template):
        t = (templates or {}).get(tid or "")
        if t and t.get("example_questions"):
            return list(t["example_questions"])[:5]
    return []


def category_of(template: dict | None, spec: dict | None = None) -> str:
    """Spec ``metadata.tags`` ``category:<분류>`` wins (sample agents), then the template category."""
    for t in ((spec or {}).get("metadata") or {}).get("tags") or []:
        if isinstance(t, str) and t.startswith("category:") and t[9:].strip():
            return t[9:].strip()
    c = (template or {}).get("category") or "general"
    return CATEGORY_LABEL.get(c, c)


async def _stats(conn, agent_ids: list) -> dict[str, dict]:
    if not agent_ids:
        return {}
    q = (select(chat_turns.c.agent_id, func.count(func.distinct(chat_turns.c.user_email)),
                func.count().filter(chat_turns.c.feedback_value.is_(True)),
                func.count().filter(chat_turns.c.feedback_value.is_(False)))
         .where(chat_turns.c.agent_id.in_(agent_ids)).group_by(chat_turns.c.agent_id))
    return {str(r[0]): {"users": r[1], "up": r[2], "down": r[3]} for r in (await conn.execute(q)).all()}


async def _my_requests(conn, email: str) -> dict[str, dict]:
    q = (select(access_requests).where(access_requests.c.requester == email)
         .order_by(desc(access_requests.c.created_at)).limit(200))
    out: dict[str, dict] = {}
    for r in repo.rows((await conn.execute(q)).all()):
        out.setdefault(str(r["agent_id"]), r)
    return out


@router.get("/cards", operation_id="hub_cards")
async def cards(q: str | None = None, x: Ctx = Depends(ctx), scope: str = "official"):
    """Hub list v2: usable + locked internal agents and external A2A agents (one shape).

    ``scope=official`` (default, 허브 목록 · 통합 검색) = 허브 공식 에이전트 + 등록된 외부 A2A only;
    ``scope=all`` = every published agent (허브 상세 — 과제 · 팀 공개 에이전트도 링크로 열림)."""
    from backend.modules.hub import authoring_mode_of, is_code_app

    st = get_state()
    async with st.engine.connect() as conn:
        from backend.modules.hub import published_all

        pub = await published_all(conn)
        projects = {p["key"]: p for p in await repo.list_projects(conn)}
        stats = await _stats(conn, [a["id"] for a in pub])
        mine = await _my_requests(conn, x.email)
        offs = await official_map(conn)
        ext = repo.rows((await conn.execute(select(external_agents).where(external_agents.c.status == "active"))).all())
    out = []
    for a in pub:
        off = offs.get(str(a["id"]))
        if scope == "official" and not off:
            continue
        if q and q.lower() not in f"{a['name']} {a['display_name']} {a.get('description') or ''}".lower():
            continue
        t = st.templates.get(a.get("template_id") or "") or {}
        s = stats.get(str(a["id"]), {"users": 0, "up": 0, "down": 0})
        usable = can_use(x, a.get("allowed_groups")) or bool(off)  # 허브 공식 = 모든 사용자
        req = mine.get(str(a["id"]))
        p = projects.get(a["project_key"]) or {}
        out.append({"id": str(a["id"]), "source": "internal", "display_name": a["display_name"], "name": a["name"],
                    "description": a.get("description") or "", "project_key": a["project_key"],
                    "project_name": p.get("name") or a["project_key"], "owner_email": p.get("owner_email"),
                    "category": category_of(t, a.get("spec")), "authoring_mode": authoring_mode_of(a.get("spec")),
                    "runtime": "code-app" if is_code_app(a) else "shared-harness", "semver": a["semver"],
                    "access": "ok" if usable else ("requested" if req and req["status"] == "pending" else "locked"),
                    "request": {"id": str(req["id"]), "status": req["status"]} if req else None,
                    "rating": rating_of(s["up"], s["down"]), "users": s["users"],
                    "example_questions": examples_of(a.get("spec"), st.templates, a.get("template_id")), "published_at": a.get("published_at"),
                    "is_builder": bool(p and project_roles(x, p) & {"owners", "developers", "admin"}),
                    "scope": scope_of(True, off),
                    "official": {"team": off["team"], "contact": off.get("contact"), "since": off.get("since"),
                                 "until": off.get("until")} if off else None})
    for e in ext:
        if q and q.lower() not in f"{e['name']} {e['display_name']} {e['description']}".lower():
            continue
        usable = not e["allowed_groups"] or can_use(x, e["allowed_groups"])
        out.append({"id": f"ext-{e['id']}", "source": "external", "display_name": e["display_name"], "name": e["name"],
                    "description": e["description"], "project_key": e.get("project_key"), "project_name": e["provider"],
                    "owner_email": e["created_by"], "category": e.get("category") or "외부", "authoring_mode": "external",
                    "runtime": "a2a", "semver": str((e.get("card") or {}).get("version") or ""),
                    "access": "ok" if usable else "locked", "request": None, "rating": rating_of(0, 0), "users": 0,
                    "example_questions": [], "published_at": e.get("created_at"), "is_builder": False,
                    "card_url": e["card_url"], "scope": "official",
                    "official": {"team": e["provider"], "contact": e["created_by"], "since": e.get("created_at"), "until": None}})
    out.sort(key=lambda c: (c["access"] != "ok", -(c["users"] or 0), c["display_name"]))
    return {"items": out}


@router.get("/cards/{card_id}", operation_id="hub_card")
async def card(card_id: str, x: Ctx = Depends(ctx)):
    """One card — readable without access (소개 탭 · 잠금 화면). Usable agents also return what they use."""
    items = (await cards(None, x, scope="all"))["items"]
    c = next((i for i in items if i["id"] == card_id), None)
    if c is None:
        raise not_found("에이전트")
    if c["source"] == "external":
        async with get_state().engine.connect() as conn:
            e = repo.row((await conn.execute(select(external_agents).where(
                external_agents.c.id == uuid.UUID(card_id.removeprefix("ext-"))))).first())
        c["card"] = (e or {}).get("card") or {}
        return c
    st = get_state()
    async with st.engine.connect() as conn:
        pl = await _hub_placement(conn, card_id)
        v = await repo.get_version(conn, pl["agent_version_id"]) if pl else None
        vs = await repo.versions(conn, card_id)
    spec = ((v or {}).get("spec") or {}).get("spec") or {}
    names = await connection_names(c.get("project_key"))
    c["uses"] = {"skills": [s.get("ref", "").split(".")[-1] for s in spec.get("skills") or []],
                 "tools": [t.get("description") or t.get("id") for t in spec.get("tools") or [] if t.get("kind") not in ("genie_agent",)],
                 "knowledge": [names.get(k.get("block") or "", "문서 지식") for k in spec.get("knowledge") or []]
                 + [names.get(t.get("space_id") or "", t.get("description") or "데이터 질문") for t in spec.get("tools") or [] if t.get("kind") == "genie_agent"]}
    c["recent"] = [{"semver": vv["semver"], "status": vv["status"], "created_at": vv["created_at"]} for vv in vs[:5]]
    c["model"] = (spec.get("model") or {}).get("service")
    c["app"] = await app_state_of((v or {}).get("compiled") or {})
    return c


async def app_state_of(compiled: dict) -> dict | None:
    """Per-agent app (compiled.runtime_kind = agent_app) state for the hub head · chat lock (목업 agDown).
    ``down`` = the chat is locked: stopped · error (deploying/starting = ``waking``, not locked). None = shared runtime."""
    if compiled.get("runtime_kind") != "agent_app" or not compiled.get("app_name"):
        return None
    from backend.modules.runtime import app_info, wake_state

    info = await asyncio.to_thread(app_info, getattr(get_state().jobs, "w", None), compiled["app_name"])
    if not info.get("readable"):
        return {"name": compiled["app_name"], "state": "unknown", "down": False, "url": compiled.get("app_url")}
    ws = wake_state(info.get("app_state"), info.get("compute_state"))
    return {"name": compiled["app_name"], "url": info.get("url") or compiled.get("app_url"), "state": ws["state"],
            "down": ws["state"] in ("stopped", "error"), "detail": ws.get("detail"),
            "app_state": info.get("app_state"), "compute_state": info.get("compute_state"),
            "size": info.get("compute_size"), "instances": info.get("instances"), "sp_name": info.get("sp_name"),
            "sp_client_id": info.get("sp_client_id"), "scopes": info.get("user_api_scopes") or [],
            "deployment": info.get("deployment"), "links": info.get("links")}


async def connection_names(project_key: str | None) -> dict[str, str]:
    """Data connection resource (index · Genie space) → display name, for people-readable "쓰는 것"."""
    if not project_key:
        return {}
    try:
        from backend.modules.data_connect import T_CONN
    except ImportError:
        return {}
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, project_key)
        if p is None:
            return {}
        rows_ = repo.rows((await conn.execute(select(T_CONN).where(T_CONN.c.project_id == p["id"]))).all())
    out = {}
    for r in rows_:
        for key in {r.get("resource_ref"), (r.get("config") or {}).get("index"), (r.get("config") or {}).get("space_id")}:
            if key:
                out[str(key)] = r.get("display_name") or r.get("name") or "데이터 연결"
    return out


@router.get("/connection-names", operation_id="hub_connection_names")
async def connection_names_api(project: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, project)
    if p is None or not (x.is_admin or project_roles(x, p)):
        raise forbidden()
    return {"items": await connection_names(project)}


# ── 접근 요청 ─────────────────────────────────────────────────────────────────────────────
class AccessIn(BaseModel):
    reason: str = Field(min_length=2, max_length=1000)
    period_days: int | None = Field(default=None, ge=1, le=365)


@router.post("/agents/{agent_id}/access-requests", status_code=201, operation_id="hub_access_request")
async def request_access(agent_id: str, body: AccessIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        try:
            a = await repo.get_agent(conn, agent_id)
        except Exception as e:  # noqa: BLE001
            raise not_found("에이전트") from e
        if a is None:
            raise not_found("에이전트")
        pl = await _hub_placement(conn, agent_id)
        if pl is None or not pl["active"]:
            raise Problem(409, "AGENT_NOT_PLACED", "게시된 에이전트에만 접근을 요청할 수 있습니다")
        if can_use(x, pl["allowed_groups"]):
            raise Problem(409, "ALREADY_ALLOWED", "이미 쓸 수 있는 에이전트입니다")
        dup = repo.row((await conn.execute(select(access_requests).where(and_(
            access_requests.c.agent_id == a["id"], access_requests.c.requester == x.email,
            access_requests.c.status == "pending")))).first())
        if dup:
            return {"request": dup, "duplicate": True}
        rid = uuid.uuid4()
        await conn.execute(access_requests.insert().values(
            id=rid, agent_id=a["id"], project_key=a["project_key"], requester=x.email, reason=body.reason,
            period_days=body.period_days, status="pending"))
        await audit.record(conn, actor=x.email, action="hub.access.request", target_type="agent", target_id=str(a["id"]),
                           detail={"request_id": str(rid), "period_days": body.period_days})
        r = repo.row((await conn.execute(select(access_requests).where(access_requests.c.id == rid))).first())
    return {"request": r, "duplicate": False}


def decidable(x: Ctx, project: dict | None) -> bool:
    return bool(project) and bool(project_roles(x, project) & {"owners", "admin"})


async def requests_for(x: Ctx, *, mine: bool = False, pending_only: bool = True, agent_id: str | None = None) -> list[dict]:
    st = get_state()
    q = select(access_requests).order_by(desc(access_requests.c.created_at)).limit(200)
    if mine:
        q = q.where(access_requests.c.requester == x.email)
    if pending_only:
        q = q.where(access_requests.c.status == "pending")
    if agent_id:
        q = q.where(access_requests.c.agent_id == uuid.UUID(agent_id))
    async with st.engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(q)).all())
        projects = {p["key"]: p for p in await repo.list_projects(conn)}
        names = {}
        for r in rows_:
            aid = str(r["agent_id"])
            if aid not in names:
                a = await repo.get_agent(conn, aid)
                names[aid] = (a or {}).get("display_name") or "에이전트"
    out = []
    for r in rows_:
        if not mine and not decidable(x, projects.get(r["project_key"])):
            continue
        out.append(r | {"agent_display_name": names.get(str(r["agent_id"])), "project_name": (projects.get(r["project_key"]) or {}).get("name")})
    return out


@router.get("/access-requests", operation_id="hub_access_requests")
async def list_requests(scope: str = "todo", agent_id: str | None = None, x: Ctx = Depends(ctx)):
    """scope=todo — requests I can decide · scope=mine — what I asked (any status)."""
    if scope == "mine":
        return {"items": await requests_for(x, mine=True, pending_only=False)}
    return {"items": await requests_for(x, pending_only=scope != "all", agent_id=agent_id)}


class DecideIn(BaseModel):
    decision: str = Field(pattern=r"^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/access-requests/{rid}/decide", operation_id="hub_access_decide")
async def decide(rid: str, body: DecideIn, x: Ctx = Depends(ctx)):
    """Owner decision. Approve → members API (project users group, provisioner Job)."""
    st = get_state()
    async with st.engine.connect() as conn:
        try:
            r = repo.row((await conn.execute(select(access_requests).where(access_requests.c.id == uuid.UUID(rid)))).first())
        except ValueError as e:
            raise not_found("접근 요청") from e
        if r is None:
            raise not_found("접근 요청")
        p = await repo.get_project(conn, r["project_key"])
    if not decidable(x, p):
        raise forbidden("이 에이전트 과제의 오너만 결정할 수 있습니다")
    if r["status"] != "pending":
        raise Problem(409, "ALREADY_DECIDED", "이미 처리한 요청입니다", current=r["status"])
    job = None
    if body.decision == "approve":
        from backend.modules.model import submit_provisioner

        job = await submit_provisioner(st, x, p, reason="access.approve", members=[[r["requester"], "users"]],
                                       audit_action="hub.access.approve",
                                       audit_detail={"request_id": rid, "email": r["requester"]})
    async with st.engine.begin() as conn:
        await conn.execute(update(access_requests).where(access_requests.c.id == r["id"]).values(
            status="approved" if body.decision == "approve" else "rejected", decided_by=x.email, decided_at=repo.now(),
            comment=body.comment, job_run_id=uuid.UUID(str(job["job_run"])) if job and job.get("job_run") else None))
        if body.decision == "reject":
            await audit.record(conn, actor=x.email, action="hub.access.reject", target_type="access_request",
                               target_id=rid, detail={"email": r["requester"]})
    return {"ok": True, "status": "approved" if body.decision == "approve" else "rejected", "job": job}


@router.post("/access-requests/{rid}/cancel", operation_id="hub_access_cancel")
async def cancel(rid: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.begin() as conn:
        res = await conn.execute(update(access_requests).where(and_(
            access_requests.c.id == uuid.UUID(rid), access_requests.c.requester == x.email,
            access_requests.c.status == "pending")).values(status="cancelled", decided_at=repo.now()))
    if not res.rowcount:
        raise not_found("접근 요청")
    return {"ok": True}


# ── 외부 A2A 에이전트 ─────────────────────────────────────────────────────────────────────
class ExternalIn(BaseModel):
    card_url: str = Field(pattern=r"^https://", max_length=500)
    project_key: str | None = None
    category: str | None = Field(default=None, max_length=40)
    display_name: str | None = Field(default=None, max_length=80)
    open_to_all: bool = True


def fetch_card(url: str) -> dict:
    """Read an A2A agent card (``/.well-known/agent-card.json`` or the given URL)."""
    import httpx

    u = url if url.endswith(".json") else url.rstrip("/") + "/.well-known/agent-card.json"
    r = httpx.get(u, timeout=15, follow_redirects=True)
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}")
    d = r.json()
    if not isinstance(d, dict) or not d.get("name"):
        raise RuntimeError("agent card has no name")
    return d


@router.get("/external-agents", operation_id="hub_external_list")
async def external_list(x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(external_agents).order_by(desc(external_agents.c.created_at)))).all())
    return {"items": [r for r in rows_ if r["status"] == "active" and (not r["allowed_groups"] or can_use(x, r["allowed_groups"]))]}


@router.post("/external-agents", status_code=201, operation_id="hub_external_register")
async def external_register(body: ExternalIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key) if body.project_key else None
    if not (x.is_admin or (p and project_roles(x, p) & {"owners"})):
        raise forbidden("플랫폼 관리자나 과제 오너만 외부 에이전트를 등록할 수 있습니다")
    try:
        c = await asyncio.to_thread(fetch_card, body.card_url)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "AGENT_CARD_UNREADABLE", "에이전트 카드를 읽지 못했습니다 — 주소와 인증을 확인하세요", str(e)[:300]) from e
    groups = [] if body.open_to_all or not p else [f"agt-{p['key']}-{r}" for r in ("owners", "developers", "users")]
    eid = uuid.uuid4()
    async with st.engine.begin() as conn:
        try:
            await conn.execute(external_agents.insert().values(
                id=eid, name=str(c.get("name"))[:80], display_name=(body.display_name or str(c.get("name")))[:80],
                description=str(c.get("description") or "")[:1000],
                provider=str((c.get("provider") or {}).get("organization") or "외부")[:80], card_url=body.card_url,
                card=c, project_key=body.project_key, category=body.category, allowed_groups=groups, status="active",
                created_by=x.email))
        except Exception as e:  # noqa: BLE001
            if "unique" in str(e).lower() or "duplicate" in str(e).lower():
                raise Problem(409, "EXTERNAL_EXISTS", "이미 등록한 에이전트 카드입니다") from e
            raise
        await audit.record(conn, actor=x.email, action="hub.external.register", target_type="external_agent",
                           target_id=str(eid), detail={"card_url": body.card_url})
    return {"id": f"ext-{eid}", "name": c.get("name"), "skills": [s.get("name") for s in c.get("skills") or []]}


@router.delete("/external-agents/{eid}", operation_id="hub_external_retire")
async def external_retire(eid: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.begin() as conn:
        r = repo.row((await conn.execute(select(external_agents).where(external_agents.c.id == uuid.UUID(eid.removeprefix("ext-"))))).first())
        if r is None:
            raise not_found("외부 에이전트")
        if not (x.is_admin or r["created_by"].lower() == x.email.lower()):
            raise forbidden()
        await conn.execute(update(external_agents).where(external_agents.c.id == r["id"]).values(status="retired"))
    return {"ok": True}


async def _hub_placement(conn, agent_id):
    from backend.modules.hub import hub_placement

    return await hub_placement(conn, agent_id)
