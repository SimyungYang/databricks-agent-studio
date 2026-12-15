"""/api/tools — tool catalog · external MCP registration · UC function tools · per-agent allowlist · usage.

Tools are Databricks objects: managed MCP services (``system.ai``), project MCP services (UC connection +
MCP service), and UC functions. The shell lists and creates them through Databricks APIs with the
request user's identity. Tool metadata 원본 = UC (N47): description = UC comment, owner = UC owner, risk = UC tag
``agent_studio_risk``. ``skills.tool_registry`` is only a fallback for tools whose tag could not be written.
The per-agent allowlist is written into the Agent Spec draft (``spec.tools[].include_tools``) — the
Spec stays the original.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_builder
from backend.errors import Problem, forbidden, not_found
from backend.modules import gateway_tools as gt
from backend.modules import skills as sk
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/tools", tags=["tools"])

from sqlalchemy import Column, DateTime, MetaData, Table, Text  # noqa: E402
from sqlalchemy.dialects.postgresql import UUID  # noqa: E402

_md = MetaData()
T_REG = Table(
    "tool_registry", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("project_id", UUID(as_uuid=True)),
    Column("kind", Text), Column("full_name", Text), Column("connection_name", Text), Column("label", Text),
    Column("description", Text), Column("risk", Text), Column("auth", Text), Column("status", Text),
    Column("created_by", Text), Column("created_at", DateTime(timezone=True)), schema="skills")

IDENT = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
SQL_TYPES = {"STRING", "INT", "BIGINT", "DOUBLE", "DECIMAL(18,2)", "BOOLEAN", "DATE", "TIMESTAMP"}


# Model tool-name rule (OpenAI-compatible function names). Skills MCP exposes ``skill_<c>.<s>.<name>`` per skill
# (dots → providers answer 400) and create/update/delete_skill (CLI strings) — neither may be allowlisted.
TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
SKILLS_WRITE_TOOLS = ("create_skill", "update_skill", "delete_skill")
SKILLS_DEFAULT_TOOLS = ("load_skill", "get_skill_files")


def tool_block_reason(name: str) -> str | None:
    if name in SKILLS_WRITE_TOOLS:
        return "스킬을 바꾸는 도구라 에이전트에 줄 수 없습니다"
    if not TOOL_NAME_RE.match(name or ""):
        return "도구 이름에 모델이 받지 않는 문자(점 등)가 있어 쓸 수 없습니다 — load_skill 로 대신 불러옵니다"
    return None


def classify_tools(tools: list[dict], *, skills_mcp: bool = False) -> list[dict]:
    """tools/list → + ``selectable`` · ``reason`` · ``default`` (what the allowlist screen pre-checks)."""
    out = []
    for t in tools:
        reason = tool_block_reason(t.get("name") or "")
        default = (t.get("name") in SKILLS_DEFAULT_TOOLS) if skills_mcp else reason is None
        out.append({**t, "selectable": reason is None, "reason": reason, "default": bool(default and reason is None)})
    return out


def code_snippet(url_path: str, allowed: list[str], name: str = "tools") -> str:
    """Same allowlist for agents written in code (OpenAI Agents SDK on Databricks)."""
    names = ", ".join(json.dumps(n) for n in allowed)
    return (
        "from agents.mcp import create_static_tool_filter\n"
        "from databricks_openai.agents import McpServer\n\n"
        f"{name} = McpServer(\n"
        f"    url=f\"{{host}}{url_path}\",\n"
        f"    name=\"{name}\",\n"
        "    workspace_client=user_client,  # request user's identity\n"
        f"    tool_filter=create_static_tool_filter(allowed_tool_names=[{names}]),\n"
        ")\n")


def _mcp_path(full_name: str) -> str:
    return f"/ai-gateway/mcp-services/{full_name}"


def _functions_mcp_path(catalog: str, schema: str) -> str:
    return f"/api/2.0/mcp/functions/{catalog}/{schema}"


async def _project(conn, x: Ctx, key: str, *, builder: bool = True) -> dict:
    p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    if builder:
        require_builder(x, p)
    elif not (x.is_admin or project_roles(x, p)):
        raise forbidden("과제 구성원만 볼 수 있습니다")
    return p


RISK_TAG = "agent_studio_risk"
TAG_TYPES = {"mcp_service": "mcp-services", "uc_function": "functions"}


async def _uc_risk(x: Ctx, kind: str, full: str) -> str | None:
    et = TAG_TYPES.get(kind)
    if not et or not full:
        return None
    try:
        d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET",
                                    f"/api/2.1/unity-catalog/entity-tag-assignments/{et}/{full}/tags", sp_fallback=True)
    except Exception:  # noqa: BLE001 — tag not readable → fall back to the registry / default
        return None
    for t in (d or {}).get("tag_assignments") or []:
        if t.get("tag_key") == RISK_TAG and t.get("tag_value") in sk.RISKS:
            return t["tag_value"]
    return None


async def _tag_risk(token: str | None, kind: str, full: str, risk: str) -> bool:
    """Write the risk label onto the UC object (the tool's original). False = could not (registry fallback)."""
    body = {"entity_type": TAG_TYPES[kind], "entity_name": full, "tag_key": RISK_TAG, "tag_value": risk}
    try:
        await asyncio.to_thread(sk.DBX.do, token, "POST", "/api/2.1/unity-catalog/entity-tag-assignments", body=body)
        return True
    except Exception as e:  # noqa: BLE001
        if "already exists" in str(e).lower() or "ALREADY_EXISTS" in str(e):
            try:
                await asyncio.to_thread(sk.DBX.do, token, "PATCH",
                                        f"/api/2.1/unity-catalog/entity-tag-assignments/{TAG_TYPES[kind]}/{full}/tags/{RISK_TAG}",
                                        query={"update_mask": "tag_value"}, body=body)
                return True
            except Exception as e2:  # noqa: BLE001
                log.warning("risk tag update failed on %s: %s", full, e2)
                return False
        log.warning("risk tag failed on %s: %s", full, e)
        return False


def _svc(s: dict, *, source: str) -> dict:
    full = (s.get("name") or "").removeprefix("mcp-services/")
    conn = ((s.get("config") or {}).get("source_connection") or {})
    kind = conn.get("securable_kind") or ""
    return {"kind": "mcp_service", "source": source, "full_name": full, "name": full.split(".")[-1],
            "description": (s.get("comment") or "").split("[Documentation]")[0].strip()[:300],
            "uc_owner": s.get("effective_owner") or s.get("owner"), "created_by": s.get("created_by"),
            "connection": (conn.get("name") or "").removeprefix("connections/") or None,
            "url": conn.get("url"), "auth_kind": kind or ("internal" if "internal" in (s.get("config") or {}) else ""),
            "user_login": "U2M" in kind or (source == "managed" and "internal" not in (s.get("config") or {}))}


async def _list_mcp(x: Ctx, schema_full: str, source: str) -> list[dict]:
    try:
        d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", "/api/2.1/unity-catalog/mcp-services",
                                    query={"parent": f"schemas/{schema_full}", "view": "FULL"}, sp_fallback=True)
    except Exception as e:  # noqa: BLE001
        log.info("mcp services list failed for %s: %s", schema_full, type(e).__name__)
        return []
    return [_svc(s, source=source) for s in (d or {}).get("mcp_services", [])]


async def _list_functions(x: Ctx, catalog: str, schema: str) -> list[dict]:
    try:
        d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", "/api/2.1/unity-catalog/functions",
                                    query={"catalog_name": catalog, "schema_name": schema}, sp_fallback=True)
    except Exception as e:  # noqa: BLE001
        log.info("functions list failed for %s.%s: %s", catalog, schema, type(e).__name__)
        return []
    out = []
    for f in (d or {}).get("functions", []):
        params = [{"name": p.get("name"), "type": p.get("type_text"), "comment": p.get("comment")}
                  for p in ((f.get("input_params") or {}).get("parameters") or [])]
        out.append({"kind": "uc_function", "source": "project", "full_name": f.get("full_name"),
                    "name": f.get("name"), "description": f.get("comment") or "", "params": params,
                    "uc_owner": f.get("owner"), "created_by": f.get("created_by"),
                    "returns": f.get("data_type") or f.get("full_data_type")})
    return out


@router.get("/catalog", operation_id="tools_catalog")
async def catalog(project: str | None = None, x: Ctx = Depends(ctx)):
    """Managed MCP (system.ai) + the project's MCP services + UC functions, merged with registry labels."""
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, x, project, builder=False) if project else None
        reg = {r["full_name"]: r for r in repo.rows((await conn.execute(select(T_REG))).all())}
    tasks = [_list_mcp(x, "system.ai", "managed")]
    if p:
        sch = st.settings.project_schema(p["key"])
        tasks += [_list_mcp(x, f"{st.settings.catalog}.{sch}", "project"),
                  _list_functions(x, st.settings.catalog, sch)]
    groups = await asyncio.gather(*tasks)
    items = [i for g in groups for i in g]
    # risk 원본 = UC tag on the object (managed system.ai services are read-only → "read")
    risks = await asyncio.gather(*(_uc_risk(x, i["kind"], i["full_name"]) if i["source"] != "managed"
                                   else asyncio.sleep(0, result=None) for i in items))
    for i, uc_risk in zip(items, risks):
        r = reg.get(i["full_name"])
        i["risk"] = uc_risk or (r or {}).get("risk") or "read"
        i["risk_source"] = "uc_tag" if uc_risk else ("registry" if (r or {}).get("risk") else "default")
        i["registered_by"] = i.get("created_by") or (r or {}).get("created_by")
        i["label"] = i["name"]
        if i.get("connection") and i.get("user_login"):
            i["login_url"] = sk.workspace_url(f"/explore/connections/{i['connection']}")
    return {"items": items, "project": (p or {}).get("key"),
            "schema": f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}" if p else None,
            "links": {"catalog": sk.workspace_url("/explore/data"),
                      "connections": sk.workspace_url("/explore/connections")}}


@router.get("/mcp/{full_name}/tools", operation_id="tools_mcp_list")
async def mcp_tools(full_name: str, x: Ctx = Depends(ctx)):
    """``tools/list`` of an MCP service as the caller. 401 from the provider → account link needed."""
    if not re.match(r"^[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+\.[a-zA-Z0-9_-]+$", full_name):
        raise Problem(400, "INVALID_NAME", "MCP 서비스 이름은 catalog.schema.name")
    try:
        tools = await asyncio.to_thread(sk.DBX.mcp_tools, x.caller.user_token, _mcp_path(full_name))
    except sk.McpError as e:
        if e.needs_login:
            return {"tools": [], "needs_login": True, "message": str(e)[:300],
                    "login_url": sk.workspace_url(f"/explore/connections/{full_name}"
                                                  if full_name.startswith("system.ai.") else "/explore/connections")}
        raise Problem(502, "MCP_ERROR", "도구 목록을 읽지 못했습니다", str(e)[:300]) from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MCP_ERROR", "도구 목록을 읽지 못했습니다", str(e)[:300]) from e
    tools = classify_tools(tools)
    return {"tools": tools, "needs_login": False,
            "snippet": code_snippet(_mcp_path(full_name), [t["name"] for t in tools if t["default"]],
                                    full_name.split(".")[-1])}


@router.get("/skills/{catalog}/{schema}/tools", operation_id="tools_skills_mcp_list")
async def skills_mcp_tools(catalog: str, schema: str, x: Ctx = Depends(ctx)):
    """Skills MCP of one schema as the caller — only load_skill · get_skill_files are allowlistable."""
    if not (re.match(r"^[a-zA-Z0-9_]+$", catalog) and re.match(r"^[a-zA-Z0-9_]+$", schema)):
        raise Problem(400, "INVALID_NAME", "catalog · schema 이름이 올바르지 않습니다")
    path = f"/ai-gateway/skills/?schema={catalog}.{schema}"
    try:
        tools = await asyncio.to_thread(sk.DBX.mcp_tools, x.caller.user_token, path)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MCP_ERROR", "스킬 도구 목록을 읽지 못했습니다", str(e)[:300]) from e
    return {"tools": classify_tools(tools, skills_mcp=True),
            "snippet": code_snippet(path, list(SKILLS_DEFAULT_TOOLS), "skills")}


@router.get("/functions/{catalog}/{schema}/tools", operation_id="tools_functions_list")
async def function_tools(catalog: str, schema: str, x: Ctx = Depends(ctx)):
    """UC functions exposed as MCP tools (managed MCP for UC functions) as the caller."""
    try:
        tools = await asyncio.to_thread(sk.DBX.mcp_tools, x.caller.user_token, _functions_mcp_path(catalog, schema))
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MCP_ERROR", "함수 도구 목록을 읽지 못했습니다", str(e)[:300]) from e
    return {"tools": classify_tools(tools)}


