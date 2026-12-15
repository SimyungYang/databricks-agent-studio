"""/api/projects — 과제 흐름 (T190B, 구현 3차): 등록 신청 → 관리자 승인 → 준비(프로비저너 Job) → 과제 상세.

원본은 모두 Databricks — 앱은 신청 값(Lakebase ``core.project_attrs``)과 처리 기록(감사)만 가진다.

| 화면 칸 | 원본 |
|---|---|
| 신청 · 승인 상태 | Lakebase ``core.projects`` · ``core.approvals`` (+ 신청 값 ``core.project_attrs``) |
| 준비 단계 7개 | 지금 있는지 Databricks 에서 바로 확인 — 계정 그룹 · 서비스 주체 · UC 스키마 · 볼륨 · 모델 서비스 · 비용 태그 · 폴더 |
| 구성원 · 역할 | 계정 그룹 ``agt-<키>-owners · developers · users`` 직접 구성원 (역할 바꾸기 = 그룹 구성원 바꾸기) |
| 모델 · 한도 | 과제 스키마의 Unity AI Gateway 모델 서비스 목록 · 호출 한도 |
| 비용 · 예산 | ``system.billing.usage`` · ``system.ai_gateway.usage`` (과제 태그) — 비면 "집계 준비 중" |
| 감사 | Lakebase 앱 감사 ``core.audit_events`` |
| 승인 값 (T190B2) | 하네스 프로필 = 스키마 태그 ``agent_studio_profile`` · 가드레일 세트 = 과제 스키마의 Unity Gateway 서비스 정책 |
| 보관 · 삭제 (T190B2) | 앱 목록 상태만(``core.project_attrs.life``) — Databricks 자원은 지우지 않음 |

신원 읽기는 한 곳(``_who``)에 모아 둔다 — 트랙 A 의 과제 역할 훅이 생기면 그 함수만 바꾼다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, Numeric, DateTime, MetaData, Table, Text, and_, desc, func, select, update
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.schema import approvals as T_APPROVALS
from platform_core.schema import audit_events as T_AUDIT
from platform_core.schema import job_runs as T_JOBS
from platform_core.schema import projects as T_PROJECTS
from platform_core.schema import provisioning_runs as T_PROV
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects", tags=["projects"])

# ── table (migration projects_0001) ─────────────────────────────────────────────
_md = MetaData()
T_ATTRS = Table(
    "project_attrs", _md, Column("project_id", UUID(as_uuid=True), primary_key=True), Column("dept", Text),
    Column("budget_usd", Numeric(14, 2)), Column("expected_users", Text), Column("sens", Text), Column("invite", JSONB),
    Column("approval", JSONB), Column("updated_by", Text), Column("updated_at", DateTime(timezone=True)),
    Column("life", JSONB), schema="core")  # life = migration projects_0003 (보관 · 삭제)
_HAS_LIFE: dict[str, bool] = {}


async def _has_life(conn) -> bool:
    """projects_0003 applied? (운영 적용은 리드 확인 뒤 — 그 전에도 나머지 화면은 그대로 동작)."""
    if "v" not in _HAS_LIFE:
        from sqlalchemy import text

        q = text("SELECT 1 FROM information_schema.columns WHERE table_schema='core' AND table_name='project_attrs' "
                 "AND column_name='life'")
        _HAS_LIFE["v"] = bool((await conn.execute(q)).first())
    return _HAS_LIFE["v"]


async def _attr_cols(conn):
    return [c for c in T_ATTRS.c if c.name != "life" or await _has_life(conn)]

KEY_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}[a-z0-9]$")
RESERVED_KEYS = frozenset({"new", "costs", "requests", "owned-publish"})  # /api/projects/<이 이름> 주소와 겹침
DATA_CLASSES = ("public", "internal", "confidential", "restricted")
SENS_LABEL = {"public": "공개", "internal": "사내 한정", "confidential": "대외비", "restricted": "개인정보 포함"}
ROLES = ("owners", "developers", "users")
ROLE_GROUPS = {"owners": ("owners", "developers", "users"), "developers": ("developers", "users"), "users": ("users",)}
ROLE_LABEL = {"owners": "과제 오너", "developers": "만드는 사람", "users": "쓰는 사람"}
USERS_OPTS = ("100명 이하", "1,000명 이하", "1,000명 넘음")

# 준비 단계 — 목업 PJ_STEPS 와 같은 순서 · 이름
STEPS: list[tuple[str, str]] = [("groups", "그룹 3개"), ("sp", "서비스 주체"), ("schema", "UC 스키마"), ("volumes", "볼륨"),
                                ("model", "모델 서비스"), ("tags", "예산 태그"), ("folder", "실험 폴더")]
COST_TAG = "agent_studio_project"  # same key as provisioner.governance
DEPT_TAG = "agent_studio_dept"


def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    if not h:
        try:
            from databricks.sdk import WorkspaceClient

            h = WorkspaceClient().config.host or ""
        except Exception:  # noqa: BLE001
            h = ""
    return (h if h.startswith("http") or not h else f"https://{h}").rstrip("/")


# ═══════════════════════════════════════════════════════════════════════════════
# 신원 — 한 곳에서만 읽음 (트랙 A 의 과제 역할 훅이 생기면 여기만 바꿈)
# ═══════════════════════════════════════════════════════════════════════════════
def _roles(x: Ctx, p: dict) -> set[str]:
    return project_roles(x, p)


def _can_own(x: Ctx, p: dict) -> bool:
    return x.is_admin or "owners" in _roles(x, p)


SELF_KIND = "project_register"  # 승인 규칙 종류 (작업함 종류 id 와 같음)
LIFE_KIND = "project_life"


def _test_switch() -> bool:
    """시험 전용 스위치 (로컬 · 한 사람 시험). 운영 값으로 넣지 않는다 — 운영의 자기 승인은 아래 공용 함수(승인 규칙)로만."""
    return os.environ.get("AS_ALLOW_SELF_APPROVE") == "1"


async def self_rule(x: Ctx, kind: str) -> bool:
    """트랙 A 공용 함수 ``self_approve_allowed(who, kind)`` (리드 12-16): 단독 관리자 + 관리 › 승인 규칙
    ``single_admin_self_approve`` 켜짐일 때만 True. 함수가 아직 없거나 실패하면 False (닫힌 쪽)."""
    import importlib
    import inspect

    for mod in ("backend.deps", "backend.modules.inbox", "backend.modules.approvals", "backend.modules.me"):
        try:
            fn = getattr(importlib.import_module(mod), "self_approve_allowed", None)
        except Exception:  # noqa: BLE001
            fn = None
        if fn is None:
            continue
        try:
            r = fn(x, kind)
            return bool(await r if inspect.isawaitable(r) else r)
        except Exception:  # noqa: BLE001 — rule read failed → no self approval
            log.warning("self_approve_allowed(%s) failed", kind, exc_info=True)
            return False
    return False


def self_mode(own: bool, test_switch: bool, rule: bool) -> str | None:
    """자기 요청 처리 방식 (순수 — 유닛 시험): None = 자기 요청 아님 · 'test' = 시험 스위치 · 'rule' = 단독 관리자 규칙
    (사유 필수 · 감사 표시) · 'blocked' = 다른 관리자가 처리."""
    if not own:
        return None
    if test_switch:
        return "test"
    return "rule" if rule else "blocked"


def self_audit(mode: str | None) -> dict:
    """감사 detail — B 표시(self_approved) + 트랙 A 공용 모양(deps.SELF_APPROVE_AUDIT: self_approve='single_admin')."""
    if not mode:
        return {}
    out: dict[str, Any] = {"self_approved": mode}
    if mode == "rule":
        try:
            from backend.deps import SELF_APPROVE_AUDIT

            out |= SELF_APPROVE_AUDIT
        except ImportError:
            pass
    return out


def self_reason_check(mode: str | None, reason: str) -> None:
    if mode == "blocked":
        raise Problem(409, "SELF_APPROVAL", "자기가 낸 요청은 다른 관리자가 처리합니다")
    if mode == "rule" and not reason.strip():
        raise Problem(400, "SELF_APPROVE_REASON", "단독 관리자 자기 승인은 사유를 적어야 합니다 — 감사에 자기 승인으로 남습니다")


def _can_decide(x: Ctx, p: dict, rule: bool = False) -> bool:
    """관리자이고 (자기 신청이 아님 · 시험 스위치 · 단독 관리자 규칙)."""
    own = p["created_by"].lower() == x.email.lower()
    return x.is_admin and self_mode(own, _test_switch(), rule) != "blocked"


def _iam():
    """Identity writes (group membership) — the shell's own identity, after the app checked 과제 오너 · 관리자.
    Users have no SCIM write scope; locally this is the CLI profile."""
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


def _reader(x: Ctx):
    """Reads with the caller's own permissions (OBO) — falls back to the shell identity without a user token."""
    from platform_core.identity import user_client_from

    if x.caller.user_token:
        return user_client_from(x.caller)
    return _iam()


# ═══════════════════════════════════════════════════════════════════════════════
# pure rules — unit-tested
# ═══════════════════════════════════════════════════════════════════════════════
def request_state(status: str, decision: str | None) -> str:
    """Project status + latest approval decision → 신청 상태 (목업 PJ_REQ st)."""
    if status == "pending_approval":
        return "returned" if decision == "returned" else "waiting"
    return {"provisioning": "preparing", "approved": "preparing", "active": "done", "failed": "failed",
            "rejected": "rejected", "closed": "canceled", "draft": "waiting"}.get(status, status)


REQ_LABEL = {"waiting": "승인 대기", "returned": "보완 요청", "preparing": "준비 중", "done": "준비 끝",
             "failed": "준비 실패", "rejected": "반려", "canceled": "취소"}


def step_states(present: dict[str, bool | None], status: str, job_state: str | None) -> list[str]:
    """Live resource presence + project status + provisioner run state → one state per step.

    ok = 있음 · run = 만드는 중 · wait = 기다림 · fail = 실패 · todo = 승인 뒤 만듦 · no = 만들지 않음 · missing = 없음(다시 적용)
    · unknown = 확인 못 함(권한)."""
    ids = [s for s, _ in STEPS]
    if status in ("pending_approval", "draft"):
        return ["todo"] * len(ids)
    if status in ("rejected", "closed"):
        return ["no"] * len(ids)
    out: list[str] = []
    running = status in ("provisioning", "approved") and job_state in (None, "queued", "running")
    failed = status == "failed" or job_state == "failed"
    first_gap = True
    for i in ids:
        v = present.get(i)
        if v is True:
            out.append("ok")
        elif v is None:
            out.append("unknown")
        elif running:
            out.append("run" if first_gap else "wait")
            first_gap = False
        elif failed:
            out.append("fail" if first_gap else "wait")
            first_gap = False
        else:
            out.append("missing")
    return out


def steps_summary(states: list[str]) -> str:
    n, t = sum(s == "ok" for s in states), len(states)
    if all(s in ("ok", "no") for s in states) and n:
        return "모두 끝남"
    if "fail" in states:
        return f"실패 {sum(s == 'fail' for s in states)}단계"
    if set(states) == {"todo"}:
        return "승인 뒤 만듦"
    if set(states) == {"no"}:
        return "만들지 않음"
    return f"{n} / {t} 진행"


def role_of(groups_in: set[str]) -> str | None:
    """Highest project role from the role groups a principal is a direct member of."""
    for r in ROLES:
        if r in groups_in:
            return r
    return None


def membership_diff(have: set[str], role: str | None) -> tuple[list[str], list[str]]:
    """Groups to add · remove so the principal ends with exactly ``role`` (None = leave the project)."""
    want = set(ROLE_GROUPS[role]) if role else set()
    return sorted(want - have, key=ROLES.index), sorted(have - want, key=ROLES.index)


def owners_after(rows: list[dict], principal_id: str, role: str | None) -> int:
    """Number of people (users) left in the owners group after the change."""
    n = 0
    for r in rows:
        if r["kind"] != "user":
            continue
        is_owner = (role == "owners") if r["principal_id"] == principal_id else ("owners" in r["groups"])
        n += is_owner
    return n


def budget_policy(monthly_usd: float | None, owner: str, *, action: str = "alert", alert_pct: int = 80) -> dict | None:
    """Requested budget → the provisioner's account-budget body (목록가 USD — 트랙 H 예산 계약)."""
    if not monthly_usd:
        return None
    return {"monthly_usd": round(float(monthly_usd), 2), "alert_pct": int(alert_pct), "action": action,
            "recipients": [owner]}


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


# ═══════════════════════════════════════════════════════════════════════════════
# Lakebase helpers
# ═══════════════════════════════════════════════════════════════════════════════
async def _attrs(conn, pid) -> dict:
    r = repo.row((await conn.execute(select(*await _attr_cols(conn)).where(T_ATTRS.c.project_id == pid))).first())
    return r or {"dept": "", "budget_usd": None, "expected_users": "", "sens": "", "invite": [], "approval": {}, "life": {}}


async def _attrs_many(conn, pids: list) -> dict[str, dict]:
    if not pids:
        return {}
    rs = repo.rows((await conn.execute(select(*await _attr_cols(conn)).where(T_ATTRS.c.project_id.in_(pids)))).all())
    return {r["project_id"]: r for r in rs}


async def _put_attrs(conn, pid, by: str, **vals) -> None:
    vals = {k: v for k, v in vals.items() if v is not None}
    stmt = pg_insert(T_ATTRS).values(project_id=pid, updated_by=by, updated_at=repo.now(), **vals)
    await conn.execute(stmt.on_conflict_do_update(index_elements=["project_id"],
                                                  set_={**vals, "updated_by": by, "updated_at": repo.now()}))


async def _latest_approval(conn, pid) -> dict | None:
    q = (select(T_APPROVALS).where(and_(T_APPROVALS.c.subject_type == "project", T_APPROVALS.c.subject_id == pid))
         .order_by(desc(T_APPROVALS.c.step)).limit(1))
    return repo.row((await conn.execute(q)).first())


async def _latest_approvals(conn) -> dict[str, dict]:
    q = select(T_APPROVALS).where(T_APPROVALS.c.subject_type == "project").order_by(T_APPROVALS.c.step)
    out: dict[str, dict] = {}
    for r in repo.rows((await conn.execute(q)).all()):
        out[r["subject_id"]] = r  # last step wins
    return out


