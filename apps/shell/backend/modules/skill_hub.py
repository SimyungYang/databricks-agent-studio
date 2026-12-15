"""/api/skills (extension) — browse hundreds of skills · bundles · clone (UI v2 스킬, ui-plan-v2 5.10 · 5.11 · 6.3).

Adds to the skills module without changing it. Routes here are mounted **before** ``skills.py`` (module order is
core first, then alphabetical: ``skill_hub`` < ``skills``), so the fixed paths ``/browse`` · ``/bundles`` win over
``/{skill_id}``.

- browse   library ⨝ standard skill metadata (``agentstudio.category`` · ``requires_tools``) ⨝ usage counts →
           tabs · filters · sort · page (``page`` · ``size`` · ``total``)
- bundles  curated sets used together (shipped defaults + Lakebase ``skills.bundles``)
- clone    a standard or project skill → fields for a new skill draft (saved by ``POST /api/skills``)

Categories are read from skill metadata, never hard-coded; project skills without a category fall back to
the project name (과제별 업무 분류).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import ARRAY, Column, DateTime, MetaData, Table, Text, desc, select, update
from sqlalchemy.dialects.postgresql import UUID

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/skills", tags=["skills"])

_md = MetaData()
T_BUNDLES = Table(
    "bundles", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("name", Text), Column("description", Text),
    Column("skill_refs", ARRAY(Text)), Column("target", Text), Column("project_id", UUID(as_uuid=True)),
    Column("status", Text), Column("created_by", Text), Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)), schema="skills")

# ── standard skill files (shipped with the app) ───────────────────────────────────
_HERE = Path(__file__).resolve()
_CANDIDATES = [_HERE.parents[2] / "skills_std", _HERE.parents[4] / "skills_std"]  # dist_app/ · repo root (dev)


def _std_dir() -> Path | None:
    return next((p for p in _CANDIDATES if p.exists()), None)


def parse_skill_md(text: str) -> tuple[dict, str]:
    """SKILL.md → (front matter, body)."""
    if not text.startswith("---"):
        return {}, text
    _, fm, body = text.split("---", 2)
    return yaml.safe_load(fm) or {}, body.lstrip("\n")


def std_meta(d: Path | None = None) -> dict[str, dict]:
    """name → {category, requires_tools, risk, version, body, description} from ``agentstudio.*`` metadata."""
    d = d or _std_dir()
    out: dict[str, dict] = {}
    for f in sorted(d.glob("*/SKILL.md")) if d else []:
        try:
            fm, body = parse_skill_md(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — a broken file must not hide the whole library
            continue
        md = fm.get("metadata") or {}
        tools = [t.strip() for t in str(md.get("agentstudio.requires_tools") or "").split(",") if t.strip()]
        files = {str(p.relative_to(f.parent)): p.read_text(encoding="utf-8")
                 for p in sorted(f.parent.rglob("*")) if p.is_file() and p.name != "SKILL.md"
                 and p.suffix in (".md", ".txt", ".json", ".yaml", ".yml", ".csv")}
        out[fm.get("name") or f.parent.name] = {
            "category": md.get("agentstudio.category") or None, "requires_tools": tools,
            "risk": md.get("agentstudio.risk") or "read", "version": md.get("agentstudio.version"),
            "description": (fm.get("description") or "").strip(), "body": body, "files": files}
    return out


# 화면 이름 (목업 이름 바꾼 표 (내부 메모)) — 이름(id)은 UC 원본 그대로, 보이는 이름만.
# 표에 없는 스킬은 SKILL.md 첫 제목(# …)에서 괄호 설명을 뺀 것.
TITLE_RENAMES = {
    "escalation-guide": "담당자 연결 안내", "code-execution": "계산은 코드로 하기", "chart-from-data": "차트 이미지 만들기",
    "document-summary": "길이 · 대상별 요약", "office-file-generation": "파일 형식 골라 내보내기",
    "document-extract": "문서 파일에서 항목 뽑기", "external-api-call": "등록된 업무 시스템 호출",
    "structured-output": "정해진 형식(JSON)으로 답하기", "confirm-before-action": "쓰기 전에 동의 받기",
    "prompt-authoring": "에이전트 지침 쓰기", "skill-authoring": "스킬 작성 · 다듬기",
    "redteam-questions": "공격 시험 질문 만들기", "agent-spec-review": "에이전트 게시 전 점검",
    "alert-explain": "이상 알림 해설 · 묶기", "analysis-check": "분석 결과 검수", "chart-design": "차트 디자인 규칙",
    "brainstorm": "아이디어 구체화", "info-extract": "글에서 정해 둔 항목 뽑기",
    "batch-extract-table": "표의 글 열에서 항목 일괄 뽑기", "photo-extract": "사진 속 글자 · 값 읽기",
    "bulk-sentiment": "리뷰 · 설문 감정 일괄 분석", "criteria-decide": "기준 충족 여부 판정",
    "policy-checklist": "과제 점검표로 항목별 확인", "job-trigger": "Lakeflow 작업 실행 · 상태 확인",
    "outbound-data-check": "사외 전송 전 점검", "runbook": "장애 대응 안내서", "pareto-analysis": "상위 집중도 보기",
    "correlation-read": "두 지표 관계 분석", "what-if-scenario": "가정별 결과 비교", "dedupe-match": "같은 고객 · 거래처 묶기",
    "join-help": "두 표 합치기 점검", "data-dictionary": "표 · 열 설명 쓰기", "doc-coauthor": "문서 함께 쓰기",
    "feedback-write": "동료 피드백 쓰기", "grammar-fix-bulk": "표의 글 열 일괄 교정", "doc-redact": "개인정보 가린 파일 사본",
    "doc-index-prep": "문서를 검색 조각으로 나누기", "secret-guard": "비밀번호 · 키 노출 막기",
    "date-aware": "날짜 · 시간 기준 밝히기", "link-safety": "의심 링크 · 첨부 점검", "screenshot-help": "화면 캡처 풀이",
    "audio-batch-transcribe": "녹음 파일 일괄 받아쓰기", "genie-space-prep": "데이터 질문 에이전트 준비",
    "knowledge-prep": "문서 검색 설계", "memory-design": "장기 기억 설계", "forecast": "지표 예측하기",
    "inquiry-send": "외부 문의 보내고 답 정리", "weekly-digest": "한 주 소식 모아 보기",
}


def title_of(name: str, body: str = "") -> str:
    if name in TITLE_RENAMES:
        return TITLE_RENAMES[name]
    for line in (body or "").splitlines():
        if line.startswith("# "):
            import re as _re

            return _re.sub(r"\s*\([^)]*\)\s*$", "", line[2:].strip()) or name
    return name


_TITLES: dict[str, str] | None = None


def std_titles() -> dict[str, str]:
    """name → 화면 이름 (표준 스킬). 앱과 함께 배포된 SKILL.md 에서 한 번 읽어 둠."""
    global _TITLES
    if _TITLES is None:
        _TITLES = {n: title_of(n, m.get("body") or "") for n, m in std_meta().items()}
    return _TITLES


# ═══════════════════════════════════════════════════════════════════════════════
# Pure helpers (unit tested)
# ═══════════════════════════════════════════════════════════════════════════════
TABS = ("all", "project", "standard", "review", "draft")
SORTS = ("standard_first", "popular", "recent", "quality", "name")


def enrich(items: list[dict], meta: dict[str, dict], used: dict[str, int], project_names: dict[str, str]) -> list[dict]:
    out = []
    for i in items:
        m = meta.get(i["name"]) if i.get("scope") == "standard" else None
        cat = (m or {}).get("category") or i.get("category") or (
            project_names.get(i.get("project_key") or "") if i.get("scope") == "project" else None)
        ts = i.get("test_summary") or {}
        out.append(i | {
            "category": cat, "kind": "standard" if i.get("scope") == "standard" else "project",
            "title": title_of(i["name"], (m or {}).get("body") or "") if i.get("scope") == "standard" else None,
            "requires_tools": i.get("requires_tools") or (m or {}).get("requires_tools") or [],
            "used_by": used.get(i["ref"], 0),
            "quality": round(ts["trigger_accuracy"] * 100) if ts.get("trigger_accuracy") is not None else None})
    return out


def filter_skills(items: list[dict], *, tab: str = "all", q: str | None = None, category: str | None = None,
                  kind: str | None = None, status: str | None = None, risk: str | None = None,
                  mine: set[str] | None = None) -> list[dict]:
    out = items
    if tab == "project":
        out = [i for i in out if i["kind"] == "project" and (mine is None or i.get("project_key") in mine)]
    elif tab == "standard":
        out = [i for i in out if i["kind"] == "standard"]
    elif tab == "review":
        out = [i for i in out if i.get("status") == "in_review" or i.get("latest_status") == "in_review"]
    elif tab == "draft":
        out = [i for i in out if i.get("status") == "draft"]
    if category:
        out = [i for i in out if i.get("category") == category]
    if kind:
        out = [i for i in out if i["kind"] == kind]
    if risk:
        out = [i for i in out if i.get("risk") == risk]
    if status == "certified":
        out = [i for i in out if i.get("certified")]
    elif status:
        out = [i for i in out if i.get("status") == status]
    if q and q.strip():
        ql = q.strip().lower()
        out = [i for i in out if ql in " ".join(str(i.get(k) or "") for k in (
            "name", "title", "description", "ref", "category", "owner_group", "project_key")).lower()
            or any(ql in t.lower() for t in i.get("requires_tools") or [])]
    return out


def sort_skills(items: list[dict], sort: str = "standard_first", mine_first: set[str] | None = None) -> list[dict]:
    def key(i: dict) -> tuple:
        mf = 0 if (mine_first and i.get("project_key") in mine_first) else 1
        if sort == "popular":
            return (mf, -i.get("used_by", 0), i["name"])
        if sort == "recent":
            return (mf, -(_ts(i.get("updated_at"))), i["name"])
        if sort == "quality":
            return (mf, -(i.get("quality") if i.get("quality") is not None else -1), i["name"])
        if sort == "name":
            return (mf, i["name"])
        return (0 if i["kind"] == "standard" else 1, mf, -i.get("used_by", 0), i["name"])  # standard_first
    return sorted(items, key=key)


def _ts(v: Any) -> float:
    try:
        return v.timestamp() if hasattr(v, "timestamp") else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def tab_counts(items: list[dict], mine: set[str]) -> dict[str, int]:
    return {t: len(filter_skills(items, tab=t, mine=mine)) for t in TABS}


def page_of(items: list, page: int, size: int) -> dict:
    size = max(1, min(size, 200))
    total = len(items)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    return {"items": items[(page - 1) * size: page * size], "total": total, "page": page, "size": size}


# Shipped bundles (standard skills only; refs are skill names in skills_std, resolved at read time)
DEFAULT_BUNDLES = [
    {"id": "std-doc-qa", "name": "문서 Q&A 기본 묶음", "target": "문서 · 규정 질의응답",
     "description": "문서 근거로 답하는 에이전트에 기본으로 — 사내 검색 · 근거 인용 · 표로 정리",
     "skills": ["internal-search", "cite-and-clarify", "table-summary"]},
    {"id": "std-data", "name": "데이터 분석 묶음", "target": "표 · 지표 질문",
     "description": "표를 묻고 해설 · 그래프로 받는 에이전트", "skills": ["data-answer-explain", "chart-from-data",
                                                               "table-summary"]},
    {"id": "std-research", "name": "조사 · 보고 묶음", "target": "조사 · 보고서",
     "description": "웹 · 사내 자료를 모아 근거와 함께 정리", "skills": ["web-search", "internal-search", "deep-research",
                                                          "document-summary"]},
    {"id": "std-action", "name": "업무 처리 묶음", "target": "조회 → 초안 → 실행",
     "description": "변경 · 전송 전에 확인을 받고 실행", "skills": ["confirm-before-action", "external-api-call",
                                                       "email-draft"]},
    {"id": "std-safe", "name": "사내 안전 기본 묶음", "target": "모든 사내 에이전트",
     "description": "개인정보 가리기 · 사내 문체 · 담당자 안내", "skills": ["pii-masking-guide", "korean-business-tone",
                                                            "escalation-guide"]},
]


def resolve_bundle(b: dict, by_name: dict[str, dict], by_ref: dict[str, dict]) -> dict:
    refs = b.get("skill_refs") or []
    skills = [by_ref.get(r) or by_name.get(r) for r in (refs or b.get("skills") or [])]
    return {k: b.get(k) for k in ("id", "name", "description", "target", "project_key", "created_by")} | {
        "shipped": not refs and bool(b.get("skills")),
        "skills": [{k: s.get(k) for k in ("id", "name", "ref", "description", "category", "risk", "status",
                                          "certified", "used_by", "kind")} for s in skills if s],
        "missing": len([s for s in skills if not s]),
        "used_by": sum((s or {}).get("used_by", 0) for s in skills) // max(1, len(skills))}


# ═══════════════════════════════════════════════════════════════════════════════
# Library assembly
# ═══════════════════════════════════════════════════════════════════════════════
async def _usage_and_projects(x: Ctx) -> tuple[dict[str, int], dict[str, str], set[str]]:
    st = get_state()
    async with st.engine.connect() as conn:
        projects = await repo.list_projects(conn)
        agents = await repo.list_agents(conn)
    used: dict[str, int] = {}
    for a in agents:
        for s in ((a.get("draft_spec") or {}).get("spec") or {}).get("skills") or []:
            if s.get("ref"):
                used[s["ref"]] = used.get(s["ref"], 0) + 1
    mine = {p["key"] for p in projects if project_roles(x, p) & {"owners", "developers", "users"}}
    return used, {p["key"]: p["name"] for p in projects}, mine


STANDARD_ONLY = "__standard_only__"  # build_library(project=<no such key>) → platform schema only


async def library(x: Ctx, project: str | None = None) -> tuple[list[dict], set[str]]:
    from backend.modules import skills

    items = await skills.build_library(x, project)
    used, names, mine = await _usage_and_projects(x)
    return enrich(items, std_meta(), used, names), mine


@router.get("/browse", operation_id="skills_browse")
async def browse(tab: str = "all", q: str | None = None, category: str | None = None, kind: str | None = None,
                 status: str | None = None, risk: str | None = None, sort: str = "standard_first",
                 mine_first: bool = True, project: str | None = None, page: int = 1, size: int = 20,
                 x: Ctx = Depends(ctx)):
    if tab not in TABS:
        raise Problem(400, "INVALID_TAB", "tab 은 " + " · ".join(TABS))
    if sort not in SORTS:
        raise Problem(400, "INVALID_SORT", "sort 는 " + " · ".join(SORTS))
    items, mine = await library(x, project)
    counts = tab_counts(items, mine)
    scoped = filter_skills(items, tab=tab, mine=mine)
    categories: dict[str, int] = {}
    for i in scoped:
        if i.get("category"):
            categories[i["category"]] = categories.get(i["category"], 0) + 1
    rows = sort_skills(filter_skills(scoped, q=q, category=category, kind=kind, status=status, risk=risk),
                       sort, mine if mine_first else None)
    # 많이 쓰는 스킬: within the current tab, general-purpose (standard) first
    popular = sorted([i for i in scoped if i.get("used_by")], key=lambda i: (i["kind"] != "standard", -i["used_by"]))[:4]
    tools = sorted({t for i in items for t in i.get("requires_tools") or []})
    return page_of(rows, page, size) | {
        "counts": counts | {"bundles": await _bundle_count(x)},
        "categories": [{"id": k, "count": v} for k, v in sorted(categories.items())],
        "popular": popular, "tools": tools, "my_projects": sorted(mine)}


async def _bundle_rows(x: Ctx) -> list[dict]:
    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["id"]: p for p in await repo.list_projects(conn)}
        try:
            rows = repo.rows((await conn.execute(select(T_BUNDLES).where(T_BUNDLES.c.status == "active")
                                                 .order_by(desc(T_BUNDLES.c.updated_at)))).all())
        except Exception as e:  # noqa: BLE001 — migration not applied yet → shipped bundles only
            log.info("skills.bundles unavailable: %s", type(e).__name__)
            rows = []
    out = []
    for r in rows:
        p = projects.get(r["project_id"]) if r.get("project_id") else None
        if p is not None and not project_roles(x, p):
            continue
        out.append(r | {"project_key": p["key"] if p else None})
    return out


async def _bundle_count(x: Ctx) -> int:
    return len(DEFAULT_BUNDLES) + len(await _bundle_rows(x))


@router.get("/bundles", operation_id="skills_bundles")
async def bundles(q: str | None = None, page: int = 1, size: int = 20, x: Ctx = Depends(ctx)):
    items, _ = await library(x)
    by_name = {i["name"]: i for i in items if i["kind"] == "standard"}
    by_ref = {i["ref"]: i for i in items}
    out = [resolve_bundle(b, by_name, by_ref) for b in DEFAULT_BUNDLES]
    out += [resolve_bundle(b, by_name, by_ref) for b in await _bundle_rows(x)]
    if q and q.strip():
        ql = q.strip().lower()
        out = [b for b in out if ql in (b["name"] + " " + (b["description"] or "") + " " + (b["target"] or "")).lower()
               or any(ql in s["name"].lower() for s in b["skills"])]
    return page_of(out, page, size)


class BundleIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=500)
    target: str = Field(default="", max_length=120)
    skill_refs: list[str] = Field(min_length=2, max_length=12)
    project_key: str | None = None  # None → standard bundle (platform admins)


@router.post("/bundles", status_code=201, operation_id="skills_bundle_create")
async def create_bundle(body: BundleIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        pid = None
        if body.project_key:
            p = await repo.get_project(conn, body.project_key)
            if p is None:
                raise not_found("과제")
            if not (project_roles(x, p) & {"owners", "admin"}):
                raise forbidden("과제 묶음은 과제 오너가 만듭니다")
            pid = p["id"]
        elif not x.is_admin:
            raise forbidden("표준 묶음은 플랫폼 관리자가 만듭니다")
        bid = uuid7()
        await conn.execute(T_BUNDLES.insert().values(
            id=bid, name=body.name, description=body.description, target=body.target,
            skill_refs=list(dict.fromkeys(body.skill_refs)), project_id=pid, status="active", created_by=x.email,
            created_at=repo.now(), updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="skill.bundle.create", target_type="skill_bundle",
                           target_id=str(bid), project_id=pid, detail={"skills": body.skill_refs})
    return {"id": bid}


@router.delete("/bundles/{bid}", operation_id="skills_bundle_archive")
async def archive_bundle(bid: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        try:
            r = repo.row((await conn.execute(select(T_BUNDLES).where(T_BUNDLES.c.id == bid))).first())
        except Exception as e:  # noqa: BLE001
            raise not_found("묶음") from e
        if r is None:
            raise not_found("묶음")
        p = await repo.get_project_by_id(conn, r["project_id"]) if r.get("project_id") else None
        if not (x.is_admin or (p and project_roles(x, p) & {"owners"}) or r["created_by"] == x.email):
            raise forbidden("만든 사람 · 과제 오너 · 관리자만 보관할 수 있습니다")
        await conn.execute(update(T_BUNDLES).where(T_BUNDLES.c.id == bid).values(status="archived",
                                                                                updated_at=repo.now()))
    return {"ok": True}


class CloneIn(BaseModel):
    ref: str = Field(description="스킬 id(uuid) 또는 UC 전체 이름 · 표준 스킬 이름")


@router.post("/clone", operation_id="skills_clone")
async def clone(body: CloneIn, x: Ctx = Depends(ctx)):
    """Fields for a new skill copied from a standard or visible project skill (not saved — the new-skill screen
    shows them in the editor and saves with ``POST /api/skills`` · ``origin.kind = clone``)."""
    from backend.modules import skills

    items, _ = await library(x)
    src = next((i for i in items if body.ref in (str(i.get("id") or ""), i["ref"], i["name"])), None)
    if src is None:
        raise not_found("스킬")
    fields: dict[str, Any]
    if src.get("id"):
        st = get_state()
        async with st.engine.connect() as conn:
            s = await skills._get_skill(conn, str(src["id"]))
        d = s.get("draft") or {}
        fields = {"description": d.get("description") or s.get("description") or "", "body": d.get("body") or "",
                  "risk": d.get("risk") or s.get("risk") or "read", "requires_tools": d.get("requires_tools") or [],
                  "files": d.get("files") or {}, "test_cases": d.get("test_cases") or []}
    else:
        m = std_meta().get(src["name"])
        if not m:
            raise Problem(404, "SOURCE_UNREADABLE", "이 스킬의 원본 파일을 읽을 수 없습니다", src["ref"])
        fields = {"description": m["description"], "body": m["body"], "risk": m["risk"],
                  "requires_tools": m["requires_tools"], "files": m["files"], "test_cases": []}
    return {"fields": fields | {"name": f"{src['name']}-copy"[:64]},
            "origin": {"kind": "clone", "source_ref": src["ref"], "source_name": src["name"],
                       "source_version": src.get("version")},
            "source": {k: src.get(k) for k in ("name", "ref", "kind", "category", "version")}}


@router.get("/standard/{name}", operation_id="skills_standard_detail")
async def standard_detail(name: str, x: Ctx = Depends(ctx)):
    """Shipped standard skill (no studio row): read-only detail in the same shape as ``GET /api/skills/{id}``."""
    from backend.modules import skills

    items, _ = await library(x, STANDARD_ONLY)  # platform schema only — admins see ~170 project schemas
    row = next((i for i in items if i["kind"] == "standard" and i["name"] == name and not i.get("id")), None)
    m = std_meta().get(name)
    if row is None or m is None:
        raise not_found("표준 스킬")
    async with get_state().engine.connect() as conn:
        usage = await skills.skill_usage(conn, row["ref"])
    draft = {"name": name, "description": m["description"], "body": m["body"], "risk": m["risk"],
             "requires_tools": m["requires_tools"], "files": m["files"], "test_cases": []}
    return {"skill": {"id": None, "name": name, "title": title_of(name, m["body"]), "uc_name": row["ref"], "ref": row["ref"], "scope": "standard",
                      "project_key": None, "risk": m["risk"], "status": "certified", "description": m["description"],
                      "category": m["category"], "version": m["version"], "owner_group": row.get("owner_group")},
            "draft": draft, "validation": None, "versions": [], "tests": [], "reviews": [], "usage": usage,
            "can_edit": False, "can_approve": False, "standard": True, "audit": await skill_audit([row["ref"]])}


async def skill_audit(targets: list[str], limit: int = 50) -> list[dict]:
    """감사 탭 — 앱 이벤트(core.audit_events)에서 그 스킬 · 버전 대상 행. 원본 감사(system.access.audit)는 관리 › 감사."""
    from platform_core.schema import audit_events as ae

    t = [str(x) for x in targets if x]
    if not t:
        return []
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(ae).where(ae.c.target_id.in_(t)).order_by(desc(ae.c.at)).limit(limit))).all())
    return [{"at": r["at"], "actor": r["actor"], "action": r["action"], "label": AUDIT_LABEL.get(r["action"], r["action"]),
             "detail": r["detail"]} for r in rows_]


AUDIT_LABEL = {
    "skill.create": "만들기", "skill.draft.save": "초안 저장", "skill.version.create": "버전 확정",
    "skill.test.request": "호출 시험", "skill.certify.request": "인증 요청", "skill.certify.self": "인증 (조회 스킬 — 본인)",
    "skill.certify.approve": "인증", "skill.certify.reject": "반려", "skill.publish.request": "게시 요청",
    "skill.publish.ok": "게시 완료 (UC Skills)", "skill.publish.failed": "게시 실패", "skill.archive": "보관",
    "skill.restore": "되살리기",
}
