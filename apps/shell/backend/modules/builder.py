"""/api/builder — templates · skills · agent drafts · versions · publish (plan 6.2, slice scope)."""

from __future__ import annotations

import asyncio
import base64
import json
import re

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from agent_spec import ProjectContext, build_spec, validate_spec
from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_builder
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit


def _standards():
    """Template · profile store (backend/modules/standards.py) — absent until integrated → app-shipped seeds."""
    try:
        from backend.modules import standards
    except ImportError:
        return None
    return standards


async def _profiles_ready(x: Ctx = Depends(ctx)) -> None:
    """Admin-made harness profile versions (UC volume) are registered before any Spec is validated here."""
    std = _standards()
    if std is not None:
        await std.ensure_profiles(x.caller.user_token)


router = APIRouter(prefix="/api/builder", tags=["builder"], dependencies=[Depends(_profiles_ready)])
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$")


def _ctx_for(project: dict) -> ProjectContext:
    s = get_state().settings
    return ProjectContext(key=project["key"], catalog=s.catalog, platform_schema=s.platform_schema,
                          schema_prefix=s.project_schema_prefix, data_class=project["data_class"])


async def resolve_template(conn, template_id: str, x: Ctx, project: dict | None = None) -> dict:
    """Published template body: UC volume version file (standards) · app-shipped seed before seeding."""
    std = _standards()
    if std is not None:
        return await std.resolve_template(conn, template_id, x, project)
    t = get_state().templates.get(template_id)
    if t is None:
        raise not_found("템플릿")
    return t


@router.get("/templates", operation_id="builder_templates")
async def templates(x: Ctx = Depends(ctx)):
    """새 에이전트 화면의 템플릿 — 게시된 버전 중 공개 범위 안의 것 (전사 · 내 과제 · 내 그룹)."""
    std = _standards()
    if std is not None:
        async with get_state().engine.connect() as conn:
            return {"items": await std.visible_templates(conn, x)}
    out = []
    for t in get_state().templates.values():
        out.append({k: t.get(k) for k in ("id", "name", "category", "status_badge", "description", "default_prompt",
                                          "default_skills", "example_questions", "icon", "authoring_mode", "parts",
                                          "data_slots", "optional_tools", "harness_profile", "test_questions")}
                   | {"tools": [tl.get("id") for tl in t["spec"].get("tools", [])]})
    return {"items": out}


@router.get("/harness-profiles", operation_id="builder_harness_profiles")
async def harness_profiles(x: Ctx = Depends(ctx)):
    """Profiles a builder can pick: built-ins + each admin profile's published version (drafts hidden) + field
    metadata for sliders (harness spec 5.5)."""
    from agent_spec.profiles import FIELDS, LABELS, PROFILES

    st = get_state()
    std = _standards()
    async with st.engine.connect() as conn:
        used: dict[str, int] = {}
        for a in await repo.list_agents(conn):
            prof = ((a.get("draft_spec") or {}).get("spec", {}).get("harness") or {}).get("profile", "readonly@1")
            used[prof] = used.get(prof, 0) + 1
        rows = await std.profile_rows(conn) if std is not None else []
    from agent_spec.profile_store import _BUILTIN

    show = set(_BUILTIN) | {f"{r['id']}@{r['published_version']}" for r in rows
                            if r["published_version"] and r["status"] != "archived"}
    show |= {ref for ref in used if ref in PROFILES}  # versions still in use stay pickable
    return {"items": [{"id": pid, "label": LABELS[pid][0], "description": LABELS[pid][1], "values": vals,
                       "used_by": used.get(pid, 0)} for pid, vals in PROFILES.items() if pid in show],
            "fields": FIELDS}


@router.get("/skills", operation_id="builder_skills")
async def skills(x: Ctx = Depends(ctx)):
    return {"items": get_state().skills_catalog}


class NewAgent(BaseModel):
    project_key: str
    template_id: str = "business-data-assistant"
    name: str = Field(description="에이전트 이름 (slug)")
    display_name: str = Field(min_length=1, max_length=80)
    description: str = ""
    prompt: str | None = None
    skills: list[str] | None = None
    authoring_mode: str = Field(default="nocode", pattern=r"^(nocode|skill|code)$")
    location: str = Field(default="shared", pattern=r"^(shared|omnigent|data-question)$")
    space_id: str | None = Field(default=None, max_length=64)
    # 구성 화면(새 에이전트 · v3)이 한 번에 넘기는 절 — 없으면 템플릿 값 그대로
    model_service: str | None = Field(default=None, max_length=255, description="과제 모델 서비스 전체 이름")
    tools: list[dict] | None = None  # 템플릿 도구에 더할 것
    knowledge: list[dict] | None = None  # 템플릿 지식에 더할 블록
    skills_auto_discover: dict | None = None
    example_questions: list[str] | None = None
    language: str | None = Field(default=None, pattern=r"^(ko|en|multi)$", description="답 언어 — multi = 질문 언어 따름")
    # 코드로 만든 · 옮긴 에이전트 (트랙 K): 코드 위치 {folder, kind: workspace|git|zip, framework, entry, git_url?}
    code_source: dict | None = None
    tags: list[str] | None = Field(default=None, max_length=20)