# ── external MCP: UC connection + MCP service (wizard) ──────────────────────────
class ExternalMcpIn(BaseModel):
    project_key: str
    name: str = Field(description="서비스 이름 (소문자 · 숫자 · 밑줄)")
    url: str = Field(min_length=8, max_length=500)
    auth: str = "bearer"  # bearer | oauth_m2m
    bearer_token: str | None = Field(default=None, repr=False)
    client_id: str | None = None
    client_secret: str | None = Field(default=None, repr=False)
    token_endpoint: str | None = None
    oauth_scope: str | None = None
    description: str = ""
    risk: str = "external"
    include_tools: list[str] = []


def connection_body(name: str, b: ExternalMcpIn) -> dict:
    """UC HTTP connection marked as an MCP connection. Secrets pass through to UC, never stored here."""
    from urllib.parse import urlparse

    u = urlparse(b.url)
    if u.scheme != "https" or not u.hostname:
        raise Problem(400, "INVALID_URL", "https 주소만 등록할 수 있습니다")
    opts: dict[str, str] = {"host": f"https://{u.hostname}", "port": str(u.port or 443),
                            "base_path": u.path or "/", "is_mcp_connection": "true"}
    if b.auth == "bearer":
        if not b.bearer_token:
            raise Problem(400, "TOKEN_REQUIRED", "토큰이 필요합니다")
        opts["bearer_token"] = b.bearer_token
    elif b.auth == "oauth_m2m":
        if not (b.client_id and b.client_secret and b.token_endpoint):
            raise Problem(400, "OAUTH_REQUIRED", "client id · secret · 토큰 주소가 필요합니다")
        opts |= {"client_id": b.client_id, "client_secret": b.client_secret, "token_endpoint": b.token_endpoint,
                 "oauth_scope": b.oauth_scope or ""}
    else:
        raise Problem(400, "AUTH_UNSUPPORTED", "사용자별 로그인(OAuth U2M) 연결은 Databricks 화면에서 만드세요",
                      sk.workspace_url("/explore/connections"))
    return {"name": name, "connection_type": "HTTP", "options": opts,
            "comment": f"Agent Studio external MCP ({b.project_key})"}


@router.post("/external-mcp", status_code=201, operation_id="tools_register_external_mcp")
async def register_external_mcp(body: ExternalMcpIn, x: Ctx = Depends(ctx)):
    """HRN-TOOL-07: project owners or admins register. 과제 스키마 단위 UC 연결 → Unity AI Gateway MCP 서비스
    (``gateway_tools``). 허용 기능은 하나 이상 — 빈 목록은 앞으로 생길 기능까지 모두 열기 때문에 막음."""
    st = get_state()
    if not IDENT.match(body.name):
        raise Problem(400, "INVALID_NAME", "이름은 소문자로 시작, 소문자 · 숫자 · 밑줄 2~41자")
    if body.risk not in sk.RISKS:
        raise Problem(400, "RISK_INVALID", "위험도는 read · write · external 중 하나")
    selectors = gt.normalize_selectors(body.include_tools)
    async with st.engine.connect() as conn:
        p = await _project(conn, x, body.project_key)
    if not (project_roles(x, p) & {"owners", "admin"}):
        raise forbidden("외부 MCP 등록은 과제 오너 · 관리자만 할 수 있습니다")
    sch = st.settings.project_schema(p["key"])
    schema_full = f"{st.settings.catalog}.{sch}"
    full = f"{schema_full}.{body.name}"
    token = x.caller.user_token
    cbody = gt.connection_body(body.name, schema_full, body.url, auth=body.auth, bearer_token=body.bearer_token,
                               client_id=body.client_id, client_secret=body.client_secret,
                               token_endpoint=body.token_endpoint, oauth_scope=body.oauth_scope,
                               comment=f"Agent Studio external MCP ({body.project_key})")
    try:
        await gt.create_connection(token, cbody)
    except Problem as e:
        if e.code != "CONNECTION_EXISTS":
            raise
    await gt.register_mcp_service(token, schema_full, body.name, full, selectors,
                                  comment=body.description or f"external MCP for {p['key']}")
    tagged = await _tag_risk(token, "mcp_service", full, body.risk)
    async with st.engine.begin() as conn:
        exists = (await conn.execute(select(T_REG.c.id).where(T_REG.c.full_name == full))).first()
        if not exists and not tagged:  # fallback only — UC tag is the original
            await conn.execute(T_REG.insert().values(
                id=uuid7(), project_id=p["id"], kind="mcp_service", full_name=full, connection_name=full,
                label=body.name, description=body.description, risk=body.risk, auth="user", status="active",
                created_by=x.email, created_at=repo.now()))
        await audit.record(conn, actor=x.email, action="tool.mcp.register", target_type="mcp_service",
                           target_id=full, project_id=p["id"], detail={"url": body.url, "auth": body.auth,
                                                                       "include_tools": selectors})
    tools: list[dict] = []
    err = None
    try:
        tools = await asyncio.to_thread(sk.DBX.mcp_tools, token, _mcp_path(full))
    except Exception as e:  # noqa: BLE001 — registered, but the server did not answer yet
        err = str(e)[:300]
    return {"full_name": full, "connection": full, "tools": tools, "tools_error": err,
            "links": {"connection": sk.workspace_url(f"/explore/connections/{full}")}}


def _redact(msg: str, b: ExternalMcpIn) -> str:
    for s in (b.bearer_token, b.client_secret):
        if s:
            msg = msg.replace(s, "***")
    return msg


# ── UC function tool (simple form → CREATE FUNCTION) ────────────────────────────
class FnParam(BaseModel):
    name: str
    type: str = "STRING"
    comment: str = ""


class FunctionIn(BaseModel):
    project_key: str
    name: str
    description: str = Field(min_length=1, max_length=1000)
    params: list[FnParam] = Field(default=[], max_length=10)
    returns: str = "STRING"
    body: str = Field(min_length=1, max_length=8000, description="SQL 식 · SELECT 하나 (RETURN 뒤) 또는 Python 함수 본문")
    risk: str = "read"
    language: str = "sql"  # sql | python (T190E2 함수 편집기)
    replace: bool = True  # False = 같은 이름이 있으면 409 (편집기에서 새로 만들 때)
    scope: str = "project"  # me | project | company(→ 관리자 승인 요청)
    args: dict[str, str] = {}  # 시험 호출 값 (try 에서만)


def _sql_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def function_sql(full: str, f: FunctionIn) -> str:
    """Build ``CREATE [OR REPLACE] FUNCTION`` from the form; identifiers and types are allowlisted.
    SQL = one read-only expression (RETURN …), Python = the function body (``LANGUAGE PYTHON AS $$ … $$``)."""
    if not IDENT.match(f.name):
        raise Problem(400, "INVALID_NAME", "함수 이름은 소문자로 시작, 소문자 · 숫자 · 밑줄")
    for p in f.params:
        if not IDENT.match(p.name):
            raise Problem(400, "INVALID_PARAM", f"매개변수 이름이 올바르지 않습니다: {p.name}")
        if p.type.upper() not in SQL_TYPES:
            raise Problem(400, "INVALID_TYPE", f"지원하지 않는 형식: {p.type}")
    if len({p.name for p in f.params}) != len(f.params):
        raise Problem(400, "INVALID_PARAM", "입력 이름이 겹칩니다")
    if f.returns.upper() not in SQL_TYPES:
        raise Problem(400, "INVALID_TYPE", f"지원하지 않는 반환 형식: {f.returns}")
    lang = (f.language or "sql").lower()
    if lang not in ("sql", "python"):
        raise Problem(400, "INVALID_LANGUAGE", "본문 언어는 SQL · Python 중 하나")
    args = ", ".join(f"{p.name} {p.type.upper()} COMMENT {_sql_str(p.comment or p.name)}" for p in f.params)
    head = f"CREATE {'OR REPLACE ' if f.replace else ''}FUNCTION {full}({args}) RETURNS {f.returns.upper()}"
    if lang == "python":
        b = f.body.strip("\n")
        if "$$" in b:
            raise Problem(400, "INVALID_BODY", "Python 본문에 $$ 를 쓸 수 없습니다")
        if not b.strip():
            raise Problem(400, "INVALID_BODY", "Python 본문이 비어 있습니다")
        if not re.search(r"(?m)^\s*return\b", b):
            raise Problem(400, "INVALID_BODY", "Python 본문에 return 이 있어야 합니다 (입력 이름을 변수로 씀)")
        return f"{head} LANGUAGE PYTHON COMMENT {_sql_str(f.description)} AS $$\n{b}\n$$"
    b = f.body.strip().rstrip(";").strip()
    if ";" in b or "--" in b or "/*" in b:
        raise Problem(400, "INVALID_BODY", "본문은 SQL 식 하나만 (세미콜론 · 주석 불가)")
    if re.search(r"(?i)\b(drop|delete|insert|update|merge|alter|grant|revoke|truncate|create)\b", b):
        raise Problem(400, "INVALID_BODY", "본문에는 조회 식만 쓸 수 있습니다")
    expr = f"({b})" if b.lower().startswith("select") else b
    return f"{head} COMMENT {_sql_str(f.description)} RETURN {expr}"


def function_call_sql(full: str, params: list[FnParam], args: dict[str, str]) -> str:
    """시험 호출 — 입력 값은 문자열 리터럴을 형식으로 CAST (빈 값 = NULL)."""
    vals = []
    for p in params:
        v = args.get(p.name)
        vals.append("NULL" if v is None or v == "" else f"CAST({_sql_str(str(v))} AS {p.type.upper()})")
    return f"SELECT CAST({full}({', '.join(vals)}) AS STRING) AS result"


class Sql:
    """SQL Statement Execution with the caller's token (``sql`` scope)."""

    def run(self, token: str | None, warehouse_id: str, statement: str) -> dict:
        w = sk.DBX._user(token)
        r = w.statement_execution.execute_statement(warehouse_id=warehouse_id, statement=statement,
                                                    wait_timeout="50s")
        state = getattr(getattr(r.status, "state", None), "value", None)
        err = getattr(getattr(r.status, "error", None), "message", None)
        return {"state": state, "error": err, "statement_id": r.statement_id}


SQL = Sql()


@router.post("/functions", status_code=201, operation_id="tools_create_function")
async def create_function(body: FunctionIn, x: Ctx = Depends(ctx)):
    st = get_state()
    if body.risk not in sk.RISKS:
        raise Problem(400, "RISK_INVALID", "위험도는 read · write · external 중 하나")
    async with st.engine.connect() as conn:
        p = await _project(conn, x, body.project_key)
    full = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}.{body.name}"
    stmt = function_sql(full, body)
    try:
        r = await asyncio.to_thread(SQL.run, x.caller.user_token, st.settings.warehouse_id, stmt)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "FUNCTION_FAILED", "함수를 만들지 못했습니다", str(e)[:300]) from e
    if r["state"] != "SUCCEEDED":
        err = r.get("error") or r["state"] or ""
        if "already exists" in err.lower() or "ROUTINE_ALREADY_EXISTS" in err:
            raise Problem(409, "FUNCTION_EXISTS", "같은 이름의 함수가 이미 있습니다 — 다른 이름을 쓰거나 편집으로 여세요", err[:300])
        raise Problem(403 if _is_perm(err) else 422, "FUNCTION_FAILED", "함수를 만들지 못했습니다", err[:300])
    tagged = await _tag_risk(x.caller.user_token, "uc_function", full, body.risk)
    scope = body.scope if body.scope in SCOPES else "project"
    await _set_tag(x.caller.user_token, "functions", full, SCOPE_TAG, "project" if scope == "company" else scope)
    req = None
    async with st.engine.begin() as conn:
        exists = (await conn.execute(select(T_REG.c.id).where(T_REG.c.full_name == full))).first()
        if not exists and not tagged:  # fallback only — UC tag is the original
            await conn.execute(T_REG.insert().values(
                id=uuid7(), project_id=p["id"], kind="uc_function", full_name=full, label=body.name,
                description=body.description, risk=body.risk, auth="user", status="active", created_by=x.email,
                created_at=repo.now()))
        await audit.record(conn, actor=x.email, action="tool.function.create", target_type="uc_function",
                           target_id=full, project_id=p["id"],
                           detail={"language": body.language, "replace": body.replace, "sql": stmt[:4000]})
        if scope == "company":
            req = await _scope_request(conn, x, kind="uc_function", full_name=full, project_id=p["id"], risk=body.risk,
                                       reason=body.description)
    return {"full_name": full, "sql": stmt, "risk": body.risk, "scope_request": req,
            "spec": {"kind": "uc_function", "id": tool_id_of(body.name), "function": full, "auth": "user", "risk": body.risk,
                     "approval": attach_rule(body.risk)["approval"], "description": body.description},
            "links": {"function": sk.workspace_url(f"/explore/data/functions/{full.replace('.', '/')}")}}


# ── per-agent allowlist (written into the Spec draft) ───────────────────────────
async def _agent(conn, x: Ctx, agent_id: str) -> tuple[dict, dict]:
    try:
        a = await repo.get_agent(conn, agent_id)
    except Exception as e:  # noqa: BLE001
        raise not_found("에이전트") from e
    if a is None:
        raise not_found("에이전트")
    p = await repo.get_project(conn, a["project_key"])
    require_builder(x, p)
    return a, p


