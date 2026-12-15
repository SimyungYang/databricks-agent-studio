"""/api/admin/templates · /api/admin/harness-profiles — 템플릿 · 하네스 프로필 쓰기 (R35, ui-plan-v2 5.14 · 6.3).

원본 = UC 볼륨의 YAML 버전 파일, 앱 표(``builder.std_templates`` · ``builder.std_profiles``)에는 목록 메타만.

| 무엇 | 볼륨 경로 | 누가 쓰나 |
|---|---|---|
| 전사 템플릿 | ``/Volumes/<c>/agent_platform/artifacts/standards/templates/<id>/v0001.yaml`` | 플랫폼 관리자 |
| 과제 전용 템플릿 | ``/Volumes/<c>/agt_<key>/artifacts/standards/templates/<id>/v0001.yaml`` | 그 과제 오너 |
| 하네스 프로필 | ``/Volumes/<c>/agent_platform/artifacts/standards/harness-profiles/<id>/v0001.yaml`` | 플랫폼 관리자 |

- 쓰기는 **요청 사용자 토큰(OBO)** 으로 → UC 가 볼륨 쓰기 권한을 직접 검사 (앱은 역할을 한 번 더 확인)
- 읽기는 셸 SP 먼저, 안 되면 요청 사용자 토큰. 버전 파일은 바뀌지 않으므로 경로 단위로 캐시
- 편집 = 새 버전 파일. 게시 버전(``published_version``)만 빌더에게 보이고, 프로필은 Spec 이 버전을 고정(``<id>@<n>``)
- 저장소 시드(``templates/*.yaml`` · 기본 프로필 3종)는 ``POST /api/admin/standards/seed`` 로 볼륨에 v1 로 올림.
  시드 전 · 볼륨을 못 읽을 때는 앱에 실린 시드로 동작(빌더가 멈추지 않게)
"""

from __future__ import annotations

import asyncio
import copy
import io
import json
import logging
import re
import time
from typing import Any

import yaml
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import ARRAY, Boolean, Column, DateTime, Integer, MetaData, Table, Text, select, update
from sqlalchemy.dialects.postgresql import UUID, insert as pg_insert

from agent_spec import ProjectContext, build_spec, validate_spec
from agent_spec import profile_store as PS
from agent_spec import profiles as P
from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit

log = logging.getLogger(__name__)
router = APIRouter(tags=["standards"])

_md = MetaData()
T_TPL = Table(
    "std_templates", _md,
    Column("id", Text, primary_key=True), Column("scope", Text), Column("project_id", UUID(as_uuid=True)),
    Column("kind", Text), Column("name", Text), Column("category", Text), Column("description", Text),
    Column("visibility", Text), Column("groups", ARRAY(Text)), Column("status", Text), Column("certified", Boolean),
    Column("certified_by", Text), Column("certified_at", DateTime(timezone=True)), Column("latest_version", Integer),
    Column("published_version", Integer), Column("volume_dir", Text), Column("source", Text),
    Column("created_by", Text), Column("updated_by", Text), Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)), schema="builder")
T_PROF = Table(
    "std_profiles", _md,
    Column("id", Text, primary_key=True), Column("label", Text), Column("description", Text), Column("status", Text),
    Column("latest_version", Integer), Column("published_version", Integer), Column("projects", ARRAY(Text)),
    Column("volume_dir", Text), Column("source", Text), Column("created_by", Text), Column("updated_by", Text),
    Column("created_at", DateTime(timezone=True)), Column("updated_at", DateTime(timezone=True)), schema="builder")

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$")
TEMPLATE_KEYS = ("id", "name", "category", "icon", "status_badge", "language", "authoring_mode", "description", "parts",
                 "default_prompt", "default_skills", "data_slots", "optional_tools", "harness_profile",
                 "example_questions", "test_questions", "spec", "kind", "code")
CODE_TOOL_KINDS = {"sandbox", "mcp", "uc-function", "genie-agent", "genie-one"}


# ── volume IO (identity: SP first for reads, the caller's token for writes) ─────────────────────────────
class Volume:
    """UC volume files via the Files API. Tests replace ``VOL`` with an in-memory fake."""

    def _client(self, token: str | None):
        from databricks.sdk import WorkspaceClient

        from backend.modules.authoring import _host

        return WorkspaceClient(host=_host(), token=token, auth_type="pat") if token else WorkspaceClient()

    def write(self, token: str | None, path: str, text: str) -> None:
        if not token:
            raise PermissionError("no user token")
        self._client(token).files.upload(path, io.BytesIO(text.encode("utf-8")), overwrite=False)

    def read(self, token: str | None, path: str) -> str:
        last: Exception | None = None
        for tok in (None, token) if token else (None,):
            try:
                return self._client(tok).files.download(path).contents.read().decode("utf-8")
            except Exception as e:  # noqa: BLE001 — SP without READ VOLUME → try the caller
                last = e
        raise PermissionError(f"volume read failed: {type(last).__name__}: {str(last)[:200]}")

    def list(self, token: str | None, directory: str) -> list[str]:
        for tok in (None, token) if token else (None,):
            try:
                return sorted(e.path for e in self._client(tok).files.list_directory_contents(directory))
            except Exception:  # noqa: BLE001
                continue
        return []


VOL = Volume()
_TEXT: dict[str, str] = {}  # version files never change → cache by path


async def _read(path: str, token: str | None) -> str:
    if path not in _TEXT:
        _TEXT[path] = await asyncio.to_thread(VOL.read, token, path)
    return _TEXT[path]


async def _write(path: str, text: str, token: str | None) -> None:
    try:
        await asyncio.to_thread(VOL.write, token, path, text)
    except PermissionError as e:
        raise Problem(403, "VOLUME_WRITE_DENIED", "원본 볼륨에 쓸 권한이 없습니다", str(e)[:200]) from e
    except Exception as e:  # noqa: BLE001
        s = str(e).lower()
        if "already exists" in s or "409" in s:
            raise Problem(409, "VERSION_EXISTS", "같은 버전 파일이 이미 있습니다 — 새로 고친 뒤 다시 저장하세요") from e
        if any(k in s for k in ("permission", "forbidden", "403", "401", "scope")):
            raise Problem(403, "VOLUME_WRITE_DENIED", "원본 볼륨에 쓸 권한이 없습니다", str(e)[:200]) from e
        raise
    _TEXT[path] = text


def platform_base() -> str:
    s = get_state().settings
    return f"/Volumes/{s.catalog}/{s.platform_schema}/artifacts/standards"


def project_base(key: str) -> str:
    s = get_state().settings
    return f"/Volumes/{s.catalog}/{s.project_schema(key)}/artifacts/standards"


def version_file(directory: str, n: int) -> str:
    return f"{directory.rstrip('/')}/v{int(n):04d}.yaml"