def project_service_prefix(p: dict) -> str:
    s = get_state().settings
    return f"{s.catalog}.{s.project_schema(p['key'])}."


def set_model_service(raw: dict, service: str | None, prefix: str) -> dict:
    """Builder-picked model service → ``model.mode=fixed`` + ``endpoint`` (the project default stays ``service``).
    Only services of the agent's own project schema are accepted (agt_<과제>.llm · agt_<과제>.<모델 키>)."""
    if not service:
        return raw
    if not service.startswith(prefix) or service.count(".") != 2:
        raise Problem(400, "MODEL_SERVICE_OTHER_PROJECT", "이 과제의 모델 서비스만 고를 수 있습니다", service)
    m = raw["spec"].setdefault("model", {})
    if service == m.get("service"):
        m.pop("endpoint", None)
        m["mode"] = "project_default"
    else:
        m["mode"], m["endpoint"] = "fixed", service
    return raw


def apply_sections(raw: dict, body: "NewAgent", prefix: str) -> dict:
    raw = set_model_service(raw, body.model_service, prefix)
    sp = raw["spec"]
    if body.tools:  # 템플릿 도구 + 구성 화면에서 더한 것 (같은 id 는 한 번)
        have = {t.get("id") for t in sp.get("tools") or []}
        sp["tools"] = list(sp.get("tools") or []) + [t for t in body.tools if t.get("id") not in have]
    if body.knowledge:  # 템플릿 지식 + 더한 지식 블록 (같은 block 은 한 번)
        have = {k.get("block") for k in sp.get("knowledge") or []}
        sp["knowledge"] = list(sp.get("knowledge") or []) + [k for k in body.knowledge if k.get("block") not in have]
    if body.skills_auto_discover is not None:
        sp["skills_auto_discover"] = body.skills_auto_discover
    if body.example_questions:
        raw["metadata"]["example_questions"] = [q.strip()[:200] for q in body.example_questions if q.strip()][:5]
    if getattr(body, "language", None):
        raw["metadata"]["language"] = body.language
    if getattr(body, "description", None):
        raw["metadata"]["description"] = body.description.strip()[:1024]
    if getattr(body, "code_source", None):
        raw["metadata"]["code_source"] = {k: v for k, v in body.code_source.items()
                                          if k in ("folder", "kind", "framework", "entry", "git_url") and v not in (None, "")}
    if getattr(body, "tags", None):
        raw["metadata"]["tags"] = sorted({*(raw["metadata"].get("tags") or []), *[t.strip()[:60] for t in body.tags if t.strip()]})
    return raw


# ── MCP 허용 기능 (docs/gateway-tools-mapping.md — C 몫) ─────────────────────────────────────────────
def mcp_picks(spec: dict) -> dict[tuple[str, str], list[str]]:
    """(도구 id, MCP 서비스) → Spec 허용 목록 (``include_tools``)."""
    return {(t.get("id"), t.get("service")): list(t.get("include_tools") or [])
            for t in ((spec or {}).get("spec") or {}).get("tools") or [] if t.get("kind") == "mcp_service" and t.get("service")}


def disallowed(selectors: list[str], include: list[str]) -> list[str]:
    """서비스 허용 기능(``include_tool_selectors``, 빈 목록 = 모두) 밖의 기능 — Gateway 와 같은 규칙."""
    try:
        from backend.modules.gateway_tools import selector_allows
    except ImportError:
        def selector_allows(sel, tool):  # same rule as gateway_tools.selector_allows
            return not sel or any(tool == x or (x.endswith("*") and tool.startswith(x[:-1])) for x in sel)
    return [n for n in include if not selector_allows(selectors, n)]