@router.get("/agents/{agent_id}/allowlist", operation_id="tools_agent_allowlist")
async def agent_allowlist(agent_id: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        a, _ = await _agent(conn, x, agent_id)
    tools = ((a.get("draft_spec") or {}).get("spec") or {}).get("tools") or []
    return {"agent_id": agent_id, "tools": tools}


class AllowIn(BaseModel):
    tool_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    kind: str = "mcp_service"  # mcp_service | uc_function
    service: str | None = None  # mcp_service full name
    function: str | None = None  # uc_function full name
    include_tools: list[str] = []
    risk: str = "read"
    approval: str = "none"
    description: str | None = None
    remove: bool = False


def apply_allowlist(spec: dict, b: AllowIn) -> dict:
    """Upsert / remove one tool entry in ``spec.tools`` (pure — unit tested)."""
    spec = json.loads(json.dumps(spec))
    tools: list[dict[str, Any]] = spec.setdefault("spec", {}).setdefault("tools", [])
    tools[:] = [t for t in tools if t.get("id") != b.tool_id]
    if b.remove:
        return spec
    if b.kind == "mcp_service":
        if not b.service:
            raise Problem(400, "SERVICE_REQUIRED", "MCP 서비스를 고르세요")
        if not b.include_tools:
            raise Problem(400, "EMPTY_ALLOWLIST", "허용할 도구를 하나 이상 고르세요 (빈 목록은 오류 — HRN-TOOL-01)")
        blocked = [n for n in b.include_tools if tool_block_reason(n)]
        if blocked:
            raise Problem(400, "TOOL_NOT_ALLOWED", "허용할 수 없는 도구가 있습니다", ", ".join(blocked)[:300])
        entry = {"kind": "mcp_service", "id": b.tool_id, "service": b.service, "include_tools": b.include_tools}
    elif b.kind == "uc_function":
        if not b.function:
            raise Problem(400, "FUNCTION_REQUIRED", "함수를 고르세요")
        entry = {"kind": "uc_function", "id": b.tool_id, "function": b.function}
    else:
        raise Problem(400, "KIND_UNSUPPORTED", "mcp_service · uc_function 만 지원합니다")
    entry |= {"auth": "user", "risk": b.risk if b.risk in sk.RISKS else "read",
              "approval": "ask" if b.approval == "ask" or b.risk in ("write", "external") else "none"}
    if b.description:
        entry["description"] = b.description
    tools.append(entry)
    return spec


def new_spec_errors(before: dict, after: dict) -> list:
    """Spec errors the change introduced (pre-existing draft errors are not blamed on the allowlist)."""
    from agent_spec import validate_spec

    had = {(e.rule, e.message) for e in validate_spec(before).errors} if before else set()
    return [e for e in validate_spec(after).errors if (e.rule, e.message) not in had]


@router.put("/agents/{agent_id}/allowlist", operation_id="tools_set_agent_allowlist")
async def set_agent_allowlist(agent_id: str, body: AllowIn, x: Ctx = Depends(ctx)):
    from agent_spec import validate_spec

    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _agent(conn, x, agent_id)
        before = a.get("draft_spec") or {}
        spec = apply_allowlist(before, body)
        bad = new_spec_errors(before, spec)
        if bad:
            raise Problem(422, "SPEC_INVALID", "이 도구는 이 에이전트에 붙일 수 없습니다", bad[0].message,
                          errors=[e.model_dump() for e in bad])
        await repo.save_draft(conn, agent_id, spec)
        await audit.record(conn, actor=x.email, action="agent.tools.allowlist", target_type="agent",
                           target_id=agent_id, project_id=p["id"],
                           detail={"tool_id": body.tool_id, "remove": body.remove, "include_tools": body.include_tools})
    return {"tools": spec["spec"]["tools"], "validation": validate_spec(spec).model_dump()}


# ── usage ───────────────────────────────────────────────────────────────────────
async def tool_usage(conn, full_name: str) -> list[dict]:
    out = []
    for a in await repo.list_agents(conn):
        for t in ((a.get("draft_spec") or {}).get("spec") or {}).get("tools") or []:
            if full_name in (t.get("service"), t.get("function")):
                out.append({"agent_id": a["id"], "name": a["name"], "display_name": a["display_name"],
                            "project_key": a["project_key"], "tool_id": t.get("id"),
                            "include_tools": t.get("include_tools") or []})
    return out


@router.get("/usage", operation_id="tools_usage")
async def usage(name: str, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        items = await tool_usage(conn, name)
    if not x.is_admin:
        keys = {k for k in (p["key"] for p in (await _my_projects(x)))}
        items = [i for i in items if i["project_key"] in keys]
    return {"items": items}


async def _my_projects(x: Ctx) -> list[dict]:
    async with get_state().engine.connect() as conn:
        return [p for p in await repo.list_projects(conn) if project_roles(x, p)]


# ═══════════════════════════════════════════════════════════════════════════════
# 연결 (T190E) — UC HTTP 연결 · 외부 MCP 목록 · 시험 호출 · 만들기 · HTTP 연결을 함수 도구로 · 공개 범위
# 원본 = UC connection · MCP service · UC function · UC tag. 앱에는 전사 공개 요청 행만 (skills_0002).
# ═══════════════════════════════════════════════════════════════════════════════
SCOPE_TAG = "agent_studio_scope"
SCOPES = ("me", "project", "company")
SCOPE_LABEL = {"me": "나만", "project": "과제 · 팀", "company": "전사"}
RISK_WORD = {"read": "조회", "write": "쓰기", "external": "외부 전송"}
AUTH_LABEL = {"BEARER_TOKEN": "과제 공용 토큰", "OAUTH_M2M": "과제 공용 앱 계정 (OAuth)",
              "OAUTH_U2M_MAPPING": "사용자별 계정 연결 (OAuth)", "OAUTH_U2M": "사용자별 계정 연결 (OAuth)",
              "NONE": "없음 (사내 전용)"}
WRITE_VERB = re.compile(
    r"(?i)(^|[_\-\s.])(create|update|delete|remove|insert|upsert|post|send|write|set|add|upload|put|patch|merge|"
    r"drop|edit|comment|reply|publish|move|archive|assign|close|approve|reject|cancel|invite|share|run|execute|"
    r"trigger|submit|book|order|pay|transfer)([_\-\s.]|$)")
NO_AUTH_PLACEHOLDER = "agent-studio-no-auth"
T_SCOPE = Table(
    "tool_scope_requests", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("kind", Text), Column("full_name", Text),
    Column("project_id", UUID(as_uuid=True)), Column("risk", Text), Column("reason", Text), Column("status", Text),
    Column("requested_by", Text), Column("requested_at", DateTime(timezone=True)), Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)), Column("comment", Text),
    Column("result", __import__("sqlalchemy.dialects.postgresql", fromlist=["JSONB"]).JSONB), schema="skills")


def infer_tool_risk(name: str, description: str = "", *, external: bool = False) -> str:
    """위험도 낱말 셋 (조회 · 쓰기 · 외부 전송) — 이름 · 설명의 동사로 추정. 바깥 서비스에 쓰는 도구 = 외부 전송.
    추정값일 뿐이고, 원본은 UC tag ``agent_studio_risk`` (사람이 바꾼 값이 이김)."""
    writes = bool(WRITE_VERB.search(name or "")) or bool(WRITE_VERB.search((description or "")[:120]))
    if writes:
        return "external" if external else "write"
    return "read"


def attach_rule(risk: str) -> dict:
    """도구 붙이기 승인 (설계 결정, T187J): '나만' 초안엔 바로 · 실행 때 확인 카드 · 공개 · 게시 때 과제 오너 승인."""
    confirm = {"write": "질문한 사람", "external": "과제 오너"}.get(risk)
    return {"attach": "now", "confirm_by": confirm, "approval": "ask" if confirm else "none",
            "publish_approval": "과제 오너" if confirm else None,
            "text": ("초안에 바로 붙여 시험합니다" + (f" — 부를 때마다 확인 카드({confirm}), 과제 · 팀 공개 · 게시 때 과제 오너가 승인"
                                              if confirm else ""))}


def tool_id_of(name: str, taken: set[str] | None = None) -> str:
    """Spec tool id (``^[a-z][a-z0-9_]{1,40}$``) from any display name; suffix _2, _3 … when taken."""
    s = re.sub(r"[^a-z0-9_]+", "_", (name or "").lower()).strip("_")
    s = re.sub(r"_+", "_", s)
    if not s or not s[0].isalpha():
        s = "t_" + s
    s = s[:38].rstrip("_") or "tool"
    if len(s) < 2:
        s += "_t"
    out, n = s, 2
    while taken and out in taken:
        out, n = f"{s[:36]}_{n}", n + 1
    return out


def connection_project(c: dict, schemas: dict[str, str]) -> str | None:
    """Which project owns a UC connection — name prefix ``<과제 스키마>_`` or the studio comment's project key."""
    name = c.get("name") or ""
    parts = (c.get("full_name") or name).split(".")
    for key, sch in schemas.items():
        if name.startswith(sch + "_") or (len(parts) == 3 and parts[1] == sch):
            return key
    m = re.search(r'"project"\s*:\s*"([a-z0-9-]+)"', c.get("comment") or "")
    if m and m.group(1) in schemas:
        return m.group(1)
    m = re.search(r"Agent Studio external MCP \(([a-z0-9-]+)\)", c.get("comment") or "")
    return m.group(1) if m and m.group(1) in schemas else None


def conn_view(c: dict, *, project: str | None, mcp: dict | None = None, functions: list[dict] | None = None) -> dict:
    o = c.get("options") or {}
    cred = c.get("credential_type") or ""
    is_mcp = str(o.get("is_mcp_connection") or "").lower() == "true" or bool(mcp)
    no_auth = cred == "BEARER_TOKEN" and (o.get("auth_header_name") == gt.NO_AUTH_HEADER
                                          or str(c.get("comment") or "").find("no-auth") >= 0)
    cname = c.get("full_name") or c.get("name")  # 과제 스키마 단위 연결 = catalog.schema.name
    auth = "NONE" if no_auth else cred
    disp = None
    m = re.search(r'"display_name"\s*:\s*"([^"]+)"', c.get("comment") or "")
    if m:
        disp = m.group(1)
    return {"name": cname, "display_name": disp or c.get("name"), "kind": "mcp" if is_mcp else "http",
            "kind_label": "MCP 서버" if is_mcp else "HTTP 도구", "host": o.get("host"), "base_path": o.get("base_path") or "/",
            "port": o.get("port"), "auth": auth, "auth_label": AUTH_LABEL.get(auth, auth or "—"),
            "user_login": "U2M" in auth, "owner": c.get("owner"), "project_key": project,
            "comment": re.sub(r"\[agent-studio\].*$", "", c.get("comment") or "").strip(),
            "created_at": c.get("created_at"), "updated_at": c.get("updated_at"),
            "mcp_service": (mcp or {}).get("full_name"), "functions": [f["full_name"] for f in functions or []],
            "login_url": sk.workspace_url(f"/explore/connections/{cname}") if "U2M" in auth else None,
            "uc_url": sk.workspace_url(f"/explore/connections/{cname}"),
            "gateway": gt.route_of({"kind": "mcp_service" if is_mcp else "http", "service": (mcp or {}).get("full_name")})}


def http_function_sql(full: str, conn: str, *, method: str, path: str, params: list["FnParam"], description: str,
                      body_params: bool = False) -> str:
    """UC SQL function that calls a UC HTTP connection (``http_request``) — the External Tool Calling pattern.
    Parameters become query parameters (GET) or a JSON body (POST · PUT · PATCH)."""
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise Problem(400, "INVALID_METHOD", "GET · POST · PUT · PATCH · DELETE 중 하나")
    if not re.match(r"^[A-Za-z0-9_/{}.\-~%]*$", path or ""):
        raise Problem(400, "INVALID_PATH", "경로에는 영문 · 숫자 · / - _ . ~ % 만 씁니다 (질의 문자열은 매개변수로)")
    if not re.match(r"^[a-zA-Z0-9_\-]+$", conn):
        raise Problem(400, "INVALID_CONNECTION", "연결 이름이 올바르지 않습니다")
    for p in params:
        if not IDENT.match(p.name):
            raise Problem(400, "INVALID_PARAM", f"매개변수 이름이 올바르지 않습니다: {p.name}")
        if p.type.upper() not in SQL_TYPES:
            raise Problem(400, "INVALID_TYPE", f"지원하지 않는 형식: {p.type}")
    args = ", ".join(f"{p.name} {p.type.upper()} COMMENT {_sql_str(p.comment or p.name)}" for p in params)
    kv = ", ".join(f"{_sql_str(p.name)}, CAST({p.name} AS STRING)" for p in params)
    call = f"conn => {_sql_str(conn)}, method => {_sql_str(method)}, path => {_sql_str(path or '')}"
    if params and (body_params or method != "GET"):
        call += f", json => to_json(map({kv}))"
    elif params:
        call += f", params => map({kv})"
    return (f"CREATE OR REPLACE FUNCTION {full}({args}) RETURNS STRING COMMENT {_sql_str(description)} "
            f"RETURN (SELECT http_request({call}).text)")


