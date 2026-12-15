"""/api/builder (authoring) — 작성 방식 자유 선택: 노코드 · 스킬 기반 · 코드 (docs/agent-authoring-modes.md 5장).

- ``GET  /authoring-modes``                 allowed combinations (mode × where it runs × framework)
- ``POST /agents/import-code``              BD-15: register a deployed Agent Runtime app (code agent) in the hub
- ``GET  /frameworks``                     만드는 방식 · 프레임워크 · 코드 옵션 (설정값)
- ``POST /agents/scaffold``                 R14: Agent Bricks CLI project in a serverless Job → zip · Git folder · deploy
- ``GET  /scaffolds/{job_run}`` (+ ``/download``, list ``?project=``)  steps · checks · outputs · hub registration
- ``POST /agents/{id}/export-code``         노코드 · 스킬 → 코드 = the same scaffold Job (GET answers 410)
- ``PUT  /agents/{id}/code-source``         re-point an imported code agent (app · experiment · placement)
- ``POST /agents/{id}/switch-location``     BD-17: skill-based agent ↔ Omnigent session (pass-through), new draft

Whatever the mode, the hub record is the same agent id · placement · trace experiment · feedback key
(authoring modes 3.2). The mode is a version attribute (``metadata.authoring_mode``), recorded on traces.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field

from agent_spec import validate_spec
from agent_spec.profiles import resolve
from backend import repo
from backend.deps import Ctx, ctx, require_builder
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/builder", tags=["authoring"])

MODES = [
    {"mode": "nocode", "label": "노코드로 만들기", "who": "업무 담당자",
     "hint": "대화 · 템플릿 · 폼으로 지시문 · 도구 · 데이터 연결을 고릅니다",
     "example": "예약 데이터를 물어보는 업무 데이터 비서",
     "locations": [{"id": "shared", "label": "공용 실행 서버", "default": True},
                   {"id": "data-question", "label": "데이터 질문 에이전트 그대로 연결"}]},
    {"mode": "skill", "label": "스킬로 만들기", "who": "업무 전문가 · 개발자",
     "hint": "업무 절차를 스킬로 두고 짧은 지시문만 씁니다. 같은 스킬을 다른 에이전트도 씁니다",
     "example": "휴가 규정을 근거 조항과 함께 답하는 규정 비서",
     "locations": [{"id": "shared", "label": "공용 실행 서버", "default": True},
                   {"id": "omnigent", "label": "코딩 에이전트 세션 (claude-sdk)"}]},
    {"mode": "code", "label": "코드로 만들기", "who": "개발자",
     "hint": "프레임워크 코드로 짜고 전용 실행 서버로 배포한 뒤 허브에 등록합니다",
     "example": "분기 · 상태가 많은 업무 처리 에이전트",
     "locations": [{"id": "dedicated", "label": "전용 실행 서버", "default": True}],
     "frameworks": [{"id": "langgraph", "label": "LangGraph"}, {"id": "openai-agents", "label": "OpenAI Agents SDK"}]},
]


@router.get("/authoring-modes", operation_id="builder_authoring_modes")
async def authoring_modes(x: Ctx = Depends(ctx)):
    return {"items": MODES}


def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


# ── BD-15 · import a deployed code agent ─────────────────────────────────────────────────────────────
class ImportIn(BaseModel):
    project_key: str
    app_name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$")
    display_name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=1024)
    framework: str = Field(default="openai-agents", pattern=r"^(langgraph|openai-agents)$")
    experiment: str | None = Field(default=None, max_length=400, description="실험 ID 또는 경로 (없으면 앱 설정에서 찾음)")
    app_url: str | None = Field(default=None, max_length=300)


def code_spec(p: dict, body: ImportIn, catalog: str, schema_prefix: str) -> dict:
    """Agent Spec record of an imported code agent — the hub · permissions · evaluation read this; the code
    itself stays in the app (authoring modes 4.2: only what the Spec can express is imported)."""
    dep = re.sub(r"^agent-bricks-", "", body.app_name)[:17].rstrip("-")
    if not re.match(r"^[a-z][a-z0-9-]{0,16}$", dep):
        dep = "code-agent"
    schema = f"{schema_prefix}{p['key'].replace('-', '_')}"
    return {"metadata": {"name": body.name, "display_name": body.display_name, "project": p["key"],
                         "description": body.description, "owner_group": f"agt-{p['key']}-owners",
                         "data_class": p["data_class"], "authoring_mode": "code", "template": "code-import"},
            "spec": {"runtime": {"kind": "agent-runtime", "framework": body.framework, "deployment_name": dep},
                     "model": {"service": f"{catalog}.{schema}.llm"},
                     "instructions": {"text": f"(코드 에이전트 — 지시문은 앱 {body.app_name} 의 코드에 있습니다)"},
                     "channels": ["hub-chat"]}}


def _resolve_app(w, name: str) -> dict:
    """Deployed app → URL · state · trace experiment. agentbricks deploy binds the experiment as an app resource
    (``experiment.experiment_id``); older deployments carry it in the env as an id or a name."""
    try:
        a = w.apps.get(name=name)
    except Exception as e:  # noqa: BLE001
        return {"readable": False, "error": type(e).__name__}
    exp = None
    for r in getattr(a, "resources", None) or []:
        e = getattr(r, "experiment", None)
        if e is not None and getattr(e, "experiment_id", None):
            exp = str(e.experiment_id)
            break
    env = {}
    try:
        dep = a.active_deployment
        for kv in (getattr(getattr(dep, "deployment_artifacts", None), "env", None) or []):
            env[kv.name] = kv.value
    except Exception:  # noqa: BLE001
        pass
    return {"readable": True, "url": a.url, "state": getattr(getattr(a.app_status, "state", None), "value", None),
            "experiment_id": exp or env.get("MLFLOW_EXPERIMENT_ID") or env.get("MLFLOW_EXPERIMENT_NAME")}


def _resolve_experiment(ref: str | None) -> dict:
    """Experiment id or path → id, and whether the shell SP can write feedback there (CAN_EDIT)."""
    import mlflow

    if not ref:
        return {"id": None, "readable": False}
    mlflow.set_tracking_uri("databricks")
    try:
        e = mlflow.get_experiment(ref) if ref.isdigit() else mlflow.get_experiment_by_name(ref)
    except Exception as ex:  # noqa: BLE001
        return {"id": ref if ref.isdigit() else None, "readable": False, "error": type(ex).__name__}
    return {"id": e.experiment_id if e else (ref if ref.isdigit() else None), "readable": e is not None,
            "path": getattr(e, "name", None)}


def _code_checks(url: str, exp: dict, groups: list[str]) -> list[dict]:
    sp = os.environ.get("DATABRICKS_CLIENT_ID", "")
    return [
        {"item": "앱 응답 주소", "ok": True, "detail": url},
        {"item": "트레이스 실험", "ok": bool(exp.get("id")), "detail": exp.get("path") or exp.get("id") or "찾지 못함"},
        {"item": "의견(👍·👎) 기록 권한", "ok": bool(exp.get("readable")),
         "detail": "가능" if exp.get("readable") else f"실험 권한 화면에서 셸 앱({sp or '서비스 주체'})에 편집 권한을 주세요"},
        {"item": "허브 사용자 앱 사용 권한", "ok": None,
         "detail": f"앱 권한 화면에서 {groups[2]} 그룹에 사용 권한(CAN_USE)을 주세요"},
    ]


async def register_code_agent(conn, p: dict, body: ImportIn, url: str, exp: dict, actor: str) -> dict:
    """Hub record of a deployed code agent: agent + published version (compiled = app) + placement ``app:<name>``.
    Shared by 코드 가져오기 and the scaffold Job's 바로 배포."""
    st = get_state()
    raw = code_spec(p, body, st.settings.catalog, st.settings.project_schema_prefix)
    r = validate_spec(raw)
    if not r.ok:
        raise Problem(422, "SPEC_INVALID", "가져오기 정보가 규칙에 맞지 않습니다", errors=[e.model_dump() for e in r.errors])
    groups = [f"agt-{p['key']}-{g}" for g in ("owners", "developers", "users")]
    try:
        async with conn.begin_nested():
            a = await repo.create_agent(conn, project_id=p["id"], name=body.name, display_name=body.display_name,
                                        description=body.description, template_id="code-import",
                                        users_group=groups[2], draft=r.spec, created_by=actor)
    except Exception as e:  # noqa: BLE001
        if "unique" in str(e).lower() or "duplicate" in str(e).lower():
            raise Problem(409, "AGENT_EXISTS", "같은 이름의 에이전트가 이미 있습니다", body.name) from e
        raise
    v = await repo.create_version(conn, agent_id=a["id"], semver="0.1.0", spec=r.spec, spec_hash=r.spec_hash,
                                  created_by=actor)
    await repo.set_version_status(conn, v["id"], "published", compiled={
        "kind": "code-app", "app_name": body.app_name, "app_url": url.rstrip("/"),
        "experiment_id": exp.get("id"), "framework": body.framework, "spec_hash": r.spec_hash})
    await repo.upsert_placement(conn, runtime_id=f"app:{body.app_name}", agent_id=a["id"], version_id=v["id"],
                                allowed_groups=groups, experiment_id=exp.get("id") or "", active=True)
    await repo.set_agent(conn, a["id"], experiment_id=exp.get("id"), hub_status="listed")
    await audit.record(conn, actor=actor, action="agent.import.code", target_type="agent", target_id=a["id"],
                       project_id=p["id"], detail={"app": body.app_name, "framework": body.framework,
                                                   "experiment_id": exp.get("id")})
    return {"agent_id": a["id"], "version": "0.1.0", "checks": _code_checks(url, exp, groups),
            "links": {"app": f"{_host()}/apps/{body.app_name}",
                      "experiment": f"{_host()}/ml/experiments/{exp.get('id')}" if exp.get("id") else None}}


