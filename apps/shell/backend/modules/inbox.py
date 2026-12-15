"""/api/inbox · /api/search (헤더 — 작업함 · 알림 · 통합 검색).

작업함 = 등록된 "항목 종류"(InboxKind)를 모두 읽어 한 목록으로 (T190A). 종류는 등록제 — 다른 모듈이
``register(InboxKind(...))`` 한 줄로 더한다(규약: docs/impl-v3-a.md 3장). 한 원천이 실패하면 경고 한 줄, 500 없음.

| 칸 | 뜻 |
|---|---|
| todo (처리할 것) | 내가 처리할 승인 · 확인 — 자기 요청은 빠짐(자기 승인 금지: 다른 과제 오너 · 관리자가 처리) |
| mine (내 요청) | 내가 보낸 요청과 상태 |
| done (처리한 것) | 내가 처리한 것 (최근) |
| notices (알림) | 끝난 작업 (최근 3일) |

처리 = ``POST /api/inbox/decide`` — 종류의 ``decide`` 로 넘김(그 종류의 원래 API · 권한 검사를 그대로 씀).
``decide`` 가 없는 종류는 화면에서 처리(``to`` 주소).
통합 검색 = agents · hub · skills · knowledge · projects the caller can see (name · description match).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import and_, desc, select

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem
from backend.state import get_state
from platform_core.schema import agents as T_AGENTS
from platform_core.schema import approvals as T_APPROVALS
from platform_core.schema import chat_turns, job_runs, projects as T_PROJECTS

log = logging.getLogger(__name__)
router = APIRouter(tags=["inbox"])

BOXES = ("todo", "mine", "done", "notices")


# ═══════════════════════════════════════════════════════════════════════════════
# 등록 규약 — 항목 종류 (other modules register their own kinds)
# ═══════════════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class Action:
    id: str                 # 'approved' · 'rejected' · 'done' … (decide 에 그대로 넘김)
    label: str              # 단추 글자 '승인' · '반려'
    reason: bool = False    # True = 사유 필수 (반려)


APPROVE = (Action("approved", "승인"), Action("rejected", "반려", reason=True))

Source = Callable[[Ctx], Awaitable[list[dict]]]
Decide = Callable[[Ctx, str, str, "str | None"], Awaitable[dict]]


@dataclass(frozen=True)
class InboxKind:
    kind: str                       # 'publish' · 'access_request' … (영문 소문자 · _)
    label: str                      # 작업함 종류 칩 · 행 머리 글자 ('게시 승인')
    box: str                        # todo · mine · done · notices
    source: Source                  # (x) → items (``item()`` 으로 만든 dict 목록)
    decide: Decide | None = None    # (x, ref, action, comment) → dict. 없으면 화면(to)에서 처리
    actions: tuple[Action, ...] = ()
    approver: str = "owner"         # 누가 처리하나: owner(과제 오너) · admin(관리자) · self(본인 — 도구 실행 확인)
    rule: str | None = None         # 관리 › 승인 규칙 행 id (목업 IBX_KRULE: r-pub · r-wide · r-off …)
    order: int = 100                # 처리할 것 안 순서 (작을수록 위)
    module: str = field(default="")  # 등록한 모듈 (경고 문구 · 문서용)


REGISTRY: dict[tuple[str, str], InboxKind] = {}


def register(k: InboxKind) -> InboxKind:
    """Add (or replace — re-import safe) one kind in one box. Call at module import time."""
    if k.box not in BOXES:
        raise ValueError(f"box must be one of {BOXES}")
    REGISTRY[(k.box, k.kind)] = k
    return k


def kinds(box: str | None = None) -> list[InboxKind]:
    return sorted((k for k in REGISTRY.values() if box is None or k.box == box), key=lambda k: (k.order, k.kind))


def item(kind: str, ref: str, title: str, to: str, *, sub: str = "", at=None, icon: str = "inbox",
         by: str | None = None, project: dict | None = None, status: str | None = None,
         status_label: str | None = None, rows: list[list[str]] | None = None, **extra) -> dict[str, Any]:
    """One inbox row. ``id`` = '<kind>:<ref>' (decide 가 이 id 로 종류를 찾음). ``by`` = 요청한 사람 이메일
    (todo 에서 by == 나 → 자기 요청이라 빠짐). ``project`` = {key, name}. ``rows`` = 상세 칸 [[이름, 값]]."""
    return {"id": f"{kind}:{ref}", "kind": kind, "ref": str(ref), "title": title, "sub": sub, "at": at, "to": to,
            "icon": icon, "by": by, "project": project, "status": status, "status_label": status_label,
            "rows": rows or [], **extra}


def pj(p: dict | None) -> dict | None:
    return {"key": p["key"], "name": p["name"]} if p else None


async def owned_projects(x: Ctx) -> list[dict]:
    """Projects where the caller is 과제 오너 (agt-<key>-owners or owner_email) — for owner-approved kinds."""
    async with get_state().engine.connect() as conn:
        ps = await repo.list_projects(conn)
    return [p for p in ps if "owners" in project_roles(x, p)]


def can_approve(x: Ctx, project: dict | None, requested_by: str | None) -> bool:
    """자기 승인 금지 공통 판정: 요청한 사람 ≠ 나, 그리고 (그 과제 오너 또는 관리자)."""
    if requested_by and requested_by.lower() == x.email.lower():
        return False
    return x.is_admin or bool(project and "owners" in project_roles(x, project))


def _decorate(k: InboxKind, i: dict) -> dict:
    return {"kind_label": k.label, "approver": k.approver, "rule": k.rule,
            "actions": [a.__dict__ for a in k.actions] if k.decide else [], "screen": k.decide is None, "self_approve": False} | i


async def _safe(k: InboxKind, x: Ctx, warnings: list[str]) -> list[dict]:
    try:
        return [_decorate(k, i) for i in await k.source(x)]
    except Exception as e:  # noqa: BLE001 — one broken source must not hide the others
        log.warning("inbox source %s/%s failed: %s", k.box, k.kind, type(e).__name__)
        warnings.append(f"{k.label}을(를) 읽지 못해 일부만 보입니다")
        return []


def _at(i: dict) -> str:
    return str(i.get("at") or "")


async def collect(x: Ctx) -> dict:
    w: list[str] = []
    ks = kinds()
    parts = await asyncio.gather(*(_safe(k, x, w) for k in ks))
    out: dict[str, list[dict]] = {b: [] for b in BOXES}
    for k, items in zip(ks, parts):
        out[k.box].extend(items)
    me = x.email.lower()
    from backend.deps import SELF_APPROVE_LABEL, self_approve_allowed

    todo = []
    for i in out["todo"]:  # 자기 요청 → 내 요청에만. 단독 관리자 자기 승인 규칙이 켜진 종류만 남김(배지 · 사유 필수)
        if (i.get("by") or "").lower() != me:
            todo.append(i)
        elif i.get("actions") and await self_approve_allowed(x, i["kind"]):
            todo.append(i | {"self_approve": True, "self_approve_label": SELF_APPROVE_LABEL,
                             "actions": [{**a, "reason": True} for a in i["actions"]]})
    out["todo"] = todo
    order = {k.kind: k.order for k in ks}
    out["todo"].sort(key=_at, reverse=True)
    out["todo"].sort(key=lambda i: order.get(i["kind"], 100))
    for b in ("mine", "done", "notices"):
        out[b].sort(key=_at, reverse=True)
    out["done"] = out["done"][:50]
    counts: dict[str, int] = {}
    for i in out["todo"]:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return {**out, "counts": counts, "warnings": w,
            "kinds": [{"kind": k.kind, "label": k.label, "box": k.box, "approver": k.approver, "rule": k.rule,
                       "actions": [a.__dict__ for a in k.actions] if k.decide else []} for k in ks]}


@router.get("/api/inbox", operation_id="inbox")
async def inbox(x: Ctx = Depends(ctx)):
    return await collect(x)


class DecideIn(BaseModel):
    id: str = Field(min_length=3, max_length=200, description="'<kind>:<ref>' from /api/inbox")
    action: str = Field(min_length=2, max_length=40)
    comment: str | None = Field(default=None, max_length=1000)


async def decide_one(x: Ctx, body: DecideIn) -> dict:
    kind, _, ref = body.id.partition(":")
    k = REGISTRY.get(("todo", kind))
    if k is None or not ref:
        raise Problem(404, "INBOX_KIND_UNKNOWN", "작업함에 없는 항목입니다", body.id)
    if k.decide is None:
        raise Problem(409, "INBOX_SCREEN_ONLY", "이 항목은 화면에서 처리합니다", kind)
    a = next((a for a in k.actions if a.id == body.action), None)
    if a is None:
        raise Problem(400, "INBOX_ACTION_INVALID", "할 수 없는 처리입니다", f"{kind}: {body.action}")
    if a.reason and not (body.comment or "").strip():
        raise Problem(400, "INBOX_REASON_REQUIRED", f"{a.label} 사유를 적어 주세요")
    return {"id": body.id, "action": a.id, "result": await k.decide(x, ref, a.id, body.comment)}


@router.post("/api/inbox/decide", operation_id="inbox_decide")
async def decide(body: DecideIn, x: Ctx = Depends(ctx)):
    """처리 하나 — 종류의 원래 API(권한 검사 · 감사 기록 포함)로 넘김."""
    return await decide_one(x, body)


class DecideManyIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=50)
    action: str = Field(min_length=2, max_length=40)
    comment: str | None = Field(default=None, max_length=1000)


@router.post("/api/inbox/decide-many", operation_id="inbox_decide_many")
async def decide_many(body: DecideManyIn, x: Ctx = Depends(ctx)):
    """같은 종류 여러 건 한꺼번에 — 건마다 결과(실패해도 나머지는 계속)."""
    out = []
    for i in body.ids:
        try:
            out.append({"ok": True, **await decide_one(x, DecideIn(id=i, action=body.action, comment=body.comment))})
        except Problem as e:
            out.append({"ok": False, "id": i, "code": e.code, "title": e.title})
        except Exception as e:  # noqa: BLE001 — one failure must not stop the rest
            log.warning("inbox decide %s failed: %s", i, type(e).__name__)
            out.append({"ok": False, "id": i, "code": "INTERNAL", "title": "처리하지 못했습니다"})
    return {"items": out, "ok": sum(1 for r in out if r["ok"]), "failed": sum(1 for r in out if not r["ok"])}


# ═══════════════════════════════════════════════════════════════════════════════
# 셸 기본 종류 (원천이 이미 있는 것)
# ═══════════════════════════════════════════════════════════════════════════════
JOB_TEXT = {
    "agent_publish": ("게시", "에이전트 게시"), "agent_preview": ("미리보기", "초안 미리보기 준비"),
    "provisioner_ws": ("과제 준비", "과제 자원 준비"), "skills_publish": ("스킬 게시", "스킬 게시"),
    "skills_test": ("스킬 시험", "스킬 시험"), "quality_evaluator": ("평가", "품질 평가"),
    "quality_issue_scan": ("문제 찾기", "나쁜 답 찾기"), "data_rag_ingest": ("색인", "문서 색인"),
    "data_genie_builder": ("데이터 연결", "데이터 질문 연결"), "data_search_eval": ("검색 비교", "검색 방식 비교"),
}
DECIDED = {"pending": "대기", "approved": "승인됨", "rejected": "반려", "cancelled": "취소", "done": "완료"}


async def _projects_by(key: str = "key") -> dict:
    async with get_state().engine.connect() as conn:
        return {p[key]: p for p in await repo.list_projects(conn)}


# ── 접근 요청 (과제 오너) ─────────────────────────────────────────────────────────
async def _access_todo(x: Ctx) -> list[dict]:
    from backend.modules.hub_access import requests_for

    return [item("access_request", r["id"], f"{r['requester']} 님이 \"{r['agent_display_name']}\" 사용을 요청",
                 f"/agents/{r['agent_id']}/access", sub=f"\"{r['reason'][:40]}\"", at=r["created_at"], icon="lock",
                 by=r["requester"], project={"key": r["project_key"], "name": r.get("project_name") or r["project_key"]},
                 rows=[["이유", r["reason"]], ["기간", f"{r['period_days']}일" if r.get("period_days") else "정하지 않음"]])
            for r in await requests_for(x)]


async def _access_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    from backend.modules.hub_access import DecideIn as AccessIn, decide as access_decide

    return await access_decide(ref, AccessIn(decision="approve" if action == "approved" else "reject", comment=comment), x)


async def _access_mine(x: Ctx) -> list[dict]:
    from backend.modules.hub_access import requests_for

    return [item("access_request", r["id"], f"\"{r['agent_display_name']}\" 접근 요청", f"/hub/{r['agent_id']}/about",
                 sub=r.get("project_name") or "", at=r["created_at"], icon="lock", by=r["requester"],
                 project={"key": r["project_key"], "name": r.get("project_name") or r["project_key"]},
                 status=r["status"], status_label=DECIDED.get(r["status"], r["status"]),
                 rows=[["처리한 사람", r.get("decided_by") or "—"], ["메모", r.get("comment") or "—"]])
            for r in await requests_for(x, mine=True, pending_only=False)][:20]


async def _access_done(x: Ctx) -> list[dict]:
    from backend.modules.hub_access import access_requests

    q = (select(access_requests).where(access_requests.c.decided_by == x.email)
         .order_by(desc(access_requests.c.decided_at)).limit(20))
    async with get_state().engine.connect() as conn:
        rs = repo.rows((await conn.execute(q)).all())
    return [item("access_request", r["id"], f"{r['requester']} 님 접근 요청 — {DECIDED.get(r['status'], r['status'])}",
                 f"/agents/{r['agent_id']}/access", at=r["decided_at"], icon="lock", by=r["requester"],
                 project={"key": r["project_key"], "name": r["project_key"]}, status=r["status"],
                 status_label=DECIDED.get(r["status"], r["status"]), rows=[["메모", r.get("comment") or "—"]])
            for r in rs]


# ── 도구 실행 확인 (본인 — 대화에서 멈춘 도구 호출) ─────────────────────────────────
async def _tool_runs(x: Ctx) -> list[dict]:
    q = (select(chat_turns, T_AGENTS.c.display_name.label("agent_display_name"), T_PROJECTS.c.key.label("project_key"),
                T_PROJECTS.c.name.label("project_name"))
         .join(T_AGENTS, T_AGENTS.c.id == chat_turns.c.agent_id)
         .join(T_PROJECTS, T_PROJECTS.c.id == T_AGENTS.c.project_id)
         .where(chat_turns.c.user_email == x.email, chat_turns.c.status == "interrupted")
         .order_by(desc(chat_turns.c.created_at)).limit(20))
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(q)).all())
    out = []
    for t in rows_:
        reqs = ((t.get("interrupt") or {}).get("value") or {}).get("action_requests") or []
        what = ", ".join(str(r.get("name")) for r in reqs[:2]) or "도구 실행"
        out.append(item("tool_run", t["id"], f"{t['agent_display_name']} 가 \"{what}\" 실행 확인을 기다립니다",
                        f"/hub/{t['agent_id']}/chat?session={t['session_id']}", sub="내 대화", at=t["created_at"],
                        icon="shield", project={"key": t["project_key"], "name": t["project_name"]},
                        rows=[["도구", ", ".join(str(r.get("name")) for r in reqs) or "—"]]))
    return out


# ── 스킬 인증 (과제 오너 그룹 · 관리자) ─────────────────────────────────────────────
async def _skill_reviews(x: Ctx) -> list[dict]:
    from backend.modules.skills import reviews

    return [item("skill_review", i["id"], f"\"{i['name']}\" {i.get('semver') or ''} 인증 요청".replace("  ", " "),
                 f"/skills/{i['skill_id']}/review", sub=f"요청 {i.get('requested_by') or ''}", at=i.get("due_at"),
                 icon="skill", by=i.get("requested_by"), rows=[["위험도", str(i.get("risk") or "—")]])
            for i in (await reviews(x))["items"]]


async def _skill_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    from backend.modules.skills import DecideIn as SkillIn, decide as skill_decide

    return await skill_decide(ref, SkillIn(decision=action, comment=comment), x)


# ── 과제 등록 (관리자) ─────────────────────────────────────────────────────────────
async def _project_register(x: Ctx) -> list[dict]:
    if not x.is_admin:
        return []
    async with get_state().engine.connect() as conn:
        rs = await repo.pending_approvals(conn)
        by = {p["id"]: p for p in await repo.list_projects(conn)}
    return [item("project_register", i["id"], f"\"{i['name']}\" 과제 등록 신청", "/admin/projects",
                 sub=i.get("owner_email") or "", at=i.get("due_at"), icon="project",
                 by=(by.get(i["subject_id"]) or {}).get("created_by"), project={"key": i["key"], "name": i["name"]},
                 rows=[["과제 오너", i.get("owner_email") or "—"], ["데이터 등급", i.get("data_class") or "—"],
                       ["목적", (i.get("purpose") or "—")[:200]]])
            for i in rs]


async def _project_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    from backend.modules.core import Decision, decide as core_decide

    if not x.is_admin:
        raise Problem(403, "FORBIDDEN", "플랫폼 관리자만 할 수 있습니다")
    return await core_decide(ref, Decision(decision=action, comment=comment), x, None)


async def _project_mine(x: Ctx) -> list[dict]:
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(T_PROJECTS).where(T_PROJECTS.c.created_by == x.email)
                                              .order_by(desc(T_PROJECTS.c.created_at)).limit(10))).all())
    label = {"pending_approval": "승인 대기", "provisioning": "준비 중", "active": "사용 중", "rejected": "반려", "failed": "실패"}
    st = {"pending_approval": "pending", "provisioning": "pending", "active": "approved", "rejected": "rejected", "failed": "rejected"}
    return [item("project_register", p["id"], f"\"{p['name']}\" 과제 등록", f"/projects/{p['key']}/overview",
                 at=p["created_at"], icon="project", by=x.email, project=pj(p), status=st.get(p["status"], "pending"),
                 status_label=label.get(p["status"], p["status"]))
            for p in rows_ if p["status"] != "draft"]


async def _project_done(x: Ctx) -> list[dict]:
    if not x.is_admin:
        return []
    q = (select(T_APPROVALS, T_PROJECTS.c.key, T_PROJECTS.c.name).join(T_PROJECTS, T_PROJECTS.c.id == T_APPROVALS.c.subject_id)
         .where(and_(T_APPROVALS.c.subject_type == "project", T_APPROVALS.c.decided_by == x.email))
         .order_by(desc(T_APPROVALS.c.decided_at)).limit(20))
    async with get_state().engine.connect() as conn:
        rs = repo.rows((await conn.execute(q)).all())
    return [item("project_register", r["id"], f"\"{r['name']}\" 과제 등록 — {DECIDED.get(r['decision'], r['decision'])}",
                 f"/projects/{r['key']}/overview", at=r["decided_at"], icon="project",
                 project={"key": r["key"], "name": r["name"]}, status=r["decision"],
                 status_label=DECIDED.get(r["decision"], r["decision"]), rows=[["메모", r.get("comment") or "—"]])
            for r in rs]


# ── 커넥터 요청 (관리자) ───────────────────────────────────────────────────────────
def _conn_item(r: dict, projects: dict, *, decided: bool = False) -> dict:
    p = projects.get(r.get("project_id"))
    name = r.get("source_name") or r.get("connector_id") or "커넥터"
    return item("connector_request", r["id"], f"\"{name}\" 커넥터 요청" + (f" — {DECIDED.get(r['status'], r['status'])}" if decided else ""),
                "/admin/connectors", sub=(r.get("purpose") or "")[:60], at=r.get("decided_at") if decided else r.get("created_at"),
                icon="plug", by=r.get("requested_by"), project=pj(p), status=r.get("status"),
                status_label=DECIDED.get(r.get("status") or "", r.get("status")),
                rows=[["원천", name], ["목적", r.get("purpose") or "—"], ["요청한 사람", r.get("requested_by") or "—"]])


async def _connectors(x: Ctx, where) -> list[dict]:
    from backend.modules.connectors import T_REQ

    async with get_state().engine.connect() as conn:
        rs = repo.rows((await conn.execute(select(T_REQ).where(where(T_REQ)).order_by(desc(T_REQ.c.created_at)).limit(50))).all())
        projects = {p["id"]: p for p in await repo.list_projects(conn)}
    return [r | {"_p": projects} for r in rs]


async def _conn_todo(x: Ctx) -> list[dict]:
    if not x.is_admin:
        return []
    return [_conn_item(r, r.pop("_p")) for r in await _connectors(x, lambda t: t.c.status == "pending")]


async def _conn_mine(x: Ctx) -> list[dict]:
    return [_conn_item(r, r.pop("_p")) for r in await _connectors(x, lambda t: t.c.requested_by == x.email)][:20]


async def _conn_done(x: Ctx) -> list[dict]:
    return [_conn_item(r, r.pop("_p"), decided=True) for r in await _connectors(x, lambda t: t.c.decided_by == x.email)][:20]


async def _conn_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    from backend.modules.connectors import DecideIn as ConnIn, decide as conn_decide

    return await conn_decide(ref, ConnIn(decision=action, comment=comment), x)


# ── 알림 (끝난 작업) ──────────────────────────────────────────────────────────────
async def _notices(x: Ctx) -> list[dict]:
    since = repo.now() - timedelta(days=3)
    q = (select(job_runs).where(and_(job_runs.c.submitted_by == x.email, job_runs.c.finished_at.is_not(None),
                                     job_runs.c.finished_at >= since))
         .order_by(desc(job_runs.c.finished_at)).limit(15))
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(q)).all())
    out = []
    for j in rows_:
        short, name = JOB_TEXT.get(j["job_kind"], ("작업", j["job_kind"]))
        ok = j["state"] == "succeeded"
        to = "/home"
        if j["job_kind"] == "agent_publish":
            to = "/agents"
        elif j["job_kind"] == "agent_preview":
            to = f"/agents/{j['subject_id']}/build"
        elif j["job_kind"].startswith("data_"):
            to = "/knowledge"
        elif j["job_kind"].startswith("skills_"):
            to = "/skills"
        out.append(item("job", j["id"], f"{name} {'완료' if ok else '실패'}", to, sub=short, at=j["finished_at"],
                        icon="check" if ok else "alert", status="approved" if ok else "rejected",
                        status_label="완료" if ok else "실패"))
    return out


M = "inbox"
register(InboxKind("access_request", "접근 요청", "todo", _access_todo, _access_decide, APPROVE, "owner", "r-acc", 30, M))
register(InboxKind("access_request", "접근 요청", "mine", _access_mine, module=M))
register(InboxKind("access_request", "접근 요청", "done", _access_done, module=M))
register(InboxKind("tool_run", "도구 실행 확인", "todo", _tool_runs, approver="self", order=10, module=M))
register(InboxKind("skill_review", "스킬 인증", "todo", _skill_reviews, _skill_decide, APPROVE, "owner", "r-skill", 50, M))
register(InboxKind("project_register", "과제 등록", "todo", _project_register, _project_decide, APPROVE, "admin", "r-pjreg", 60, M))
register(InboxKind("project_register", "과제 등록", "mine", _project_mine, module=M))
register(InboxKind("project_register", "과제 등록", "done", _project_done, module=M))
register(InboxKind("connector_request", "커넥터", "todo", _conn_todo, _conn_decide,
                   (Action("approved", "승인"), Action("rejected", "반려", reason=True), Action("done", "완료로 표시")),
                   "admin", "r-conn", 70, M))
register(InboxKind("connector_request", "커넥터", "mine", _conn_mine, module=M))
register(InboxKind("connector_request", "커넥터", "done", _conn_done, module=M))
register(InboxKind("job", "끝난 작업", "notices", _notices, module=M))


# ── 통합 검색 ─────────────────────────────────────────────────────────────────────────────
def _hit(text: str, q: str) -> bool:
    t = (text or "").lower()
    return all(part in t for part in q.lower().split())


@router.get("/api/search", operation_id="search")
async def search(q: str = "", limit: int = 6, x: Ctx = Depends(ctx)):
    q = (q or "").strip()
    if not q:
        return {"groups": [], "warnings": []}
    w: list[str] = []
    st = get_state()
    async with st.engine.connect() as conn:
        ps = [p for p in await repo.list_projects(conn) if x.is_admin or project_roles(x, p)]
        builder_ps = [p for p in ps if x.is_admin or project_roles(x, p) & {"owners", "developers"}]
        my_agents = await repo.list_agents(conn, [p["id"] for p in builder_ps]) if builder_ps else []
    groups = []
    agents = [{"id": str(a["id"]), "title": a["display_name"], "sub": f"에이전트 · {a['project_key']}", "to": f"/agents/{a['id']}/build"}
              for a in my_agents if _hit(f"{a['display_name']} {a['name']} {a.get('description') or ''}", q)]
    groups.append({"kind": "agent", "label": "에이전트", "items": agents[:limit]})

    async def hub_cards():
        from backend.modules.hub_access import cards

        mine = {a["id"] for a in agents}
        return [{"id": c["id"], "title": c["display_name"], "sub": f"허브 · {c['project_name']}" + (" · 접근 필요" if c["access"] != "ok" else ""),
                 "to": f"/hub/{c['id']}/about"} for c in (await cards(None, x))["items"]
                if c["id"] not in mine and _hit(f"{c['display_name']} {c['name']} {c['description']}", q)]

    async def skill_items():
        from backend.modules.skills import build_library

        return [{"id": i["ref"], "title": i["name"], "sub": f"스킬 · {'표준' if i['scope'] == 'standard' else i.get('project_key') or '과제'}",
                 "to": f"/skills/{i['id']}/content" if i.get("id") else f"/skills?q={i['name']}"}
                for i in await build_library(x) if _hit(f"{i['name']} {i['description']}", q)]

    async def knowledge_items():
        from backend.modules.data_connect import connections

        return [{"id": c["id"], "title": c.get("display_name") or c.get("name"), "sub": f"데이터 · 지식 · {c.get('project_key')}",
                 "to": f"/knowledge/{c['id']}/overview"}
                for c in (await connections(None, None, x))["items"] if _hit(f"{c.get('display_name') or ''} {c.get('name') or ''} {c.get('description') or ''}", q)]

    for kind, label, fn in (("hub", "허브", hub_cards), ("skill", "스킬", skill_items), ("knowledge", "데이터 · 지식", knowledge_items)):
        try:
            groups.append({"kind": kind, "label": label, "items": (await fn())[:limit]})
        except Exception as e:  # noqa: BLE001
            log.warning("search source %s failed: %s", kind, type(e).__name__)
            w.append(f"{label} 검색을 읽지 못했습니다")
    groups.append({"kind": "project", "label": "과제", "items": [
        {"id": p["key"], "title": p["name"], "sub": f"과제 · {p['status']}", "to": f"/projects/{p['key']}/overview"}
        for p in ps if _hit(f"{p['name']} {p['key']} {p.get('purpose') or ''}", q)][:limit]})
    return {"groups": [g for g in groups if g["items"]], "warnings": w}


# ── 게시 승인 · 공식 게시 승인 (원천 = D 의 release.requests_for_inbox — release 가 실렸을 때만) ─────────────
def _release_ready() -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec("backend.modules.release") is not None
    except (ImportError, ValueError):
        return False


def _pub_item(kind: str, r: dict, *, mine: bool) -> dict:
    what = f"\"{r.get('agent_display_name') or '에이전트'}\" {r.get('semver') or ''}".strip()
    title = (f"{what} {'공식 게시' if kind == 'official_publish' else '게시'} 요청" if mine
             else f"{r.get('requester')} 님이 {what} {'허브 공식 게시' if kind == 'official_publish' else '게시'}를 요청")
    return item(kind, r["id"], title, r.get("to") or f"/agents/{r.get('agent_id')}/publish", sub=r.get("memo") or "",
                at=r.get("created_at"), icon="publish", by=r.get("requester"),
                project={"key": r.get("project_key"), "name": r.get("project_name") or r.get("project_key")},
                status=r.get("status"), status_label=r.get("status_label"),
                rows=[["버전", r.get("semver") or "—"], ["메모", r.get("memo") or "—"]])


def _pub_source(kind: str, mine: bool):
    want = "official" if kind == "official_publish" else "publish"

    async def src(x: Ctx) -> list[dict]:
        from backend.modules.release import requests_for_inbox

        return [_pub_item(kind, r, mine=mine) for r in await requests_for_inbox(x, mine=mine) if r.get("kind") == want]
    return src


async def _pub_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    from backend.modules.release import PubDecideIn, decide_request

    return await decide_request(ref, PubDecideIn(decision="approve" if action == "approved" else "reject", comment=comment), x)


if _release_ready():
    for _k, _l, _ap, _rule, _o in (("publish", "게시 승인", "owner", "r-pub", 20), ("official_publish", "허브 공식 게시", "owner", "r-off", 25)):
        register(InboxKind(_k, _l, "todo", _pub_source(_k, False), _pub_decide, APPROVE, _ap, _rule, _o, M))
        register(InboxKind(_k, _l, "mine", _pub_source(_k, True), module=M))