def _row(r) -> dict | None:
    return repo.row(r)  # uuid → str · datetime → ISO, same as every other repo read


async def _tables_ready(conn) -> bool:
    from sqlalchemy import text

    r = await conn.execute(text("SELECT to_regclass('builder.std_templates') IS NOT NULL"))
    return bool(r.scalar())


# ── templates: documents ────────────────────────────────────────────────────────────────────────────
def check_template_doc(doc: dict) -> list[str]:
    out = []
    if not isinstance(doc, dict):
        return ["템플릿 본문은 객체(YAML 매핑)여야 합니다"]
    if not ID_RE.match(str(doc.get("id", ""))):
        out.append("id 는 영문 소문자 · 숫자 · 하이픈 3~48자입니다")
    if not str(doc.get("name") or "").strip():
        out.append("name(이름)이 필요합니다")
    unknown = sorted(set(doc) - set(TEMPLATE_KEYS) - {"version_meta"})
    if unknown:
        out.append("알 수 없는 항목: " + ", ".join(unknown))
    if doc.get("kind", "spec") == "code":
        c = doc.get("code") or {}
        if c.get("framework") not in ("langgraph", "openai"):
            out.append("code.framework 는 langgraph · openai 중 하나입니다")
        if c.get("server", "agentbricks") not in ("agentbricks", "custom"):
            out.append("code.server 는 agentbricks · custom 중 하나입니다")
        bad = [t.get("kind") for t in c.get("tools") or [] if t.get("kind") not in CODE_TOOL_KINDS]
        if bad:
            out.append("code.tools 종류가 올바르지 않습니다: " + ", ".join(map(str, bad)))
    elif not isinstance(doc.get("spec"), dict):
        out.append("spec(Agent Spec 조각)이 필요합니다")
    return out


def dump_template(doc: dict) -> str:
    head = f"# 템플릿 {doc['id']} v{(doc.get('version_meta') or {}).get('version', '?')} — Agent Studio 원본 버전 파일\n"
    return head + yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)


def blank_template(tid: str, name: str, kind: str, description: str = "", category: str = "") -> dict:
    base = {"id": tid, "name": name, "category": category or "general", "description": description, "kind": kind,
            "language": "ko", "default_prompt": "", "default_skills": [], "data_slots": [], "example_questions": [],
            "test_questions": []}
    if kind == "code":
        return base | {"authoring_mode": "code",
                       "code": {"framework": "langgraph", "server": "agentbricks", "chat_app": True, "tools": [],
                                "git": {"url": "", "provider": "gitHub", "branch": "main"}}}
    return base | {"authoring_mode": "nocode", "harness_profile": "readonly@1",
                   "spec": {"runtime": {"kind": "shared-harness", "framework": "langgraph", "shared_pool": "std"},
                            "model": {"service": "{model_service}", "max_tokens": 2048}, "tools": [],
                            "harness": {"profile": "readonly@1"}, "policy": {"tier": "std"}, "channels": ["hub-chat"]}}


def _sample_ctx() -> ProjectContext:
    s = get_state().settings
    return ProjectContext(key="sample", catalog=s.catalog, platform_schema=s.platform_schema,
                          schema_prefix=s.project_schema_prefix)


def _ctx_for(p: dict) -> ProjectContext:
    s = get_state().settings
    return ProjectContext(key=p["key"], catalog=s.catalog, platform_schema=s.platform_schema,
                          schema_prefix=s.project_schema_prefix, data_class=p["data_class"])


def preview_doc(doc: dict, pctx: ProjectContext, name: str = "preview-agent") -> dict:
    """생성될 Spec (spec 템플릿) 또는 코드 프로젝트 옵션 (code 템플릿) + 검증."""
    problems = check_template_doc(doc)
    if problems:
        return {"kind": doc.get("kind", "spec"), "valid": False, "problems": problems}
    if doc.get("kind") == "code":
        return {"kind": "code", "valid": True, "problems": [], "code": doc["code"],
                "scaffold": {"framework": doc["code"]["framework"], "server": doc["code"].get("server", "agentbricks"),
                             "chat_app": doc["code"].get("chat_app", True), "tools": doc["code"].get("tools") or [],
                             "instructions": doc.get("default_prompt") or ""}}
    raw = build_spec(doc, pctx, name=name, display_name=doc.get("name", name),
                     prompt_text=doc.get("default_prompt") or "(기본 지침)", skills=doc.get("default_skills") or [])
    r = validate_spec(raw)
    return {"kind": "spec", "valid": r.ok, "problems": [e.message for e in r.errors],
            "warnings": [w.message for w in r.warnings], "spec": r.spec if r.ok else raw}


def generalize_agent(spec: dict, p: dict, tid: str, name: str, description: str, category: str) -> dict:
    """기존 에이전트 → 템플릿: 과제 고유 값(모델 서비스 · 과제 스키마 · 그룹)을 자리표시로 바꾸고, 데이터 연결은 빈칸 안내로."""
    pctx = _ctx_for(p)
    v = pctx.values()
    swaps = [(v["model_service"], "{model_service}"),
             (f"{v['catalog']}.{v['project_schema']}", "{catalog}.{project_schema}"),
             (f"{v['catalog']}.{v['platform_schema']}", "{catalog}.{platform_schema}"),
             *[(v[g], "{" + g + "}") for g in ("owners_group", "developers_group", "users_group")]]
    text = json.dumps(spec.get("spec") or {}, ensure_ascii=False)
    for old, new in swaps:  # most specific first (model service before its schema)
        text = text.replace(old, new)
    body = json.loads(text)
    skills = [k["ref"] for k in body.pop("skills", []) or []]
    knowledge = body.pop("knowledge", []) or []
    body.pop("instructions", None)
    tools = body.get("tools") or []
    slots = [{"kind": "search", "label": f"문서 블록 ({k.get('block', '').split('.')[-1]})", "required": True,
              "hint": "만들 때 과제의 문서 블록을 고릅니다"} for k in knowledge]
    slots += [{"kind": "genie", "label": f"데이터 질문 에이전트 ({t['id']})", "required": False,
               "hint": "만들 때 과제의 데이터 질문 에이전트를 고릅니다"} for t in tools if t.get("kind") == "genie_agent"]
    body["tools"] = [t for t in tools if t.get("kind") != "genie_agent"]
    md = spec.get("metadata") or {}
    return {"id": tid, "name": name, "category": category or "general",
            "description": description or md.get("description") or "", "kind": "spec", "language": md.get("language", "ko"),
            "authoring_mode": md.get("authoring_mode", "nocode"),
            "default_prompt": ((spec.get("spec") or {}).get("instructions") or {}).get("text") or "",
            "default_skills": skills, "data_slots": slots,
            "harness_profile": (body.get("harness") or {}).get("profile", "readonly@1"),
            "example_questions": [], "test_questions": [], "spec": body}