def _check_app_url(url: str | None, app: dict) -> str:
    if not url:
        raise Problem(400, "APP_NOT_FOUND", "앱 주소를 찾지 못했습니다 — 앱 이름을 확인하거나 앱 주소를 직접 적으세요",
                      app.get("error", ""))
    if not url.startswith("https://") or not url.split("/")[2].endswith(".databricksapps.com"):
        raise Problem(400, "APP_URL_INVALID", "이 워크스페이스의 앱 주소(https://….databricksapps.com)만 등록할 수 있습니다")
    return url


@router.post("/agents/import-code", status_code=201, operation_id="builder_import_code")
async def import_code(body: ImportIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key)
    if p is None:
        raise not_found("과제")
    require_builder(x, p)
    w = getattr(st.jobs, "w", None)
    app = await asyncio.to_thread(_resolve_app, w, body.app_name) if w is not None else {"readable": False}
    url = _check_app_url(body.app_url or app.get("url"), app)
    exp = await asyncio.to_thread(_resolve_experiment, body.experiment or app.get("experiment_id"))
    async with st.engine.begin() as conn:
        return await register_code_agent(conn, p, body, url, exp, x.email)


class CodeSourceIn(BaseModel):
    """Point an imported code agent at another app · experiment (same agent id, hub card, feedback, evaluation)."""
    app_name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{1,62}$")
    app_url: str | None = Field(default=None, max_length=300)
    experiment: str | None = Field(default=None, max_length=400, description="실험 ID 또는 경로 (없으면 앱 설정에서 찾음)")
    framework: str | None = Field(default=None, pattern=r"^(langgraph|openai-agents)$")