async def check_mcp_allowed(x: Ctx, new: dict, old: dict | None = None) -> None:
    """Spec 의 MCP 허용 목록은 그 MCP 서비스의 허용 기능 안에서만 — 바뀐 도구만 서비스를 읽어 확인.
    서비스를 읽지 못하면(권한 · 일시 오류) 막지 않음 — 호출 때 Gateway 가 다시 막음."""
    before = mcp_picks(old or {})
    changed = {k: v for k, v in mcp_picks(new).items() if before.get(k) != v}
    if not changed:
        return
    try:
        from backend.modules import gateway_tools as gt
    except ImportError:
        return
    for (tid, svc), include in changed.items():
        try:
            sel = gt.service_view(await gt.get_mcp_service(x.caller.user_token, svc))["include_tools"]
        except Exception:  # noqa: BLE001
            continue
        bad = disallowed(sel, include)
        if bad:
            raise Problem(400, "TOOL_NOT_ALLOWED_BY_SERVICE", "MCP 서비스가 허용하지 않은 기능이 있습니다",
                          f"{svc} — {', '.join(bad[:5])} (서비스 허용 기능 안에서 고르세요)", tool=tid, service=svc, blocked=bad)


def visibility_of(a: dict) -> str:
    """목록 칩 '공개 범위' — 게시 전 초안 = 나만, 허브에 게시 = 과제 (공식 · 사람 공유는 게시 · 공유 담당이 더함)."""
    return {"listed": "project", "retired": "retired"}.get(a.get("hub_status") or "private", "me")


def can_see_draft(x: Ctx, p: dict, a: dict) -> bool:
    """'나만' 초안은 만든 사람 · 과제 오너 · 관리자만 봄 — 목록에서도, 상세 주소로 직접 와도 (그 밖은 404, 리드 결정 12-16)."""
    if visibility_of(a) != "me" or (a.get("created_by") or "").lower() == x.email.lower():
        return True
    return bool(project_roles(x, p) & {"owners", "admin"})


async def _project_for_builder(conn, x: Ctx, key: str) -> dict:
    p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    require_builder(x, p)
    return p


async def _agent_for_builder(conn, x: Ctx, agent_id: str) -> tuple[dict, dict]:
    try:
        a = await repo.get_agent(conn, agent_id)
    except Exception as e:  # noqa: BLE001 — malformed uuid
        raise not_found("에이전트") from e
    if a is None:
        raise not_found("에이전트")
    p = await repo.get_project(conn, a["project_key"])
    if not can_see_draft(x, p, a):  # 남의 '나만' 초안 — 있다는 것도 알리지 않음
        raise not_found("에이전트")
    require_builder(x, p)
    return a, p


def _validated(raw: dict) -> dict:
    r = validate_spec(raw)
    return r.model_dump()


# ── 에이전트마다 MLflow 실험 — 초안을 만들 때 함께 (리드 결정 12-16: 미리보기 · 게시 전에도 평가 데이터셋을 넣게) ─────
# 경로 · UC 트레이스 위치는 게시 Job(jobs/agent_publish ensure_experiment)과 같음 → 게시 Job 은 이 실험을 그대로 씀.
def draft_experiment_on() -> bool:
    """배포본(Databricks Apps) = 켬, 로컬 · 시험 = AS_DRAFT_EXPERIMENT=1 일 때만 (시험이 실험을 만들지 않게)."""
    import os

    v = os.environ.get("AS_DRAFT_EXPERIMENT")
    return v == "1" if v is not None else bool(os.environ.get("DATABRICKS_APP_NAME"))


def experiment_path(project_key: str, agent_name: str) -> str:
    return f"/Shared/agent-studio/{project_key}/{agent_name}"


def experiment_acl(project_key: str) -> list[tuple[str, str]]:
    """게시 Job 과 같은 그룹 권한 (실행 서버 SP 는 게시 때 Job 이 더함)."""
    return [(f"agt-{project_key}-owners", "CAN_EDIT"), (f"agt-{project_key}-developers", "CAN_READ")]