def probe_reason(code: int | None, err: str | None = None) -> str:
    """시험 호출 실패 이유 (쉬운 말)."""
    if code in (401, 403):
        return "이 주소는 인증을 요구하거나 넣은 토큰이 맞지 않습니다 — 인증을 확인하세요"
    if code == 404:
        return "주소 경로가 없습니다 — API 문서의 경로 · 버전을 확인하세요"
    if code and code >= 500:
        return "상대 서버 오류입니다 — 잠시 뒤 다시 시험하세요"
    if err and ("timed out" in err.lower() or "timeout" in err.lower()):
        return "응답이 없습니다 — 주소 · 사내망 허용 여부를 확인하세요"
    if err:
        return "연결하지 못했습니다 — 주소를 확인하세요"
    return ""


async def _my_schemas(conn, x: Ctx, project: str | None) -> dict[str, str]:
    st = get_state()
    ps = [p for p in await repo.list_projects(conn) if p["status"] == "active" and (x.is_admin or project_roles(x, p))]
    if project:
        ps = [p for p in ps if p["key"] == project]
    return {p["key"]: st.settings.project_schema(p["key"]) for p in ps}


async def _uc_connections(x: Ctx, max_pages: int = 10) -> list[dict]:
    out: list[dict] = []
    token = None
    for _ in range(max_pages):
        q = {"max_results": 1000, **({"page_token": token} if token else {})}
        try:
            d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", "/api/2.1/unity-catalog/connections",
                                        query=q, sp_fallback=True)
        except Exception as e:  # noqa: BLE001
            log.info("connections list failed: %s", type(e).__name__)
            break
        out += [c for c in (d or {}).get("connections", []) if c.get("connection_type") == "HTTP"]
        token = (d or {}).get("next_page_token")
        if not token:
            break
    return out


def project_of_conn_name(name: str, schemas: dict[str, str]) -> str | None:
    return connection_project({"name": name}, schemas)


async def _uc_tag(x: Ctx, et: str, full: str, key: str) -> str | None:
    try:
        d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET",
                                    f"/api/2.1/unity-catalog/entity-tag-assignments/{et}/{full}/tags", sp_fallback=True)
    except Exception:  # noqa: BLE001
        return None
    for t in (d or {}).get("tag_assignments") or []:
        if t.get("tag_key") == key:
            return t.get("tag_value")
    return None


async def _set_tag(token: str | None, et: str, full: str, key: str, value: str) -> bool:
    body = {"entity_type": et, "entity_name": full, "tag_key": key, "tag_value": value}
    try:
        await asyncio.to_thread(sk.DBX.do, token, "POST", "/api/2.1/unity-catalog/entity-tag-assignments", body=body)
        return True
    except Exception as e:  # noqa: BLE001
        if "exist" in str(e).lower():
            try:
                await asyncio.to_thread(sk.DBX.do, token, "PATCH",
                                        f"/api/2.1/unity-catalog/entity-tag-assignments/{et}/{full}/tags/{key}",
                                        query={"update_mask": "tag_value"}, body=body)
                return True
            except Exception as e2:  # noqa: BLE001
                log.warning("tag %s update failed on %s: %s", key, full, e2)
                return False
        log.warning("tag %s failed on %s: %s", key, full, e)
        return False


async def list_connections(x: Ctx, project: str | None = None) -> list[dict]:
    st = get_state()
    async with st.engine.connect() as conn:
        schemas = await _my_schemas(conn, x, project)
    conns, scoped = await asyncio.gather(_uc_connections(x), _schema_connections(x, schemas))
    mine = [(c, connection_project(c, schemas)) for c in conns]
    mine = [(c, k) for c, k in mine if k] + scoped
    used = sorted({schemas[k] for _, k in mine})  # only schemas that own a connection (admins see ~170 projects)
    by_conn: dict[str, dict] = {}
    fns_by_conn: dict[str, list[dict]] = {}
    lists = await asyncio.gather(*[_list_mcp(x, f"{st.settings.catalog}.{s}", "project") for s in used],
                                 *[_list_functions_full(x, st.settings.catalog, s) for s in used])
    n = len(used)
    for svc in (i for g in lists[:n] for i in g):
        if svc.get("connection"):
            by_conn[svc["connection"]] = svc
    for f in (i for g in lists[n:] for i in g):
        for c, _ in mine:
            if f"'{c['name']}'" in (f.get("definition") or ""):
                fns_by_conn.setdefault(c.get("full_name") or c["name"], []).append(f)
    async with st.engine.connect() as conn:
        agents_ = await repo.list_agents(conn)
    out = []
    for c, k in mine:
        cn = c.get("full_name") or c["name"]
        v = conn_view(c, project=k, mcp=by_conn.get(cn), functions=fns_by_conn.get(cn))
        targets = {v["mcp_service"], *v["functions"]} - {None}
        users = [a for a in agents_ if any(t.get("service") in targets or t.get("function") in targets
                                           for t in ((a.get("draft_spec") or {}).get("spec") or {}).get("tools") or [])]
        v["used_by"] = [{"agent_id": str(a["id"]), "name": a["display_name"] or a["name"], "project_key": a["project_key"]}
                        for a in users]
        out.append(v)
    return sorted(out, key=lambda v: (v["project_key"] or "", v["display_name"]))


async def _schema_connections(x: Ctx, schemas: dict[str, str]) -> list[tuple[dict, str]]:
    """과제 스키마 단위 UC 연결 (새 MCP 연결) — 메타스토어 목록에 안 나와 스키마마다 ``parent`` 로 읽음."""
    cat = get_state().settings.catalog
    sem = asyncio.Semaphore(16)

    async def one(key: str, sch: str) -> list[tuple[dict, str]]:
        async with sem:
            try:
                d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", "/api/2.1/unity-catalog/connections",
                                            query={"parent": f"schemas/{cat}.{sch}"}, sp_fallback=True)
            except Exception:  # noqa: BLE001
                return []
        return [(c, key) for c in (d or {}).get("connections") or [] if c.get("connection_type") == "HTTP"
                and "." in (c.get("full_name") or "")]
    return [i for g in await asyncio.gather(*[one(k, s_) for k, s_ in schemas.items()]) for i in g]


async def _list_functions_full(x: Ctx, catalog: str, schema: str) -> list[dict]:
    try:
        d = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", "/api/2.1/unity-catalog/functions",
                                    query={"catalog_name": catalog, "schema_name": schema}, sp_fallback=True)
    except Exception:  # noqa: BLE001
        return []
    return [{"full_name": f.get("full_name"), "name": f.get("name"), "definition": f.get("routine_definition") or "",
             "description": f.get("comment") or ""} for f in (d or {}).get("functions", [])]


async def _one_connection(x: Ctx, name: str) -> dict:
    async with get_state().engine.connect() as conn:
        schemas = await _my_schemas(conn, x, None)
    key = project_of_conn_name(name, schemas)
    items = [c for c in await list_connections(x, key) if c["name"] == name] if key else []
    if not items:  # not named after a project → full scan (comment-tagged connections)
        items = [c for c in await list_connections(x) if c["name"] == name]
    if not items:
        raise not_found("연결")
    return items[0]


@router.get("/connections", operation_id="tools_connections")
async def connections(project: str | None = None, x: Ctx = Depends(ctx)):
    """내 과제의 UC HTTP 연결 (HTTP 도구 · 외부 MCP) — 원본 UC, 쓰는 에이전트는 초안 Spec 에서 셈."""
    items = await list_connections(x, project)
    return {"items": items, "links": {"connections": sk.workspace_url("/explore/connections")}}


@router.get("/connections/{name}", operation_id="tools_connection")
async def connection_detail(name: str, x: Ctx = Depends(ctx)):
    c = await _one_connection(x, name)
    async with get_state().engine.connect() as conn:
        rows_ = repo.rows((await conn.execute(select(T_AUDIT_EV).where(T_AUDIT_EV.c.target_id.in_(
            [name, c.get("mcp_service") or "", *c["functions"]])).order_by(T_AUDIT_EV.c.at.desc()).limit(50))).all())
    full = c.get("mcp_service")
    c["risk"] = (await _uc_risk(x, "mcp_service", full)) if full else None
    c["scope"] = (await _uc_tag(x, "mcp-services", full, SCOPE_TAG)) if full else None
    c["public"] = await public_state(full or name)
    if c["public"]:
        c["scope"] = "company"
    c["audit"] = [{"at": r["at"], "actor": r["actor"], "action": r["action"], "detail": r["detail"]} for r in rows_]
    return c


class ProbeIn(BaseModel):
    kind: str = "mcp"  # mcp | http
    url: str = Field(min_length=8, max_length=500)
    auth: str = "bearer"  # bearer | none
    bearer_token: str | None = Field(default=None, repr=False)


def _probe(b: ProbeIn) -> dict:
    import time

    import httpx
    from urllib.parse import urlparse

    u = urlparse(b.url)
    if u.scheme != "https" or not u.hostname:
        raise Problem(400, "INVALID_URL", "https:// 로 시작하는 주소만 등록할 수 있습니다")
    h = {"Authorization": f"Bearer {b.bearer_token}"} if b.auth == "bearer" and b.bearer_token else {}
    t0 = time.time()
    if b.kind == "mcp":
        try:
            tools = sk.mcp_list_tools(b.url, h, timeout=20)
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            code = int(m.group(1)) if (m := re.search(r"HTTP (\d{3})", msg)) else None
            return {"ok": False, "code": code, "ms": int((time.time() - t0) * 1000), "reason": probe_reason(code, msg),
                    "request": f"POST {b.url}\n{{ \"method\": \"initialize\" }} → tools/list", "response": msg[:300]}
        for t in tools:
            t["risk"] = infer_tool_risk(t["name"], t.get("description") or "", external=True)
            t["risk_label"] = RISK_WORD[t["risk"]]
            t["blocked"] = tool_block_reason(t["name"])
        return {"ok": True, "code": 200, "ms": int((time.time() - t0) * 1000), "tools": tools,
                "request": f"POST {b.url}\n{{ \"method\": \"tools/list\" }}",
                "response": json.dumps({"tools": [t["name"] for t in tools]}, ensure_ascii=False)[:600]}
    try:
        r = httpx.get(b.url, headers=h, timeout=20, follow_redirects=False)
        code, body = r.status_code, r.text[:600]
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "code": None, "ms": int((time.time() - t0) * 1000), "reason": probe_reason(None, str(e)),
                "request": f"GET {b.url}", "response": str(e)[:300]}
    return {"ok": code < 400, "code": code, "ms": int((time.time() - t0) * 1000), "reason": probe_reason(code),
            "request": f"GET {b.url}", "response": body}


@router.post("/connections/probe", operation_id="tools_connection_probe")
async def connection_probe(body: ProbeIn, x: Ctx = Depends(ctx)):
    """등록 전 시험 호출 — 넣은 주소 · 인증으로 한 번 부름 (토큰은 저장하지 않음). MCP 면 기능 목록 + 위험도 추정."""
    out = await asyncio.to_thread(_probe, body)
    if body.auth == "none":
        from urllib.parse import urlparse

        out["no_auth"] = no_auth_rule(is_admin=x.is_admin, host=urlparse(body.url).hostname, allowed=await allowed_domains())
    if body.bearer_token:
        out = json.loads(json.dumps(out).replace(body.bearer_token, "***"))
    return out


class ConnectionIn(BaseModel):
    project_key: str
    kind: str = "mcp"  # mcp | http
    name: str = Field(description="이름 (소문자 · 숫자 · 밑줄) — UC 연결 이름 = <과제 스키마>_<이름>")
    display_name: str | None = Field(default=None, max_length=80)
    description: str = Field(default="", max_length=1000)
    url: str = Field(min_length=8, max_length=500)
    auth: str = "bearer"  # bearer (과제 공용 토큰 — 과제 오너) | none (사내 전용) | oauth_m2m (과제 오너)
    bearer_token: str | None = Field(default=None, repr=False)
    client_id: str | None = None
    client_secret: str | None = Field(default=None, repr=False)
    token_endpoint: str | None = None
    oauth_scope: str | None = None
    include_tools: list[str] = []  # MCP: 허용할 기능 (빈 = 전부)
    risk: str | None = None  # 없으면 고른 기능에서 추정
    scope: str = "project"  # me | project | company(→ 관리자 승인 요청)