@router.put("/agents/{agent_id}/code-source", operation_id="builder_code_source")
async def code_source(agent_id: str, body: CodeSourceIn, x: Ctx = Depends(ctx)):
    """Re-point a code agent: published version ``compiled`` (app · url · experiment) + placement
    ``app:<name>`` (old app placement off) + agent experiment — so hub feedback and evaluation follow."""
    from sqlalchemy import update as sa_update

    from platform_core.schema import placements

    st = get_state()
    async with st.engine.connect() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project(conn, a["project_key"])
        require_builder(x, p)
        vs = await repo.versions(conn, agent_id)
    cur = next((v for v in vs if v["status"] == "published" and (v.get("compiled") or {}).get("kind") == "code-app"), None)
    if cur is None:
        raise Problem(409, "NOT_CODE_AGENT", "코드 에이전트(가져온 앱)만 코드 원본을 바꿀 수 있습니다")
    comp = dict(cur["compiled"])
    app_name = body.app_name or comp["app_name"]
    w = getattr(st.jobs, "w", None)
    app = await asyncio.to_thread(_resolve_app, w, app_name) if w is not None else {"readable": False}
    url = _check_app_url(body.app_url or app.get("url") or (comp.get("app_url") if app_name == comp["app_name"] else None), app)
    exp = await asyncio.to_thread(_resolve_experiment, body.experiment or app.get("experiment_id") or comp.get("experiment_id"))
    if not exp.get("id"):
        raise Problem(400, "EXPERIMENT_NOT_FOUND", "트레이스 실험을 찾지 못했습니다 — 실험 ID 나 경로를 직접 적으세요")
    new = {**comp, "app_name": app_name, "app_url": url.rstrip("/"), "experiment_id": exp["id"],
           "framework": body.framework or comp.get("framework")}
    groups = [f"agt-{p['key']}-{g}" for g in ("owners", "developers", "users")]
    async with st.engine.begin() as conn:
        await repo.set_version_status(conn, cur["id"], "published", compiled=new)
        if app_name != comp["app_name"]:
            await conn.execute(sa_update(placements).where(placements.c.agent_id == a["id"])
                               .where(placements.c.runtime_id == f"app:{comp['app_name']}").values(active=False))
        await repo.upsert_placement(conn, runtime_id=f"app:{app_name}", agent_id=a["id"], version_id=cur["id"],
                                    allowed_groups=groups, experiment_id=exp["id"], active=True)
        await repo.set_agent(conn, a["id"], experiment_id=exp["id"])
        await audit.record(conn, actor=x.email, action="agent.code_source.update", target_type="agent",
                           target_id=a["id"], project_id=p["id"],
                           detail={"from": {k: comp.get(k) for k in ("app_name", "experiment_id")},
                                   "to": {"app_name": app_name, "experiment_id": exp["id"]}})
    return {"agent_id": str(a["id"]), "compiled": new, "checks": _code_checks(url, exp, groups)}


# ── R14 · code project scaffold (Agent Bricks CLI in a serverless Job) ─────────────────────────────────────
SCAFFOLD_JOB = "agent-studio-authoring-scaffold"
SCAFFOLD_KIND = "authoring_scaffold"

FRAMEWORKS = {
    "items": [
        {"id": "nocode", "kind": "nocode", "label": "노코드", "default": True, "who": "현업 빌더",
         "pros": "화면에서 바로 고치고 시험, 코드 관리 없음", "cons": "복잡한 분기 · 상태 흐름은 어려움",
         "runs_on": "공용 실행 서버"},
        {"id": "langgraph", "kind": "code", "cli": "langgraph", "label": "LangGraph", "default_code": True,
         "who": "흐름을 그래프로 짜는 개발자", "pros": "분기 · 반복 · 상태를 명확하게, 채팅 화면 기본 포함",
         "cons": "코드 · 저장소 관리 필요", "runs_on": "전용 실행 서버",
         "enforces": ["모델 호출 한도", "도구별 호출 한도", "실행 단계", "사람 승인"]},
        {"id": "openai", "kind": "code", "cli": "openai", "label": "OpenAI Agents SDK",
         "who": "도구 호출 중심으로 짧게 짜는 개발자", "pros": "코드가 짧고 도구 · 넘겨주기가 쉬움",
         "cons": "복잡한 상태 흐름은 직접 구현", "runs_on": "전용 실행 서버",
         "enforces": ["모델 호출 한도(최대 차례)", "사람 승인"]},
        {"id": "omnigent", "kind": "skill-session", "label": "코딩 에이전트 하네스", "who": "스킬 중심 업무 전문가",
         "pros": "지시문 + 스킬 파일만으로 동작, 문서 · 파일 작업에 강함", "cons": "데이터 도구 금지 · 실행 기록은 통과형",
         "runs_on": "코딩 에이전트 세션", "create": {"authoring_mode": "skill", "location": "omnigent"}},
    ],
    "options": {
        "server": [{"id": "agentbricks", "label": "Agent Bricks 서버", "recommended": True,
                    "hint": "스트리밍 · 백그라운드 실행 · 끊겨도 이어서 · 대화 저장"},
                   {"id": "custom", "label": "최소 서버", "hint": "요청 한 번에 답 한 번만 필요할 때"}],
        "chat_app": {"default": True, "label": "채팅 화면 포함", "hint": "API 만 필요하면 끕니다"},
        "tools": [
            {"kind": "sandbox", "label": "코드 실행 샌드박스", "fields": []},
            {"kind": "mcp", "label": "MCP 서비스", "fields": [
                {"key": "service", "label": "서비스", "placeholder": "system.ai.web_search", "required": True}]},
            {"kind": "uc-function", "label": "함수 도구", "fields": [
                {"key": "function", "label": "함수", "placeholder": "카탈로그.스키마.함수", "required": True}]},
            {"kind": "genie-agent", "label": "데이터 질문 에이전트", "fields": [
                {"key": "space_id", "label": "에이전트 ID(32자)", "required": True},
                {"key": "name", "label": "도구 이름", "placeholder": "sales"}]},
            {"kind": "genie-one", "label": "전사 데이터 질문", "fields": []},
        ],
        "platform": [
            {"key": "pinned_skills", "label": "고정 스킬", "hint": "스킬 불러오기 도구 두 개(load_skill · get_skill_files)만 허용"},
            {"key": "knowledge", "label": "문서 블록", "hint": "질문한 사람의 그룹으로만 거르는 문서 검색 도구"},
            {"key": "profile", "label": "하네스 프로필", "hint": "모델 호출 · 도구 호출 · 단계 한도"},
            {"key": "memory", "label": "장기 기억", "default": False, "hint": "배포 환경에서는 꺼 둡니다(저장소 쓰기 권한 미승인)"},
        ],
        "destinations": [
            {"id": "git", "label": "워크스페이스 Git 폴더", "fields": [
                {"key": "git_url", "label": "원격 저장소 주소", "placeholder": "https://github.com/…"},
                {"key": "git_provider", "label": "제공자", "placeholder": "gitHub"}],
             "hint": "파일은 커밋 전 변경으로 들어갑니다. Git 화면에서 본인 Git 자격으로 커밋 · 푸시합니다"},
            {"id": "zip", "label": "zip 내려받기", "default": True},
            {"id": "deploy", "label": "바로 배포", "hint": "agent-bricks-<이름> 앱으로 배포하고 허브에 등록합니다"},
        ],
    },
    "cli": {"name": "Agent Bricks CLI", "version": "0.12.0"},
}