async def _latest_jobs(conn) -> dict[str, dict]:
    q = select(T_JOBS).where(T_JOBS.c.job_kind == "provisioner_ws").order_by(T_JOBS.c.submitted_at)
    out: dict[str, dict] = {}
    for r in repo.rows((await conn.execute(q)).all()):
        out[r["subject_id"]] = r
    return out


async def _agent_counts(conn) -> dict[str, int]:
    from platform_core.schema import agents as T_AGENTS

    q = select(T_AGENTS.c.project_id, func.count()).where(T_AGENTS.c.hub_status != "retired").group_by(T_AGENTS.c.project_id)
    return {str(pid): n for pid, n in (await conn.execute(q)).all()}


async def _project(key: str) -> dict:
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    return p


LIFE_REQ_LABEL = {"archive": "과제 종료", "delete": "과제 삭제"}
LIFE_REQ_STATE = {"waiting": "관리자 승인 대기", "approved": "승인됨", "rejected": "반려", "canceled": "취소"}


def life_request_view(r: dict | None) -> dict | None:
    """과제 종료 · 삭제 요청 (T190B3) — 화면 모양. 요청이 없으면 None."""
    if not r or not r.get("action"):
        return None
    st = r.get("state") or "waiting"
    return {"id": r.get("id"), "action": r["action"], "label": LIFE_REQ_LABEL.get(r["action"], r["action"]),
            "state": st, "state_label": LIFE_REQ_STATE.get(st, st), "by": r.get("by"), "at": r.get("at"),
            "why": r.get("why") or "", "decided_by": r.get("decided_by"), "decided_at": r.get("decided_at"),
            "comment": r.get("comment") or ""}


def life_of(a: dict | None) -> str | None:
    """앱 목록 상태: None(보통) · archived(보관됨) · deleted(삭제됨 — 목록에서 숨김)."""
    st = ((a or {}).get("life") or {}).get("state")
    return st if st in ("archived", "deleted") else None


def _view(p: dict, a: dict, ap: dict | None, x: Ctx, *, agents: int = 0, job: dict | None = None, rule: bool = False) -> dict:
    st = request_state(p["status"], (ap or {}).get("decision"))
    life = (a.get("life") or {}) if life_of(a) else {}
    return {"life": life_of(a), "life_detail": life and {k: life.get(k) for k in ("by", "at", "why")},
            "life_request": life_request_view((a.get("life") or {}).get("request")),
            "key": p["key"], "name": p["name"], "purpose": p["purpose"], "owner_email": p["owner_email"],
            "created_by": p["created_by"], "created_at": p["created_at"], "status": p["status"],
            "data_class": p["data_class"], "sens_label": SENS_LABEL.get(p["data_class"], p["data_class"]),
            "dept": a.get("dept") or "", "budget_usd": _num(a.get("budget_usd")), "expected_users": a.get("expected_users") or "",
            "invite": a.get("invite") or [], "approval_values": a.get("approval") or {},
            "request": {"state": st, "label": REQ_LABEL.get(st, st), "comment": (ap or {}).get("comment"),
                        "decided_by": (ap or {}).get("decided_by"), "decided_at": (ap or {}).get("decided_at"),
                        "approval_id": (ap or {}).get("id"), "step": (ap or {}).get("step")},
            "job": job and {k: job.get(k) for k in ("id", "state", "run_id", "error", "submitted_at", "finished_at")},
            "roles": sorted(_roles(x, p)), "can_own": _can_own(x, p), "agents": agents,
            "can_decide": _can_decide(x, p, rule),
            "self_approve": x.is_admin and self_mode(p["created_by"].lower() == x.email.lower(), _test_switch(), rule) or None,
            "schema": p.get("uc_schema") or f"{get_state().settings.catalog}.{get_state().settings.project_schema(p['key'])}"}


# ═══════════════════════════════════════════════════════════════════════════════
# 목록 · 등록 신청
# ═══════════════════════════════════════════════════════════════════════════════
FX_KEY = "krw_per_usd"  # 관리 › 기본값 (트랙 H) — 원화 참고값 환율. 없으면 원화를 보이지 않는다 (사용자 결정 12-15)


async def _fx() -> float | None:
    """USD 기준 + 원화 참고: 관리자가 정한 환율(1 USD = ? 원). 값이 없거나 이상하면 None → 화면이 원화를 숨김."""
    try:
        from backend.modules import admin as admin_mod

        v = _num((await admin_mod.current_defaults()).get(FX_KEY))
    except Exception:  # noqa: BLE001
        return None
    return v if v and 100 <= v <= 100_000 else None


@router.get("", operation_id="projects_list")
async def list_projects(x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        ps = await repo.list_projects(conn)
        attrs = await _attrs_many(conn, [p["id"] for p in ps])
        aps = await _latest_approvals(conn)
        jobs = await _latest_jobs(conn)
        counts = await _agent_counts(conn)
    out = []
    rule: bool | None = None  # 단독 관리자 자기 승인 규칙 — 내 신청이 기다릴 때만 한 번 읽음
    for p in ps:
        if p["status"] == "closed" and p["created_by"].lower() != x.email.lower() and not x.is_admin:
            continue
        if life_of(attrs.get(p["id"])) == "deleted":
            continue
        if not (x.is_admin or _roles(x, p)):
            continue
        if rule is None and x.is_admin and p["created_by"].lower() == x.email.lower() and p["status"] == "pending_approval":
            rule = await self_rule(x, SELF_KIND)
        out.append(_view(p, attrs.get(p["id"], {}), aps.get(p["id"]), x, agents=counts.get(p["id"], 0),
                         job=jobs.get(p["id"]), rule=bool(rule)))
    return {"items": out, "me": x.email, "is_admin": x.is_admin, "fx_krw_per_usd": await _fx()}


def month_costs(cost: dict | None, err: str | None) -> dict:
    """F 비용 계약(by_project) → 과제 목록 카드의 이번 달 비용. 없으면 '집계 준비 중'."""
    rows = (cost or {}).get("by_project") or []
    items = {r["project_key"]: {"effective_usd": _num(r.get("effective_usd")), "list_usd": _num(r.get("list_usd"))} for r in rows}
    ready = cost is not None and not err
    return {"state": "ready" if ready else "pending", "items": items, "error": err,
            "note": None if ready else "집계 준비 중 — 비용 원천이 준비되면 보입니다",
            "basis": "할인 반영 금액(USD) · 이번 달 1일부터", "as_of": (cost or {}).get("as_of")}


@router.get("/costs", operation_id="projects_costs")
async def costs(x: Ctx = Depends(ctx)):
    """과제 목록 카드 · 개요의 이번 달 비용 (트랙 F ``ops.dash_cost`` — 보는 사람 권한 OBO SQL, 과제 행 거르기는 뷰가 함)."""
    from backend.modules import ops as ops_mod

    days = max(1, date.today().day - 1)  # date_sub(today, day-1) = 이번 달 1일
    fn = getattr(ops_mod, "dash_cost", None)
    if fn is None:
        return month_costs(None, "비용 집계 연결 전")
    try:
        data = await fn(x, days=days)
        data = data if isinstance(data, dict) else data.model_dump()
    except Problem as e:
        return month_costs(None, e.title)
    except Exception as e:  # noqa: BLE001
        log.exception("dash_cost failed")
        return month_costs(None, type(e).__name__)
    return month_costs(data, None)


class ProjectIn(BaseModel):
    key: str = Field(description="과제 키 — 소문자 · 숫자 · 하이픈 3~32자")
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=2000)
    owner_email: str | None = None
    dept: str = Field(default="", max_length=80)
    budget_usd: float | None = Field(default=None, ge=0, le=10_000_000)
    expected_users: str = ""
    data_class: str = "internal"
    invite: list[str] = Field(default_factory=list, max_length=50)


# ═══════════════════════════════════════════════════════════════════════════════
# 내 과제 관리 (T190B3 — 목업 T187CX #/my-projects) — 오너인 과제의 게시 현황. 승인 대기 = /api/inbox,
# 예산 · 비용 = /{key}/cost, 구성원 = /{key}/members (화면이 같은 API 를 그대로 부름 — 숫자 원본 하나)
# ═══════════════════════════════════════════════════════════════════════════════
SCOPE_LABEL = {"private": "나만", "team": "과제 · 팀", "official": "공식"}


def publish_row(a: dict, pub: dict | None, official: dict | None, open_req: dict | None) -> dict:
    """에이전트 하나의 게시 현황 — 공개 범위는 게시 탭과 같은 규칙(hub_access.scope_of). 순수 — 유닛 시험."""
    from backend.modules.hub_access import scope_of

    sc = scope_of(bool(pub), official)
    st = ("waiting" if open_req else "published" if pub else "draft")
    return {"id": str(a["id"]), "name": a["name"], "display_name": a["display_name"], "project_key": a["project_key"],
            "scope": sc, "scope_label": SCOPE_LABEL[sc], "state": st,
            "state_label": {"waiting": "승인 대기", "published": "게시됨", "draft": "초안"}[st],
            "semver": (pub or {}).get("semver"), "open_request": open_req and {
                "kind": open_req.get("kind"), "status": open_req.get("status"), "semver": open_req.get("semver"),
                "requester": open_req.get("requester")}}


@router.get("/owned-publish", operation_id="projects_owned_publish")
async def owned_publish(x: Ctx = Depends(ctx)):
    """내가 과제 오너인 과제(관리자도 오너인 과제만)의 에이전트 공개 범위 · 게시 상태 — 게시 탭과 같은 원본(Lakebase 게시본 ·
    허브 공식 · 게시 요청)."""
    from backend.modules import hub_access as H

    open_st = ("pending_owner", "pending_admin")
    async with get_state().engine.connect() as conn:
        ps = [p for p in await repo.list_projects(conn) if "owners" in _roles(x, p)]
        attrs = await _attrs_many(conn, [p["id"] for p in ps])
        ps = [p for p in ps if life_of(attrs.get(p["id"])) != "deleted"]
        ags = [a for a in await repo.list_agents(conn, [p["id"] for p in ps]) if a["hub_status"] != "retired"] if ps else []
        off = await H.official_map(conn)
        reqs: dict[str, dict] = {}
        try:
            if ags:
                q = (select(H.publish_requests).where(and_(H.publish_requests.c.agent_id.in_([a["id"] for a in ags]),
                                                           H.publish_requests.c.status.in_(open_st)))
                     .order_by(H.publish_requests.c.created_at))
                for r in repo.rows((await conn.execute(q)).all()):
                    reqs[str(r["agent_id"])] = r
        except Exception:  # noqa: BLE001 — before hub_access_0001 there are no publish requests
            log.warning("publish_requests read failed")
        pubs: dict[str, dict] = {}
        if ags:  # one read for every agent (same rule as release._published_version: status = published, newest)
            from platform_core.schema import agent_versions as T_VER

            q = (select(T_VER.c.agent_id, T_VER.c.semver, T_VER.c.created_at)
                 .where(and_(T_VER.c.agent_id.in_([a["id"] for a in ags]), T_VER.c.status == "published"))
                 .order_by(T_VER.c.created_at))
            for r in repo.rows((await conn.execute(q)).all()):
                pubs[str(r["agent_id"])] = r  # last (newest) wins
        items = [publish_row(a, pubs.get(str(a["id"])), off.get(str(a["id"])), reqs.get(str(a["id"]))) for a in ags]
    counts = {k: sum(i["state"] == k for i in items) for k in ("draft", "waiting", "published")}
    counts |= {f"scope_{k}": sum(i["scope"] == k for i in items) for k in SCOPE_LABEL}
    return {"projects": [{"key": p["key"], "name": p["name"]} for p in ps], "items": items, "counts": counts,
            "source": "게시본 · 허브 공식 · 게시 요청 (에이전트 › 게시 탭과 같은 원본)"}


def validate_new(b: ProjectIn) -> None:
    if not KEY_RE.match(b.key):
        raise Problem(400, "INVALID_KEY", "과제 키 형식이 올바르지 않습니다", "소문자로 시작, 소문자 · 숫자 · 하이픈 3~32자")
    if b.key in RESERVED_KEYS:
        raise Problem(400, "INVALID_KEY", "쓸 수 없는 과제 키입니다", " · ".join(sorted(RESERVED_KEYS)))
    if b.data_class not in DATA_CLASSES:
        raise Problem(400, "INVALID_DATA_CLASS", "민감도가 올바르지 않습니다", "/".join(DATA_CLASSES))
    if b.expected_users and b.expected_users not in USERS_OPTS:
        raise Problem(400, "INVALID_USERS", "예상 사용자 값이 올바르지 않습니다", " · ".join(USERS_OPTS))
    if b.budget_usd is not None and 0 < b.budget_usd < 10:
        raise Problem(400, "INVALID_BUDGET", "월 예산은 $10 이상으로 넣으세요")
    bad = [e for e in b.invite if not re.match(r"^[^@\s]+@[^@\s]+$", e)]
    if bad:
        raise Problem(400, "INVALID_INVITE", "함께 만들 사람 이메일이 올바르지 않습니다", ", ".join(bad[:3]))


@router.post("", status_code=201, operation_id="projects_create")
async def create_project(body: ProjectIn, x: Ctx = Depends(ctx)):
    validate_new(body)
    owner = (body.owner_email or x.email).strip()
    if owner.lower() != x.email.lower() and not x.is_admin:
        raise forbidden("다른 사람을 과제 오너로 등록하려면 관리자 권한이 필요합니다")
    st = get_state()
    async with st.engine.begin() as conn:
        if await repo.get_project(conn, body.key):
            raise Problem(409, "PROJECT_EXISTS", "같은 키의 과제가 이미 있습니다", body.key)
        same = (await conn.execute(select(T_PROJECTS.c.key).where(and_(
            T_PROJECTS.c.name == body.name.strip(), T_PROJECTS.c.status.notin_(("closed", "rejected")))))).scalar()
        if same:
            raise Problem(409, "PROJECT_NAME_EXISTS", "같은 이름의 과제가 이미 있습니다", same)
        p = await repo.create_project(conn, key=body.key, name=body.name.strip(), purpose=body.purpose.strip(),
                                      owner_email=owner, data_class=body.data_class, created_by=x.email,
                                      approver_group=st.settings.admin_group)
        invite = sorted({e.strip().lower() for e in body.invite if e.strip().lower() != owner.lower()})
        await _put_attrs(conn, p["id"], x.email, dept=body.dept.strip(), budget_usd=body.budget_usd,
                         expected_users=body.expected_users, sens=body.data_class, invite=invite, approval={})
        await audit.record(conn, actor=x.email, action="project.register", target_type="project", target_id=body.key,
                           project_id=p["id"], detail={"data_class": body.data_class, "dept": body.dept,
                                                       "budget_usd": body.budget_usd, "invite": len(invite)})
        a = await _attrs(conn, p["id"])
        ap = await _latest_approval(conn, p["id"])
    return _view(p, a, ap, x)