# ── templates: visibility · resolution (used by builder.py) ────────────────────────────────────────────
def _can_see(x: Ctx, row: dict, project_ids: set) -> bool:
    if x.is_admin:
        return True
    if row["scope"] == "project":
        return row["project_id"] in project_ids
    if row["visibility"] == "groups":
        return bool(set(row["groups"] or []) & set(x.groups))
    return True


async def _member_project_ids(conn, x: Ctx) -> set:
    return {p["id"] for p in await repo.list_projects(conn) if project_roles(x, p) & {"owners", "developers", "users", "admin"}}


async def template_rows(conn) -> list[dict]:
    if not await _tables_ready(conn):
        return []
    return [_row(r) for r in (await conn.execute(select(T_TPL).order_by(T_TPL.c.scope, T_TPL.c.id))).all()]


async def load_version(row: dict, version: int, token: str | None) -> dict:
    text = await _read(version_file(row["volume_dir"], version), token)
    return yaml.safe_load(text) or {}


def _seed(tid: str) -> dict | None:
    t = get_state().templates.get(tid)
    return copy.deepcopy(t) if t else None


def _listing(doc: dict, row: dict | None) -> dict:
    out = {k: doc.get(k) for k in ("id", "name", "category", "status_badge", "description", "default_prompt",
                                   "default_skills", "example_questions", "icon", "authoring_mode", "parts",
                                   "data_slots", "optional_tools", "harness_profile", "test_questions")}
    out["tools"] = [t.get("id") for t in (doc.get("spec") or {}).get("tools", [])]
    out["kind"] = doc.get("kind", "spec")
    if out["kind"] == "code":
        out["code"] = doc.get("code")
    out |= ({"scope": row["scope"], "visibility": row["visibility"], "certified": row["certified"],
             "version": row["published_version"], "source": "volume"} if row else
            {"scope": "platform", "visibility": "all", "certified": True, "version": 1, "source": "app-seed"})
    return out


async def visible_templates(conn, x: Ctx) -> list[dict]:
    """빌더 목록: 게시된 버전 중 볼 수 있는 것 + 아직 볼륨에 올리지 않은 앱 시드(같은 ID 의 메타가 없을 때만)."""
    rows = await template_rows(conn)
    pids = await _member_project_ids(conn, x) if rows else set()
    out = []
    for r in rows:
        if r["status"] != "published" or not r["published_version"] or not _can_see(x, r, pids):
            continue
        try:
            doc = await load_version(r, r["published_version"], x.caller.user_token)
        except PermissionError:
            doc = _seed(r["id"]) if r["source"] == "seed" and r["published_version"] == 1 else None
            if doc is None:
                log.warning("template %s v%s unreadable", r["id"], r["published_version"])
                continue
        out.append(_listing(doc, r))
    have = {r["id"] for r in rows}
    return out + [_listing(t, None) for tid, t in get_state().templates.items() if tid not in have]


async def resolve_template(conn, tid: str, x: Ctx, project: dict | None = None) -> dict:
    """템플릿 본문(게시 버전). 과제 전용 템플릿은 그 과제에서만. 메타가 없으면 앱 시드, 둘 다 없으면 404."""
    r = _row((await conn.execute(select(T_TPL).where(T_TPL.c.id == tid))).first()) if await _tables_ready(conn) else None
    if r is None:
        t = _seed(tid)
        if t is None:
            raise not_found("템플릿")
        return t
    if r["status"] != "published" or not r["published_version"]:
        raise Problem(409, "TEMPLATE_NOT_PUBLISHED", "게시되지 않았거나 보관된 템플릿입니다")
    if r["scope"] == "project" and (project is None or r["project_id"] != project["id"]):
        raise not_found("템플릿")
    if not _can_see(x, r, await _member_project_ids(conn, x)):
        raise forbidden("이 템플릿의 공개 범위 밖입니다")
    try:
        return await load_version(r, r["published_version"], x.caller.user_token)
    except PermissionError as e:
        t = _seed(tid) if r["source"] == "seed" and r["published_version"] == 1 else None
        if t is None:
            raise Problem(503, "TEMPLATE_UNREADABLE", "템플릿 원본을 읽지 못했습니다", str(e)[:200]) from e
        return t


# ── templates: management API ───────────────────────────────────────────────────────────────────────
async def _project(conn, key: str) -> dict:
    p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    return p


async def _manageable(conn, x: Ctx, tid: str) -> tuple[dict, dict | None]:
    r = _row((await conn.execute(select(T_TPL).where(T_TPL.c.id == tid))).first()) if await _tables_ready(conn) else None
    if r is None:
        raise not_found("템플릿")
    p = await repo.get_project_by_id(conn, r["project_id"]) if r["project_id"] else None
    _require_manage(x, r["scope"], p)
    return r, p


def _require_manage(x: Ctx, scope: str, p: dict | None) -> None:
    if scope == "platform" and not x.is_admin:
        raise forbidden("전사 템플릿은 플랫폼 관리자만 관리합니다")
    if scope == "project" and not (p and project_roles(x, p) & {"owners", "admin"}):
        raise forbidden("과제 전용 템플릿은 그 과제 오너만 관리합니다")


def _view(r: dict, p: dict | None = None) -> dict:
    out = {k: r[k] for k in ("id", "scope", "kind", "name", "category", "description", "visibility", "groups", "status",
                             "certified", "certified_by", "latest_version", "published_version", "source",
                             "created_by", "updated_by")}
    out["project_key"] = p["key"] if p else None
    out["updated_at"] = r.get("updated_at")
    out["volume_dir"] = r["volume_dir"]
    return out


@router.get("/api/admin/templates", operation_id="admin_templates")
async def admin_templates(scope: str | None = None, project: str | None = None, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        rows = await template_rows(conn)
        projects = {p["id"]: p for p in await repo.list_projects(conn)}
    items = []
    for r in rows:
        p = projects.get(r["project_id"])
        if scope and r["scope"] != scope or project and (not p or p["key"] != project):
            continue
        if x.is_admin or (p and project_roles(x, p) & {"owners"}):
            items.append(_view(r, p))
    if not x.is_admin and not any(project_roles(x, p) & {"owners"} for p in projects.values()):
        raise forbidden("템플릿 관리는 플랫폼 관리자 · 과제 오너만 할 수 있습니다")
    have = {r["id"] for r in rows}
    return {"items": items, "unseeded": sorted(t for t in st.templates if t not in have) if x.is_admin else []}


class TemplateIn(BaseModel):
    id: str = Field(pattern=ID_RE.pattern)
    name: str = Field(min_length=1, max_length=80)
    scope: str = Field(default="platform", pattern=r"^(platform|project)$")
    project_key: str | None = None
    kind: str = Field(default="spec", pattern=r"^(spec|code)$")
    category: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=1024)
    visibility: str = Field(default="all", pattern=r"^(all|project|groups)$")
    groups: list[str] = Field(default_factory=list, max_length=20)
    source: str = Field(default="blank", pattern=r"^(blank|template:[a-z0-9-]{2,48})$")
    content: dict | None = None  # full document (overrides the blank / cloned start)
    note: str = Field(default="", max_length=300)