TOOL_FIELDS = {"sandbox": (), "genie-one": (), "mcp": ("service",), "uc-function": ("function",),
               "genie-agent": ("space_id",)}
GIT_PROVIDERS = ("gitHub", "gitHubEnterprise", "gitLab", "gitLabEnterpriseEdition", "bitbucketCloud",
                 "bitbucketServer", "azureDevOpsServices", "awsCodeCommit")


class ScaffoldTool(BaseModel):
    kind: str = Field(pattern=r"^(sandbox|mcp|uc-function|genie-agent|genie-one)$")
    service: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
    function: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
    space_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,40}$")
    auth: str = Field(default="user", pattern=r"^(user|app)$")


class ScaffoldPlatform(BaseModel):
    pinned_skills: list[str] | None = Field(default=None, max_length=20)
    knowledge: list[str] | None = Field(default=None, max_length=10, description="문서 블록 = AI Search 색인 전체 이름")
    profile: str | None = Field(default=None, max_length=40)
    instructions: str | None = Field(default=None, max_length=20000)
    memory: bool = False


class ScaffoldDest(BaseModel):
    kind: str = Field(default="zip", pattern=r"^(zip|git|deploy)$")
    git_url: str | None = Field(default=None, pattern=r"^https://[^\s]+$", max_length=300)
    git_provider: str | None = None
    add_to_hub: bool = True  # 바로 배포 후 허브 등록(코드 가져오기 경로)
    hub_name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$")


class ScaffoldIn(BaseModel):
    project_key: str
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,16}$", description="배포 이름 17자 이내 → 앱 agent-bricks-<이름>")
    display_name: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=1024)
    agent_id: str | None = None
    template_id: str | None = None
    framework: str = Field(default="langgraph", pattern=r"^(langgraph|openai)$")
    server: str = Field(default="agentbricks", pattern=r"^(agentbricks|custom)$")
    chat_app: bool = True
    tools: list[ScaffoldTool] = Field(default_factory=list, max_length=10)
    platform: ScaffoldPlatform = Field(default_factory=ScaffoldPlatform)
    destination: ScaffoldDest = Field(default_factory=ScaffoldDest)


@router.get("/frameworks", operation_id="builder_frameworks")
async def frameworks(x: Ctx = Depends(ctx)):
    """만드는 방식 · 프레임워크 + 코드 옵션 (설정값 — CLI 가 지원을 늘리면 여기만 바뀜). 코드 프레임워크 템플릿은
    템플릿 목록(kind=code)에서 같이 보입니다."""
    return FRAMEWORKS


def spec_tools_to_cli(spec_tools: list[dict]) -> tuple[list[dict], list[str]]:
    """Agent Spec tools → ``agentbricks tools add`` bindings; kinds the CLI cannot bind are reported."""
    out, skipped = [], []
    for t in spec_tools:
        k, auth = t.get("kind"), t.get("auth", "user")
        if k == "genie_agent":
            out.append({"kind": "genie-agent", "space_id": t["space_id"], "name": t["id"], "auth": auth})
        elif k == "mcp_service" and t.get("service") == "system.ai.genie_one_mcp":
            out.append({"kind": "genie-one", "auth": auth})
        elif k == "mcp_service":
            out.append({"kind": "mcp", "service": t["service"], "auth": auth})
        elif k == "uc_function":
            out.append({"kind": "uc-function", "function": t["function"], "name": t["id"], "auth": auth})
        elif k == "sandbox":
            out.append({"kind": "sandbox", "auth": auth})
        else:
            skipped.append(f"{t.get('id')}({k})")
    return out, skipped


def _skill_desc(ref: str) -> str:
    for s in get_state().skills_catalog or []:
        if s.get("ref") == ref:
            return (s.get("description") or "")[:300]
    return ""


def build_scaffold_plan(p: dict, body: ScaffoldIn, src: dict, *, catalog: str, schema_prefix: str,
                        requested_by: str) -> dict:
    """Scaffold plan (Job input). ``src`` = the Agent Spec to start from (an agent draft · a template · minimal);
    ``body.platform`` / ``body.tools`` override it. Pure — the shell unit tests check it without a Job."""
    s = (src or {}).get("spec") or {}
    md = (src or {}).get("metadata") or {}
    plat = body.platform
    skills = plat.pinned_skills if plat.pinned_skills is not None else [k["ref"] for k in s.get("skills") or []]
    blocks = plat.knowledge if plat.knowledge is not None else [k["block"] for k in s.get("knowledge") or []]
    h = s.get("harness") or {}
    profile = plat.profile or h.get("profile") or "readonly@1"
    limits = resolve(profile, (h.get("overrides") or {}) if profile == h.get("profile") else {})
    from agent_spec.profile_store import EDITABLE

    spec_tools, skipped = spec_tools_to_cli(s.get("tools") or [])
    tools = [t.model_dump(exclude_none=True) for t in body.tools] if body.tools else spec_tools
    for t in tools:
        miss = [f for f in TOOL_FIELDS[t["kind"]] if not t.get(f)]
        if miss:
            raise Problem(400, "TOOL_FIELD_REQUIRED", f"{t['kind']} 도구에 {', '.join(miss)} 값이 필요합니다")
    dest = body.destination
    if dest.kind == "git" and dest.git_provider and dest.git_provider not in GIT_PROVIDERS:
        raise Problem(400, "GIT_PROVIDER", "지원하지 않는 Git 제공자입니다", ", ".join(GIT_PROVIDERS))
    schema = f"{schema_prefix}{p['key'].replace('-', '_')}"
    instructions = plat.instructions if plat.instructions is not None else ((s.get("instructions") or {}).get("text") or "")
    return {
        "project_key": p["key"], "agent_id": body.agent_id, "template_id": body.template_id or md.get("template"),
        "name": body.name, "display_name": body.display_name or md.get("display_name") or body.name,
        "framework": body.framework, "server": body.server, "chat_app": body.chat_app, "tools": tools,
        "platform": {
            "model": (s.get("model") or {}).get("service") or f"{catalog}.{schema}.llm",
            "instructions": instructions,
            "skills": [{"ref": r, "description": _skill_desc(r)} for r in skills],
            "knowledge": [{"name": b.split(".")[-1], "index": b} for b in blocks],
            "require_approval": sorted({n for t in s.get("tools") or [] if t.get("approval") == "ask"
                                        for n in (t.get("include_tools") or [t["id"]])}),
            "limits": {"profile": profile, **{k: limits[k] for k in EDITABLE if k in limits}},
            "experiment": f"/Shared/agent-studio/{p['key']}/{body.name}-code",
            "memory": bool(plat.memory),
        },
        "destination": {"kind": dest.kind,
                        "volume_dir": f"/Volumes/{catalog}/{schema}/artifacts/scaffolds/{body.name}",
                        **({"workspace_dir": f"/Workspace/Users/{requested_by}/agent-studio/{body.name}",
                            "git_url": dest.git_url, "git_provider": dest.git_provider or "gitHub"}
                           if dest.kind == "git" else {})},
        "request": {"display_name": body.display_name or md.get("display_name") or body.name,
                    "description": body.description or md.get("description") or "",
                    "add_to_hub": dest.add_to_hub, "hub_name": dest.hub_name or f"{body.name}-code"[:48],
                    "skipped_tools": skipped},
        "requested_by": requested_by,
    }