# ═══════════════════════════════════════════════════════════════════════════════
# 관리 › 과제 승인 — 신청 목록 · 처리
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/requests", operation_id="projects_requests")
async def requests(x: Ctx = Depends(ctx)):
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 볼 수 있습니다")
    r = await list_projects(x)
    order = {"waiting": 0, "returned": 1, "preparing": 2, "failed": 3, "done": 4, "rejected": 5, "canceled": 6}
    items = sorted(r["items"], key=lambda i: (order.get(i["request"]["state"], 9), str(i["created_at"])))
    counts: dict[str, int] = {}
    for i in items:
        counts[i["request"]["state"]] = counts.get(i["request"]["state"], 0) + 1
    return {"items": items, "counts": counts}


# ── 승인 창 선택지 (T190B2): 하네스 프로필 · 가드레일 세트 · 승인 조건 ─────────────────────────────────────
# 가드레일 세트 = 과제 스키마 agt_<키> 에 한 번 거는 Unity Gateway 서비스 정책 묶음 — 그 스키마의 모든 모델 서비스가
# 상속한다(설계 결정 "가드레일 = 상속 기본 + 서비스별 추가"). 세트 원본이 관리 › 정책에 생기면 GUARD_SETS 만 바꾼다.
ALL_PII = ["email_address", "phone_number", "credit_card", "ip_address", "iban_code", "mac_address", "vin"]
KR_ALL = ["rrn", "frn", "mobile", "account", "passport"]
GUARD_SETS: list[dict] = [
    {"id": "base", "label": "기본", "desc": "프롬프트 공격 막기 · 주민 · 외국인 등록번호가 있으면 막기",
     "pii": None, "guard": {"kr_pii": ["rrn", "frn"], "prompt_attack": True, "mode": "ENFORCE"}},
    {"id": "pii", "label": "개인정보 강화", "desc": "메일 · 전화번호 · 카드 번호 가리기 + 한국 개인정보 5종 막기 + 프롬프트 공격 막기",
     "pii": {"action": "MASK", "classifiers": ["credit_card", "email_address", "phone_number"]},
     "guard": {"kr_pii": KR_ALL, "prompt_attack": True, "mode": "ENFORCE"}},
    {"id": "public", "label": "대외 공개용", "desc": "개인정보 7종이 보이면 요청 막기 + 한국 개인정보 5종 막기 + 프롬프트 공격 막기",
     "pii": {"action": "BLOCK", "classifiers": ALL_PII}, "guard": {"kr_pii": KR_ALL, "prompt_attack": True, "mode": "ENFORCE"}},
]
GSET_BY = {g["id"]: g for g in GUARD_SETS}
CONDITIONS: list[tuple[str, str, str]] = [
    ("budget_cap", "월 예산 상한", "Unity AI Gateway 예산 — 100% 에 닿으면 새 호출을 막습니다"),
    ("trial_90", "90일 시범", "시범 끝 날짜를 과제 저장 공간 태그로 남기고 과제 개요에 보입니다 — 자동으로 막지는 않습니다"),
    ("no_external", "외부 전송 도구 금지", "과제 저장 공간 태그로 남깁니다 — 도구를 붙일 때 승인 단계에서 확인합니다"),
    ("pii_cols", "개인정보 열 가림", "데이터를 연결할 때 지킬 조건으로 남깁니다"),
]
COND_BY = {c[0]: c for c in CONDITIONS}
PROFILE_ALIAS = {"lookup": "readonly", "act": "action"}  # 관리 › 기본값의 옛 키 → 하네스 프로필 id


def default_gset(data_class: str, admin_default: str | None) -> str:
    """민감도가 높으면 개인정보 강화, 아니면 관리 › 기본값의 과제 기본 세트(없으면 기본)."""
    if data_class in ("confidential", "restricted"):
        return "pii"
    return admin_default if admin_default in GSET_BY else "base"


def gset_payload(gid: str, beta: dict[str, bool], function: str) -> dict:
    """Desired guardrail set for the provisioner. ``enabled`` = 플랫폼 관리자가 Unity Gateway 서비스 정책(미리 보기)을
    승인했는지(core.beta_features) — 꺼져 있으면 프로비저너는 아무것도 쓰지 않고 '대기'로 남긴다(켜지 않음)."""
    g = GSET_BY[gid]
    on, py = bool(beta.get("service_policies")), bool(beta.get("python_policies"))
    return {"id": gid, "label": g["label"], "enabled": on, "pii": g["pii"] if on else None,
            "guard": {"function": function, "tier": {k: g["guard"][k] for k in ("kr_pii", "prompt_attack")},
                      "mode": g["guard"]["mode"]} if on and py and g.get("guard") else None}


def gset_state(beta: dict[str, bool]) -> dict:
    on, py = bool(beta.get("service_policies")), bool(beta.get("python_policies"))
    if not on:
        return {"state": "off", "label": "꺼짐 · 관리자 승인 필요",
                "detail": "Unity Gateway Service Policies(미리 보기)가 꺼져 있습니다 — 플랫폼 관리자가 관리 › 미리 보기 기능에서 "
                          "승인하면 고른 세트가 과제 저장 공간에 걸립니다. 그 전에는 고른 값만 남깁니다"}
    if not py:
        return {"state": "partial", "label": "일부 적용 · 맞춤 Python 정책 승인 필요",
                "detail": "개인정보 가리기는 걸리고, 한국 개인정보 · 프롬프트 공격 막기는 맞춤 Python 정책 승인 뒤 걸립니다"}
    return {"state": "on", "label": "켜짐 · 과제 저장 공간에 걸림",
            "detail": "과제 저장 공간에 한 번 걸고, 그 안의 모든 모델 서비스가 상속합니다"}


def conditions_payload(conds: list[str], today: date | None = None) -> dict:
    """승인 조건 → 프로비저너가 남길 태그 값 (월 예산 상한은 예산 막기로 따로 반영)."""
    t = today or date.today()
    out: dict[str, Any] = {}
    if "trial_90" in conds:
        out["trial_until"] = (t + timedelta(days=90)).isoformat()
    if "no_external" in conds:
        out["no_external"] = True
    return out


def _profile_ok(item: dict, key: str) -> bool:
    return item.get("status") == "published" and bool(item.get("published_ref")) and \
        (not item.get("projects") or key in item["projects"])


async def _profiles(x: Ctx) -> list[dict]:
    """하네스 프로필 목록 — 원본은 관리 › 하네스 프로필(UC 볼륨 YAML · 게시 버전)."""
    from backend.modules import standards

    try:
        return (await standards.admin_profiles(x))["items"]
    except Problem:
        raise
    except Exception:  # noqa: BLE001 — profile store unreadable → built-ins only
        log.exception("harness profiles unreadable")
        return []


@router.get("/{key}/approve-options", operation_id="projects_approve_options")
async def approve_options(key: str, x: Ctx = Depends(ctx)):
    """승인 창 처음 값 · 고를 것: 하네스 프로필 · 가드레일 세트(+ 미리 보기 상태) · 승인 조건 · 관리 › 기본값."""
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 볼 수 있습니다")
    from backend.modules import admin as admin_mod
    from backend.modules import policy as policy_mod

    p = await _project(key)
    defs = await admin_mod.current_defaults()
    beta = await policy_mod.beta_flags()
    profs = [i for i in await _profiles(x) if _profile_ok(i, key)]
    want = PROFILE_ALIAS.get(defs.get("p_profile") or "", defs.get("p_profile") or "")
    dprof = next((i for i in profs if i["id"] == want), profs[0] if profs else None)
    return {"profiles": [{"ref": i["published_ref"], "id": i["id"], "label": i["label"], "description": i["description"],
                          "agents": i.get("agents", 0), "limited": bool(i.get("projects"))} for i in profs],
            "guard_sets": [{"id": g["id"], "label": g["label"], "desc": g["desc"]} for g in GUARD_SETS],
            "guard_state": gset_state(beta) | {"schema": f"{get_state().settings.catalog}.{get_state().settings.project_schema(key)}"},
            "conditions": [{"id": c, "label": l, "how": h} for c, l, h in CONDITIONS],
            "defaults": {"profile": dprof and dprof["published_ref"], "guard_set": default_gset(p["data_class"], defs.get("p_gset")),
                         "conditions": ["budget_cap"], "tier": defs.get("p_tier"), "model": defs.get("p_model"),
                         "budget_usd": defs.get("p_budget_usd"), "source": defs.get("source")}}


class DecideIn(BaseModel):
    decision: Literal["approved", "returned", "rejected"]
    tier: str | None = None
    dept: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, pattern=r"^system\.ai\.[a-z0-9-]+$")
    budget_usd: float | None = Field(default=None, ge=10, le=10_000_000)
    budget_action: Literal["alert", "block"] = "alert"
    profile: str | None = Field(default=None, max_length=80, description="하네스 프로필 게시 버전 (예: readonly@1)")
    guard_set: str | None = Field(default=None, max_length=40)
    conditions: list[str] | None = Field(default=None, max_length=10)
    memo: str = Field(default="", max_length=1000)
    reason: str = Field(default="", max_length=1000)


def validate_approval(body: DecideIn, profiles: list[dict], key: str) -> None:
    if body.guard_set is not None and body.guard_set not in GSET_BY:
        raise Problem(400, "INVALID_GUARD_SET", "가드레일 세트를 목록에서 고르세요", " · ".join(GSET_BY))
    bad = [c for c in body.conditions or [] if c not in COND_BY]
    if bad:
        raise Problem(400, "INVALID_CONDITION", "승인 조건을 목록에서 고르세요", ", ".join(bad))
    if "budget_cap" in (body.conditions or []) and not body.budget_usd:
        pass  # 신청 예산 · 기본값을 쓴다 — decide 가 확인
    if body.profile is not None:
        hit = next((i for i in profiles if i.get("published_ref") == body.profile), None)
        if hit is None:
            raise Problem(400, "INVALID_PROFILE", "게시된 하네스 프로필을 고르세요", body.profile)
        if not _profile_ok(hit, key):
            raise Problem(400, "PROFILE_NOT_ALLOWED", "이 과제에 허용되지 않은 하네스 프로필입니다", body.profile)


async def _valid_invites(emails: list[str]) -> tuple[list[str], list[str]]:
    """Only workspace users can join an account group through the provisioner — unknown ones are reported."""
    if not emails:
        return [], []
    w = _iam()

    def check() -> tuple[list[str], list[str]]:
        ok, missing = [], []
        for e in emails:
            hit = list(w.users.list(filter=f'userName eq "{e}"', attributes="id,userName"))
            (ok if hit else missing).append(e)
        return ok, missing

    return await asyncio.to_thread(check)


def _shell_sp() -> str | None:
    """셸 앱 서비스 주체 application id (Databricks Apps 가 넣는 값). 로컬 실행에는 없음 → 그룹 관리자 단계 건너뜀."""
    return os.environ.get("AS_SHELL_SP_APP_ID") or os.environ.get("DATABRICKS_CLIENT_ID") or None


async def _merge_desired(job_run_id, extra: dict) -> None:
    """console.provisioning_runs.desired_state 에 승인 값을 더함 (submit_provisioner 는 tier · budget 만 싣는다)."""
    if not extra:
        return
    async with get_state().engine.begin() as conn:
        cur = (await conn.execute(select(T_PROV.c.desired_state).where(T_PROV.c.job_run_id == job_run_id))).scalar()
        if cur is not None:
            await conn.execute(update(T_PROV).where(T_PROV.c.job_run_id == job_run_id)
                               .values(desired_state={**cur, **extra}))