def new_connection_body(conn_name: str, b: ConnectionIn) -> dict:
    """UC HTTP connection body. Secrets pass through to UC only. 'none' = 사내 전용 주소 (placeholder token)."""
    from urllib.parse import urlparse

    u = urlparse(b.url)
    if u.scheme != "https" or not u.hostname:
        raise Problem(400, "INVALID_URL", "https:// 로 시작하는 주소만 등록할 수 있습니다")
    opts: dict[str, str] = {"host": f"https://{u.hostname}", "port": str(u.port or 443), "base_path": u.path or "/"}
    if b.kind == "mcp":
        opts["is_mcp_connection"] = "true"
    if b.auth == "bearer":
        if not b.bearer_token:
            raise Problem(400, "TOKEN_REQUIRED", "토큰을 넣으세요")
        opts["bearer_token"] = b.bearer_token
    elif b.auth == "none":  # 자리표시 값을 Authorization 으로 보내면 공개 서버가 거절 → 쓰지 않는 머리글로 (T192 실측)
        opts |= {"bearer_token": NO_AUTH_PLACEHOLDER, "auth_header_name": gt.NO_AUTH_HEADER}
    elif b.auth == "oauth_m2m":
        if not (b.client_id and b.client_secret and b.token_endpoint):
            raise Problem(400, "OAUTH_REQUIRED", "client id · secret · 토큰 주소가 필요합니다")
        opts |= {"client_id": b.client_id, "client_secret": b.client_secret, "token_endpoint": b.token_endpoint,
                 "oauth_scope": b.oauth_scope or ""}
    else:
        raise Problem(400, "AUTH_UNSUPPORTED", "사용자별 계정 연결(OAuth)은 Databricks 연결 화면에서 만듭니다",
                      sk.workspace_url("/explore/connections"))
    meta = {"display_name": b.display_name or b.name, "project": b.project_key, "kind": b.kind,
            **({"auth": "no-auth"} if b.auth == "none" else {})}
    return {"name": conn_name, "connection_type": "HTTP", "options": opts,
            "comment": f"{b.description[:400]} [agent-studio] {json.dumps(meta, ensure_ascii=False)}".strip()}


def connection_role_need(auth: str) -> str:
    """과제 공용 자격 증명(토큰 · 앱 계정) = 과제 오너만, 사내 전용(인증 없음) = 만드는 사람 이상."""
    return "owners" if auth in ("bearer", "oauth_m2m") else "developers"


@router.post("/connections", status_code=201, operation_id="tools_connection_create")
async def connection_create(body: ConnectionIn, x: Ctx = Depends(ctx)):
    """새 연결 — UC HTTP 연결 (+ MCP 면 MCP 서비스 · 허용 기능) 을 사용자 권한으로. 전사 공개는 관리자 승인 요청."""
    st = get_state()
    if not IDENT.match(body.name):
        raise Problem(400, "INVALID_NAME", "이름은 영문 소문자로 시작, 소문자 · 숫자 · 밑줄 2~41자")
    if body.kind not in ("mcp", "http") or body.scope not in SCOPES:
        raise Problem(400, "INVALID_KIND", "종류는 mcp · http, 공개 범위는 me · project · company")
    async with st.engine.connect() as conn:
        p = await _project(conn, x, body.project_key)
    if body.auth == "none":
        from urllib.parse import urlparse

        rule = no_auth_rule(is_admin=x.is_admin, host=urlparse(body.url).hostname, allowed=await allowed_domains())
        if not rule["allowed"]:
            raise Problem(403, "NO_AUTH_DOMAIN", "인증 없이 연결할 수 없는 주소입니다", rule["reason"] or "",
                          domains=rule["domains"], admin_only=rule["admin_only"])
    need = connection_role_need(body.auth)
    if need == "owners" and not (project_roles(x, p) & {"owners", "admin"}):
        raise forbidden("과제 공용 토큰 · 앱 계정은 그 과제 오너만 등록합니다 — 인증을 '없음' 으로 하거나 과제 오너에게 요청하세요")
    sch = st.settings.project_schema(p["key"])
    schema_full = f"{st.settings.catalog}.{sch}"
    token = x.caller.user_token
    selectors: list[str] = []
    if body.kind == "mcp":  # 과제 스키마 단위 연결 + Gateway MCP 서비스 (docs/gateway-tools-mapping.md) · 빈 허용 목록 = 모든 기능 → 막음
        selectors = gt.normalize_selectors(body.include_tools)
        conn_name = f"{schema_full}.{body.name}"
        meta = json.loads(new_connection_body(conn_name, body)["comment"].split("[agent-studio]", 1)[1])
        cbody = gt.connection_body(body.name, schema_full, body.url, auth=body.auth, bearer_token=body.bearer_token,
                                   client_id=body.client_id, client_secret=body.client_secret,
                                   token_endpoint=body.token_endpoint, oauth_scope=body.oauth_scope,
                                   comment=f"{body.description[:400]} [agent-studio] {json.dumps(meta, ensure_ascii=False)}".strip())
    else:  # HTTP = http_request 함수 도구가 부르는 메타스토어 연결 (Gateway 밖 — 한계 9.7)
        conn_name = f"{sch}_{body.name}"[:60]
        cbody = new_connection_body(conn_name, body)
    try:
        await asyncio.to_thread(sk.DBX.do, token, "POST", "/api/2.1/unity-catalog/connections", body=cbody)
    except Exception as e:  # noqa: BLE001
        msg = _redact_any(str(e), body.bearer_token, body.client_secret)
        if "already exists" in msg.lower():
            raise Problem(409, "CONNECTION_EXISTS", "같은 이름의 연결이 이미 있습니다 — 다른 이름을 쓰세요") from e
        if _is_perm(msg):
            raise Problem(403, "UC_PERMISSION", "연결을 만들 권한이 없습니다 (UC CREATE CONNECTION) — 관리자에게 요청하세요",
                          msg[:300]) from e
        raise Problem(502, "CONNECTION_FAILED", "연결을 만들지 못했습니다", msg[:300]) from e
    full, tools = None, []
    risk = body.risk if body.risk in sk.RISKS else None
    if body.kind == "mcp":
        full = f"{schema_full}.{body.name}"
        try:
            await gt.register_mcp_service(token, schema_full, body.name, conn_name, selectors,
                                          comment=body.description or (body.display_name or body.name))
        except Problem as e:
            try:  # roll back the connection this request just made (nothing else uses it yet)
                await asyncio.to_thread(sk.DBX.do, token, "DELETE", f"/api/2.1/unity-catalog/connections/{conn_name}")
            except Exception:  # noqa: BLE001
                log.warning("rollback of connection %s failed", conn_name)
            raise Problem(e.status, e.code, e.title + " — 연결은 되돌렸습니다", _redact_any(e.detail, body.bearer_token, body.client_secret)) from e
        try:
            tools = await asyncio.to_thread(sk.DBX.mcp_tools, token, _mcp_path(full))
        except Exception:  # noqa: BLE001 — registered; the gateway may need a moment
            tools = []
        if risk is None:
            picked = [t for t in tools if gt.selector_allows(selectors, t["name"])]
            rs = {infer_tool_risk(t["name"], t.get("description") or "", external=True) for t in picked}
            risk = "external" if "external" in rs else "write" if "write" in rs else "read"
        await _tag_risk(token, "mcp_service", full, risk)
        await _set_tag(token, "mcp-services", full, SCOPE_TAG, "project" if body.scope == "company" else body.scope)
    req = None
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="tool.connection.create", target_type="connection",
                           target_id=conn_name, project_id=p["id"],
                           detail={"kind": body.kind, "host": cbody["options"]["host"], "auth": body.auth,
                                   "mcp_service": full, "include_tools": selectors, "scope": body.scope})
        if body.scope == "company":
            req = await _scope_request(conn, x, kind="mcp_service" if full else "connection",
                                       full_name=full or conn_name, project_id=p["id"], risk=risk or "read",
                                       reason=body.description)
    return {"connection": conn_name, "mcp_service": full, "tools": tools, "risk": risk,
            "scope": body.scope if body.scope != "company" else "project", "scope_request": req,
            "links": {"connection": sk.workspace_url(f"/explore/connections/{conn_name}")}}


def _redact_any(msg: str, *secrets: str | None) -> str:
    for s in secrets:
        if s:
            msg = msg.replace(s, "***")
    return msg


def _is_perm(msg: str) -> bool:
    m = msg.lower()
    return any(k in m for k in ("permission", "forbidden", "not authorized", "403", "privilege"))


class ConnTestIn(BaseModel):
    path: str = ""
    params: dict[str, str] = {}
    method: str = "GET"
    tool: str | None = None  # MCP: 이 기능을 한 번 불러 봄 (tools/call, Unity AI Gateway · 내 권한)
    arguments: dict[str, Any] = {}


def mcp_call(url: str, token: str | None, tool: str, arguments: dict, timeout: float = 60.0) -> dict:
    """Gateway MCP 서비스에 tools/call 한 번 (initialize → initialized → tools/call). → {status, result | error}."""
    import httpx

    h = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    def post(body: dict, sid: str | None):
        return httpx.post(url, headers=dict(h, **({"Mcp-Session-Id": sid} if sid else {})), json=body, timeout=timeout)

    r = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                          "clientInfo": {"name": "agent-studio-shell", "version": "0.1"}}}, None)
    if r.status_code >= 400:
        return {"status": r.status_code, "error": r.text[:300]}
    sid = r.headers.get("mcp-session-id")
    post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, sid)
    r = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}, sid)
    if r.status_code >= 400:
        return {"status": r.status_code, "error": r.text[:300]}
    msg = sk._rpc_json(r)
    if "error" in msg:
        return {"status": r.status_code, "error": str((msg.get("error") or {}).get("message") or msg["error"])[:300]}
    res = msg.get("result") or {}
    text = "\n".join(c.get("text", "") for c in res.get("content") or [] if isinstance(c, dict))
    return {"status": r.status_code, "is_error": bool(res.get("isError")), "text": text[:1500]}


@router.post("/connections/{name}/test", operation_id="tools_connection_test")
async def connection_test(name: str, body: ConnTestIn, x: Ctx = Depends(ctx)):
    """등록된 연결을 내 권한으로 불러 봄 — HTTP 는 ``http_request``(SQL), MCP 는 Unity AI Gateway tools/list."""
    import time

    st = get_state()
    c = await _one_connection(x, name)
    t0 = time.time()
    if c["kind"] == "mcp" and c.get("mcp_service") and body.tool:
        if not x.caller.user_token:
            raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
        r = await asyncio.to_thread(mcp_call, sk._host() + gt.mcp_path(c["mcp_service"]), x.caller.user_token, body.tool,
                                    body.arguments)
        ok = r["status"] < 400 and not r.get("error") and not r.get("is_error")
        reason = "" if ok else (r["status"] != 200 and gt.STATUS_WORD.get(r["status"])) or ("기능이 오류를 돌려줬습니다" if r.get("is_error") else "부르지 못했습니다")
        return {"ok": ok, "code": r["status"], "ms": int((time.time() - t0) * 1000), "via": "Unity AI Gateway (tools/call)",
                "reason": reason, "response": r.get("text") or r.get("error") or ""}
    if c["kind"] == "mcp" and c.get("mcp_service"):
        try:
            tools = await asyncio.to_thread(sk.DBX.mcp_tools, x.caller.user_token, _mcp_path(c["mcp_service"]))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "ms": int((time.time() - t0) * 1000), "reason": "기능 목록을 읽지 못했습니다",
                    "response": str(e)[:300], "needs_login": isinstance(e, sk.McpError) and e.needs_login}
        return {"ok": True, "ms": int((time.time() - t0) * 1000), "via": "Unity AI Gateway",
                "tools": classify_tools(tools), "response": json.dumps({"tools": [t["name"] for t in tools]})[:600]}
    if not re.match(r"^[A-Za-z0-9_/{}.\-~%]*$", body.path) or body.method not in ("GET", "POST"):
        raise Problem(400, "INVALID_PATH", "경로 · 방식이 올바르지 않습니다")
    kv = ", ".join(f"{_sql_str(k)}, {_sql_str(v)}" for k, v in body.params.items() if IDENT.match(k) or re.match(r"^[a-zA-Z0-9_]+$", k))
    stmt = (f"SELECT r.status_code AS code, substr(r.text, 1, 1500) AS body FROM (SELECT http_request(conn => {_sql_str(name)}, "
            f"method => {_sql_str(body.method)}, path => {_sql_str(body.path)}" + (f", params => map({kv})" if kv else "") + ") AS r)")
    try:
        r = await asyncio.to_thread(SQL.query, x.caller.user_token, st.settings.warehouse_id, stmt)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "reason": "부르지 못했습니다", "response": str(e)[:300]}
    if r.get("error") or not r.get("rows"):
        err = r.get("error") or ""
        reason = "이 연결을 쓸 권한이 없습니다 (USE CONNECTION)" if _is_perm(err) else "부르지 못했습니다"
        return {"ok": False, "ms": int((time.time() - t0) * 1000), "reason": reason, "response": err[:300]}
    code, text_ = r["rows"][0][0], r["rows"][0][1]
    code_i = int(code) if str(code).isdigit() else None
    return {"ok": bool(code_i and code_i < 400), "code": code_i, "ms": int((time.time() - t0) * 1000),
            "via": "http_request (SQL)", "reason": probe_reason(code_i) if code_i and code_i >= 400 else "",
            "response": text_}