async def _scaffold_job_id() -> int:
    env = os.environ.get("AS_SCAFFOLD_JOB_ID")
    if env:
        return int(env)
    w = getattr(get_state().jobs, "w", None)
    if w is None:
        raise Problem(503, "SCAFFOLD_JOB_MISSING", "코드 프로젝트 만들기 Job 을 찾지 못했습니다")

    def find():
        for j in w.jobs.list(name=SCAFFOLD_JOB):
            return int(j.job_id)
        return None

    jid = await asyncio.to_thread(find)
    if not jid:
        raise Problem(503, "SCAFFOLD_JOB_MISSING", "코드 프로젝트 만들기 Job 이 아직 배포되지 않았습니다", SCAFFOLD_JOB)
    return jid


async def _scaffold_source(conn, x: Ctx, p: dict, body: ScaffoldIn) -> dict:
    from agent_spec import ProjectContext, build_spec

    st = get_state()
    if body.agent_id:
        a = await repo.get_agent(conn, body.agent_id)
        if a is None or a["project_key"] != p["key"]:
            raise not_found("에이전트")
        if (a.get("template_id") or "") == "code-import":
            raise Problem(409, "CODE_AGENT", "이미 코드 에이전트입니다 — 코드 원본은 앱 쪽에서 고칩니다")
        return a["draft_spec"] or {}
    if body.template_id:
        from backend.modules.builder import resolve_template

        t = await resolve_template(conn, body.template_id, x, p)
        if t.get("kind") == "code":  # code framework template: its CLI options are defaults for the request
            return {"metadata": {"template": t["id"], "display_name": t.get("name"), "description": t.get("description")},
                    "spec": {"instructions": {"text": t.get("default_prompt") or ""}}}
        ctxp = ProjectContext(key=p["key"], catalog=st.settings.catalog, platform_schema=st.settings.platform_schema,
                              schema_prefix=st.settings.project_schema_prefix, data_class=p["data_class"])
        return build_spec(t, ctxp, name="code-start", display_name=body.display_name or t.get("name", ""), prompt_text=t.get("default_prompt", ""),
                          skills=t.get("default_skills", []))
    return {}


def _apply_code_template(body: ScaffoldIn, t: dict) -> ScaffoldIn:
    """A code framework template fills framework · server · chat app · tools the request left at defaults."""
    c = t.get("code") or {}
    upd = {}
    fs = body.model_fields_set
    for k in ("framework", "server", "chat_app"):
        if k not in fs and k in c:
            upd[k] = c[k]
    if "tools" not in fs and c.get("tools"):
        upd["tools"] = [ScaffoldTool(**tt) for tt in c["tools"]]
    return body.model_copy(update=upd) if upd else body