@router.post("/{key}/decide", status_code=202, operation_id="projects_decide")
async def decide(key: str, body: DecideIn, x: Ctx = Depends(ctx)):
    """승인 → 준비 Job(프로비저너) 제출 · 보완 요청 · 반려. 자기 신청은 직접 승인할 수 없음."""
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 처리할 수 있습니다")
    st = get_state()
    p = await _project(key)
    own = p["created_by"].lower() == x.email.lower()
    smode = self_mode(own, _test_switch(), own and not _test_switch() and await self_rule(x, SELF_KIND))
    if smode == "blocked":
        raise Problem(409, "SELF_APPROVAL", "자기가 신청한 과제는 다른 관리자가 처리합니다")
    if body.decision != "approved" and not body.reason.strip():
        raise Problem(400, "REASON_REQUIRED", "사유를 적으세요")
    self_reason_check(smode, body.memo if body.decision == "approved" else body.reason)
    from backend.modules import admin as admin_mod
    from backend.modules import policy as policy_mod

    profiles = await _profiles(x) if body.decision == "approved" else []
    if body.decision == "approved":
        validate_approval(body, profiles, key)
    defs = await admin_mod.current_defaults() if body.decision == "approved" else {}
    async with st.engine.begin() as conn:
        ap = await _latest_approval(conn, p["id"])
        if ap is None or ap["decision"] is not None or p["status"] != "pending_approval":
            raise Problem(409, "ALREADY_DECIDED", "이미 처리된 신청입니다", p["status"])
        a = await _attrs(conn, p["id"])
        comment = body.reason.strip() if body.decision != "approved" else body.memo.strip()
        if body.decision != "approved" and body.memo.strip():
            comment = f"{comment} — {body.memo.strip()}"
        n = await repo.decide_approval(conn, ap["id"], decision=body.decision, by=x.email, comment=comment or None)
        if not n:
            raise Problem(409, "ALREADY_DECIDED", "이미 처리된 신청입니다")
        await audit.record(conn, actor=x.email, action=f"project.{body.decision}", target_type="project",
                           target_id=key, project_id=p["id"], detail={"comment": comment, "tier": body.tier,
                                                                      "model": body.model, "budget_usd": body.budget_usd,
                                                                      "profile": body.profile, "guard_set": body.guard_set,
                                                                      "conditions": body.conditions,
                                                                      **self_audit(smode)})
        if body.decision == "rejected":
            await repo.set_project_status(conn, p["id"], "rejected")
        if body.decision != "approved":
            return {"project": key, "status": "rejected" if body.decision == "rejected" else "pending_approval",
                    "request": request_state("rejected" if body.decision == "rejected" else "pending_approval",
                                             body.decision)}
        dept = (body.dept if body.dept is not None else a.get("dept") or "").strip()
        budget_usd = body.budget_usd or _num(a.get("budget_usd"))
        conds = list(dict.fromkeys(body.conditions if body.conditions is not None else ["budget_cap"]))
        if "budget_cap" in conds and not budget_usd:
            conds.remove("budget_cap")  # 예산이 없으면 상한도 없음
        action = "block" if "budget_cap" in conds else body.budget_action
        pub = [i for i in profiles if _profile_ok(i, key)]
        want = PROFILE_ALIAS.get(defs.get("p_profile") or "", defs.get("p_profile") or "")
        prof = body.profile or next((i["published_ref"] for i in pub if i["id"] == want), None) or (pub[0]["published_ref"] if pub else None)
        gid = body.guard_set or default_gset(p["data_class"], defs.get("p_gset"))
        cond_vals = conditions_payload(conds)
        values = {"tier": body.tier, "model": body.model or st.settings.default_model, "budget_usd": budget_usd,
                  "budget_action": action, "memo": body.memo.strip(), "dept": dept, "by": x.email,
                  "profile": prof, "profile_label": next((i["label"] for i in profiles if i.get("published_ref") == prof), prof),
                  "guard_set": gid, "guard_set_label": GSET_BY[gid]["label"], "conditions": conds, **cond_vals}
        await _put_attrs(conn, p["id"], x.email, dept=dept, approval=values)
    # policy = tier (admin's pick, default by sensitivity) + budget + department — enforced by Databricks
    from backend.modules import model as model_mod

    tiers_by = {t["id"]: t for t in await policy_mod._tiers()}
    t = tiers_by.get(body.tier or "") or tiers_by.get(policy_mod.default_tier_for(p["data_class"])) or tiers_by.get("std")
    beta = await policy_mod.beta_flags()
    policy: dict[str, Any] = {"dept": dept, "guard_set": gset_payload(gid, beta, policy_mod.guard_function())}
    if prof:
        policy["profile"] = prof
    if cond_vals:
        policy["conditions"] = cond_vals
    if _shell_sp():
        policy["shell_sp"] = _shell_sp()
    if t:
        policy["tier"] = policy_mod.tier_payload(t, beta, function=policy_mod.guard_function())
        allowed = policy["tier"].get("allowed_models") or []
        if allowed and values["model"] not in allowed:
            values["model"] = allowed[0]
    b = budget_policy(budget_usd, p["owner_email"], action=action)
    if b:
        policy["budget"] = b
    ok, missing = await _valid_invites(list(a.get("invite") or []))
    async with st.engine.begin() as conn:
        await repo.set_project_status(conn, p["id"], "provisioning")
    try:
        r = await model_mod.submit_provisioner(
            st, x, p, reason="approve", model=values["model"], members=[[e, "developers"] for e in ok],
            policy=policy, audit_action="project.provision.submit",
            audit_detail={"tier": (t or {}).get("id"), "model": values["model"], "budget": policy.get("budget"),
                          "invite": ok, "invite_missing": missing, "profile": prof, "guard_set": gid,
                          "guard_enabled": policy["guard_set"]["enabled"], "conditions": conds})
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.set_project_status(conn, p["id"], "failed")
        raise Problem(502, "JOB_SUBMIT_FAILED", "과제 준비 Job 을 시작하지 못했습니다", str(e)[:300]) from e
    await _merge_desired(r.get("job_run"), {k: policy[k] for k in ("profile", "guard_set", "conditions", "dept") if k in policy}
                         | {"approval_conditions": conds})
    return {"project": key, "status": "provisioning", "request": "preparing", **r, "invite_missing": missing,
            "tier": (t or {}).get("id"), "model": values["model"], "profile": prof, "guard_set": gid,
            "guard_state": gset_state(beta)["state"], "conditions": conds}


class ResubmitIn(BaseModel):
    purpose: str = Field(min_length=1, max_length=2000)
    fix: str = Field(min_length=1, max_length=1000)
    dept: str | None = Field(default=None, max_length=80)
    budget_usd: float | None = Field(default=None, ge=0, le=10_000_000)


@router.post("/{key}/resubmit", operation_id="projects_resubmit")
async def resubmit(key: str, body: ResubmitIn, x: Ctx = Depends(ctx)):
    """보완 요청을 받은 신청자가 고쳐서 다시 요청 → 새 승인 단계(대기)."""
    st = get_state()
    p = await _project(key)
    if p["created_by"].lower() != x.email.lower() and p["owner_email"].lower() != x.email.lower():
        raise forbidden("신청한 사람 · 과제 오너만 다시 요청할 수 있습니다")
    async with st.engine.begin() as conn:
        ap = await _latest_approval(conn, p["id"])
        if not ap or ap["decision"] != "returned" or p["status"] != "pending_approval":
            raise Problem(409, "NOT_RETURNED", "보완 요청을 받은 신청만 다시 요청할 수 있습니다")
        await conn.execute(update(T_PROJECTS).where(T_PROJECTS.c.id == p["id"])
                           .values(purpose=body.purpose.strip(), updated_at=repo.now()))
        await conn.execute(T_APPROVALS.insert().values(id=uuid7(), subject_type="project", subject_id=p["id"],
                                                       step=int(ap["step"]) + 1, approver_group=st.settings.admin_group))
        await _put_attrs(conn, p["id"], x.email, dept=body.dept, budget_usd=body.budget_usd)
        await audit.record(conn, actor=x.email, action="project.resubmit", target_type="project", target_id=key,
                           project_id=p["id"], detail={"fix": body.fix})
    return {"project": key, "request": "waiting"}


@router.post("/{key}/cancel", operation_id="projects_cancel")
async def cancel(key: str, x: Ctx = Depends(ctx)):
    """승인 전 신청 취소 (신청한 사람)."""
    st = get_state()
    p = await _project(key)
    if p["created_by"].lower() != x.email.lower():
        raise forbidden("신청한 사람만 취소할 수 있습니다")
    async with st.engine.begin() as conn:
        ap = await _latest_approval(conn, p["id"])
        if p["status"] != "pending_approval" or (ap and ap["decision"] not in (None, "returned")):
            raise Problem(409, "NOT_PENDING", "승인 전 신청만 취소할 수 있습니다")
        if ap and ap["decision"] is None:
            await repo.decide_approval(conn, ap["id"], decision="rejected", by=x.email, comment="신청자가 취소")
        await repo.set_project_status(conn, p["id"], "closed")
        await audit.record(conn, actor=x.email, action="project.cancel", target_type="project", target_id=key,
                           project_id=p["id"], detail={})
    return {"project": key, "request": "canceled"}


# ═══════════════════════════════════════════════════════════════════════════════
# 상세 · 준비 단계 (Databricks 에서 바로 확인)
# ═══════════════════════════════════════════════════════════════════════════════
ACTION_TEXT = {"project.register": "등록 신청", "project.approved": "승인", "project.returned": "보완 요청",
               "project.rejected": "반려", "project.resubmit": "고쳐서 다시 요청", "project.cancel": "신청 취소",
               "project.provision.submit": "과제 준비 Job 시작", "project.provision.ok": "준비 끝남",
               "project.provision.failed": "준비 실패", "project.member.add": "구성원 넣음",
               "project.member.role": "역할 바꿈", "project.member.remove": "구성원 뺌", "project.update": "기본 정보 바꿈",
               "project.policy.apply": "정책 · 예산 적용", "model.route": "모델 바꿈", "model.limits": "호출 한도 바꿈",
               "model.rules": "한도 규칙 · 대체 모델 바꿈", "project.archive": "과제 보관", "project.restore": "과제 되살림",
               "project.delete": "과제 삭제(목록에서 뺌)", "project.life_request": "종료 · 삭제 요청",
               "project.life_request.rejected": "종료 · 삭제 요청 반려", "project.life_request.canceled": "종료 · 삭제 요청 취소"}


def log_text(r: dict) -> str:
    t = _log_text(r)
    sa = (r.get("detail") or {}).get("self_approved")
    return t + (" · 단독 관리자 자기 승인" if sa == "rule" else " · 자기 승인(시험)" if sa == "test" else "")


def _log_text(r: dict) -> str:
    d = r.get("detail") or {}
    base = ACTION_TEXT.get(r["action"], r["action"])
    if r["action"] == "project.resubmit" and d.get("fix"):
        return f"{base} — {d['fix']}"
    if r["action"].startswith("project.member") and d.get("email"):
        role = ROLE_LABEL.get(d.get("role") or "", "")
        return f"{base} — {d['email']}" + (f" · {role}" if role else "")
    if r["action"] == "project.approved" and (d.get("guard_set") or d.get("profile")):
        bits = [GSET_BY.get(d.get("guard_set") or "", {}).get("label", ""), d.get("profile") or "",
                " · ".join(COND_BY[c][1] for c in d.get("conditions") or [] if c in COND_BY)]
        return f"{base} — " + " · ".join(b for b in bits if b) + (f" · {d['comment']}" if d.get("comment") else "")
    if r["action"].startswith("project.life_request"):
        lab = LIFE_REQ_LABEL.get(d.get("what") or "", "과제 종료 · 삭제")
        verb = {"project.life_request": "요청", "project.life_request.rejected": "요청 반려",
                "project.life_request.canceled": "요청 취소"}[r["action"]]
        return f"{lab} {verb}" + (f" — {d['why']}" if d.get("why") else "")
    if r["action"] in ("project.archive", "project.delete") and d.get("why"):
        return f"{base} — {d['why']}"
    if r["action"] in ("project.returned", "project.rejected", "project.approved") and d.get("comment"):
        return f"{base} — {d['comment']}"
    if r["action"] == "project.register" and d.get("budget_usd"):
        return f"{base} — 월 예산 ${float(d['budget_usd']):,.0f}"
    return base


@router.get("/{key}", operation_id="projects_get")
async def get_project(key: str, x: Ctx = Depends(ctx)):
    p = await _project(key)
    if not (x.is_admin or _roles(x, p)):
        raise forbidden("구성원만 봅니다")
    async with get_state().engine.connect() as conn:
        a = await _attrs(conn, p["id"])
        if life_of(a) == "deleted":
            raise not_found("과제")
        ap = await _latest_approval(conn, p["id"])
        job = await repo.latest_job_for(conn, "project", p["id"])
        agents = await repo.list_agents(conn, [p["id"]])
        logs = repo.rows((await conn.execute(select(T_AUDIT).where(T_AUDIT.c.project_id == p["id"])
                                             .order_by(T_AUDIT.c.at).limit(200))).all())
    if job and job["state"] in ("queued", "running"):
        from backend import reconcile

        try:
            job = await reconcile.reconcile_one(get_state(), job)
            p = await _project(key)
        except Exception:  # noqa: BLE001 — the reconciler loop retries
            log.exception("reconcile on read failed")
    rule = (x.is_admin and p["created_by"].lower() == x.email.lower() and p["status"] == "pending_approval"
            and await self_rule(x, SELF_KIND))
    v = _view(p, a, ap, x, agents=sum(ag["hub_status"] != "retired" for ag in agents), job=job, rule=bool(rule))
    v["agents_list"] = [{k: ag[k] for k in ("id", "name", "display_name", "hub_status")} for ag in agents
                        if ag["hub_status"] != "retired"]
    v["log"] = [{"at": r["at"], "by": r["actor"], "action": r["action"], "text": log_text(r)} for r in logs
                if r["action"].startswith("project.")]
    return v


def probe_steps(w, catalog: str, schema: str, key: str) -> dict[str, dict]:
    """Does each provisioning step's resource exist right now? (sync — run in a thread)."""
    from databricks.sdk.errors import NotFound, PermissionDenied, ResourceDoesNotExist

    full = f"{catalog}.{schema}"
    host = _host()
    out: dict[str, dict] = {}

    def probe(sid: str, name: str, fn, link: str | None = None) -> None:
        try:
            extra = fn()
            out[sid] = {"present": bool(extra is not False), "name": name, "link": link,
                        **(extra if isinstance(extra, dict) else {})}
        except (NotFound, ResourceDoesNotExist):
            out[sid] = {"present": False, "name": name, "link": link}
        except PermissionDenied as e:
            out[sid] = {"present": None, "name": name, "link": link, "error": f"권한 없음: {str(e)[:120]}"}
        except Exception as e:  # noqa: BLE001
            out[sid] = {"present": None, "name": name, "link": link, "error": f"{type(e).__name__}: {str(e)[:120]}"}

    def groups():
        ids = {}
        for r in ROLES:
            g = f"agt-{key}-{r}"
            resp = w.api_client.do("GET", "/api/2.0/identity/groups", query={"filter": f'group_name eq "{g}"', "page_size": 50})
            hit = [i for i in (resp or {}).get("groups") or [] if i.get("group_name") == g]
            if not hit:
                return False
            ids[r] = str(hit[0]["group_id"])
        return {"ids": ids}

    def sp():
        n = f"agt-{key}-sp"
        hit = [s for s in w.service_principals.list(filter=f'displayName eq "{n}"', attributes="id,displayName,applicationId")
               if (s.display_name or "") == n]
        return {"application_id": hit[0].application_id} if hit else False

    def schema_():
        s = w.schemas.get(full)
        return {"owner": s.owner}

    def volumes():
        for v in ("knowledge", "artifacts"):
            w.volumes.read(f"{full}.{v}")
        return {}

    def model():
        r = w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}.llm") or {}
        return {"service_id": r.get("id")}  # not "id" — the step row's id is the step name (T190B3 fix)

    def tags():
        r = w.api_client.do("GET", f"/api/2.1/unity-catalog/entity-tag-assignments/schemas/{full}/tags") or {}
        m = {t["tag_key"]: t.get("tag_value") for t in r.get("tag_assignments") or []}
        return {"value": m.get(COST_TAG), "dept": m.get(DEPT_TAG), "tier": m.get("agent_studio_tier")} if m.get(COST_TAG) else False

    def folder():
        s = w.workspace.get_status(f"/Shared/agent-studio/{key}")
        return {"object_id": s.object_id}

    jobs = [("groups", ", ".join(f"agt-{key}-{r}" for r in ROLES), groups, f"{host}/settings/workspace/identity-and-access/groups"),
            ("sp", f"agt-{key}-sp", sp, f"{host}/settings/workspace/identity-and-access/service-principals"),
            ("schema", full, schema_, f"{host}/explore/data/{catalog}/{schema}"),
            ("volumes", f"{full}.knowledge · {full}.artifacts", volumes, f"{host}/explore/data/volumes/{catalog}/{schema}/knowledge"),
            ("model", f"{full}.llm", model, f"{host}/explore/data/{catalog}/{schema}"),
            ("tags", f"{COST_TAG} = {key}", tags, f"{host}/explore/data/{catalog}/{schema}"),
            ("folder", f"/Shared/agent-studio/{key}", folder, None)]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:  # 7 independent reads — ~1 s instead of ~4 s
        list(pool.map(lambda j: probe(*j[:1], j[1], j[2], j[3]), jobs))
    f = out.get("folder") or {}
    if f.get("object_id"):
        f["link"] = f"{host}/browse/folders/{f['object_id']}"
    return out