async def _create_template(conn, x: Ctx, *, tid: str, scope: str, p: dict | None, doc: dict, visibility: str,
                           groups: list[str], source: str, note: str, status: str = "draft",
                           certified: bool = False) -> dict:
    _require_manage(x, scope, p)
    if not await _tables_ready(conn):
        raise Problem(503, "STANDARDS_NOT_READY", "템플릿 표가 아직 준비되지 않았습니다(마이그레이션 대기)")
    if _row((await conn.execute(select(T_TPL.c.id).where(T_TPL.c.id == tid))).first()):
        raise Problem(409, "TEMPLATE_EXISTS", "같은 ID 의 템플릿이 이미 있습니다", tid)
    doc = dict(doc, id=tid)
    problems = check_template_doc(doc)
    if problems:
        raise Problem(422, "TEMPLATE_INVALID", "템플릿 본문이 규칙에 맞지 않습니다", "; ".join(problems), problems=problems)
    if scope == "project" and visibility == "all":
        visibility = "project"
    d = f"{(project_base(p['key']) if scope == 'project' else platform_base())}/templates/{tid}"
    doc["version_meta"] = {"version": 1, "created_by": x.email, "created_at": repo.now().isoformat(), "note": note,
                           "source": source}
    await _write(version_file(d, 1), dump_template(doc), x.caller.user_token)
    await conn.execute(T_TPL.insert().values(
        id=tid, scope=scope, project_id=p["id"] if p else None, kind=doc.get("kind", "spec"), name=doc["name"],
        category=doc.get("category") or "", description=doc.get("description") or "", visibility=visibility,
        groups=groups, status=status, certified=certified, certified_by="system" if certified else None,
        certified_at=repo.now() if certified else None, latest_version=1,
        published_version=1 if status == "published" else None, volume_dir=d, source=source, created_by=x.email,
        updated_by=x.email))
    await audit.record(conn, actor=x.email, action="template.create", target_type="template", target_id=tid,
                       project_id=p["id"] if p else None, detail={"scope": scope, "source": source, "kind": doc.get("kind")})
    return _view(_row((await conn.execute(select(T_TPL).where(T_TPL.c.id == tid))).first()), p)


@router.post("/api/admin/templates", status_code=201, operation_id="admin_template_create")
async def admin_template_create(body: TemplateIn, x: Ctx = Depends(ctx)):
    """새 템플릿 — 빈 상태(blank) 또는 다른 템플릿 복제(template:<id>). 기존 에이전트에서 만들기는
    ``POST /api/builder/agents/{id}/save-as-template``."""
    async with get_state().engine.begin() as conn:
        p = await _project(conn, body.project_key) if body.scope == "project" else None
        if body.scope == "project" and not body.project_key:
            raise Problem(400, "PROJECT_REQUIRED", "과제 전용 템플릿은 과제를 골라야 합니다")
        if body.source.startswith("template:"):
            doc = copy.deepcopy(await resolve_template(conn, body.source.split(":", 1)[1], x, p))
            doc.pop("version_meta", None)
            doc.update(name=body.name, description=body.description or doc.get("description", ""))
        else:
            doc = blank_template(body.id, body.name, body.kind, body.description, body.category)
        if body.content:
            doc = {**doc, **body.content}
        return await _create_template(conn, x, tid=body.id, scope=body.scope, p=p, doc=doc, visibility=body.visibility,
                                      groups=body.groups, source=body.source, note=body.note)


async def _versions(r: dict, token: str | None) -> list[dict]:
    files = await asyncio.to_thread(VOL.list, token, r["volume_dir"])
    out = []
    for n in range(1, int(r["latest_version"]) + 1):
        path = version_file(r["volume_dir"], n)
        meta: dict = {"version": n, "path": path, "exists": path in files or not files}
        try:
            meta |= {k: v for k, v in ((yaml.safe_load(await _read(path, token)) or {}).get("version_meta") or {}).items()
                     if k in ("created_by", "created_at", "note", "source")}
        except PermissionError:
            meta["readable"] = False
        meta["published"] = n == r["published_version"]
        out.append(meta)
    return out[::-1]