@router.post("/agents/scaffold", status_code=202, operation_id="builder_scaffold")
async def scaffold(body: ScaffoldIn, x: Ctx = Depends(ctx)):
    """코드 프로젝트 만들기 — 서버리스 Job 이 Agent Bricks CLI 로 만들고 플랫폼 연결을 넣어 zip · Git 폴더 · 바로 배포로
    넘깁니다. 상태는 ``GET /api/builder/scaffolds/{job_run}``. 같은 요청을 다시 보내면 같은 실행을 돌려줍니다."""
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key)
        if p is None:
            raise not_found("과제")
        require_builder(x, p)
        if body.template_id:
            from backend.modules.builder import resolve_template

            t = await resolve_template(conn, body.template_id, x, p)
            if t.get("kind") == "code":
                body = _apply_code_template(body, t)
        src = await _scaffold_source(conn, x, p, body)
    try:
        plan = build_scaffold_plan(p, body, src, catalog=st.settings.catalog,
                                   schema_prefix=st.settings.project_schema_prefix, requested_by=x.email)
    except ValueError as e:  # unknown profile · override out of range
        raise Problem(400, "PROFILE_INVALID", "하네스 프로필 값이 올바르지 않습니다", str(e)) from e
    import hashlib

    h = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    key = f"scaffold:{p['key']}:{body.name}:{h}"
    job_id = await _scaffold_job_id()
    async with st.engine.begin() as conn:
        existing = await repo.job_run_by_key(conn, key)
        if existing and existing["state"] in ("queued", "running", "succeeded"):
            return {"job_run": str(existing["id"]), "state": existing["state"], "run_id": existing.get("run_id"),
                    "reused": True}
        if existing:
            key = f"{key}:retry:{repo.now().timestamp():.0f}"
        jr = await repo.create_job_run(conn, job_kind=SCAFFOLD_KIND, job_id=job_id, subject_type="project_scaffold",
                                       subject_id=p["id"], idempotency_key=key, submitted_by=x.email)
        await audit.record(conn, actor=x.email, action="agent.scaffold.request", target_type="project",
                           target_id=p["key"], project_id=p["id"],
                           detail={"name": body.name, "framework": body.framework, "destination": body.destination.kind,
                                   "agent_id": body.agent_id, "template_id": body.template_id})
    b64 = base64.b64encode(json.dumps(plan, ensure_ascii=False).encode()).decode()
    try:
        run_id = await asyncio.to_thread(st.jobs.run_now, job_id, {"plan_b64": b64}, str(jr["id"]).replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
        raise Problem(502, "JOB_SUBMIT_FAILED", "코드 프로젝트 만들기 Job 제출에 실패했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return {"job_run": str(jr["id"]), "state": "queued", "run_id": run_id, "reused": False,
            "plan": {k: plan[k] for k in ("name", "framework", "server", "chat_app", "tools")} |
                    {"destination": plan["destination"]["kind"], "skipped_tools": plan["request"]["skipped_tools"],
                     "app_name": f"agent-bricks-{body.name}" if body.destination.kind == "deploy" else None}}


def _ws_link(path: str) -> str:
    return f"{_host()}/#workspace{path}"


def scaffold_view(jr: dict) -> dict:
    """Job run → screen model: steps · checks · outputs (zip download · Git folder · app) · failed step."""
    res = jr.get("result") or {}
    outs = []
    for o in res.get("outputs") or []:
        o = dict(o)
        if o.get("kind") == "zip":
            o["download"] = f"/api/builder/scaffolds/{jr['id']}/download"
        elif o.get("kind") == "git":
            o["link"] = _ws_link(o["path"])
        elif o.get("kind") == "deploy":
            o["link"] = f"{_host()}/apps/{o['app_name']}"
        outs.append(o)
    return {"job_run": str(jr["id"]), "state": jr["state"], "run_id": jr.get("run_id"),
            "submitted_by": jr.get("submitted_by"), "submitted_at": jr.get("submitted_at"),
            "name": res.get("name"), "framework": res.get("framework"), "destination": res.get("destination"),
            "steps": res.get("steps") or [], "checks": res.get("checks") or [], "outputs": outs,
            "failed_step": res.get("failed_step"), "error": jr.get("error") if jr["state"] == "failed" else None,
            "registered": res.get("registered"), "experiment": res.get("experiment"),
            "experiment_id": res.get("experiment_id")}


async def _scaffold_run(conn, x: Ctx, job_run: str) -> tuple[dict, dict]:
    import uuid as _uuid

    try:
        jid = _uuid.UUID(job_run)
    except ValueError as e:
        raise not_found("실행") from e
    jr = await repo.get_job_run(conn, jid)
    if jr is None or jr["job_kind"] != SCAFFOLD_KIND:
        raise not_found("실행")
    p = await repo.get_project_by_id(conn, jr["subject_id"])
    require_builder(x, p)
    return jr, p


async def _register_after_deploy(jr: dict, p: dict) -> dict | None:
    """바로 배포 + 허브 등록: the finished Job's app goes through the 코드 가져오기 path once (result.registered)."""
    res = jr.get("result") or {}
    dep = next((o for o in res.get("outputs") or [] if o.get("kind") == "deploy"), None)
    req = res.get("request") or {}
    if jr["state"] != "succeeded" or dep is None or not req.get("add_to_hub") or res.get("registered"):
        return None
    st = get_state()
    body = ImportIn(project_key=p["key"], app_name=dep["app_name"], name=req.get("hub_name") or f"{res['name']}-code",
                    display_name=req.get("display_name") or res["name"], description=req.get("description") or "",
                    framework="openai-agents" if res.get("framework") == "openai" else "langgraph",
                    experiment=res.get("experiment_id") or res.get("experiment"), app_url=dep.get("url"))
    exp = await asyncio.to_thread(_resolve_experiment, body.experiment)
    async with st.engine.begin() as conn:
        fresh = await repo.get_job_run(conn, jr["id"], for_update=True)
        if (fresh.get("result") or {}).get("registered"):
            return fresh["result"]["registered"]
        try:
            reg = await register_code_agent(conn, p, body, _check_app_url(body.app_url, {}), exp,
                                            jr.get("submitted_by") or "system:scaffold")
            reg = {"agent_id": str(reg["agent_id"]), "checks": reg["checks"]}
        except Problem as e:
            reg = {"error": e.code, "detail": getattr(e, "title", "")}
        await repo.update_job_run(conn, jr["id"], result={**(fresh.get("result") or {}), "registered": reg})
    return reg


@router.get("/scaffolds/{job_run}", operation_id="builder_scaffold_status")
async def scaffold_status(job_run: str, x: Ctx = Depends(ctx)):
    from backend import reconcile

    st = get_state()
    async with st.engine.connect() as conn:
        jr, p = await _scaffold_run(conn, x, job_run)
    jr = await reconcile.reconcile_one(st, jr)
    reg = await _register_after_deploy(jr, p)
    if reg is not None:
        jr = {**jr, "result": {**(jr.get("result") or {}), "registered": reg}}
    return scaffold_view(jr)


@router.get("/scaffolds", operation_id="builder_scaffolds")
async def scaffolds(project: str, x: Ctx = Depends(ctx)):
    from sqlalchemy import desc, select

    from platform_core.schema import job_runs

    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, project)
        if p is None:
            raise not_found("과제")
        require_builder(x, p)
        q = (select(job_runs).where(job_runs.c.job_kind == SCAFFOLD_KIND).where(job_runs.c.subject_id == p["id"])
             .order_by(desc(job_runs.c.submitted_at)).limit(30))
        rows = repo.rows((await conn.execute(q)).all())
    return {"items": [scaffold_view(r) for r in rows]}


@router.get("/scaffolds/{job_run}/download", operation_id="builder_scaffold_download")
async def scaffold_download(job_run: str, x: Ctx = Depends(ctx)):
    """zip from the project's artifacts volume — read with the caller's token (builders have READ VOLUME there)."""
    st = get_state()
    async with st.engine.connect() as conn:
        jr, _p = await _scaffold_run(conn, x, job_run)
    z = next((o for o in (jr.get("result") or {}).get("outputs") or [] if o.get("kind") == "zip"), None)
    if jr["state"] != "succeeded" or z is None:
        raise Problem(409, "NOT_READY", "아직 받을 zip 이 없습니다")

    def read() -> bytes:
        from databricks.sdk import WorkspaceClient

        tok = x.caller.user_token
        w = WorkspaceClient(host=_host(), token=tok, auth_type="pat") if tok else WorkspaceClient()
        return w.files.download(z["path"]).contents.read()

    try:
        data = await asyncio.to_thread(read)
    except Exception as e:  # noqa: BLE001
        raise Problem(403, "VOLUME_READ_DENIED", "zip 을 읽을 권한이 없습니다 — 과제 산출물 볼륨 읽기 권한이 필요합니다",
                      str(e)[:200]) from e
    fn = z["path"].rsplit("/", 1)[-1]
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{fn}"'})