def ensure_agent_experiment_sync(*, catalog: str, schema: str, project_key: str, agent_name: str, w=None,
                                 client=None, link=None) -> dict:
    """``/Shared/agent-studio/<과제>/<이름>`` 실험 — 있으면 그대로, 없으면 만들고 UC 트레이스 위치
    (``<catalog>.<schema>.<이름_>_otel_*``)를 잇고 과제 그룹 권한. 잇기가 실패하면 실험을 치워(이름 바꾼 뒤 삭제)
    게시 Job 이 처음부터 만들게 둔다 (위치 없는 실험을 남기지 않음)."""
    import time as _t

    import mlflow
    from mlflow import MlflowClient

    if w is None:
        from databricks.sdk import WorkspaceClient

        w = WorkspaceClient()
    mlflow.set_tracking_uri("databricks")
    client = client or MlflowClient(tracking_uri="databricks")
    path = experiment_path(project_key, agent_name)
    cur = client.get_experiment_by_name(path)
    if cur is not None and getattr(cur, "lifecycle_stage", "active") == "active":
        return {"state": "have", "experiment_id": cur.experiment_id, "path": path}
    w.workspace.mkdirs(path.rsplit("/", 1)[0])
    eid = client.create_experiment(path, tags={"agent_studio.kind": "agent", "agent_studio.project": project_key})
    try:
        if link is None:
            from mlflow.entities.trace_location import UnityCatalog
            from mlflow.tracking.fluent import _resolve_experiment_to_trace_location as link_fn

            def link(exp_id: str) -> None:  # no global tracing state is touched (unlike mlflow.set_experiment)
                link_fn(client.get_experiment(exp_id), UnityCatalog(catalog_name=catalog, schema_name=schema,
                                                                    table_prefix=agent_name.replace("-", "_")))
        link(eid)
    except Exception:
        try:
            client.rename_experiment(eid, f"{path}-unlinked-{int(_t.time())}")
            client.delete_experiment(eid)
        except Exception:  # noqa: BLE001
            pass
        raise
    steps = []
    try:
        from databricks.sdk.service.ml import ExperimentAccessControlRequest as R
        from databricks.sdk.service.ml import ExperimentPermissionLevel as L

        w.experiments.update_permissions(eid, access_control_list=[R(group_name=g, permission_level=L(lv))
                                                                   for g, lv in experiment_acl(project_key)])
        steps.append("acl")
    except Exception as e:  # noqa: BLE001 — group missing: the publish Job re-applies
        steps.append(f"acl failed: {type(e).__name__}")
    return {"state": "created", "experiment_id": eid, "path": path, "steps": steps}