@router.get("/{key}/steps", operation_id="projects_steps")
async def steps(key: str, x: Ctx = Depends(ctx)):
    p = await _project(key)
    if not (x.is_admin or _roles(x, p)):
        raise forbidden("구성원만 봅니다")
    st = get_state()
    async with st.engine.connect() as conn:
        job = await repo.latest_job_for(conn, "project", p["id"])
    probes: dict[str, dict] = {}
    if p["status"] not in ("pending_approval", "draft", "rejected", "closed"):
        probes = await asyncio.to_thread(probe_steps, _reader(x), st.settings.catalog,
                                         st.settings.project_schema(key), key)
    states = step_states({k: v.get("present") for k, v in probes.items()}, p["status"], (job or {}).get("state"))
    items = [{**{k: v for k, v in (probes.get(sid) or {}).items() if k != "present"}, "id": sid, "label": label, "state": s}
             for (sid, label), s in zip(STEPS, states)]
    return {"items": items, "summary": steps_summary(states), "done": sum(s == "ok" for s in states), "total": len(STEPS),
            "status": p["status"], "job": job and {k: job.get(k) for k in ("id", "state", "run_id", "error")},
            "source": "Databricks (계정 그룹 · 서비스 주체 · Unity Catalog · Unity AI Gateway · 작업 공간)"}


# ═══════════════════════════════════════════════════════════════════════════════
# 구성원 — 계정 그룹 직접 구성원이 원본 (역할 바꾸기 = 그룹 구성원 바꾸기)
# ═══════════════════════════════════════════════════════════════════════════════
def read_members(w, key: str) -> tuple[dict[str, str], list[dict]]:
    """Role groups → principal rows (sync). Each row: principal_id · kind · name · email · groups · role."""
    gids: dict[str, str] = {}
    for r in ROLES:
        g = f"agt-{key}-{r}"
        resp = w.api_client.do("GET", "/api/2.0/identity/groups", query={"filter": f'group_name eq "{g}"', "page_size": 50})
        hit = [i for i in (resp or {}).get("groups") or [] if i.get("group_name") == g]
        if hit:
            gids[r] = str(hit[0]["group_id"])
    rows: dict[str, dict] = {}
    for r, gid in gids.items():
        token = None
        while True:
            q = {"page_size": 200} | ({"page_token": token} if token else {})
            resp = w.api_client.do("GET", f"/api/2.0/identity/groups/{gid}/direct-members", query=q) or {}
            for m in resp.get("direct_group_members") or []:
                pid = str(m["principal_id"])
                row = rows.setdefault(pid, {"principal_id": pid, "kind": (m.get("principal_type") or "USER").lower()
                                            .replace("service_principal", "sp"), "name": m.get("display_name") or pid,
                                            "email": None, "groups": [], "source": m.get("membership_source")})
                row["groups"].append(r)
            token = resp.get("next_page_token")
            if not token:
                break
    for row in rows.values():
        if row["kind"] == "user":
            try:
                u = w.api_client.do("GET", f"/api/2.0/identity/users/{row['principal_id']}") or {}
                row["email"] = u.get("username")
                row["active"] = u.get("account_user_status", "ACTIVE") == "ACTIVE"
            except Exception:  # noqa: BLE001
                pass
        row["groups"] = sorted(set(row["groups"]), key=ROLES.index)
        row["role"] = role_of(set(row["groups"]))
    order = {r: i for i, r in enumerate(ROLES)}
    return gids, sorted(rows.values(), key=lambda r: (r["kind"] != "user", order.get(r["role"] or "", 9),
                                                      (r["email"] or r["name"]).lower()))


@router.get("/{key}/members", operation_id="projects_members")
async def members(key: str, x: Ctx = Depends(ctx)):
    p = await _project(key)
    if not (x.is_admin or _roles(x, p)):
        raise forbidden("구성원만 봅니다")
    try:
        gids, rows = await asyncio.to_thread(read_members, _iam(), key)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MEMBERS_READ_FAILED", "구성원을 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    for r in rows:
        r["role_label"] = ROLE_LABEL.get(r["role"] or "", "—")
        r["is_record_owner"] = bool(r.get("email") and r["email"].lower() == p["owner_email"].lower())
    people = [r for r in rows if r["kind"] == "user"]
    counts = {r: sum(1 for m in people if m["role"] == r) for r in ROLES}
    return {"items": rows, "groups": {r: {"name": f"agt-{key}-{r}", "id": gids.get(r)} for r in ROLES},
            "counts": counts | {"people": len(people), "sp": sum(r["kind"] == "sp" for r in rows),
                                "group": sum(r["kind"] == "group" for r in rows)},
            "can_change": _can_own(x, p) and p["status"] == "active",
            "source": "계정 그룹 직접 구성원 (Databricks)", "links": {"groups": f"{_host()}/settings/workspace/identity-and-access/groups"}}


class MemberIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")
    role: Literal["owners", "developers", "users"]


class RoleIn(BaseModel):
    role: Literal["owners", "developers", "users"]


def group_write_denied(key: str, raw: str = "") -> Problem:
    """403 — 사람이 읽는 말로: 무엇이 막혔고 · 누가 · 무엇을 하면 풀리는지 (T190B2)."""
    groups = [f"agt-{key}-{r}" for r in ROLES]
    sp = _shell_sp()
    return Problem(
        403, "GROUP_WRITE_DENIED", "구성원을 바꾸지 못했습니다 — Agent Studio 앱이 이 과제의 그룹을 바꿀 수 없습니다",
        "과제 오너 권한은 확인했지만, 그룹을 실제로 바꾸는 Agent Studio 앱에 그룹 관리 역할이 없습니다.", who="플랫폼 관리자",
        todo=[f"플랫폼 관리자에게 '{' · '.join(groups)}' 그룹의 관리자로 Agent Studio 앱을 넣어 달라고 요청하세요",
              "플랫폼 관리자가 과제 준비를 한 번 다시 적용하면 앱이 그룹 관리자로 들어갑니다 (관리 › 과제 승인 › 과제 열기)",
              "급하면 플랫폼 관리자가 Databricks 의 그룹 화면에서 직접 넣거나 뺄 수 있습니다"],
        groups=groups, app_sp=sp, raw=raw[:300], links={"groups": f"{_host()}/settings/workspace/identity-and-access/groups"})


async def _not_archived(p: dict) -> None:
    async with get_state().engine.connect() as conn:
        a = await _attrs(conn, p["id"])
    if life_of(a):
        raise Problem(409, "PROJECT_ARCHIVED", "보관된 과제는 바꿀 수 없습니다 — 플랫폼 관리자가 되살린 뒤 바꿉니다")


def apply_membership(w, gids: dict[str, str], principal_id: str, add: list[str], remove: list[str]) -> None:
    from databricks.sdk.errors import AlreadyExists, NotFound, ResourceAlreadyExists, ResourceDoesNotExist

    for r in add:
        try:
            w.api_client.do("POST", f"/api/2.0/identity/groups/{gids[r]}/direct-members",
                            body={"principal_id": int(principal_id)})
        except (AlreadyExists, ResourceAlreadyExists):
            pass
    for r in remove:
        try:
            w.api_client.do("DELETE", f"/api/2.0/identity/groups/{gids[r]}/direct-members/{principal_id}")
        except (NotFound, ResourceDoesNotExist):
            pass