# ── 코드 묶음(오버레이) — 동기 미리보기용 호환 함수. 실제 프로젝트는 스캐폴드 Job 이 CLI 로 만듭니다 ─────────────────
def export_files(spec: dict, framework: str) -> dict[str, str]:
    """Spec → small overlay files (studio_spec · Skills MCP · agent.toml snippet) without the CLI — kept for the
    playground "코드 받기" preview. A runnable project comes from ``POST /api/builder/agents/scaffold``."""
    m, s = spec["metadata"], spec["spec"]
    h = resolve(s.get("harness", {}).get("profile", "readonly@1"), s.get("harness", {}).get("overrides", {}) or {})
    name = m["name"]
    dep = name[:17].rstrip("-")
    skills = [sk["ref"] for sk in s.get("skills", [])]
    schemas = sorted({".".join(r.split(".")[:2]) for r in skills})
    genie = [t for t in s.get("tools", []) if t.get("kind") == "genie_agent"]
    approval = sorted({n for t in s.get("tools", []) if t.get("approval") == "ask" for n in (t.get("include_tools") or [t["id"]])})
    fw = {"langgraph": "langgraph", "openai-agents": "openai", "openai": "openai"}[framework]
    toml = [
        "# Agent Studio 에서 내보냄 — `agentbricks init` 이 만든 agent.toml 에 아래 값을 합칩니다",
        "[agent]", f'framework = "{fw}"', 'server = "agentbricks"', f'deployment_name = "{dep}"', "",
        "[tracing]", f'experiment_name = "/Shared/agent-studio/{m["project"]}/{name}-code"', "",
    ]
    for t in genie:
        toml += ["[[tools]]", f'id = "{t["id"]}"', 'auth = "user"', f'source = {{kind = "genie_agent", space_id = "{t["space_id"]}"}}', ""]
    toml += ["[auth.user]", "required = true", 'additional_api_scopes = ["ai-gateway", "genie", "sql"]', ""]
    studio = [
        '"""Agent Studio 에서 내보낸 값 — 지시문 · 모델 · 스킬 · 하네스 한도. 원본을 코드로 정했다면 여기서 고칩니다."""', "",
        f"MODEL = {json.dumps(s['model']['service'])}",
        f"MAX_TOKENS = {int(s['model'].get('max_tokens', 2048))}",
        f"INSTRUCTIONS = {json.dumps((s.get('instructions') or {}).get('text') or '', ensure_ascii=False)}",
        f"SKILLS = {json.dumps(skills)}  # UC 스킬 — Skills MCP 로 불러옴 (읽기 도구 2개만)",
        f"REQUIRE_APPROVAL = {json.dumps(approval)}",
        "# 하네스 프로필 " + str(s.get("harness", {}).get("profile", "readonly@1")) + " 의 한도",
        f"MAX_TURNS = {int(h['max_steps'])}",
        f"MODEL_CALL_LIMIT = {int(h['model_call_limit'])}",
        f"TOOL_CALL_LIMIT = {int(h['tool_call_limit'])}",
        f"SCOPE = {json.dumps(m.get('scope') or {}, ensure_ascii=False)}", "",
    ]
    if fw == "openai":
        mcps = [
            '"""Skills MCP — 플랫폼 스킬 재사용. 요청 사용자 신원(OBO)으로 부르고 읽기 도구 2개만 허용합니다."""', "",
            "from agents.mcp import create_static_tool_filter", "from databricks_openai.agents import McpServer", "",
            "from databricks_agentkit import workspace_client", "from databricks_agentkit.runtime import mcp_auth", "",
            "SKILLS_MCP_ALLOWED = [\"load_skill\", \"get_skill_files\"]",
            f"SKILL_SCHEMAS = {json.dumps(schemas)}", "", "",
            "def build_mcp_servers(workspace_client_for=None) -> list[McpServer]:",
            '    client = mcp_auth.resolve_mcp_workspace_client("user", "skills", workspace_client_for, workspace_client)',
            "    host = client.config.host.rstrip(\"/\")",
            "    return [McpServer(url=f\"{host}/ai-gateway/skills/?schema={sch}\", name=f\"skills_{i}\", workspace_client=client,",
            "                      timeout=60.0, tool_filter=create_static_tool_filter(allowed_tool_names=SKILLS_MCP_ALLOWED))",
            "            for i, sch in enumerate(SKILL_SCHEMAS)]", "",
        ]
    else:
        mcps = [
            '"""Skills MCP — 플랫폼 스킬 재사용. 요청 사용자 신원(OBO)으로 부르고 읽기 도구 2개만 허용합니다."""', "",
            "from databricks_langchain import DatabricksMCPServer, DatabricksMultiServerMCPClient", "",
            "SKILLS_MCP_ALLOWED = {\"load_skill\", \"get_skill_files\"}",
            f"SKILL_SCHEMAS = {json.dumps(schemas)}", "", "",
            "async def skill_tools(user_client) -> list:",
            "    host = user_client.config.host.rstrip(\"/\")",
            "    servers = [DatabricksMCPServer(name=f\"skills_{i}\", url=f\"{host}/ai-gateway/skills/?schema={sch}\",",
            "                                   workspace_client=user_client, timeout=60.0) for i, sch in enumerate(SKILL_SCHEMAS)]",
            "    if not servers:", "        return []",
            "    tools = await DatabricksMultiServerMCPClient(servers).get_tools()",
            "    return [t for t in tools if t.name in SKILLS_MCP_ALLOWED]", "",
        ]
    readme = [
        f"# {m['display_name']} — 코드 묶음 (미리보기)", "",
        "실행되는 프로젝트는 Agent Studio › 코드 프로젝트 만들기(스캐폴드 Job)가 Agent Bricks CLI 로 만들어 줍니다.", "",
        f"직접 만들 때: `agentbricks init --framework {fw} --name {dep}` → 이 묶음의 파일을 `agent/` 에 넣고 값을 씁니다.", "",
    ]
    return {"README.md": "\n".join(readme), "agent.toml.snippet": "\n".join(toml),
            "agent/studio_spec.py": "\n".join(studio), "agent/mcps.py": "\n".join(mcps),
            "AGENTS.md": ((s.get("instructions") or {}).get("text") or "") + "\n",
            "studio-spec.json": json.dumps(spec, ensure_ascii=False, indent=1)}