def _sql_query(self, token: str | None, warehouse_id: str, statement: str) -> dict:
    w = sk.DBX._user(token)
    r = w.statement_execution.execute_statement(warehouse_id=warehouse_id, statement=statement, wait_timeout="50s")
    state = getattr(getattr(r.status, "state", None), "value", None)
    err = getattr(getattr(r.status, "error", None), "message", None)
    rows_ = (r.result.data_array if r.result and r.result.data_array else []) if state == "SUCCEEDED" else []
    return {"state": state, "error": err, "rows": rows_}


Sql.query = _sql_query  # type: ignore[attr-defined]


class HttpFunctionIn(BaseModel):
    project_key: str
    connection: str
    name: str
    description: str = Field(min_length=1, max_length=1000)
    method: str = "GET"
    path: str = ""
    params: list[FnParam] = Field(default=[], max_length=10)
    risk: str | None = None
    scope: str = "project"


@router.post("/http-functions", status_code=201, operation_id="tools_http_function_create")
async def http_function_create(body: HttpFunctionIn, x: Ctx = Depends(ctx)):
    """HTTP 연결 → 에이전트가 부르는 함수 도구 (UC SQL 함수 안에서 ``http_request``). 사용자 권한으로 만듦."""
    st = get_state()
    if not IDENT.match(body.name):
        raise Problem(400, "INVALID_NAME", "함수 이름은 영문 소문자로 시작, 소문자 · 숫자 · 밑줄")
    async with st.engine.connect() as conn:
        p = await _project(conn, x, body.project_key)
    sch = st.settings.project_schema(p["key"])
    if not body.connection.startswith(sch + "_"):
        raise forbidden("이 과제의 연결만 함수 도구로 만들 수 있습니다")
    full = f"{st.settings.catalog}.{sch}.{body.name}"
    stmt = http_function_sql(full, body.connection, method=body.method.upper(), path=body.path, params=body.params,
                             description=body.description)
    try:
        r = await asyncio.to_thread(SQL.run, x.caller.user_token, st.settings.warehouse_id, stmt)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "FUNCTION_FAILED", "함수를 만들지 못했습니다", str(e)[:300]) from e
    if r["state"] != "SUCCEEDED":
        raise Problem(403 if _is_perm(r.get("error") or "") else 422, "FUNCTION_FAILED", "함수를 만들지 못했습니다",
                      (r.get("error") or r["state"] or "")[:300])
    risk = body.risk if body.risk in sk.RISKS else ("external" if body.method.upper() != "GET" else "read")
    await _tag_risk(x.caller.user_token, "uc_function", full, risk)
    await _set_tag(x.caller.user_token, "functions", full, SCOPE_TAG, "project" if body.scope == "company" else body.scope)
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="tool.function.http", target_type="uc_function", target_id=full,
                           project_id=p["id"], detail={"connection": body.connection, "method": body.method, "path": body.path})
        req = None
        if body.scope == "company":
            req = await _scope_request(conn, x, kind="uc_function", full_name=full, project_id=p["id"], risk=risk,
                                       reason=body.description)
    return {"full_name": full, "sql": stmt, "risk": risk, "scope_request": req,
            "spec": {"kind": "uc_function", "id": tool_id_of(body.name), "function": full, "auth": "user", "risk": risk,
                     "approval": attach_rule(risk)["approval"], "description": body.description},
            "links": {"function": sk.workspace_url(f"/explore/data/functions/{full.replace('.', '/')}")}}


# ── 공개 범위 · 전사 공개 승인 ─────────────────────────────────────────────────────
from platform_core.schema import audit_events as T_AUDIT_EV  # noqa: E402

SCOPE_ET = {"mcp_service": "mcp-services", "uc_function": "functions"}
GRANT_PRIV = {"mcp_service": ("mcp_service", "EXECUTE"), "uc_function": ("function", "EXECUTE"),
              "connection": ("connection", "USE_CONNECTION")}


async def _scope_request(conn, x: Ctx, *, kind: str, full_name: str, project_id, risk: str, reason: str) -> dict:
    open_ = (await conn.execute(select(T_SCOPE.c.id).where(
        (T_SCOPE.c.kind == kind) & (T_SCOPE.c.full_name == full_name) & (T_SCOPE.c.status == "pending")))).first()
    if open_:
        return {"id": str(open_[0]), "status": "pending"}
    rid = uuid7()
    await conn.execute(T_SCOPE.insert().values(id=rid, kind=kind, full_name=full_name, project_id=project_id, risk=risk,
                                               reason=(reason or "")[:500], status="pending", requested_by=x.email,
                                               requested_at=repo.now(), result={}))
    await audit.record(conn, actor=x.email, action="tool.scope.request", target_type=kind, target_id=full_name,
                       project_id=project_id, detail={"scope": "company", "risk": risk})
    return {"id": str(rid), "status": "pending", "approver": "플랫폼 관리자"}


class ScopeIn(BaseModel):
    kind: str  # mcp_service | uc_function | connection
    full_name: str
    project_key: str
    scope: str  # me | project | company
    reason: str = ""


@router.put("/scope", operation_id="tools_set_scope")
async def set_scope(body: ScopeIn, x: Ctx = Depends(ctx)):
    """공개 범위 — 나만 · 과제 = 바로 (UC tag), 전사 = 관리자 승인 요청."""
    st = get_state()
    if body.scope not in SCOPES or body.kind not in GRANT_PRIV:
        raise Problem(400, "INVALID_SCOPE", "공개 범위는 me · project · company")
    async with st.engine.connect() as conn:
        p = await _project(conn, x, body.project_key)
    sch = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}"
    if not (body.full_name.startswith(sch + ".") or body.full_name.startswith(st.settings.project_schema(p["key"]) + "_")):
        raise forbidden("이 과제의 도구 · 연결만 바꿀 수 있습니다")
    if body.kind == "connection" and await _is_mcp_connection(x, body.full_name):
        raise Problem(400, "MCP_VIA_SERVICE", "MCP 연결은 MCP 서비스로 공개합니다 — 연결 사용 권한(USE CONNECTION)은 허용 기능 · 정책을 건너뜁니다")
    if body.scope == "company":
        risk = (await _uc_risk(x, body.kind, body.full_name)) or "read"
        async with st.engine.begin() as conn:
            req = await _scope_request(conn, x, kind=body.kind, full_name=body.full_name, project_id=p["id"], risk=risk,
                                       reason=body.reason)
        return {"scope": None, "scope_request": req}
    revoked = None
    if await public_state(body.full_name):  # 전사 공개를 좁히면 = 공개 내리기 (승인 때 더한 권한만 뺌)
        revoked = (await revoke_public(x, body.kind, body.full_name, body.reason or f"범위 → {SCOPE_LABEL[body.scope]}"))["revoked"]
    ok = await _set_tag(x.caller.user_token, SCOPE_ET[body.kind], body.full_name, SCOPE_TAG, body.scope) \
        if body.kind in SCOPE_ET else True
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="tool.scope.set", target_type=body.kind, target_id=body.full_name,
                           project_id=p["id"], detail={"scope": body.scope, "tagged": ok, "revoked": bool(revoked)})
    return {"scope": body.scope, "tagged": ok, "revoked": revoked}


@router.get("/scope-requests", operation_id="tools_scope_requests")
async def scope_requests(status: str = "pending", x: Ctx = Depends(ctx)):
    """전사 공개 요청 — 관리자는 모두, 그 밖은 내가 요청한 것만."""
    q = select(T_SCOPE).order_by(T_SCOPE.c.requested_at.desc()).limit(200)
    if status != "all":
        q = q.where(T_SCOPE.c.status == status)
    if not x.is_admin:
        q = q.where(T_SCOPE.c.requested_by == x.email)
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(q)).all())
    for i in items:
        i["risk_label"] = RISK_WORD.get(i["risk"], i["risk"])
        i["kind_label"] = {"mcp_service": "MCP 서버", "uc_function": "함수 도구", "connection": "HTTP 연결"}[i["kind"]]
    return {"items": items, "can_decide": x.is_admin}


class ScopeDecideIn(BaseModel):
    decision: str  # approve | reject
    comment: str = ""
    principal: str = "account users"


@router.post("/scope-requests/{rid}/decide", operation_id="tools_scope_decide")
async def scope_decide(rid: str, body: ScopeDecideIn, x: Ctx = Depends(ctx)):
    """관리자 결정. 승인 = 관리자 본인 권한으로 ``account users`` 에 그 도구만 쓸 권한 (복사하지 않음 · 리드 결정 2026-12-16):
    MCP 서버 = 카탈로그 USE CATALOG · 과제 스키마 USE SCHEMA · EXECUTE, 함수 도구 = + 안에서 부르는 연결 USE CONNECTION,
    HTTP 연결 = USE CONNECTION. 이미 있던 권한은 '원래 있음'으로 적어 공개를 내릴 때 남깁니다."""
    if not x.is_admin:
        raise forbidden("전사 공개는 플랫폼 관리자가 승인합니다")
    if body.decision not in ("approve", "reject"):
        raise Problem(400, "INVALID_DECISION", "approve · reject")
    st = get_state()
    r = await _scope_row(rid)
    if r["status"] != "pending":
        raise Problem(409, "ALREADY_DECIDED", "이미 처리한 요청입니다")
    result: dict = {}
    if body.decision == "approve" and r["kind"] == "connection" and await _is_mcp_connection(x, r["full_name"]):
        raise Problem(400, "MCP_VIA_SERVICE", "MCP 연결에는 연결 사용 권한을 주지 않습니다 — MCP 서비스 EXECUTE 로 공개하세요")
    if body.decision == "approve":
        conns = await _function_connections(x, r["full_name"]) if r["kind"] == "uc_function" else []
        plan = company_grant_plan(r["kind"], r["full_name"], connections=conns)
        done: list[dict] = []
        for g in plan:
            try:
                had = await _has_priv(x.caller.user_token, g["sec"], g["full"], body.principal, g["priv"])
                if not had and g["sec"] == "mcp_service":  # MCP = EXECUTE 만 (gateway_tools 가 USE CONNECTION 을 막음)
                    await gt.grant_execute(x.caller.user_token, g["full"], body.principal)
                elif not had:
                    await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "PATCH",
                                            f"/api/2.1/unity-catalog/permissions/{g['sec']}/{g['full']}",
                                            body={"changes": [{"principal": body.principal, "add": [g["priv"]]}]})
                done.append({**g, "added": not had})
            except Exception as e:  # noqa: BLE001 — undo what this approval added, then report
                await _remove_grants(x.caller.user_token, body.principal, [d for d in done if d["added"]])
                raise Problem(502, "GRANT_FAILED", "권한을 주지 못했습니다 — 이번 승인에서 준 권한은 되돌렸습니다",
                              f"{g['sec']} {g['full']} {g['priv']}: {str(e)[:300]}") from e
        result = {"principal": body.principal, "grants": done,
                  "granted": {"principal": body.principal, "privilege": GRANT_PRIV[r["kind"]][1]}}  # T190E 응답 모양 유지
        if r["kind"] in SCOPE_ET:
            result["tagged"] = await _set_tag(x.caller.user_token, SCOPE_ET[r["kind"]], r["full_name"], SCOPE_TAG, "company")
    async with st.engine.begin() as conn:
        await conn.execute(T_SCOPE.update().where(T_SCOPE.c.id == r["id"]).values(
            status="approved" if body.decision == "approve" else "rejected", decided_by=x.email,
            decided_at=repo.now(), comment=body.comment[:500], result=result))
        await audit.record(conn, actor=x.email, action=f"tool.scope.{body.decision}", target_type=r["kind"],
                           target_id=r["full_name"], project_id=r["project_id"], detail=result)
    return {"status": "approved" if body.decision == "approve" else "rejected", "result": result}


# ── 전사 공개 — 권한 계획 · 내리기 (T190E2) ─────────────────────────────────────────────────────
# 공개 상태 원본 = UC grant(+ 범위 tag). 앱의 요청 행은 무엇을 더했는지만 기억합니다(내릴 때 그것만 뺌).
# 상태 낱말은 skills_0002 CHECK 그대로 — 내리면 행은 approved 로 두고 result.revoked 를 적습니다(마이그레이션 없음).
CONN_ARG = re.compile(r"conn\s*=>\s*'([A-Za-z0-9_\-]+)'")