async def _member_change(key: str, x: Ctx, *, email: str | None = None, principal_id: str | None = None,
                         role: str | None, action: str) -> dict:
    from databricks.sdk.errors import PermissionDenied

    st = get_state()
    p = await _project(key)
    if not _can_own(x, p):
        raise forbidden("과제 오너만 구성원을 바꿀 수 있습니다")
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제 준비가 끝난 뒤 바꿀 수 있습니다")
    await _not_archived(p)
    w = _iam()
    gids, rows = await asyncio.to_thread(read_members, w, key)
    if len(gids) < len(ROLES):
        raise Problem(409, "GROUPS_MISSING", "과제 그룹이 없습니다 — 과제 준비를 다시 적용하세요")
    if principal_id is None:
        hit = await asyncio.to_thread(lambda: list(w.users.list(filter=f'userName eq "{email}"', attributes="id,userName")))
        if not hit:
            raise Problem(404, "USER_NOT_FOUND", "이 작업 공간의 사용자가 아닙니다", email or "")
        principal_id = str(hit[0].id)
    cur = next((r for r in rows if r["principal_id"] == principal_id), None)
    if cur and cur["kind"] == "user" and owners_after(rows, principal_id, role) == 0:
        raise Problem(409, "LAST_OWNER", "과제 오너가 한 명은 있어야 합니다 — 다른 사람을 먼저 과제 오너로 넣으세요")
    have = set((cur or {}).get("groups") or [])
    add, remove = membership_diff(have, role)
    try:
        await asyncio.to_thread(apply_membership, w, gids, principal_id, add, remove)
    except PermissionDenied as e:
        raise group_write_denied(key, str(e)) from e
    who = (cur or {}).get("email") or email or (cur or {}).get("name") or principal_id
    async with st.engine.begin() as conn:
        # the record owner keeps every role in the app (deps.project_roles) — hand it to another owner on demotion
        if who and who.lower() == p["owner_email"].lower() and role != "owners":
            nxt = next((r["email"] for r in rows if r["kind"] == "user" and "owners" in r["groups"]
                        and r["principal_id"] != principal_id and r.get("email")), None)
            if nxt:
                await conn.execute(update(T_PROJECTS).where(T_PROJECTS.c.id == p["id"])
                                   .values(owner_email=nxt, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action=action, target_type="project", target_id=key, project_id=p["id"],
                           detail={"email": who, "role": role, "added": add, "removed": remove})
    st.groups._d.pop(str(who), None) if hasattr(st.groups, "_d") else None  # their next request re-reads groups
    return {"principal_id": principal_id, "email": who, "role": role, "added": add, "removed": remove}


@router.post("/{key}/members", operation_id="projects_member_add")
async def member_add(key: str, body: MemberIn, x: Ctx = Depends(ctx)):
    return await _member_change(key, x, email=body.email.strip(), role=body.role, action="project.member.add")


@router.put("/{key}/members/{principal_id}", operation_id="projects_member_role")
async def member_role(key: str, principal_id: str, body: RoleIn, x: Ctx = Depends(ctx)):
    return await _member_change(key, x, principal_id=principal_id, role=body.role, action="project.member.role")


@router.delete("/{key}/members/{principal_id}", operation_id="projects_member_remove")
async def member_remove(key: str, principal_id: str, x: Ctx = Depends(ctx)):
    return await _member_change(key, x, principal_id=principal_id, role=None, action="project.member.remove")


# ═══════════════════════════════════════════════════════════════════════════════
# 모델 · 한도 — 과제 스키마의 Unity AI Gateway 모델 서비스
# ═══════════════════════════════════════════════════════════════════════════════
LIMIT_KEY_LABEL = {"RATE_LIMIT_KEY_USER_DEFAULT": "사람마다 기본", "RATE_LIMIT_KEY_SERVICE": "서비스 전체",
                   "RATE_LIMIT_KEY_USER": "사람", "RATE_LIMIT_KEY_USER_GROUP": "그룹",
                   "RATE_LIMIT_KEY_SERVICE_PRINCIPAL": "서비스 주체"}
PERIOD_LABEL = {"RATE_LIMIT_RENEWAL_PERIOD_MINUTE": "분", "RATE_LIMIT_RENEWAL_PERIOD_HOUR": "시간"}
# 규칙 표 칸 ↔ Unity AI Gateway 모델 서비스 config.rate_limits (SDK catalog.RateLimit: key · principal · renewal_period ·
# requests · tokens). 대체 모델 = config.routing.fallback.destinations (최대 5, 순서대로).
SCOPE_KEY = {"service": "RATE_LIMIT_KEY_SERVICE", "user_default": "RATE_LIMIT_KEY_USER_DEFAULT", "user": "RATE_LIMIT_KEY_USER",
             "group": "RATE_LIMIT_KEY_USER_GROUP", "service_principal": "RATE_LIMIT_KEY_SERVICE_PRINCIPAL"}
KEY_SCOPE = {v: k for k, v in SCOPE_KEY.items()}
PERIOD_KEY = {"minute": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "hour": "RATE_LIMIT_RENEWAL_PERIOD_HOUR"}
KEY_PERIOD = {v: k for k, v in PERIOD_KEY.items()}
MAX_RULES, MAX_GROUP_RULES, MAX_FALLBACKS = 20, 5, 5  # 공식 문서: 규칙 20개 · 그룹 규칙 5개 · 대체 5개


def _model_name(d: dict) -> str:
    m = ((d.get("pay_per_token_config") or {}).get("model") or d.get("name") or "").removeprefix("models/")
    return m.replace("system.ai.databricks-", "system.ai.")


def rule_rows(raw_limits: list[dict] | None) -> list[dict]:
    """config.rate_limits → 규칙 표 행 (scope · principal · period · requests · tokens)."""
    out = []
    for r in raw_limits or []:
        out.append({"scope": KEY_SCOPE.get(r.get("key"), r.get("key")), "principal": r.get("principal"),
                    "period": KEY_PERIOD.get(r.get("renewal_period"), r.get("renewal_period")),
                    "requests": int(r["requests"]) if r.get("requests") is not None else None,
                    "tokens": int(r["tokens"]) if r.get("tokens") is not None else None})
    order = list(SCOPE_KEY)
    return sorted(out, key=lambda x: (order.index(x["scope"]) if x["scope"] in order else 9, x["principal"] or ""))


def service_view(raw: dict) -> dict:
    cfg = raw.get("config") or {}
    routing = cfg.get("routing") or {}
    dests = [d for d in routing.get("destinations") or [] if not d.get("is_deleted")]
    fb = [d for d in (routing.get("fallback") or {}).get("destinations") or []]
    limits = []
    for r in cfg.get("rate_limits") or []:
        per = PERIOD_LABEL.get(r.get("renewal_period"), r.get("renewal_period") or "")
        parts = [f"요청 {int(r['requests']):,}회" if r.get("requests") is not None else None,
                 f"토큰 {int(r['tokens']):,}" if r.get("tokens") is not None else None]
        limits.append({"key": r.get("key"), "who": LIMIT_KEY_LABEL.get(r.get("key"), r.get("key")),
                       "principal": r.get("principal"), "text": f"{per}당 " + " · ".join(p for p in parts if p)})
    full = raw.get("name", "").removeprefix("model-services/")
    return {"name": full, "leaf": full.rsplit(".", 1)[-1], "id": raw.get("id"), "models": [m for m in map(_model_name, dests) if m],
            "traffic": [d.get("traffic_percentage") for d in dests], "limits": limits, "rules": rule_rows(cfg.get("rate_limits")),
            "fallbacks": [_model_name(d) for d in fb], "fallbacks_broken": [_model_name(d) for d in fb if d.get("is_deleted")],
            "owner": raw.get("effective_owner"), "comment": raw.get("comment") or "", "updated_at": raw.get("update_time")}


def guard_inherit(schema_pol: list[dict], svc_pol: list[dict], beta_on: bool) -> dict:
    """서비스 하나의 가드레일 = 과제 스키마에서 상속 + 이 서비스에만 더한 것."""
    if not beta_on:
        return {"state": "off", "label": "꺼짐 · 관리자 승인 필요", "inherited": [], "own": []}
    inh = [p["name"] for p in schema_pol]
    own = [p["name"] for p in svc_pol]
    label = ("상속 + 이 서비스 추가" if inh and own else "과제 저장 공간에서 상속" if inh else "이 서비스에만" if own else "걸린 세트 없음")
    return {"state": "on", "label": label, "inherited": inh, "own": own}


def _policy_names(w, securable: str, full: str) -> list[dict]:
    from databricks.sdk.errors import NotFound, PermissionDenied, ResourceDoesNotExist

    try:
        r = w.api_client.do("GET", f"/api/2.1/unity-catalog/policies/{securable}/{full}") or {}
    except (NotFound, ResourceDoesNotExist):
        return []
    except PermissionDenied:
        return []
    return [{"name": p.get("name"), "comment": p.get("comment")} for p in r.get("policies") or []]


@router.get("/{key}/models", operation_id="projects_models")
async def models(key: str, x: Ctx = Depends(ctx)):
    p = await _project(key)
    if not (x.is_admin or _roles(x, p)):
        raise forbidden("구성원만 봅니다")
    from backend.modules import policy as policy_mod

    st = get_state()
    full = f"{st.settings.catalog}.{st.settings.project_schema(key)}"
    w = _reader(x)
    beta = await policy_mod.beta_flags()

    def read() -> tuple[list[dict], list[dict], dict, dict[str, list[dict]]]:
        # the list omits routing destinations (test workspace 12-15) — read each service for its route · limits · fallback
        listed = (w.api_client.do("GET", "/api/2.1/unity-catalog/model-services", query={"parent": f"schemas/{full}"})
                  or {}).get("model_services") or []
        out, pols = [], {}
        for r in listed:
            name = r.get("name", "").removeprefix("model-services/")
            try:
                out.append(w.api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{name}") or r)
            except Exception:  # noqa: BLE001 — keep the listed row
                out.append(r)
            pols[name] = _policy_names(w, "MODEL_SERVICE", name)
        try:
            tags = (w.api_client.do("GET", f"/api/2.1/unity-catalog/entity-tag-assignments/schemas/{full}/tags") or {})
            tags = {t["tag_key"]: t.get("tag_value") for t in tags.get("tag_assignments") or []}
        except Exception:  # noqa: BLE001
            tags = {}
        return out, _policy_names(w, "SCHEMA", full), tags, pols

    try:
        raw, schema_pol, tags, svc_pol = await asyncio.to_thread(read)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MODEL_SERVICES_READ_FAILED", "모델 서비스를 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    items = [service_view(r) for r in raw]
    for i in items:
        i["guardrails"] = guard_inherit(schema_pol, svc_pol.get(i["name"]) or [], bool(beta.get("service_policies")))
    items.sort(key=lambda i: (i["leaf"] != "llm", i["leaf"]))
    async with st.engine.connect() as conn:
        job = await repo.latest_job_for(conn, "project", p["id"])
        a = await _attrs(conn, p["id"])
    applying = bool(job and job.get("state") in ("queued", "running"))
    gid = tags.get("agent_studio_guard_set") or (a.get("approval") or {}).get("guard_set")
    return {"items": items, "default": f"{full}.llm", "schema": full, "can_change": _can_own(x, p) and not life_of(a),
            "applying": applying, "job": job and {k: job.get(k) for k in ("id", "state", "error")},
            "guard_set": {"id": gid, "set_label": GSET_BY.get(gid or "", {}).get("label"), "schema_policies": [q["name"] for q in schema_pol],
                          **gset_state(beta)},
            "profile": tags.get("agent_studio_profile") or (a.get("approval") or {}).get("profile"),
            "limits_doc": {"max_rules": MAX_RULES, "max_group_rules": MAX_GROUP_RULES, "max_fallbacks": MAX_FALLBACKS},
            "source": "Unity AI Gateway 모델 서비스", "links": {"gateway": f"{_host()}/ml/ai-gateway",
                                                                   "schema": f"{_host()}/explore/data/{st.settings.catalog}/{st.settings.project_schema(key)}"}}


class RuleIn(BaseModel):
    scope: Literal["service", "user_default", "user", "group", "service_principal"]
    principal: str | None = Field(default=None, max_length=200)
    period: Literal["minute", "hour"] = "minute"
    requests: int | None = Field(default=None, ge=0, le=10_000_000)
    tokens: int | None = Field(default=None, ge=0, le=10_000_000_000)


class RulesIn(BaseModel):
    rules: list[RuleIn] = Field(default_factory=list, max_length=MAX_RULES)
    fallbacks: list[str] = Field(default_factory=list, max_length=MAX_FALLBACKS)


def rules_body(rules: list[RuleIn], fallbacks: list[str], *, own_model: str | None, allowed: set[str]) -> tuple[list[dict], list[str]]:
    """규칙 표 → config.rate_limits · 대체 모델 목록 (검사: 대상 · 숫자 · 겹침 · 그룹 수 · 허용 모델)."""
    out, seen = [], set()
    for i in rules:
        needs = i.scope in ("user", "group", "service_principal")
        pr = (i.principal or "").strip() or None
        if needs != bool(pr):
            raise Problem(400, "INVALID_RULE", "사람 · 그룹 · 서비스 주체 규칙에만 대상을 적습니다", i.scope)
        if i.requests is None and i.tokens is None:
            raise Problem(400, "INVALID_RULE", "요청 수나 토큰 수 중 하나는 적어야 합니다", i.scope)
        k = (i.scope, (pr or "").lower(), i.period)
        if k in seen:
            raise Problem(400, "DUPLICATE_RULE", "같은 대상 · 같은 주기의 규칙이 두 개 있습니다", f"{i.scope} {pr or ''}")
        seen.add(k)
        d: dict[str, Any] = {"key": SCOPE_KEY[i.scope], "renewal_period": PERIOD_KEY[i.period]}
        if pr:
            d["principal"] = pr
        if i.requests is not None:
            d["requests"] = i.requests
        if i.tokens is not None:
            d["tokens"] = i.tokens
        out.append(d)
    if sum(r.scope == "group" for r in rules) > MAX_GROUP_RULES:
        raise Problem(400, "TOO_MANY_GROUP_RULES", f"그룹 규칙은 {MAX_GROUP_RULES}개까지입니다")
    fb = list(dict.fromkeys(m.strip() for m in fallbacks if m.strip()))
    bad = [m for m in fb if not re.match(r"^system\.ai\.[a-z0-9-]+$", m) or (allowed and m not in allowed)]
    if bad:
        raise Problem(400, "MODEL_NOT_ALLOWED", "대체 모델은 정책 등급이 허용한 모델에서 고르세요", ", ".join(bad))
    if own_model and own_model in fb:
        raise Problem(400, "FALLBACK_IS_PRIMARY", "기본 모델은 대체 모델로 넣을 수 없습니다", own_model)
    return out, fb


@router.put("/{key}/models/{leaf}/rules", status_code=202, operation_id="projects_model_rules")
async def model_rules(key: str, leaf: str, body: RulesIn, x: Ctx = Depends(ctx)):
    """서비스 하나의 한도 규칙 · 대체 모델 바꾸기 — 프로비저너 Job 이 Unity AI Gateway 에 적용(바뀐 칸만)."""
    from backend.modules import model as model_mod

    st = get_state()
    p = await _project(key)
    if not _can_own(x, p):
        raise forbidden("과제 오너만 한도 · 대체 모델을 바꿀 수 있습니다")
    if p["status"] != "active":
        raise Problem(409, "PROJECT_NOT_ACTIVE", "과제 준비가 끝난 뒤 바꿀 수 있습니다")
    await _not_archived(p)
    if not re.match(r"^[a-z0-9_-]{1,64}$", leaf):
        raise Problem(400, "INVALID_SERVICE", "서비스 이름이 올바르지 않습니다", leaf)
    full = f"{st.settings.catalog}.{st.settings.project_schema(key)}.{leaf}"
    try:
        raw = await asyncio.to_thread(lambda: _reader(x).api_client.do("GET", f"/api/2.1/unity-catalog/model-services/{full}"))
    except Exception as e:  # noqa: BLE001
        raise Problem(404, "SERVICE_NOT_FOUND", "이 과제에 없는 모델 서비스입니다", f"{full}: {type(e).__name__}") from e
    own = (service_view(raw or {})["models"] or [None])[0]
    allowed = {i["name"] for i in (await model_mod.catalog(x))["items"]}
    lim, fb = rules_body(body.rules, body.fallbacks, own_model=own, allowed=allowed)
    svc = {leaf: {"rate_limits": lim, "fallbacks": fb}}
    r = await model_mod.submit_provisioner(st, x, p, reason="model.rules", policy={"services": svc},
                                           audit_action="model.rules", audit_detail={"service": full, "rate_limits": lim,
                                                                                     "fallbacks": fb})
    await _merge_desired(r.get("job_run"), {"services": svc})
    return {"project": key, "service": full, "rules": rule_rows(lim), "fallbacks": fb, **r}


# ═══════════════════════════════════════════════════════════════════════════════
# 비용 · 예산 — 트랙 F 비용 계약(ops.dash_cost) + 트랙 H 예산 계약(policy.project_budget). 없으면 '집계 준비 중'
# ═══════════════════════════════════════════════════════════════════════════════
def cost_view(cost: dict | None, cost_error: str | None, budget: dict | None) -> dict:
    """F cost (month.effective_usd · list_usd) + H BudgetView → 화면 상태. used_pct = list_usd / monthly_usd."""
    month = (cost or {}).get("month") or {}
    eff, lst = _num(month.get("effective_usd")), _num(month.get("list_usd"))
    has = bool(cost and (cost.get("daily") or eff))
    limit = _num((budget or {}).get("monthly_usd"))
    return {"state": "ready" if has else "pending", "error": cost_error,
            "month_effective_usd": eff, "month_list_usd": lst, "forecast_usd": _num(month.get("forecast_usd")),
            "last_month_usd": _num(month.get("last_month_usd")),
            "used_pct": round(lst * 100 / limit, 1) if limit and lst is not None else None,
            "daily": [d for d in (cost or {}).get("daily") or []], "by_model": (cost or {}).get("by_model") or [],
            "by_service": (cost or {}).get("by_service") or [], "budget": budget,
            "note": None if has else "집계 준비 중 — 시스템 표는 몇 시간 늦게 채워집니다. 첫 호출 뒤 하루 안에 보입니다",
            "basis": "할인 반영 금액(USD) · 예산 비율은 목록가 기준"}


async def _budget_of(x: Ctx, p: dict, a: dict) -> dict | None:
    """H 계약 함수가 있으면 그것(원본 = 계정 예산), 없으면 신청 · 승인 값(요청 상태)."""
    from backend.modules import policy as policy_mod

    fn = getattr(policy_mod, "project_budget", None)
    if fn is not None:
        try:
            return await fn(x, p)
        except Exception:  # noqa: BLE001
            log.exception("project_budget failed")
    appr = a.get("approval") or {}
    usd = _num(appr.get("budget_usd")) or _num(a.get("budget_usd"))
    if not usd:
        return None
    return {"monthly_usd": usd, "alert_pct": 80, "on_reach": appr.get("budget_action") or "alert",
            "blocks": appr.get("budget_action") == "block", "recipients": [p["owner_email"]],
            "state": "requested" if appr else "requested", "source": "desired",
            "reason": "계정 예산 적용 상태는 관리 › 비용 · 예산에서 봅니다"}


@router.get("/{key}/cost", operation_id="projects_cost")
async def cost(key: str, days: int = 30, x: Ctx = Depends(ctx)):
    p = await _project(key)
    if not (x.is_admin or _roles(x, p) & {"owners", "developers"}):
        raise forbidden("과제 오너 · 만드는 사람만 비용을 봅니다")
    async with get_state().engine.connect() as conn:
        a = await _attrs(conn, p["id"])
    data, err = None, None
    if p["status"] == "active":
        from backend.modules import ops as ops_mod

        fn = getattr(ops_mod, "dash_cost", None)
        if fn is None:
            err = "비용 집계 연결 전"
        else:
            try:
                data = await fn(x, days=days, project=key)
                data = data if isinstance(data, dict) else getattr(data, "model_dump", lambda: data)()
            except Problem as e:
                err = e.title
            except Exception as e:  # noqa: BLE001
                err = type(e).__name__
    return cost_view(data, err, await _budget_of(x, p, a)) | {"project_key": key, "days": days, "fx_krw_per_usd": await _fx()}


# ═══════════════════════════════════════════════════════════════════════════════
# 설정 — 기본 정보 (이름 · 하는 일 · 부서 · 예산 요청)
# ═══════════════════════════════════════════════════════════════════════════════
class SettingsIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    purpose: str | None = Field(default=None, min_length=1, max_length=2000)
    dept: str | None = Field(default=None, max_length=80)
    budget_usd: float | None = Field(default=None, ge=10, le=10_000_000)


@router.put("/{key}/settings", operation_id="projects_settings")
async def save_settings(key: str, body: SettingsIn, x: Ctx = Depends(ctx)):
    """부서 · 예산 바꿈은 Databricks 에 다시 적용(프로비저너 — 태그 · 계정 예산), 이름 · 하는 일은 앱 기록."""
    st = get_state()
    p = await _project(key)
    if not _can_own(x, p):
        raise forbidden("과제 오너만 바꿀 수 있습니다")
    await _not_archived(p)
    async with st.engine.begin() as conn:
        a = await _attrs(conn, p["id"])
        ch: dict[str, Any] = {}
        vals = {k: v.strip() for k, v in (("name", body.name), ("purpose", body.purpose)) if v is not None and v.strip()}
        for k, v in vals.items():
            if v != p.get(k):
                ch[k] = {"from": p.get(k), "to": v}
        if vals:
            await conn.execute(update(T_PROJECTS).where(T_PROJECTS.c.id == p["id"]).values(**vals, updated_at=repo.now()))
        if body.dept is not None and body.dept.strip() != (a.get("dept") or ""):
            ch["dept"] = {"from": a.get("dept"), "to": body.dept.strip()}
        if body.budget_usd is not None and body.budget_usd != _num(a.get("budget_usd")):
            ch["budget_usd"] = {"from": _num(a.get("budget_usd")), "to": body.budget_usd}
        if not ch:
            raise Problem(400, "NOTHING_TO_UPDATE", "바뀐 것이 없습니다")
        appr = dict(a.get("approval") or {})
        if "budget_usd" in ch and appr:
            appr["budget_usd"] = body.budget_usd
        await _put_attrs(conn, p["id"], x.email, dept=body.dept.strip() if body.dept is not None else None,
                         budget_usd=body.budget_usd, approval=appr or None)
        await audit.record(conn, actor=x.email, action="project.update", target_type="project", target_id=key,
                           project_id=p["id"], detail=ch)
    job = None
    if p["status"] == "active" and ({"dept", "budget_usd"} & set(ch)):
        from backend.modules import model as model_mod

        policy: dict[str, Any] = {}
        if "dept" in ch:
            policy["dept"] = body.dept.strip()
        if "budget_usd" in ch:
            policy["budget"] = budget_policy(body.budget_usd, p["owner_email"], action=appr.get("budget_action") or "alert")
        job = await model_mod.submit_provisioner(st, x, p, reason="settings", policy=policy,
                                                 audit_action="project.policy.apply", audit_detail=policy)
    return {"project": key, "changed": sorted(ch), "job": job}


# ═══════════════════════════════════════════════════════════════════════════════
# 보관 · 되살리기 · 삭제 · 다시 적용 (관리자) — 앱 목록 상태만, Databricks 자원은 지우지 않음
# ═══════════════════════════════════════════════════════════════════════════════
class LifeIn(BaseModel):
    why: str = Field(min_length=1, max_length=500)
    confirm: str = Field(default="", max_length=40, description="삭제는 과제 키를 그대로 적어야 함")


def life_check(action: str, life: str | None, status: str, agents_live: int, confirm: str, key: str) -> None:
    """보관 · 되살리기 · 삭제가 지금 가능한지 (순수 규칙 — 유닛 시험)."""
    if action == "archive":
        if life:
            raise Problem(409, "ALREADY_ARCHIVED", "이미 보관된 과제입니다")
        if status in ("pending_approval", "draft", "provisioning", "approved"):
            raise Problem(409, "PROJECT_NOT_READY", "승인 · 준비 중인 과제는 보관하지 않습니다 — 신청을 반려하거나 준비가 끝난 뒤 보관하세요")
    elif action == "restore":
        if life != "archived":
            raise Problem(409, "NOT_ARCHIVED", "보관된 과제만 되살립니다")
    elif action == "delete":
        if life == "deleted":
            raise Problem(409, "ALREADY_DELETED", "이미 삭제된 과제입니다")
        if confirm.strip() != key:
            raise Problem(400, "CONFIRM_REQUIRED", "삭제하려면 과제 키를 그대로 적으세요", key)
        if agents_live:
            raise Problem(409, "PROJECT_HAS_AGENTS", f"이 과제에 에이전트 {agents_live}개가 있습니다 — 먼저 보관하거나 다른 과제로 옮기세요")


def carry_request(old_req: dict | None, action: str, by: str, at: str, via: dict | None) -> dict | None:
    """보관 · 되살리기 · 삭제 뒤 남길 요청 (T190B3). 열린 요청이 있으면 관리자가 처리한 것으로 닫는다
    (요청으로 승인 = approved, 같은 일을 관리자가 직접 = approved · 다른 일 = canceled). 순수 규칙 — 유닛 시험."""
    if not old_req:
        return None
    r = dict(old_req)
    if r.get("state") == "waiting":
        if via is not None or r.get("action") == action:
            r.update(state="approved", decided_by=by, decided_at=at, comment=(via or {}).get("comment") or
                     ("" if via is not None else "관리자가 직접 처리"))
        elif action != "restore":
            r.update(state="canceled", decided_by=by, decided_at=at, comment=f"관리자가 {LIFE_VERB.get(action, action)}")
    return r


LIFE_VERB = {"archive": "보관함", "delete": "삭제함", "restore": "되살림"}


async def _life_change(key: str, x: Ctx, action: str, body: LifeIn | None, via: dict | None = None) -> dict:
    if not x.is_admin:
        raise forbidden("과제 보관 · 삭제는 플랫폼 관리자만 합니다")
    p = await _project(key)
    st = get_state()
    async with st.engine.begin() as conn:
        if not await _has_life(conn):
            raise Problem(409, "MIGRATION_PENDING", "보관 기능 준비 중입니다 — 데이터베이스 변경(projects_0003)이 아직 적용되지 않았습니다")
        a = await _attrs(conn, p["id"])
        agents = [g for g in await repo.list_agents(conn, [p["id"]]) if g["hub_status"] != "retired"]
        cur = life_of(a)
        life_check(action, cur, p["status"], len(agents), (body.confirm if body else ""), key)
        now = repo.now().isoformat()
        new = {} if action == "restore" else {"state": "archived" if action == "archive" else "deleted", "by": x.email,
                                              "at": now, "why": (body.why.strip() if body else ""), "prev": cur}
        req = carry_request((a.get("life") or {}).get("request"), action, x.email, now, via)
        if req:
            new["request"] = req
        stmt = pg_insert(T_ATTRS).values(project_id=p["id"], life=new, updated_by=x.email, updated_at=repo.now())
        await conn.execute(stmt.on_conflict_do_update(index_elements=["project_id"],
                                                      set_={"life": new, "updated_by": x.email, "updated_at": repo.now()}))
        await audit.record(conn, actor=x.email, action=f"project.{action}", target_type="project", target_id=key,
                           project_id=p["id"], detail={"why": (body.why.strip() if body else ""), "from": cur,
                                                       "agents": len(agents), "databricks_resources": "kept",
                                                       **({"request": req.get("id"), "requested_by": req.get("by")}
                                                          if via is not None and req else {}),
                                                       **self_audit((via or {}).get("self"))})
    return {"project": key, "life": new.get("state"), "kept": "Databricks 자원(그룹 · 저장 공간 · 모델 서비스 · 폴더)은 그대로 둡니다"}


@router.post("/{key}/archive", operation_id="projects_archive")
async def archive(key: str, body: LifeIn, x: Ctx = Depends(ctx)):
    """보관 = 앱 상태만 (목록 '보관됨', 바꾸기 막힘). 그룹 · 저장 공간 · 모델 서비스 · 예산은 그대로 — 지우지 않는다."""
    return await _life_change(key, x, "archive", body)


@router.post("/{key}/restore", operation_id="projects_restore")
async def restore(key: str, x: Ctx = Depends(ctx)):
    return await _life_change(key, x, "restore", None)


@router.post("/{key}/delete", operation_id="projects_delete")
async def delete_project(key: str, body: LifeIn, x: Ctx = Depends(ctx)):
    """삭제 = 앱 목록에서 뺌(감사는 남음). Databricks 자원은 지우지 않는다 — 필요하면 관리자가 Databricks 에서 직접."""
    return await _life_change(key, x, "delete", body)


@router.post("/{key}/reapply", status_code=202, operation_id="projects_reapply")
async def reapply(key: str, x: Ctx = Depends(ctx)):
    """과제 준비를 다시 적용(관리자) — 승인 값(프로필 · 가드레일 세트 · 조건) · 셸 그룹 관리자 · 빠진 자원. 멱등."""
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 다시 적용합니다")
    from backend.modules import model as model_mod
    from backend.modules import policy as policy_mod

    st = get_state()
    p = await _project(key)
    if p["status"] not in ("active", "failed"):
        raise Problem(409, "PROJECT_NOT_READY", "승인된 과제만 다시 적용합니다")
    await _not_archived(p)
    async with st.engine.connect() as conn:
        a = await _attrs(conn, p["id"])
    appr = a.get("approval") or {}
    beta = await policy_mod.beta_flags()
    gid = appr.get("guard_set") or default_gset(p["data_class"], None)
    policy: dict[str, Any] = {"guard_set": gset_payload(gid, beta, policy_mod.guard_function())}
    if a.get("dept"):
        policy["dept"] = a["dept"]
    if appr.get("profile"):
        policy["profile"] = appr["profile"]
    cv = {k: appr[k] for k in ("trial_until", "no_external") if appr.get(k)}
    if cv:
        policy["conditions"] = cv
    if _shell_sp():
        policy["shell_sp"] = _shell_sp()
    r = await model_mod.submit_provisioner(st, x, p, reason="reapply", policy=policy, audit_action="project.policy.apply",
                                           audit_detail={"reapply": True, "guard_set": gid, "profile": appr.get("profile")})
    await _merge_desired(r.get("job_run"), {k: policy[k] for k in ("profile", "guard_set", "conditions") if k in policy})
    if p["status"] == "failed":
        async with st.engine.begin() as conn:
            await repo.set_project_status(conn, p["id"], "provisioning")
    return {"project": key, **r, "guard_state": gset_state(beta)["state"]}


# ═══════════════════════════════════════════════════════════════════════════════
# 과제 종료 · 삭제 요청 (T190B3 — 리드 결정 12-16): 과제 오너 → 작업함(관리자 몫) → 관리자 처리(B2 보관 · 삭제 그대로)
# 요청은 core.project_attrs.life.request 하나(새 마이그레이션 없음), 지난 요청 · 처리는 감사에 남는다.
# ═══════════════════════════════════════════════════════════════════════════════
class LifeReqIn(BaseModel):
    action: Literal["archive", "delete"]
    why: str = Field(min_length=1, max_length=500)


def life_request_check(action: str, life: str | None, status: str, agents_live: int, open_req: dict | None) -> None:
    """요청을 낼 수 있는지 (순수 규칙 — 유닛 시험). 처리 때 B2 규칙(life_check)을 한 번 더 본다."""
    if life == "deleted":
        raise Problem(409, "ALREADY_DELETED", "이미 삭제된 과제입니다")
    if open_req and open_req.get("state") == "waiting":
        lab = LIFE_REQ_LABEL.get(open_req.get("action"), "요청")
        raise Problem(409, "LIFE_REQUEST_OPEN", f"{lab} 요청이 이미 관리자 승인을 기다립니다 — 작업함 '내 요청'에서 취소할 수 있습니다")
    if action == "archive":
        if life == "archived":
            raise Problem(409, "ALREADY_ARCHIVED", "이미 보관된 과제입니다")
        if status not in ("active", "failed"):
            raise Problem(409, "PROJECT_NOT_READY", "승인 · 준비가 끝난 과제만 종료를 요청합니다")
    elif action == "delete" and agents_live:
        raise Problem(409, "PROJECT_HAS_AGENTS", f"이 과제에 에이전트 {agents_live}개가 있습니다 — 먼저 보관하거나 다른 과제로 옮긴 뒤 삭제를 요청하세요")


async def _save_request(conn, pid, life: dict, req: dict, by: str) -> None:
    new = {**(life or {}), "request": req}
    stmt = pg_insert(T_ATTRS).values(project_id=pid, life=new, updated_by=by, updated_at=repo.now())
    await conn.execute(stmt.on_conflict_do_update(index_elements=["project_id"],
                                                  set_={"life": new, "updated_by": by, "updated_at": repo.now()}))


@router.post("/{key}/life-request", status_code=201, operation_id="projects_life_request")
async def life_request(key: str, body: LifeReqIn, x: Ctx = Depends(ctx)):
    """과제 오너가 종료(보관) · 삭제를 요청 → 관리자 작업함. 승인 전까지 과제는 지금처럼 씀."""
    p = await _project(key)
    if not _can_own(x, p):
        raise forbidden("과제 종료 · 삭제는 과제 오너가 요청합니다")
    async with get_state().engine.begin() as conn:
        if not await _has_life(conn):
            raise Problem(409, "MIGRATION_PENDING", "종료 · 삭제 요청 준비 중입니다 — 데이터베이스 변경(projects_0003)이 아직 적용되지 않았습니다")
        a = await _attrs(conn, p["id"])
        life = a.get("life") or {}
        agents = [g for g in await repo.list_agents(conn, [p["id"]]) if g["hub_status"] != "retired"]
        life_request_check(body.action, life_of(a), p["status"], len(agents), life.get("request"))
        req = {"id": uuid7().hex, "action": body.action, "state": "waiting", "by": x.email,
               "at": repo.now().isoformat(), "why": body.why.strip(), "agents": len(agents)}
        await _save_request(conn, p["id"], life, req, x.email)
        await audit.record(conn, actor=x.email, action="project.life_request", target_type="project", target_id=key,
                           project_id=p["id"], detail={"request": req["id"], "what": body.action, "why": req["why"],
                                                       "agents": len(agents)})
    return {"project": key, "request": life_request_view(req)}


@router.post("/{key}/life-request/cancel", operation_id="projects_life_request_cancel")
async def life_request_cancel(key: str, x: Ctx = Depends(ctx)):
    """요청한 사람 · 과제 오너가 승인 전에 취소."""
    p = await _project(key)
    async with get_state().engine.begin() as conn:
        if not await _has_life(conn):
            raise Problem(409, "MIGRATION_PENDING", "종료 · 삭제 요청 준비 중입니다")
        a = await _attrs(conn, p["id"])
        life = a.get("life") or {}
        r = life.get("request") or {}
        if r.get("state") != "waiting":
            raise Problem(409, "LIFE_REQUEST_NONE", "기다리는 종료 · 삭제 요청이 없습니다")
        if (r.get("by") or "").lower() != x.email.lower() and not _can_own(x, p):
            raise forbidden("요청한 사람 · 과제 오너만 취소합니다")
        r = {**r, "state": "canceled", "decided_by": x.email, "decided_at": repo.now().isoformat(), "comment": "요청 취소"}
        await _save_request(conn, p["id"], life, r, x.email)
        await audit.record(conn, actor=x.email, action="project.life_request.canceled", target_type="project",
                           target_id=key, project_id=p["id"], detail={"request": r["id"], "what": r["action"]})
    return {"project": key, "request": life_request_view(r)}


async def life_request_decide(key: str, req_id: str, action: str, comment: str | None, x: Ctx) -> dict:
    """관리자 처리: 승인 = B2 보관 · 삭제(같은 함수 · 같은 규칙 · 감사), 반려 = 과제 그대로 + 사유."""
    if not x.is_admin:
        raise forbidden("과제 종료 · 삭제는 플랫폼 관리자가 처리합니다")
    p = await _project(key)
    async with get_state().engine.connect() as conn:
        a = await _attrs(conn, p["id"])
    life = a.get("life") or {}
    r = life.get("request") or {}
    if r.get("id") != req_id or r.get("state") != "waiting":
        raise Problem(409, "LIFE_REQUEST_STALE", "이미 처리했거나 취소된 요청입니다 — 작업함을 새로 고치세요")
    own = (r.get("by") or "").lower() == x.email.lower()
    smode = self_mode(own, _test_switch(), own and not _test_switch() and await self_rule(x, LIFE_KIND))
    self_reason_check(smode, comment or "")
    if action == "approved":
        out = await _life_change(key, x, r["action"], LifeIn(why=f"{LIFE_REQ_LABEL[r['action']]} 요청 승인 — {r.get('why') or ''}"[:500],
                                                             confirm=key), via={"comment": (comment or "").strip(), "self": smode})
        return out | {"request": req_id}
    why = (comment or "").strip()
    if not why:
        raise Problem(400, "REASON_REQUIRED", "반려 사유를 적어 주세요")
    async with get_state().engine.begin() as conn:
        r2 = {**r, "state": "rejected", "decided_by": x.email, "decided_at": repo.now().isoformat(), "comment": why}
        await _save_request(conn, p["id"], life, r2, x.email)
        await audit.record(conn, actor=x.email, action="project.life_request.rejected", target_type="project",
                           target_id=key, project_id=p["id"], detail={"request": req_id, "what": r["action"], "why": why,
                                                                      "requested_by": r.get("by"),
                                                                      **self_audit(smode)})
    return {"project": key, "request": req_id, "life": life_of(a)}


async def _life_rows(where) -> list[dict]:
    """(과제, attrs) — life.request 로 거른 행. JSONB 경로 조건은 호출하는 쪽이 줌."""
    q = (select(T_PROJECTS.c.id, T_PROJECTS.c.key, T_PROJECTS.c.name, T_PROJECTS.c.owner_email, T_ATTRS.c.life)
         .join(T_ATTRS, T_ATTRS.c.project_id == T_PROJECTS.c.id).where(where))
    async with get_state().engine.connect() as conn:
        if not await _has_life(conn):
            return []
        return repo.rows((await conn.execute(q)).all())


def _life_rows_of(rs: list[dict]) -> list[dict]:
    return [r for r in rs if (r.get("life") or {}).get("request")]


async def _ibx_life_todo(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    if not x.is_admin:
        return []
    rs = await _life_rows(T_ATTRS.c.life[("request", "state")].astext == "waiting")
    out = []
    for r in _life_rows_of(rs):
        q = r["life"]["request"]
        then = ("과제가 '보관됨'으로 바뀌고 구성원 · 설정 · 한도를 바꿀 수 없습니다 — 되살릴 수 있습니다" if q["action"] == "archive"
                else "과제 목록 · 검색에서 사라지고 되살릴 수 없습니다 — 처리 기록은 감사에 남습니다")
        out.append(item("project_life", f"{r['key']}:{q['id']}", f"\"{r['name']}\" {LIFE_REQ_LABEL[q['action']]} 요청",
                        f"/admin/projects/{r['key']}", sub=f"{q.get('by')} · 과제 오너", at=q.get("at"), icon="project",
                        by=q.get("by"), project={"key": r["key"], "name": r["name"]},
                        rows=[["요청한 사람", f"{q.get('by')} — 과제 오너"], ["사유", q.get("why") or "—"],
                              ["에이전트", f"{q.get('agents') or 0}개"], ["승인하면", then],
                              ["Databricks 자원", "그룹 · 저장 공간 · 모델 서비스 · 예산 · 실험 폴더는 그대로 둡니다"]]))
    return out


async def _ibx_life_mine(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    rs = await _life_rows(func.lower(T_ATTRS.c.life[("request", "by")].astext) == x.email.lower())
    st = {"waiting": "pending", "approved": "approved", "rejected": "rejected", "canceled": "canceled"}
    out = []
    for r in _life_rows_of(rs):
        v = life_request_view(r["life"]["request"])
        sub = ("플랫폼 관리자 · 승인 대기 — 승인 전까지 지금처럼 씁니다" if v["state"] == "waiting"
               else f"사유: {v['comment']}" if v["state"] == "rejected" and v["comment"] else (v["decided_by"] or ""))
        out.append(item("project_life", f"{r['key']}:{v['id']}", f"\"{r['name']}\" {v['label']}",
                        f"/projects/{r['key']}/settings", sub=sub, at=v["decided_at"] or v["at"], icon="project", by=x.email,
                        project={"key": r["key"], "name": r["name"]}, status=st.get(v["state"], "pending"),
                        status_label=v["state_label"], rows=[["사유", v["why"] or "—"], ["처리한 사람", v["decided_by"] or "—"],
                                                             ["남긴 말", v["comment"] or "—"]],
                        cancel=f"/api/projects/{r['key']}/life-request/cancel" if v["state"] == "waiting" else None))
    return out


async def _ibx_life_done(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    if not x.is_admin:
        return []
    acts = ("project.archive", "project.delete", "project.life_request.rejected")
    q = (select(T_AUDIT, T_PROJECTS.c.name).join(T_PROJECTS, T_PROJECTS.c.id == T_AUDIT.c.project_id)
         .where(and_(T_AUDIT.c.actor == x.email, T_AUDIT.c.action.in_(acts))).order_by(desc(T_AUDIT.c.at)).limit(20))
    async with get_state().engine.connect() as conn:
        rs = repo.rows((await conn.execute(q)).all())
    out = []
    for r in rs:
        d = r.get("detail") or {}
        if r["action"] != "project.life_request.rejected" and not d.get("request"):
            continue  # 요청 없이 관리자가 직접 한 보관 · 삭제는 '처리한 것'이 아님(감사에만)
        what = d.get("what") or r["action"].split(".")[-1]
        ok = r["action"] != "project.life_request.rejected"
        out.append(item("project_life", f"{r['target_id']}:{d.get('request')}:{'a' if ok else 'r'}",
                        f"\"{r['name']}\" {LIFE_REQ_LABEL.get(what, '과제')} 요청 — {'승인' if ok else '반려'}",
                        f"/admin/projects/{r['target_id']}", at=r["at"], icon="project", by=d.get("requested_by"),
                        project={"key": r["target_id"], "name": r["name"]}, status="approved" if ok else "rejected",
                        status_label="승인" if ok else "반려", rows=[["사유", d.get("why") or "—"]]))
    return out


async def _ibx_life_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    key, _, req_id = ref.partition(":")
    return await life_request_decide(key, req_id, action, comment, x)


# ═══════════════════════════════════════════════════════════════════════════════
# 작업함 — 과제 등록 종류 (트랙 A 규약: inbox.register, 같은 (칸, 종류)는 나중 등록이 바꿈)
# ═══════════════════════════════════════════════════════════════════════════════
async def _ibx_todo(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    if not x.is_admin:
        return []
    r = await list_projects(x)
    out = []
    for i in r["items"]:
        if i["request"]["state"] != "waiting":
            continue
        rows = [["과제 오너", i["owner_email"]], ["부서", i["dept"] or "—"], ["민감도", i["sens_label"]],
                ["월 예산", f"${i['budget_usd']:,.0f}" if i["budget_usd"] else "비움 — 과제 기본값"],
                ["목적", (i["purpose"] or "—")[:200]]]
        out.append(item("project_register", i["key"], f"\"{i['name']}\" 과제 등록 신청", f"/admin/projects/{i['key']}",
                        sub=f"{i['created_by']} · {i['dept'] or '부서 없음'}", at=i["created_at"], icon="project",
                        by=i["created_by"], project={"key": i["key"], "name": i["name"]}, rows=rows))
    return out


async def _ibx_mine(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    r = await list_projects(x)
    status = {"waiting": "pending", "returned": "returned", "preparing": "approved", "done": "approved",
              "failed": "rejected", "rejected": "rejected", "canceled": "canceled"}
    out = []
    for i in r["items"]:
        if i["created_by"].lower() != x.email.lower():
            continue
        s = i["request"]["state"]
        label = {"preparing": "승인됨 · 준비 중", "done": "승인됨 · 준비 끝"}.get(s, REQ_LABEL.get(s, s))
        sub = (f"사유: {i['request']['comment']}" if s in ("returned", "rejected") and i["request"]["comment"]
               else "플랫폼 관리자 · 승인 대기 — 관리 › 과제 승인" if s == "waiting" else i["owner_email"])
        out.append(item("project_register", i["key"], f"\"{i['name']}\" 과제 등록", f"/projects/{i['key']}/overview",
                        sub=sub, at=i["request"]["decided_at"] or i["created_at"], icon="project", by=x.email,
                        project={"key": i["key"], "name": i["name"]}, status=status.get(s, "pending"), status_label=label))
    return out[:20]


async def _ibx_done(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    if not x.is_admin:
        return []
    q = (select(T_APPROVALS, T_PROJECTS.c.key, T_PROJECTS.c.name).join(T_PROJECTS, T_PROJECTS.c.id == T_APPROVALS.c.subject_id)
         .where(and_(T_APPROVALS.c.subject_type == "project", T_APPROVALS.c.decided_by == x.email))
         .order_by(desc(T_APPROVALS.c.decided_at)).limit(20))
    async with get_state().engine.connect() as conn:
        rs = repo.rows((await conn.execute(q)).all())
    lab = {"approved": "승인", "returned": "보완 요청", "rejected": "반려"}
    return [item("project_register", f"{r['key']}:{r['step']}", f"\"{r['name']}\" 과제 등록 — {lab.get(r['decision'], r['decision'])}",
                 f"/admin/projects/{r['key']}", at=r["decided_at"], icon="project", project={"key": r["key"], "name": r["name"]},
                 status=r["decision"], status_label=lab.get(r["decision"], r["decision"]), rows=[["남긴 말", r.get("comment") or "—"]])
            for r in rs if r.get("comment") != "신청자가 취소"]


async def _ibx_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    """작업함 단추: 승인 = 기본값(신청 값 · 등급 기본 · 기본 모델)으로 승인, 반려 = 보완 요청(사유 필수)."""
    if action == "approved":
        return await decide(ref, DecideIn(decision="approved", memo=comment or ""), x)
    return await decide(ref, DecideIn(decision="returned", reason=comment or ""), x)


def _register_inbox() -> None:
    try:
        from backend.modules.inbox import APPROVE, InboxKind, register
    except Exception:  # noqa: BLE001 — inbox registry not integrated yet
        return
    m = "projects"
    register(InboxKind("project_register", "과제 등록", "todo", _ibx_todo, _ibx_decide, APPROVE, "admin", "r-pjreg", 60, m))
    register(InboxKind("project_register", "과제 등록", "mine", _ibx_mine, module=m))
    register(InboxKind("project_register", "과제 등록", "done", _ibx_done, module=m))
    register(InboxKind("project_life", "과제 종료 · 삭제", "todo", _ibx_life_todo, _ibx_life_decide, APPROVE, "admin", None, 62, m))
    register(InboxKind("project_life", "과제 종료 · 삭제", "mine", _ibx_life_mine, module=m))
    register(InboxKind("project_life", "과제 종료 · 삭제", "done", _ibx_life_done, module=m))


_register_inbox()