# ── 코드로 내보내기 (노코드 · 스킬 → 코드) = the same scaffold Job ─────────────────────────────────────────
class ExportIn(BaseModel):
    name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,16}$")
    framework: str = Field(default="langgraph", pattern=r"^(langgraph|openai|openai-agents)$")
    destination: ScaffoldDest = Field(default_factory=ScaffoldDest)


@router.post("/agents/{agent_id}/export-code", status_code=202, operation_id="builder_export_code")
async def export_code(agent_id: str, body: ExportIn, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        a = await repo.get_agent(conn, agent_id)
    if a is None:
        raise not_found("에이전트")
    name = body.name or a["name"][:17].rstrip("-")
    return await scaffold(ScaffoldIn(project_key=a["project_key"], name=name, display_name=a["display_name"],
                                     agent_id=agent_id, framework="openai" if body.framework.startswith("openai") else "langgraph",
                                     destination=body.destination), x)


@router.get("/agents/{agent_id}/export-code", operation_id="builder_export_code_moved")
async def export_code_moved(agent_id: str, x: Ctx = Depends(ctx)):
    raise Problem(410, "EXPORT_MOVED", "코드 내보내기는 코드 프로젝트 만들기로 옮겼습니다",
                  f"POST /api/builder/agents/{agent_id}/export-code (또는 POST /api/builder/agents/scaffold)")


# ── BD-17 · where an agent runs: shared runtime ↔ Omnigent session ↔ data question agent (pass-through) ───────
class SwitchIn(BaseModel):
    location: str = Field(pattern=r"^(shared|omnigent|data-question)$")
    space_id: str | None = Field(default=None, max_length=64)


PASS_KINDS = ("omnigent_session", "genie_agent")


def apply_location(spec: dict, location: str, space_id: str | None = None) -> dict:
    """Same agent id, new draft: pass-through locations replace the tools with exactly one source tool (R16);
    back to the shared runtime the pass-through tool is removed (tools are re-added in the builder)."""
    out = json.loads(json.dumps(spec))
    s, md = out["spec"], out["metadata"]
    h = s.setdefault("harness", {"profile": "readonly@1"})
    if location == "omnigent":
        md["authoring_mode"] = "skill"
        s["knowledge"] = []  # R20: data blocks stay on the shared (user-identity) path
        s.setdefault("memory", {})["long_term"] = "off"
        s["tools"] = [{"kind": "omnigent_session", "id": "omnigent", "harness": "claude-sdk", "auth": "app",
                       "risk": "read", "approval": "none", "description": "코딩 에이전트 세션이 스킬 절차대로 답한다"}]
        h["mode"] = "passthrough"
    elif location == "data-question":
        if not space_id:
            raise Problem(400, "SPACE_REQUIRED", "연결할 데이터 질문 에이전트 ID 가 필요합니다")
        s["tools"] = [{"kind": "genie_agent", "id": "data_question", "space_id": space_id, "auth": "user",
                       "risk": "read", "approval": "none", "description": "데이터 질문 에이전트가 직접 답한다"}]
        h["mode"] = "passthrough"
    else:
        s["tools"] = [t for t in s.get("tools", []) if t.get("kind") not in PASS_KINDS or h.get("mode") != "passthrough"]
        h["mode"] = "agent"
    return out


@router.post("/agents/{agent_id}/switch-location", operation_id="builder_switch_location")
async def switch(agent_id: str, body: SwitchIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project(conn, a["project_key"])
        require_builder(x, p)
        if (a.get("template_id") or "") == "code-import":
            raise Problem(409, "CODE_AGENT", "코드 에이전트의 실행 위치는 앱 쪽에서 바꿉니다")
        new = apply_location(a["draft_spec"] or {}, body.location, body.space_id)
        r = validate_spec(new)
        if not r.ok:
            raise Problem(422, "SPEC_INVALID", "바꾼 초안이 규칙에 맞지 않습니다", errors=[e.model_dump() for e in r.errors])
        await repo.save_draft(conn, agent_id, new)
        await audit.record(conn, actor=x.email, action="agent.switch.location", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"location": body.location})
    return {"validation": r.model_dump(), "location": body.location}


# ── agent card · archive (hub listing housekeeping) ───────────────────────────────────────────────────
class MetaIn(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=1024)


async def _owner_agent(conn, x: Ctx, agent_id: str) -> tuple[dict, dict]:
    from backend.deps import project_roles

    a = await repo.get_agent(conn, agent_id)
    if a is None:
        raise not_found("에이전트")
    p = await repo.get_project(conn, a["project_key"])
    if not (project_roles(x, p) & {"owners", "admin"}):
        raise Problem(403, "ACCESS_REQUIRED", "과제 오너만 할 수 있습니다")
    return a, p


@router.put("/agents/{agent_id}/meta", operation_id="builder_agent_meta")
async def agent_meta(agent_id: str, body: MetaIn, x: Ctx = Depends(ctx)):
    """Hub card text (display name · description) — the agent row and the draft metadata stay in step."""
    vals = {k: v for k, v in body.model_dump().items() if v is not None}
    if not vals:
        raise Problem(400, "NOTHING_TO_CHANGE", "바꿀 값이 없습니다")
    async with get_state().engine.begin() as conn:
        a, p = await _owner_agent(conn, x, agent_id)
        draft = json.loads(json.dumps(a.get("draft_spec") or {}))
        draft.setdefault("metadata", {}).update(vals)
        await repo.set_agent(conn, agent_id, **vals)
        await repo.save_draft(conn, agent_id, draft)
        await audit.record(conn, actor=x.email, action="agent.meta.update", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail=vals)
    return {"ok": True, **vals}


@router.post("/agents/{agent_id}/archive", operation_id="builder_agent_archive")
async def archive(agent_id: str, x: Ctx = Depends(ctx)):
    """Take the agent off the hub (every placement inactive) — versions, traces and chats stay for audit."""
    from sqlalchemy import update as sa_update

    from platform_core.schema import placements

    async with get_state().engine.begin() as conn:
        a, p = await _owner_agent(conn, x, agent_id)
        await conn.execute(sa_update(placements).where(placements.c.agent_id == agent_id).values(active=False))
        await repo.set_agent(conn, agent_id, hub_status="retired")
        await audit.record(conn, actor=x.email, action="agent.archive", target_type="agent", target_id=agent_id,
                           project_id=p["id"])
    return {"ok": True, "hub_status": "retired"}