@router.get("/api/admin/templates/{tid}", operation_id="admin_template")
async def admin_template(tid: str, version: int | None = None, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        r, p = await _manageable(conn, x, tid)
    n = version or r["latest_version"]
    if not 1 <= n <= r["latest_version"]:
        raise not_found("버전")
    try:
        doc = await load_version(r, n, x.caller.user_token)
    except PermissionError as e:
        raise Problem(503, "TEMPLATE_UNREADABLE", "템플릿 원본을 읽지 못했습니다", str(e)[:200]) from e
    return {"template": _view(r, p), "version": n, "content": doc, "versions": await _versions(r, x.caller.user_token),
            "links": {"volume": _volume_link(r["volume_dir"])}}


def _volume_link(d: str) -> str:
    from backend.modules.authoring import _host

    parts = d.split("/")  # /Volumes/c/s/v/...
    return f"{_host()}/explore/data/volumes/{parts[2]}/{parts[3]}/{parts[4]}?volumePath={d}"


class TemplateEdit(BaseModel):
    content: dict
    note: str = Field(default="", max_length=300)
    base_version: int | None = None  # optimistic check: the version the editor started from


@router.put("/api/admin/templates/{tid}", operation_id="admin_template_edit")
async def admin_template_edit(tid: str, body: TemplateEdit, x: Ctx = Depends(ctx)):
    """편집 = 새 버전 파일(v<latest+1>). 게시 버전은 그대로 — 게시는 ``…/publish``."""
    async with get_state().engine.begin() as conn:
        r, p = await _manageable(conn, x, tid)
        if body.base_version and body.base_version != r["latest_version"]:
            raise Problem(409, "STALE_VERSION", "다른 사람이 먼저 고쳤습니다 — 최신 버전을 다시 연 뒤 고치세요",
                          f"최신 v{r['latest_version']}")
        doc = {k: v for k, v in body.content.items() if k != "version_meta"} | {"id": tid}
        doc.setdefault("kind", r["kind"])
        if doc["kind"] != r["kind"]:
            raise Problem(400, "KIND_IMMUTABLE", "템플릿 종류(spec · code)는 바꿀 수 없습니다")
        problems = check_template_doc(doc)
        if problems:
            raise Problem(422, "TEMPLATE_INVALID", "템플릿 본문이 규칙에 맞지 않습니다", "; ".join(problems), problems=problems)
        n = int(r["latest_version"]) + 1
        doc["version_meta"] = {"version": n, "created_by": x.email, "created_at": repo.now().isoformat(),
                               "note": body.note, "based_on": r["latest_version"]}
        await _write(version_file(r["volume_dir"], n), dump_template(doc), x.caller.user_token)
        await conn.execute(update(T_TPL).where(T_TPL.c.id == tid).values(
            latest_version=n, name=doc["name"], category=doc.get("category") or "",
            description=doc.get("description") or "", updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="template.version", target_type="template", target_id=tid,
                           project_id=r["project_id"], detail={"version": n, "note": body.note})
    return {"id": tid, "version": n, "preview": preview_doc(doc, _ctx_for(p) if p else _sample_ctx())}


class VisibilityIn(BaseModel):
    visibility: str = Field(pattern=r"^(all|project|groups)$")
    groups: list[str] = Field(default_factory=list, max_length=20)


@router.put("/api/admin/templates/{tid}/visibility", operation_id="admin_template_visibility")
async def admin_template_visibility(tid: str, body: VisibilityIn, x: Ctx = Depends(ctx)):
    """공개 범위 — 전사(all) · 과제(project, 과제 전용 템플릿) · 그룹(groups: 계정 그룹 이름)."""
    async with get_state().engine.begin() as conn:
        r, p = await _manageable(conn, x, tid)
        if r["scope"] == "project" and body.visibility == "all":
            raise Problem(400, "VISIBILITY", "과제 전용 템플릿은 전사 공개할 수 없습니다 — 전사 템플릿으로 복제하세요")
        if r["scope"] == "platform" and body.visibility == "project":
            raise Problem(400, "VISIBILITY", "전사 템플릿은 전사 또는 그룹 공개만 됩니다")
        if body.visibility == "groups" and not body.groups:
            raise Problem(400, "GROUPS_REQUIRED", "그룹 공개는 그룹을 하나 이상 고르세요")
        await conn.execute(update(T_TPL).where(T_TPL.c.id == tid).values(
            visibility=body.visibility, groups=body.groups if body.visibility == "groups" else [],
            updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="template.visibility", target_type="template", target_id=tid,
                           project_id=r["project_id"], detail=body.model_dump())
    return {"id": tid, "visibility": body.visibility, "groups": body.groups if body.visibility == "groups" else []}


class PublishIn(BaseModel):
    version: int | None = None


@router.post("/api/admin/templates/{tid}/publish", operation_id="admin_template_publish")
async def admin_template_publish(tid: str, body: PublishIn, x: Ctx = Depends(ctx)):
    """게시 — 이 버전이 빌더의 새 에이전트 화면에 보입니다. 미리보기 검증을 통과한 버전만."""
    async with get_state().engine.begin() as conn:
        r, p = await _manageable(conn, x, tid)
        n = body.version or r["latest_version"]
        if not 1 <= n <= r["latest_version"]:
            raise not_found("버전")
        doc = await load_version(r, n, x.caller.user_token)
        pv = preview_doc(doc, _ctx_for(p) if p else _sample_ctx())
        if not pv["valid"]:
            raise Problem(422, "TEMPLATE_INVALID", "검증을 통과하지 못한 버전은 게시할 수 없습니다",
                          "; ".join(pv["problems"]), problems=pv["problems"])
        await conn.execute(update(T_TPL).where(T_TPL.c.id == tid).values(
            published_version=n, status="published", updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="template.publish", target_type="template", target_id=tid,
                           project_id=r["project_id"], detail={"version": n})
    return {"id": tid, "published_version": n, "status": "published"}


class CertifyIn(BaseModel):
    certified: bool = True


@router.post("/api/admin/templates/{tid}/certify", operation_id="admin_template_certify")
async def admin_template_certify(tid: str, body: CertifyIn, x: Ctx = Depends(ctx)):
    """인증 — 플랫폼 관리자만 (과제 전용 템플릿도)."""
    if not x.is_admin:
        raise forbidden("인증은 플랫폼 관리자만 할 수 있습니다")
    async with get_state().engine.begin() as conn:
        r, _p = await _manageable(conn, x, tid)
        await conn.execute(update(T_TPL).where(T_TPL.c.id == tid).values(
            certified=body.certified, certified_by=x.email if body.certified else None,
            certified_at=repo.now() if body.certified else None, updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="template.certify", target_type="template", target_id=tid,
                           project_id=r["project_id"], detail={"certified": body.certified})
    return {"id": tid, "certified": body.certified}


@router.post("/api/admin/templates/{tid}/archive", operation_id="admin_template_archive")
async def admin_template_archive(tid: str, x: Ctx = Depends(ctx)):
    """보관 — 새 에이전트 화면에서 빠짐. 버전 파일 · 이 템플릿으로 만든 에이전트는 그대로."""
    async with get_state().engine.begin() as conn:
        r, _p = await _manageable(conn, x, tid)
        await conn.execute(update(T_TPL).where(T_TPL.c.id == tid).values(status="archived", updated_by=x.email,
                                                                         updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="template.archive", target_type="template", target_id=tid,
                           project_id=r["project_id"])
    return {"id": tid, "status": "archived"}


class PreviewIn(BaseModel):
    version: int | None = None
    project_key: str | None = None
    content: dict | None = None  # unsaved editor content


@router.post("/api/admin/templates/{tid}/preview", operation_id="admin_template_preview")
async def admin_template_preview(tid: str, body: PreviewIn, x: Ctx = Depends(ctx)):
    """미리보기 — 이 템플릿으로 만들면 생기는 Agent Spec(과제 값을 채운 설계도)과 검증 결과."""
    async with get_state().engine.connect() as conn:
        r, p = await _manageable(conn, x, tid)
        target = await _project(conn, body.project_key) if body.project_key else p
    doc = {**body.content, "id": tid} if body.content else await load_version(r, body.version or r["latest_version"],
                                                                               x.caller.user_token)
    doc.setdefault("kind", r["kind"])
    return preview_doc(doc, _ctx_for(target) if target else _sample_ctx())


class SaveAsIn(BaseModel):
    template_id: str = Field(pattern=ID_RE.pattern)
    name: str = Field(min_length=1, max_length=80)
    scope: str = Field(default="project", pattern=r"^(platform|project)$")
    description: str = Field(default="", max_length=1024)
    category: str = Field(default="", max_length=40)


@router.post("/api/builder/agents/{agent_id}/save-as-template", status_code=201, operation_id="builder_save_as_template")
async def save_as_template(agent_id: str, body: SaveAsIn, x: Ctx = Depends(ctx)):
    """기존 에이전트를 템플릿으로 저장 — 과제 고유 값은 자리표시로, 데이터 연결은 빈칸 안내로 바꿔 초안(draft) 버전 1."""
    async with get_state().engine.begin() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project(conn, a["project_key"])
        if (a.get("template_id") or "") == "code-import":
            raise Problem(409, "CODE_AGENT", "코드 에이전트는 코드 프레임워크 템플릿으로 새로 만드세요")
        doc = generalize_agent(a["draft_spec"] or {}, p, body.template_id, body.name, body.description, body.category)
        return await _create_template(conn, x, tid=body.template_id, scope=body.scope,
                                      p=p if body.scope == "project" else None, doc=doc,
                                      visibility="project" if body.scope == "project" else "all", groups=[],
                                      source=f"agent:{agent_id}", note=f"에이전트 {a['name']} 에서 저장")


# ── harness profiles ─────────────────────────────────────────────────────────────────────────────────
_LOADED = {"at": 0.0}
PROFILE_TTL_S = 300


def profile_base() -> str:
    return f"{platform_base()}/harness-profiles"


async def profile_rows(conn) -> list[dict]:
    if not await _tables_ready(conn):
        return []
    return [_row(r) for r in (await conn.execute(select(T_PROF).order_by(T_PROF.c.id))).all()]


async def ensure_profiles(token: str | None = None, *, force: bool = False) -> list[str]:
    """Register every admin-made profile version (volume files listed in ``std_profiles``) so validation (R15) ·
    resolve · forms know them. TTL-cached per process; built-ins need nothing."""
    if not force and time.time() - _LOADED["at"] < PROFILE_TTL_S:
        return []
    st = get_state()
    try:
        async with st.engine.connect() as conn:
            rows = await profile_rows(conn)
    except Exception:  # noqa: BLE001 — DB not ready: built-ins only
        return []
    done = []
    for r in rows:
        for n in range(1, int(r["latest_version"]) + 1):
            ref = f"{r['id']}@{n}"
            if ref in P.PROFILES:
                continue
            try:
                done += PS.register_texts([await _read(version_file(r["volume_dir"], n), token)])
            except PermissionError:
                log.warning("profile %s unreadable", ref)
    _LOADED["at"] = time.time()
    return done


async def startup(state) -> None:
    """Shell lifespan hook (UI lead): register volume profiles with the app SP at start."""
    try:
        await ensure_profiles(force=True)
    except Exception:  # noqa: BLE001
        log.exception("profile registration failed at start")


def require_admin_x(x: Ctx) -> None:
    if not x.is_admin:
        raise forbidden("하네스 프로필은 플랫폼 관리자만 관리합니다")


async def _usage(conn) -> dict[str, list[dict]]:
    """profile ref → agents using it (draft) with their latest published ref."""
    out: dict[str, list[dict]] = {}
    for a in await repo.list_agents(conn):
        draft_ref = (((a.get("draft_spec") or {}).get("spec") or {}).get("harness") or {}).get("profile", "readonly@1")
        pub = None
        for v in await repo.versions(conn, a["id"]):
            if v["status"] == "published":
                pub = (((v.get("spec") or {}).get("spec") or {}).get("harness") or {}).get("profile", "readonly@1")
                break
        for ref in {draft_ref, pub} - {None}:
            out.setdefault(ref, []).append({"agent_id": str(a["id"]), "name": a["name"], "display_name": a["display_name"],
                                            "project_key": a.get("project_key"), "draft": draft_ref, "published": pub})
    return out


def _profile_item(pid: str, row: dict | None, usage: dict) -> dict:
    builtin = f"{pid}@1" in PS._BUILTIN
    latest = row["latest_version"] if row else 1
    published = (row["published_version"] if row else 1) or None
    refs = [f"{pid}@{n}" for n in range(1, latest + 1)]
    values = P.PROFILES.get(f"{pid}@{latest}") or P.PROFILES.get(f"{pid}@{published}") or {}
    label = (row["label"] if row else None) or P.LABELS.get(f"{pid}@1", (pid, ""))[0]
    users = {u["agent_id"] for ref in refs for u in usage.get(ref, [])}
    return {"id": pid, "label": label, "description": (row["description"] if row else P.LABELS.get(f"{pid}@1", ("", ""))[1]),
            "builtin": builtin, "status": row["status"] if row else "published", "latest_version": latest,
            "published_version": published, "published_ref": f"{pid}@{published}" if published else None,
            "refs": refs, "projects": (row["projects"] if row else []) or [], "agents": len(users),
            "values": {k: values.get(k) for k in PS.EDITABLE},
            "updated_by": row["updated_by"] if row else "system"}


def editable_fields() -> list[dict]:
    return [P.FIELD_BY_KEY[k] | {"enforced_by": why} for k, why in PS.EDITABLE.items()]


NOT_IN_PROFILE = [
    {"item": "허용 모델 · 개인정보 가리기 · 토큰 한도", "where": "관리 › 정책 (Unity Gateway 가 강제)", "link": "/admin/policy"},
]


@router.get("/api/admin/harness-profiles", operation_id="admin_profiles")
async def admin_profiles(x: Ctx = Depends(ctx)):
    require_admin_x(x)
    await ensure_profiles(x.caller.user_token)
    async with get_state().engine.connect() as conn:
        rows = {r["id"]: r for r in await profile_rows(conn)}
        usage = await _usage(conn)
    ids = sorted({PS.split_ref(r)[0] for r in PS._BUILTIN} | set(rows))
    return {"items": [_profile_item(i, rows.get(i), usage) for i in ids], "fields": editable_fields(),
            "not_in_profile": NOT_IN_PROFILE}


class ProfileIn(BaseModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,30}$")
    label: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=300)
    from_ref: str | None = Field(default=None, description="복제할 프로필 버전(예: readonly@1). 없으면 빈 상태(기본값)")
    values: dict[str, Any] = Field(default_factory=dict)
    note: str = Field(default="", max_length=300)


async def _write_profile_version(conn, x: Ctx, pid: str, n: int, doc: dict) -> None:
    await _write(PS.version_path(profile_base(), pid, n), PS.dump(doc), x.caller.user_token)
    PS.register(doc)


@router.post("/api/admin/harness-profiles", status_code=201, operation_id="admin_profile_create")
async def admin_profile_create(body: ProfileIn, x: Ctx = Depends(ctx)):
    """새 프로필 — 빈 상태(플랫폼 기본값) 또는 복제(from_ref). 버전 1 은 초안(draft)."""
    require_admin_x(x)
    await ensure_profiles(x.caller.user_token)
    if f"{body.id}@1" in PS._BUILTIN:
        raise Problem(409, "PROFILE_EXISTS", "기본 프로필 ID 입니다 — 기본 프로필을 고치려면 새 버전을 만드세요")
    base = P.PROFILES.get(body.from_ref) if body.from_ref else {k: P.PROFILES["readonly@1"][k] for k in P.PROFILES["readonly@1"]}
    if base is None:
        raise not_found("복제할 프로필")
    try:
        doc = PS.build(body.id, 1, label=body.label, description=body.description, base_values=base,
                       changes=body.values, meta={"created_by": x.email, "created_at": repo.now().isoformat(),
                                                  "note": body.note, "based_on": body.from_ref or "기본값"})
    except ValueError as e:
        raise Problem(422, "PROFILE_INVALID", "프로필 값이 올바르지 않습니다", str(e)) from e
    async with get_state().engine.begin() as conn:
        if not await _tables_ready(conn):
            raise Problem(503, "STANDARDS_NOT_READY", "프로필 표가 아직 준비되지 않았습니다(마이그레이션 대기)")
        if _row((await conn.execute(select(T_PROF.c.id).where(T_PROF.c.id == body.id))).first()):
            raise Problem(409, "PROFILE_EXISTS", "같은 ID 의 프로필이 이미 있습니다", body.id)
        await _write_profile_version(conn, x, body.id, 1, doc)
        await conn.execute(T_PROF.insert().values(
            id=body.id, label=body.label, description=body.description, status="draft", latest_version=1,
            published_version=None, projects=[], volume_dir=f"{profile_base()}/{body.id}",
            source=f"clone:{body.from_ref}" if body.from_ref else "blank", created_by=x.email, updated_by=x.email))
        await audit.record(conn, actor=x.email, action="profile.create", target_type="harness_profile",
                           target_id=body.id, detail={"from": body.from_ref})
    return {"id": body.id, "ref": doc["ref"], "values": {k: doc["values"][k] for k in PS.EDITABLE}}


async def _profile_row(conn, pid: str, create_builtin: bool, x: Ctx) -> dict | None:
    r = _row((await conn.execute(select(T_PROF).where(T_PROF.c.id == pid))).first()) if await _tables_ready(conn) else None
    if r is None and f"{pid}@1" in PS._BUILTIN and create_builtin:
        # first edit of a built-in: its meta row starts at v1 (= the code constant, also written as a seed file)
        b = next(d for d in PS.builtin_docs() if d["id"] == pid)
        try:
            await _write(PS.version_path(profile_base(), pid, 1), PS.dump(b), x.caller.user_token)
        except Problem as e:
            if e.code != "VERSION_EXISTS":
                raise
        await conn.execute(pg_insert(T_PROF).values(
            id=pid, label=b["label"], description=b["description"], status="published", latest_version=1,
            published_version=1, projects=[], volume_dir=f"{profile_base()}/{pid}", source="builtin",
            created_by="system", updated_by=x.email).on_conflict_do_nothing())
        r = _row((await conn.execute(select(T_PROF).where(T_PROF.c.id == pid))).first())
    return r


def _diff(a: dict, b: dict) -> list[dict]:
    return [{"key": k, "label": P.FIELD_BY_KEY[k]["label"], "from": a.get(k), "to": b.get(k)}
            for k in PS.EDITABLE if a.get(k) != b.get(k)]


@router.get("/api/admin/harness-profiles/{pid}", operation_id="admin_profile")
async def admin_profile(pid: str, x: Ctx = Depends(ctx)):
    require_admin_x(x)
    await ensure_profiles(x.caller.user_token)
    async with get_state().engine.connect() as conn:
        r = await _profile_row(conn, pid, False, x)
        usage = await _usage(conn)
    if r is None and f"{pid}@1" not in PS._BUILTIN:
        raise not_found("하네스 프로필")
    item = _profile_item(pid, r, usage)
    versions = []
    prev: dict = {}
    for ref in item["refs"]:
        vals = P.PROFILES.get(ref) or {}
        n = PS.split_ref(ref)[1]
        versions.append({"version": n, "ref": ref, "values": {k: vals.get(k) for k in PS.EDITABLE},
                         "changes": _diff(prev, vals) if prev else [], "readable": bool(vals),
                         "published": n == item["published_version"],
                         "agents": [u for u in usage.get(ref, [])]})
        prev = vals
    return {"profile": item, "versions": versions[::-1], "fields": editable_fields(), "not_in_profile": NOT_IN_PROFILE}


class ProfileEdit(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    label: str | None = Field(default=None, min_length=1, max_length=40)
    description: str | None = Field(default=None, max_length=300)
    note: str = Field(default="", max_length=300)
    base_version: int | None = None


@router.put("/api/admin/harness-profiles/{pid}", operation_id="admin_profile_edit")
async def admin_profile_edit(pid: str, body: ProfileEdit, x: Ctx = Depends(ctx)):
    """편집 = 새 버전(<id>@<n+1>). 이 버전을 쓰려면 게시 후 에이전트를 다시 게시해야 합니다(변경 영향)."""
    require_admin_x(x)
    await ensure_profiles(x.caller.user_token)
    async with get_state().engine.begin() as conn:
        r = await _profile_row(conn, pid, True, x)
        if r is None:
            raise not_found("하네스 프로필")
        if body.base_version and body.base_version != r["latest_version"]:
            raise Problem(409, "STALE_VERSION", "다른 사람이 먼저 고쳤습니다 — 최신 버전을 다시 연 뒤 고치세요")
        cur = P.PROFILES.get(f"{pid}@{r['latest_version']}")
        if cur is None:
            raise Problem(503, "PROFILE_UNREADABLE", "최신 버전 원본을 읽지 못했습니다")
        n = int(r["latest_version"]) + 1
        try:
            doc = PS.build(pid, n, label=body.label or r["label"], description=body.description if body.description is not None
                           else r["description"], base_values=cur, changes=body.values,
                           meta={"created_by": x.email, "created_at": repo.now().isoformat(), "note": body.note,
                                 "based_on": f"{pid}@{r['latest_version']}"})
        except ValueError as e:
            raise Problem(422, "PROFILE_INVALID", "프로필 값이 올바르지 않습니다", str(e)) from e
        if not _diff(cur, doc["values"]) and body.label in (None, r["label"]):
            raise Problem(400, "NOTHING_TO_CHANGE", "바뀐 값이 없습니다")
        await _write_profile_version(conn, x, pid, n, doc)
        await conn.execute(update(T_PROF).where(T_PROF.c.id == pid).values(
            latest_version=n, label=doc["label"], description=doc["description"], updated_by=x.email,
            updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="profile.version", target_type="harness_profile", target_id=pid,
                           detail={"version": n, "changes": _diff(cur, doc["values"]), "note": body.note})
    return {"id": pid, "ref": doc["ref"], "version": n, "changes": _diff(cur, doc["values"])}


@router.post("/api/admin/harness-profiles/{pid}/publish", operation_id="admin_profile_publish")
async def admin_profile_publish(pid: str, body: PublishIn, x: Ctx = Depends(ctx)):
    """게시 — 새 에이전트 · 프로필 고르기 화면이 이 버전을 기본으로 보여 줍니다. 기존 에이전트는 다시 게시할 때 바뀜."""
    require_admin_x(x)
    await ensure_profiles(x.caller.user_token)
    async with get_state().engine.begin() as conn:
        r = await _profile_row(conn, pid, True, x)
        if r is None:
            raise not_found("하네스 프로필")
        n = body.version or r["latest_version"]
        if not 1 <= n <= r["latest_version"] or f"{pid}@{n}" not in P.PROFILES:
            raise not_found("버전")
        await conn.execute(update(T_PROF).where(T_PROF.c.id == pid).values(
            published_version=n, status="published", updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="profile.publish", target_type="harness_profile", target_id=pid,
                           detail={"version": n})
    return {"id": pid, "published_version": n, "ref": f"{pid}@{n}"}


class ProjectsIn(BaseModel):
    projects: list[str] = Field(default_factory=list, max_length=200)


@router.put("/api/admin/harness-profiles/{pid}/projects", operation_id="admin_profile_projects")
async def admin_profile_projects(pid: str, body: ProjectsIn, x: Ctx = Depends(ctx)):
    """적용 과제 — 이 과제들에서 새로 만드는 에이전트는 이 프로필의 게시 버전으로 시작합니다(과제마다 한 프로필)."""
    require_admin_x(x)
    async with get_state().engine.begin() as conn:
        r = await _profile_row(conn, pid, True, x)
        if r is None:
            raise not_found("하네스 프로필")
        known = {p["key"] for p in await repo.list_projects(conn)}
        bad = sorted(set(body.projects) - known)
        if bad:
            raise Problem(400, "UNKNOWN_PROJECT", "없는 과제입니다", ", ".join(bad))
        others = [o for o in await profile_rows(conn) if o["id"] != pid and set(o["projects"] or []) & set(body.projects)]
        for o in others:  # one profile per project → move the project here
            await conn.execute(update(T_PROF).where(T_PROF.c.id == o["id"]).values(
                projects=[k for k in o["projects"] if k not in body.projects]))
        await conn.execute(update(T_PROF).where(T_PROF.c.id == pid).values(
            projects=sorted(set(body.projects)), updated_by=x.email, updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="profile.projects", target_type="harness_profile", target_id=pid,
                           detail={"projects": sorted(set(body.projects)), "moved_from": [o["id"] for o in others]})
    return {"id": pid, "projects": sorted(set(body.projects)), "moved_from": [o["id"] for o in others]}


@router.get("/api/admin/harness-profiles/{pid}/impact", operation_id="admin_profile_impact")
async def admin_profile_impact(pid: str, version: int | None = None, x: Ctx = Depends(ctx)):
    """변경 영향 — 이 프로필을 쓰는 에이전트와 버전별 값 차이. 버전이 고정이라 새 버전은 다시 게시해야 적용됩니다."""
    require_admin_x(x)
    await ensure_profiles(x.caller.user_token)
    async with get_state().engine.connect() as conn:
        r = await _profile_row(conn, pid, False, x)
        usage = await _usage(conn)
    if r is None and f"{pid}@1" not in PS._BUILTIN:
        raise not_found("하네스 프로필")
    latest = r["latest_version"] if r else 1
    n = version or latest
    target = P.PROFILES.get(f"{pid}@{n}")
    if target is None:
        raise not_found("버전")
    agents, seen = [], set()
    for ref in [f"{pid}@{k}" for k in range(1, latest + 1)]:
        for u in usage.get(ref, []):
            if u["agent_id"] in seen:
                continue
            seen.add(u["agent_id"])
            used = u["published"] if (u["published"] or "").startswith(pid + "@") else u["draft"]
            agents.append(u | {"uses": used, "needs_republish": used != f"{pid}@{n}",
                               "changes": _diff(P.PROFILES.get(used) or {}, target)})
    return {"id": pid, "version": n, "ref": f"{pid}@{n}", "agents": agents,
            "summary": {"agents": len(agents), "needs_republish": sum(a["needs_republish"] for a in agents),
                        "projects": sorted({a["project_key"] for a in agents if a["project_key"]})}}


async def project_default_profile(conn, project_key: str) -> str | None:
    """적용 과제: the published profile ref a new agent of this project starts with (None = template's)."""
    for r in await profile_rows(conn):
        if project_key in (r["projects"] or []) and r["published_version"] and r["status"] != "archived":
            return f"{r['id']}@{r['published_version']}"
    return None


# ── seed: repo templates + built-in profiles → volume v1 (admin, idempotent) ───────────────────────────
@router.post("/api/admin/standards/seed", operation_id="admin_standards_seed")
async def admin_standards_seed(x: Ctx = Depends(ctx)):
    require_admin_x(x)
    st = get_state()
    done = {"templates": [], "profiles": [], "skipped": []}
    async with st.engine.begin() as conn:
        if not await _tables_ready(conn):
            raise Problem(503, "STANDARDS_NOT_READY", "템플릿 · 프로필 표가 아직 준비되지 않았습니다(마이그레이션 대기)")
        have = {r["id"] for r in await template_rows(conn)}
        for tid, t in sorted(st.templates.items()):
            if tid in have:
                done["skipped"].append(tid)
                continue
            doc = {k: v for k, v in copy.deepcopy(t).items() if k in TEMPLATE_KEYS}
            doc.setdefault("kind", "spec")
            try:
                await _create_template(conn, x, tid=tid, scope="platform", p=None, doc=doc, visibility="all", groups=[],
                                       source="seed", note="저장소 시드", status="published", certified=True)
            except Problem as e:
                if e.code != "VERSION_EXISTS":
                    raise
                await conn.execute(pg_insert(T_TPL).values(
                    id=tid, scope="platform", kind=doc["kind"], name=doc["name"], category=doc.get("category") or "",
                    description=doc.get("description") or "", visibility="all", groups=[], status="published",
                    certified=True, certified_by="system", latest_version=1, published_version=1,
                    volume_dir=f"{platform_base()}/templates/{tid}", source="seed", created_by=x.email,
                    updated_by=x.email).on_conflict_do_nothing())
            done["templates"].append(tid)
        for b in PS.builtin_docs():
            r = await _profile_row(conn, b["id"], True, x)
            if r and r["source"] == "builtin":
                done["profiles"].append(b["ref"])
        await audit.record(conn, actor=x.email, action="standards.seed", target_type="standards", target_id="seed",
                           detail={k: len(v) for k, v in done.items()})
    return done