def company_grant_plan(kind: str, full_name: str, *, connections: list[str] | tuple = ()) -> list[dict]:
    """전사 공개에 필요한 권한 (Databricks 문서: MCP = EXECUTE + 부모 USE CATALOG · USE SCHEMA, USE CONNECTION 불필요 ·
    http_request 함수 = EXECUTE + USE SCHEMA + 연결 USE CONNECTION). ``shared`` = 다른 공개 도구와 함께 쓰는 권한."""
    if kind == "connection":
        return [{"sec": "connection", "full": full_name, "priv": "USE_CONNECTION", "shared": False}]
    parts = full_name.split(".")
    if len(parts) != 3:
        raise Problem(400, "INVALID_NAME", "카탈로그.스키마.이름 형식이어야 합니다")
    plan = [{"sec": "catalog", "full": parts[0], "priv": "USE_CATALOG", "shared": True},
            {"sec": "schema", "full": f"{parts[0]}.{parts[1]}", "priv": "USE_SCHEMA", "shared": True}]
    if kind == "mcp_service":
        plan.append({"sec": "mcp_service", "full": full_name, "priv": "EXECUTE", "shared": False})
    elif kind == "uc_function":
        plan.append({"sec": "function", "full": full_name, "priv": "EXECUTE", "shared": False})
        plan += [{"sec": "connection", "full": c, "priv": "USE_CONNECTION", "shared": True} for c in dict.fromkeys(connections)]
    else:
        raise Problem(400, "INVALID_KIND", "mcp_service · uc_function · connection")
    return plan


def granted_of(row: dict) -> list[dict]:
    """요청 행이 준 권한 — T190E2 모양(grants[]) 또는 T190E 옛 모양(granted{principal, privilege})."""
    res = row.get("result") or {}
    if res.get("grants"):
        return list(res["grants"])
    if res.get("granted"):
        sec, priv = GRANT_PRIV[row["kind"]]
        return [{"sec": sec, "full": row["full_name"], "priv": priv, "shared": False, "added": True}]
    return []


def is_public_now(row: dict) -> bool:
    return row.get("status") == "approved" and not (row.get("result") or {}).get("revoked")


def revoke_plan(row: dict, others: list[dict]) -> tuple[list[dict], list[dict]]:
    """→ (뺄 권한, 남길 권한). 이번 승인이 더한 것만 빼고, 카탈로그 USE CATALOG 는 남김(모든 공개가 함께 씀),
    스키마 USE SCHEMA · 연결 USE CONNECTION 은 같은 곳을 쓰는 다른 공개 도구가 있으면 남김."""
    principal = (row.get("result") or {}).get("principal") or (row.get("result") or {}).get("granted", {}).get("principal")
    still = {(g["sec"], g["full"], g["priv"]) for o in others if is_public_now(o)
             and ((o.get("result") or {}).get("principal") or (o.get("result") or {}).get("granted", {}).get("principal")) == principal
             for g in granted_of(o)}
    drop, keep = [], []
    for g in granted_of(row):
        k = (g["sec"], g["full"], g["priv"])
        if not g.get("added", True):
            keep.append({**g, "why": "공개 전부터 있던 권한"})
        elif g["sec"] == "catalog":
            keep.append({**g, "why": "카탈로그 사용 권한은 모든 공개 도구가 함께 씀"})
        elif g.get("shared") and k in still:
            keep.append({**g, "why": "같은 곳을 쓰는 다른 공개 도구가 있음"})
        else:
            drop.append(g)
    return drop, keep


async def _scope_row(rid: str) -> dict:
    async with get_state().engine.connect() as conn:
        try:
            r = repo.row((await conn.execute(select(T_SCOPE).where(T_SCOPE.c.id == rid))).first())
        except Exception as e:  # noqa: BLE001
            raise not_found("요청") from e
    if not r:
        raise not_found("요청")
    return r


async def _has_priv(token: str | None, sec: str, full: str, principal: str, priv: str) -> bool:
    """그 사람(그룹)에게 직접 준 권한이 이미 있는지 (상속 · 소유는 셈하지 않음 — 그래도 한 번 더 주는 것은 무해)."""
    try:
        d = await asyncio.to_thread(sk.DBX.do, token, "GET", f"/api/2.1/unity-catalog/permissions/{sec}/{full}",
                                    query={"principal": principal})
    except Exception:  # noqa: BLE001 — unreadable → treat as missing (grant is idempotent)
        return False
    return any(priv in (a.get("privileges") or []) for a in (d or {}).get("privilege_assignments") or []
               if a.get("principal") == principal)


async def _remove_grants(token: str | None, principal: str, grants: list[dict]) -> list[dict]:
    failed = []
    for g in grants:
        try:
            await asyncio.to_thread(sk.DBX.do, token, "PATCH", f"/api/2.1/unity-catalog/permissions/{g['sec']}/{g['full']}",
                                    body={"changes": [{"principal": principal, "remove": [g["priv"]]}]})
        except Exception as e:  # noqa: BLE001
            failed.append({**g, "error": str(e)[:200]})
    return failed


async def _is_mcp_connection(x: Ctx, name: str) -> bool:
    try:
        c = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", f"/api/2.1/unity-catalog/connections/{name}", sp_fallback=True)
    except Exception:  # noqa: BLE001
        return False
    return str(((c or {}).get("options") or {}).get("is_mcp_connection") or "").lower() == "true"


async def _function_connections(x: Ctx, full: str) -> list[str]:
    """함수 도구 안에서 부르는 UC 연결 (``http_request(conn => '…')``)."""
    try:
        f = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", f"/api/2.1/unity-catalog/functions/{full}",
                                    sp_fallback=True)
    except Exception:  # noqa: BLE001
        return []
    return CONN_ARG.findall((f or {}).get("routine_definition") or "")


async def _public_rows() -> list[dict]:
    async with get_state().engine.connect() as conn:
        try:
            rows_ = repo.rows((await conn.execute(select(T_SCOPE).where(T_SCOPE.c.status == "approved")
                                                  .order_by(T_SCOPE.c.decided_at.desc()).limit(500))).all())
        except Exception:  # noqa: BLE001 — skills_0002 not applied
            return []
    return [r for r in rows_ if is_public_now(r)]


async def public_state(full_name: str) -> dict | None:
    """상세 화면 칸 — 지금 전사 공개인지 · 누구에게 · 언제 · 누가 승인 (없으면 None)."""
    for r in await _public_rows():
        if r["full_name"] == full_name:
            return {"request_id": str(r["id"]), "kind": r["kind"], "principal": (r.get("result") or {}).get("principal")
                    or ((r.get("result") or {}).get("granted") or {}).get("principal"), "approved_by": r["decided_by"],
                    "approved_at": r["decided_at"], "grants": granted_of(r)}
    return None


@router.get("/public", operation_id="tools_public_list")
async def public_list(project: str | None = None, x: Ctx = Depends(ctx)):
    """지금 전사 공개된 도구 · MCP · 연결 — 관리자 = 전부, 그 밖 = 내 과제 것. 관리 › 도구 카탈로그 '공개 내리기' 원본."""
    st = get_state()
    rows_ = await _public_rows()
    async with st.engine.connect() as conn:
        pmap = {p["id"]: p for p in await repo.list_projects(conn)}
    out = []
    for r in rows_:
        p = pmap.get(r["project_id"])
        if project and (not p or p["key"] != project):
            continue
        if not x.is_admin and not (p and project_roles(x, p)):
            continue
        out.append({"request_id": str(r["id"]), "kind": r["kind"], "kind_label": KIND_WORD.get(r["kind"], r["kind"]),
                    "full_name": r["full_name"], "name": r["full_name"].split(".")[-1], "risk": r["risk"],
                    "risk_label": RISK_WORD.get(r["risk"], r["risk"]), "project_key": p and p["key"],
                    "project_name": p and p["name"], "requested_by": r["requested_by"], "approved_by": r["decided_by"],
                    "approved_at": r["decided_at"], "principal": (r.get("result") or {}).get("principal")
                    or ((r.get("result") or {}).get("granted") or {}).get("principal"), "grants": granted_of(r),
                    "can_revoke": bool(x.is_admin or (p and project_roles(x, p) & {"owners", "admin"}))})
    return {"items": out, "total": len(out)}


class RevokeIn(BaseModel):
    kind: str
    full_name: str
    reason: str = ""


async def revoke_public(x: Ctx, kind: str, full_name: str, reason: str = "") -> dict:
    st = get_state()
    rows_ = await _public_rows()
    mine = [r for r in rows_ if r["kind"] == kind and r["full_name"] == full_name]
    if not mine:
        raise Problem(409, "NOT_PUBLIC", "전사 공개 상태가 아닙니다")
    async with st.engine.connect() as conn:
        p = next((q for q in await repo.list_projects(conn) if q["id"] == mine[0]["project_id"]), None)
    if not (x.is_admin or (p and project_roles(x, p) & {"owners", "admin"})):
        raise forbidden("전사 공개는 플랫폼 관리자 또는 그 과제 오너가 내립니다")
    out = None
    for i, row in enumerate(mine):  # 같은 도구를 두 번 승인한 행이 있으면 모두 내림 (오래된 것부터 남은 것 계산)
        rest = [r for r in rows_ if r["id"] != row["id"] and r not in mine[:i]]
        out = await _revoke_row(x, row, rest, reason)
    return out


async def _revoke_row(x: Ctx, row: dict, rest: list[dict], reason: str) -> dict:
    st = get_state()
    kind, full_name = row["kind"], row["full_name"]
    principal = (row.get("result") or {}).get("principal") or ((row.get("result") or {}).get("granted") or {}).get("principal")
    drop, keep = revoke_plan(row, rest)
    failed = await _remove_grants(x.caller.user_token, principal, drop)
    if failed and len(failed) == len(drop):
        raise Problem(403 if any(_is_perm(f["error"]) for f in failed) else 502, "REVOKE_FAILED",
                      "권한을 빼지 못했습니다 — 관리자에게 요청하세요", failed[0]["error"])
    tagged = await _set_tag(x.caller.user_token, SCOPE_ET[kind], full_name, SCOPE_TAG, "project") if kind in SCOPE_ET else None
    revoked = {"by": x.email, "at": repo.now().isoformat(), "reason": reason[:300],
               "removed": [g for g in drop if not any((f["sec"], f["full"], f["priv"]) == (g["sec"], g["full"], g["priv"])
                                                      for f in failed)],
               "kept": keep, "failed": failed, "tagged": tagged}
    async with st.engine.begin() as conn:
        await conn.execute(T_SCOPE.update().where(T_SCOPE.c.id == row["id"]).values(
            result={**(row.get("result") or {}), "revoked": revoked}))
        await audit.record(conn, actor=x.email, action="tool.scope.revoke", target_type=kind, target_id=full_name,
                           project_id=row["project_id"], detail={k: revoked[k] for k in ("removed", "kept", "failed", "reason")})
    return {"scope": "project", "revoked": revoked}


@router.post("/public/revoke", operation_id="tools_public_revoke")
async def public_revoke(body: RevokeIn, x: Ctx = Depends(ctx)):
    """공개 내리기 — 승인 때 더한 권한만 뺌(다른 공개 도구가 함께 쓰는 스키마 · 연결 권한은 남김), 범위 tag = 과제."""
    if body.kind not in GRANT_PRIV:
        raise Problem(400, "INVALID_KIND", "mcp_service · uc_function · connection")
    return await revoke_public(x, body.kind, body.full_name, body.reason)


KIND_WORD = {"mcp_service": "MCP 서버", "uc_function": "함수 도구", "connection": "HTTP 연결"}


# ── 인증 없는 연결 — 관리 › 기본값 '허용 도메인' (리드 결정 2026-12-16) ───────────────────────────────
# 원본 = 트랙 H 기본값 게시본(core.admin_items defaults) 의 키 ``http_allowed_domains`` (목록 또는 쉼표 · 줄바꿈 문자열).
# 목록 안 주소만 '인증 없음' 으로 만들 수 있고, 목록이 비면 관리자만 만듭니다. 관리자는 목록과 무관(목록을 고치는 사람).
def parse_domains(v: Any) -> list[str]:
    items = v if isinstance(v, list) else re.split(r"[\s,;]+", str(v or ""))
    out = []
    for d in items:
        d = str(d or "").strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0].split(":")[0]
        if d and re.match(r"^(\*\.)?[a-z0-9]([a-z0-9\-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9\-]*[a-z0-9])?)+$", d) and d not in out:
            out.append(d)
    return out


def domain_allowed(host: str | None, allowed: list[str]) -> bool:
    """``example.com`` = 그 주소와 하위 주소(a.example.com), ``*.example.com`` = 하위 주소만."""
    h = (host or "").lower().rstrip(".")
    for d in allowed:
        if d.startswith("*."):
            if h.endswith(d[1:]):
                return True
        elif h == d or h.endswith("." + d):
            return True
    return False


async def allowed_domains() -> list[str]:
    try:
        from backend.modules import admin as admin_mod
    except Exception:  # noqa: BLE001 — admin module not shipped → empty list (관리자만)
        return []
    try:
        return parse_domains((await admin_mod.current_defaults()).get("http_allowed_domains"))
    except Exception as e:  # noqa: BLE001
        log.info("defaults read failed: %s", type(e).__name__)
        return []