async def attach_experiment(a: dict, p: dict, actor: str) -> dict:
    """초안 에이전트에 실험을 잇고 ``agents.experiment_id`` 저장. 실패해도 초안은 그대로(게시 · 미리보기 때 다시)."""
    if a.get("experiment_id"):
        return {"state": "have", "experiment_id": a["experiment_id"]}
    st = get_state()
    try:
        out = await asyncio.wait_for(asyncio.to_thread(
            ensure_agent_experiment_sync, catalog=st.settings.catalog, schema=st.settings.project_schema(p["key"]),
            project_key=p["key"], agent_name=a["name"]), timeout=90)
    except Exception as e:  # noqa: BLE001
        return {"state": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    async with st.engine.begin() as conn:
        await repo.set_agent(conn, a["id"], experiment_id=out["experiment_id"])
        await audit.record(conn, actor=actor, action="agent.experiment.ensure", target_type="agent", target_id=str(a["id"]),
                           project_id=p["id"], detail={k: out.get(k) for k in ("state", "experiment_id", "path")})
    return out


@router.post("/agents/{agent_id}/experiment", operation_id="builder_agent_experiment")
async def agent_experiment(agent_id: str, x: Ctx = Depends(ctx)):
    """실험이 없는 옛 초안에 실험 잇기 (만드는 사람 이상) — 평가 데이터셋(트랙 F) · 코드 옮기기(트랙 K)가 부름."""
    async with get_state().engine.connect() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
    out = await attach_experiment(a, p, x.email)
    if out["state"] == "failed":
        raise Problem(502, "EXPERIMENT_FAILED", "에이전트 실험을 만들지 못했습니다", out["error"])
    return out


@router.post("/agents", status_code=201, operation_id="builder_create_agent")
async def create_agent(body: NewAgent, x: Ctx = Depends(ctx)):
    st = get_state()
    if not NAME_RE.match(body.name):
        raise Problem(400, "INVALID_NAME", "에이전트 이름 형식이 올바르지 않습니다", "소문자 · 숫자 · 하이픈 3~48자")
    async with st.engine.begin() as conn:
        p = await _project_for_builder(conn, x, body.project_key)
        t = await resolve_template(conn, body.template_id, x, p)
        if t.get("kind") == "code":
            raise Problem(400, "CODE_TEMPLATE", "코드 프레임워크 템플릿은 코드 프로젝트 만들기(POST /api/builder/agents/scaffold)로 시작합니다")
        raw = build_spec(t, _ctx_for(p), name=body.name, display_name=body.display_name,
                         prompt_text=body.prompt if body.prompt is not None else t.get("default_prompt", ""),
                         skills=body.skills if body.skills is not None else t.get("default_skills", []),
                         description=body.description)
        raw["metadata"]["authoring_mode"] = body.authoring_mode
        raw = apply_sections(raw, body, project_service_prefix(p))
        if body.tools:
            await check_mcp_allowed(x, {"spec": {"tools": body.tools}})
        std = _standards()
        default_profile = await std.project_default_profile(conn, p["key"]) if std is not None else None
        if default_profile:  # 적용 과제: this project's agents start with the admin's profile
            raw["spec"].setdefault("harness", {})["profile"] = default_profile
        if body.location != "shared":
            from backend.modules.authoring import apply_location

            raw = apply_location(raw, body.location, body.space_id)
        try:
            a = await repo.create_agent(conn, project_id=p["id"], name=body.name, display_name=body.display_name,
                                        description=body.description or t.get("description", ""),
                                        template_id=t["id"], users_group=f"agt-{p['key']}-users", draft=raw,
                                        created_by=x.email)
        except Exception as e:  # noqa: BLE001 — unique (project_id, name)
            if "unique" in str(e).lower() or "duplicate" in str(e).lower():
                raise Problem(409, "AGENT_EXISTS", "같은 이름의 에이전트가 이미 있습니다", body.name) from e
            raise
        await audit.record(conn, actor=x.email, action="agent.create", target_type="agent", target_id=a["id"],
                           project_id=p["id"], detail={"template": t["id"], "name": body.name})
    exp = await attach_experiment(a, p, x.email) if draft_experiment_on() else {"state": "off"}
    if exp.get("experiment_id"):
        a["experiment_id"] = exp["experiment_id"]
    return {"agent": a, "validation": _validated(raw), "experiment": exp}


# ── 목록 상태 (목록 칩 · 홈 '내 에이전트' — 트랙 I) ───────────────────────────────────────────────
STATE_LABEL = {"draft": "초안", "publishing": "게시 중", "published": "게시됨", "retired": "보관"}


def lifecycle_of(hub_status: str | None, version_states: list[str]) -> str:
    """초안 · 게시 중 · 게시됨 · 보관 — 상세 머리(lifecycleOf)와 같은 규칙."""
    if hub_status == "retired":
        return "retired"
    if "publishing" in version_states:
        return "publishing"
    if "published" in version_states or hub_status == "listed":
        return "published"
    return "draft"


def problem_of(a: dict, version_states: list[str], validation_errors: list[dict]) -> dict | None:
    """'문제 있음' 한 줄 — 원본: 초안 Spec 검증(빠진 칸) · 마지막 게시 실패. 없으면 None."""
    if validation_errors:
        e = validation_errors[0]
        return {"code": "SPEC_INVALID", "text": f"구성에 고칠 곳 {len(validation_errors)}곳 — {e.get('message', '')}"[:200],
                "go": f"/agents/{a['id']}/build"}
    if version_states and version_states[0] == "failed":
        return {"code": "PUBLISH_FAILED", "text": "마지막 게시가 실패했습니다", "go": f"/agents/{a['id']}/publish"}
    return None


async def _list_extras(conn, ids: list) -> tuple[dict, dict, dict, dict]:
    """(agent id → 버전 상태 목록(최신 먼저), → 게시본 버전, → 열린 게시 · 공식 요청, → 공식 행) — 표마다 한 번에 읽음."""
    from sqlalchemy import desc as _desc, select as _select

    from platform_core.schema import agent_versions

    vs: dict[str, list[str]] = {}
    sem: dict[str, str] = {}
    if ids:
        q = (_select(agent_versions.c.agent_id, agent_versions.c.status, agent_versions.c.semver)
             .where(agent_versions.c.agent_id.in_(ids)).order_by(_desc(agent_versions.c.created_at)))
        for r in (await conn.execute(q)).all():
            vs.setdefault(str(r.agent_id), []).append(r.status)
            if r.status == "published":
                sem.setdefault(str(r.agent_id), r.semver)
    reqs: dict[str, dict] = {}
    off: dict[str, dict] = {}
    try:  # 게시 · 공식 요청 표 (트랙 D, hub_access) — 모듈 · 표가 없으면 비움
        from backend.modules.hub_access import official_map, publish_requests

        if ids:
            async with conn.begin_nested():
                q = (_select(publish_requests.c.agent_id, publish_requests.c.kind, publish_requests.c.status,
                             publish_requests.c.semver, publish_requests.c.created_at)
                     .where(publish_requests.c.agent_id.in_(ids),
                            publish_requests.c.status.in_(("pending_owner", "pending_admin")))
                     .order_by(_desc(publish_requests.c.created_at)))
                for r in (await conn.execute(q)).all():
                    reqs.setdefault(str(r.agent_id), {"kind": r.kind, "status": r.status, "semver": r.semver,
                                                      "since": r.created_at.isoformat() if r.created_at else None})
        off = await official_map(conn)
    except Exception:  # noqa: BLE001 — module not integrated / table missing
        pass
    return vs, sem, reqs, off


def pending_label(req: dict | None) -> str | None:
    if not req:
        return None
    if req["kind"] == "official":
        return "공식 승인 대기" + (" (관리자)" if req["status"] == "pending_admin" else " (과제 오너)")
    return "게시 승인 대기"


@router.get("/agents", operation_id="builder_agents")
async def list_agents(project: str | None = None, x: Ctx = Depends(ctx)):
    """에이전트 목록 — 내가 만드는 사람 이상인 과제의 것 ('나만' 초안은 만든 사람 · 과제 오너 · 관리자만).
    줄마다 상태(``state`` · ``state_label``) · 문제(``problem``) · 열린 게시 요청(``pending`` · ``pending_label``) ·
    공식 여부 · 게시본 버전 — 목록 칩과 홈 '내 에이전트'(트랙 I)가 같은 값을 씀."""
    st = get_state()
    async with st.engine.connect() as conn:
        ps = [p for p in await repo.list_projects(conn)
              if (project is None or p["key"] == project) and (x.is_admin or project_roles(x, p) & {"owners", "developers"})]
        agents = await repo.list_agents(conn, [p["id"] for p in ps]) if ps else []
        by_key = {p["key"]: p for p in ps}
        agents = [a for a in agents if a["project_key"] in by_key and can_see_draft(x, by_key[a["project_key"]], a)]
        vs, sem, reqs, off = await _list_extras(conn, [a["id"] for a in agents])
    out = []
    for a in agents:
        aid = str(a["id"])
        states = vs.get(aid, [])
        state = lifecycle_of(a.get("hub_status"), states)
        draft = a.get("draft_spec") or {}
        errs = [e.model_dump() for e in validate_spec(draft).errors] if draft and state != "retired" else []
        req = reqs.get(aid)
        roles = project_roles(x, by_key[a["project_key"]])
        out.append({k: a.get(k) for k in ("id", "name", "display_name", "project_key", "hub_status", "experiment_id",
                                          "template_id", "created_at", "created_by", "draft_updated_at", "description")}
                   | {"authoring_mode": (draft.get("metadata") or {}).get("authoring_mode") or "nocode",
                      "visibility": visibility_of(a), "mine": (a.get("created_by") or "").lower() == x.email.lower(),
                      "role": "owner" if "owners" in roles else "builder",
                      "state": state, "state_label": STATE_LABEL[state], "version": sem.get(aid),
                      "problem": problem_of(a, states, errs), "pending": req, "pending_label": pending_label(req),
                      "official": aid in off, "category": (draft.get("metadata") or {}).get("template") or a.get("template_id")})
    counts = {"all": len([r for r in out if r["state"] != "retired"]),
              "problem": sum(1 for r in out if r["problem"] and r["state"] != "retired"),
              "pending": sum(1 for r in out if r["pending"]),
              **{k: sum(1 for r in out if r["state"] == k) for k in STATE_LABEL}}
    return {"items": out, "counts": counts}


@router.get("/agents/{agent_id}", operation_id="builder_agent")
async def get_agent(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        vs = await repo.versions(conn, agent_id)
        pl = await repo.placement(conn, st.settings.runtime_id, agent_id)
        jobs = {v["id"]: await repo.latest_job_for(conn, "agent_version", v["id"]) for v in vs[:5]}
    return {"agent": a, "validation": _validated(a["draft_spec"] or {}), "placement": pl,
            "versions": [{k: v[k] for k in ("id", "semver", "status", "spec_hash", "created_at", "compiled")}
                         | {"job": (jobs.get(v["id"]) or {}).get("id"),
                            "job_state": (jobs.get(v["id"]) or {}).get("state")} for v in vs]}


class DraftIn(BaseModel):
    spec: dict


@router.put("/agents/{agent_id}/draft", operation_id="builder_save_draft")
async def save_draft(agent_id: str, body: DraftIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        spec = body.spec
        md = spec.get("metadata") or {}
        if md.get("project") != p["key"] or md.get("name") != a["name"]:  # identity fields are not editable
            raise Problem(400, "IMMUTABLE_FIELDS", "metadata.project · metadata.name 은 바꿀 수 없습니다")
        ep = ((spec.get("spec") or {}).get("model") or {}).get("endpoint")
        if ep and not ep.startswith(project_service_prefix(p)):
            raise Problem(400, "MODEL_SERVICE_OTHER_PROJECT", "이 과제의 모델 서비스만 고를 수 있습니다", ep)
        await check_mcp_allowed(x, spec, a.get("draft_spec"))
        await repo.save_draft(conn, agent_id, spec)
        desc = md.get("description")
        if isinstance(desc, str) and desc != (a.get("description") or "") and (
                a.get("hub_status") != "listed" or project_roles(x, p) & {"owners", "admin"}):
            await repo.set_agent(conn, agent_id, description=desc[:1024])  # 소개 = 허브 카드 (게시 뒤에는 과제 오너만)
        await audit.record(conn, actor=x.email, action="agent.draft.save", target_type="agent", target_id=agent_id,
                           project_id=p["id"])
    return {"validation": _validated(spec)}


class FormIn(BaseModel):
    """The slice form: prompt + skills (the rest stays from the template)."""
    prompt: str = Field(min_length=1, max_length=20000)
    skills: list[str] = []
    display_name: str | None = None


@router.put("/agents/{agent_id}/form", operation_id="builder_save_form")
async def save_form(agent_id: str, body: FormIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        spec = json.loads(json.dumps(a["draft_spec"]))
        spec["spec"]["instructions"] = {"text": body.prompt}
        spec["spec"]["skills"] = [{"ref": s, "loading": "progressive"} for s in body.skills]
        if body.display_name:
            spec["metadata"]["display_name"] = body.display_name
        await repo.save_draft(conn, agent_id, spec)
        await audit.record(conn, actor=x.email, action="agent.draft.save", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"skills": body.skills})
    return {"validation": _validated(spec), "spec": spec}


@router.post("/agents/{agent_id}/validate", operation_id="builder_validate")
async def validate(agent_id: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        a, _ = await _agent_for_builder(conn, x, agent_id)
    return _validated(a["draft_spec"] or {})


def next_semver(existing: list[str]) -> str:
    best = (0, 0, 0)
    for v in existing:
        try:
            t = tuple(int(n) for n in v.split("."))
            best = max(best, t)  # type: ignore[arg-type]
        except ValueError:
            continue
    return "0.1.0" if best == (0, 0, 0) else f"{best[0]}.{best[1] + 1}.0"


@router.post("/agents/{agent_id}/versions", status_code=201, operation_id="builder_create_version")
async def create_version(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        existing = await repo.versions(conn, agent_id)
        spec = json.loads(json.dumps(a["draft_spec"]))
        if existing:  # unchanged draft (same content at the latest semver) → reuse, don't mint a new version
            spec["metadata"]["version"] = existing[0]["semver"]
            same = validate_spec(spec)
            if same.ok and same.spec_hash == existing[0]["spec_hash"]:
                return {"version": existing[0], "reused": True}
        semver = next_semver([v["semver"] for v in existing])
        spec["metadata"]["version"] = semver
        r = validate_spec(spec)
        if not r.ok:
            raise Problem(422, "SPEC_INVALID", "검증을 통과하지 못했습니다", errors=[e.model_dump() for e in r.errors])
        v = await repo.create_version(conn, agent_id=agent_id, semver=semver, spec=r.spec, spec_hash=r.spec_hash,
                                      created_by=x.email)
        await audit.record(conn, actor=x.email, action="agent.version.create", target_type="agent_version",
                           target_id=v["id"], project_id=p["id"], detail={"semver": semver})
    return {"version": v, "reused": False, "warnings": [w.model_dump() for w in r.warnings]}


class PublishIn(BaseModel):
    version_id: str | None = None
    override_gate: bool = False  # platform admin only, audited


async def plan_memory(project: dict, spec_memory: dict | None) -> dict | None:
    """``plan.memory`` from the memory module (memory rules → store), if integrated; None = no long-term memory."""
    try:
        from backend.modules.memory import memory_for_publish
    except ImportError:
        return None
    try:
        async with get_state().engine.connect() as conn:
            m = await memory_for_publish(conn, project, spec_memory)
    except Exception:  # noqa: BLE001 — memory is optional; publish goes on without it
        return None
    return m if m and m.get("store") else None


async def quality_gate(agent_id: str, version_id: str, x: Ctx) -> dict | None:
    """Quality gate verdict (quality module, if integrated). A finished evaluation that failed blocks publishing;
    no evaluation yet (e.g. the first publish — evaluations replay the published agent) only warns."""
    try:
        from backend.modules.quality import gate
    except ImportError:
        return None
    try:
        return await gate(agent_id, version_id=version_id, x=x)
    except Exception:  # noqa: BLE001 — gate unreadable → do not block (warned in the UI)
        return None


@router.post("/agents/{agent_id}/publish", status_code=409, operation_id="builder_publish")
async def publish_direct(agent_id: str, x: Ctx = Depends(ctx)):
    """직접 게시는 막음 (리드 결정 12-16) — 게시는 승인 흐름 안에서만: 게시 요청 → 과제 오너 승인 → 게시 Job
    (``POST /api/release/agents/{id}/requests`` kind=publish · ``POST /api/release/requests/{rid}/decide``)."""
    async with get_state().engine.connect() as conn:
        await _agent_for_builder(conn, x, agent_id)  # 없는 · 남의 '나만' 초안은 404 그대로
    raise Problem(409, "PUBLISH_VIA_RELEASE", "게시는 게시 요청 → 과제 오너 승인으로만 합니다",
                  "에이전트 › 게시 탭에서 '게시 요청'을 보내세요 (API: POST /api/release/agents/{id}/requests, kind=publish)",
                  go=f"/agents/{agent_id}/publish", request_api=f"/api/release/agents/{agent_id}/requests")


async def publish(agent_id: str, body: PublishIn, x: Ctx = Depends(ctx), idempotency_key: str | None = Header(None)):
    """게시 실행 — 승인 흐름(release: 게시 요청 승인 · 다시 게시)만 부르는 내부 함수 (HTTP 주소 없음).
    Lakebase first (version=publishing, placement inactive) → agent_publish job writes the published copy
    → reconciler marks published + placement active (M2 review ordering)."""
    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        vs = await repo.versions(conn, agent_id)
        v = next((v for v in vs if v["id"] == body.version_id), None) if body.version_id else (vs[0] if vs else None)
        if v is None:
            raise Problem(409, "NO_VERSION", "먼저 버전을 확정하세요")
    g = await quality_gate(agent_id, v["id"], x)
    if g and g.get("evaluated") and not g.get("passed"):
        if not (body.override_gate and x.is_admin):
            raise Problem(409, "QUALITY_GATE", "품질 게이트를 통과하지 못해 게시할 수 없습니다",
                          g.get("reason") or "", gate=g)
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        if g and g.get("evaluated") and not g.get("passed"):
            await audit.record(conn, actor=x.email, action="agent.publish.gate_override", target_type="agent_version",
                               target_id=v["id"], project_id=p["id"], detail={"gate": g})
        key = idempotency_key or f"publish:{v['id']}"
        existing = await repo.job_run_by_key(conn, key)
        if existing and existing["state"] in ("queued", "running", "succeeded"):
            return {"job_run": existing["id"], "version": v["semver"], "state": existing["state"]}
        if existing:  # failed before → retry with a fresh key
            key = f"{key}:retry:{repo.now().timestamp():.0f}"
        jr = await repo.create_job_run(conn, job_kind="agent_publish", job_id=int(st.settings.publish_job_id),
                                       subject_type="agent_version", subject_id=v["id"], idempotency_key=key,
                                       submitted_by=x.email)
        await repo.set_version_status(conn, v["id"], "publishing")
        prior = await repo.placement(conn, st.settings.runtime_id, agent_id)
        await repo.upsert_placement(conn, runtime_id=st.settings.runtime_id, agent_id=agent_id, version_id=v["id"],
                                    allowed_groups=[f"agt-{p['key']}-{r}" for r in ("owners", "developers", "users")],
                                    experiment_id=(prior or {}).get("experiment_id") or a.get("experiment_id") or "pending",
                                    active=bool(prior and prior["active"]), plan_path=(prior or {}).get("plan_path"))
        await repo.create_deployment(conn, version_id=v["id"], runtime_app=st.settings.runtime_app, job_run_id=jr["id"])
        await audit.record(conn, actor=x.email, action="agent.publish.request", target_type="agent_version",
                           target_id=v["id"], project_id=p["id"], detail={"semver": v["semver"]})
    spec_b64 = base64.b64encode(json.dumps(v["spec"], ensure_ascii=False).encode()).decode()
    params = {"spec_b64": spec_b64, "agent_id": agent_id, "agent_version_id": v["id"], "runtime_id": st.settings.runtime_id}
    mem = await plan_memory(p, (v["spec"].get("spec") or {}).get("memory"))
    if mem:
        params["memory_json"] = json.dumps(mem, ensure_ascii=False)
    try:
        from backend.modules.skill_discovery import discovery_param

        disc = await discovery_param(x, p, v["spec"])
    except ImportError:
        disc = ""
    if disc:
        params["discovery_json"] = disc
    try:
        run_id = await asyncio.to_thread(st.jobs.run_now, int(st.settings.publish_job_id), params,
                                         jr["id"].replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
            await repo.set_version_status(conn, v["id"], "failed")
        raise Problem(502, "JOB_SUBMIT_FAILED", "게시 Job 제출에 실패했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return {"job_run": jr["id"], "version": v["semver"], "state": "queued", "run_id": run_id}


@router.get("/agents/{agent_id}/spec-schema", operation_id="builder_spec_schema")
async def spec_schema(agent_id: str, x: Ctx = Depends(ctx)):
    from agent_spec import json_schema

    return json_schema()