def no_auth_rule(*, is_admin: bool, host: str | None, allowed: list[str]) -> dict:
    """→ {allowed, reason, domains, admin_only, text} — 새 연결 화면 · 만들기 API 가 같은 판정을 씁니다."""
    admin_only = not allowed
    ok = is_admin or (not admin_only and domain_allowed(host, allowed))
    if ok:
        reason = None
    elif admin_only:
        reason = "인증 없는 연결은 지금 관리자만 만듭니다 — 관리 › 기본값의 '허용 도메인' 목록이 비어 있습니다"
    else:
        reason = f"'{host}' 는 인증 없이 연결할 수 있는 주소가 아닙니다 — 허용 도메인: {', '.join(allowed[:8])}"
    text = ("허용 도메인 목록이 비어 있어 인증 없는 연결은 관리자만 만듭니다" if admin_only
            else f"인증 없는 연결은 허용 도메인({', '.join(allowed[:5])}{' 외' if len(allowed) > 5 else ''}) 주소만")
    return {"allowed": ok, "reason": reason, "domains": allowed, "admin_only": admin_only, "text": text}


@router.get("/connection-rules", operation_id="tools_connection_rules")
async def connection_rules(url: str | None = None, x: Ctx = Depends(ctx)):
    """새 연결 화면이 미리 보이는 규칙 — 인증 없는 연결 허용 도메인 · 내 판정(주소를 주면)."""
    from urllib.parse import urlparse

    host = urlparse(url).hostname if url else None
    rule = no_auth_rule(is_admin=x.is_admin, host=host, allowed=await allowed_domains())
    if not url:
        rule["allowed"] = x.is_admin or not rule["admin_only"]
        rule["reason"] = None if rule["allowed"] else rule["reason"]
    return {"no_auth": rule, "is_admin": x.is_admin, "source": "관리 › 기본값 · 허용 도메인 (http_allowed_domains)"}


# ── UC 함수 도구 편집기 (T190E2) — 이름 · 입력 · 설명 · SQL/Python 본문 → 시험 호출 → 과제 스키마에 CREATE FUNCTION ──
@router.post("/functions/try", operation_id="tools_function_try")
async def function_try(body: FunctionIn, x: Ctx = Depends(ctx)):
    """만들기 전 시험 — 과제 스키마에 시험용 이름으로 잠깐 만들고 불러 본 뒤 바로 지웁니다 (내 권한)."""
    import secrets
    import time

    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, x, body.project_key)
    sch = f"{st.settings.catalog}.{st.settings.project_schema(p['key'])}"
    tmp = f"zz_try_{body.name[:24]}_{secrets.token_hex(3)}"
    trial = body.model_copy(update={"name": tmp, "replace": False})
    create = function_sql(f"{sch}.{tmp}", trial)
    call = function_call_sql(f"{sch}.{tmp}", body.params, body.args)
    t0 = time.time()
    try:
        r = await asyncio.to_thread(SQL.run, x.caller.user_token, st.settings.warehouse_id, create)
        if r["state"] != "SUCCEEDED":
            err = r.get("error") or r["state"] or ""
            return {"ok": False, "stage": "create", "ms": int((time.time() - t0) * 1000),
                    "reason": "함수를 만들 권한이 없습니다 (과제 스키마 CREATE FUNCTION)" if _is_perm(err) else "본문을 해석하지 못했습니다",
                    "error": err[:600]}
        q = await asyncio.to_thread(SQL.query, x.caller.user_token, st.settings.warehouse_id, call)
        ms = int((time.time() - t0) * 1000)
        if q.get("state") != "SUCCEEDED":
            return {"ok": False, "stage": "call", "ms": ms, "reason": "불렀지만 오류가 났습니다", "error": (q.get("error") or "")[:600]}
        val = q["rows"][0][0] if q.get("rows") else None
        return {"ok": True, "stage": "call", "ms": ms, "result": val, "call": call.replace(tmp, body.name)}
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    finally:
        try:
            await asyncio.to_thread(SQL.run, x.caller.user_token, st.settings.warehouse_id, f"DROP FUNCTION IF EXISTS {sch}.{tmp}")
        except Exception:  # noqa: BLE001
            log.warning("trial function %s.%s not dropped", sch, tmp)


def function_form(f: dict) -> dict:
    """UC 함수 → 편집기 칸 (이름 · 입력 · 설명 · 반환 · 언어 · 본문)."""
    params = [{"name": q.get("name"), "type": (q.get("type_text") or "STRING").upper(), "comment": q.get("comment") or ""}
              for q in ((f.get("input_params") or {}).get("parameters") or [])]
    lang = "python" if (f.get("routine_body") or "").upper() == "EXTERNAL" or (f.get("external_language") or "").upper() == "PYTHON" else "sql"
    body = (f.get("routine_definition") or "").strip()
    if lang == "sql" and body.startswith("(") and body.endswith(")") and body[1:].lstrip().lower().startswith("select"):
        body = body[1:-1].strip()
    return {"full_name": f.get("full_name"), "name": f.get("name"), "description": f.get("comment") or "", "params": params,
            "returns": (f.get("data_type") or f.get("full_data_type") or "STRING").upper(), "language": lang, "body": body,
            "owner": f.get("owner"), "updated_at": f.get("updated_at"),
            "editable": all(q["type"] in SQL_TYPES for q in params) and
            (f.get("data_type") or "STRING").upper() in SQL_TYPES and "http_request(" not in body}


@router.get("/functions/{full_name}", operation_id="tools_function_get")
async def function_get(full_name: str, x: Ctx = Depends(ctx)):
    """편집기로 열기 — UC 함수 정의 그대로 (원본 UC). 위험도 · 공개 범위 · 전사 공개 상태 함께."""
    try:
        f = await asyncio.to_thread(sk.DBX.do, x.caller.user_token, "GET", f"/api/2.1/unity-catalog/functions/{full_name}")
    except Exception as e:  # noqa: BLE001
        raise not_found("함수") from e
    out = function_form(f or {})
    out["risk"] = await _uc_risk(x, "uc_function", full_name)
    out["scope"] = await _uc_tag(x, "functions", full_name, SCOPE_TAG)
    out["public"] = await public_state(full_name)
    out["links"] = {"function": sk.workspace_url(f"/explore/data/functions/{full_name.replace('.', '/')}")}
    return out


# ── 사용 · 만족 · 연결 성공률 — 트랙 F 대시보드 계약(docs/impl-v3-f.md 1장)에서 읽기 ───────────────────────
async def agent_metrics(x: Ctx, agents: list[dict], *, days: int = 30) -> dict:
    """그 스킬 · 연결을 붙인 에이전트들의 대화 수 · 사용자 수 · 만족도. 원천 = F 의 ``ops.dash_usage`` · ``dash_quality``
    (사용자 OBO, 행은 뷰가 과제 그룹으로 거름). 뷰가 없거나 못 읽으면 ``ready: false`` = '집계 준비 중'."""
    try:
        from backend.modules import ops
    except Exception:  # noqa: BLE001
        return {"ready": False, "reason": "집계 준비 중", "detail": "현황 대시보드 모듈이 아직 없습니다"}
    names = [(a.get("project_key"), a.get("name")) for a in agents if a.get("name")]
    base = {"days": ops.clamp_days(days), "agents": len(agents), "source": "현황 대시보드 (트레이스 · 평가 집계)"}
    if not names:
        return {**base, "ready": True, "conversations": 0, "users": 0, "satisfaction": None, "feedback_n": 0, "by_agent": []}
    projects = sorted({p for p, _ in names if p})[:5]
    try:
        usages = await asyncio.gather(*[ops.dash_usage(x, days=days, project=p) for p in projects])
        quals = await asyncio.gather(*[ops.dash_quality(x, days=days, project=p, agent=n) for p, n in names[:5]])
    except Problem as e:
        if e.code in ("DASH_VIEWS_MISSING", "DASH_VIEWS_FORBIDDEN"):
            return {**base, "ready": False, "reason": "집계 준비 중", "detail": e.title}
        return {**base, "ready": False, "reason": "집계를 읽지 못했습니다", "detail": e.detail[:200]}
    tops = {(t.get("project_key"), t.get("agent")): t for u in usages for t in u.get("top_agents") or []}
    by = []
    for (p, n), q in zip(names, [*quals, *[None] * len(names)]):
        t = tops.get((p, n)) or {}
        by.append({"project_key": p, "agent": n, "conversations": t.get("conversations", 0), "users": t.get("users", 0),
                   "satisfaction": ((q or {}).get("tiles") or {}).get("satisfaction"),
                   "feedback_n": ((q or {}).get("tiles") or {}).get("feedback_n", 0)})
    fb_n = sum(b["feedback_n"] or 0 for b in by)
    sat = (sum((b["satisfaction"] or 0) * (b["feedback_n"] or 0) for b in by) / fb_n) if fb_n else None
    return {**base, "ready": True, "conversations": sum(b["conversations"] for b in by),
            "users": sum(b["users"] for b in by), "satisfaction": None if sat is None else round(sat, 4),
            "feedback_n": fb_n, "by_agent": by,
            "note": "붙인 에이전트들의 대화 · 피드백 합계 — 스킬 · 도구 한 번 한 번의 호출 집계는 트레이스 UC 적재 뒤"}


@router.get("/connections/{name}/metrics", operation_id="tools_connection_metrics")
async def connection_metrics(name: str, days: int = 30, x: Ctx = Depends(ctx)):
    """연결 사용 · 성공률. 성공률(도구 호출 단위)은 트레이스 스팬 집계가 F 계약에 아직 없어 '집계 준비 중'."""
    c = await _one_connection(x, name)
    async with get_state().engine.connect() as conn:
        amap = {str(a["id"]): a for a in await repo.list_agents(conn)}
    agents = [{"name": (amap.get(u["agent_id"]) or {}).get("name"), "project_key": u["project_key"]} for u in c["used_by"]]
    m = await agent_metrics(x, agents, days=days)
    m["success_rate"] = None
    m["success_reason"] = "집계 준비 중 — 도구 호출 성공 · 실패는 트레이스 UC 적재 뒤 현황 대시보드에서 셉니다"
    return m

# ── 작업함 종류 tool_public (docs/impl-v3-a.md 3.2 · 3.3) — 도구 · MCP 전사 공개 = 관리자 처리 ─────────────────
APPROVE_TEXT = {
    "mcp_service": "모든 사용자가 이 MCP 서버만 부름 — 과제 스키마 사용(USE SCHEMA) · 실행(EXECUTE), 복사하지 않음",
    "uc_function": "모든 사용자가 이 함수만 부름 — 과제 스키마 사용 · 실행(EXECUTE) · 안에서 쓰는 연결 사용(USE CONNECTION)",
    "connection": "모든 사용자가 이 연결을 씀 — 연결 사용(USE CONNECTION)"}


async def _inbox_tool_public(x: Ctx) -> list[dict]:
    from backend.modules.inbox import item

    if not x.is_admin:
        return []
    async with get_state().engine.connect() as conn:
        try:
            rows_ = repo.rows((await conn.execute(select(T_SCOPE).where(T_SCOPE.c.status == "pending")
                                                  .order_by(T_SCOPE.c.requested_at.desc()).limit(100))).all())
        except Exception:  # noqa: BLE001 — skills_0002 not applied yet → nothing to show
            return []
        pmap = {p["id"]: p for p in await repo.list_projects(conn)}
    kl = {"mcp_service": "MCP 서버", "uc_function": "함수 도구", "connection": "HTTP 연결"}
    out = []
    for r in rows_:
        p = pmap.get(r["project_id"])
        name = r["full_name"].split(".")[-1]
        to = (f"/connections/uc/{r['full_name']}/settings" if r["kind"] == "connection"
              else f"/connections/uc/{(p and get_state().settings.project_schema(p['key']) + '_' + name) or name}/settings"
              if r["kind"] == "mcp_service" else "/connections")
        out.append(item("tool_public", str(r["id"]), f"{r['requested_by']} 님이 {kl[r['kind']]} \"{name}\" 전사 공개를 요청",
                        to, by=r["requested_by"], at=r["requested_at"], icon="tool",
                        project={"key": p["key"], "name": p["name"]} if p else None,
                        rows=[["종류", kl[r["kind"]]], ["이름", r["full_name"]], ["위험도", RISK_WORD.get(r["risk"], r["risk"])],
                              ["이유", r.get("reason") or "—"], ["승인하면", APPROVE_TEXT[r["kind"]]]]))
    return out


async def _inbox_tool_public_decide(x: Ctx, ref: str, action: str, comment: str | None) -> dict:
    return await scope_decide(ref, ScopeDecideIn(decision="approve" if action == "approved" else "reject",
                                                 comment=comment or ""), x)


try:
    from backend.modules.inbox import APPROVE, InboxKind, register

    register(InboxKind("tool_public", "도구 · MCP 전사 공개", "todo", _inbox_tool_public, _inbox_tool_public_decide,
                       APPROVE, approver="admin", rule="r-toolpub", order=70, module="tools"))
except ImportError:  # inbox module not shipped (older gate) — the scope-requests API still works
    pass
