"""Unity Gateway 로 도구 · MCP 를 모으는 공통 함수 (T192, 사용자 결정 2026-12-16).

대응표 · 근거 = ``docs/gateway-tools-mapping.md``, 한계 = ``docs/limitations.md`` (도구 · MCP 절).

- **Gateway 경유** = Unity Catalog MCP 서비스(``catalog.schema.service``)로 등록하고
  ``/ai-gateway/mcp-services/<full>`` 로 부르는 것: ``system.ai`` 기본 제공 MCP + UC HTTP 연결로 등록한 외부 MCP.
  권한(EXECUTE) · 허용 기능(``include_tool_selectors``) · 가드레일(서비스 정책, 스키마 상속) · 한도(QPM, tools/call 만)
  · 사용량(``system.ai_gateway.usage`` ``service_type = 'MCP_SERVICE'``) · 감사(``system.access.audit`` ``mcpCall``).
- **Gateway 밖** = UC 함수 · Genie Agent · AI Search · 옛 DBSQL(``/api/2.0/mcp/...``) · Apps 위 맞춤 MCP · HTTP(REST) 함수 도구
  · 에이전트 호출(A2A). 원본 자원 권한으로 관리 — :data:`ROUTES` 의 ``managed_by`` · ``missing``.

여기 함수는 모두 **부르는 사람 권한(OBO 토큰)** 으로 Databricks API 를 부릅니다 (``skills.DBX`` — 시험이 바꿔 끼움).
권한은 **EXECUTE 만** 줍니다: 연결 USE CONNECTION 은 허용 기능 · 서비스 정책을 건너뛰어 직접 부를 수 있게 하므로
(공식 문서 Govern an MCP) 셸은 절대 주지 않습니다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Callable
from urllib.parse import urlparse

from backend.errors import Problem
from backend.modules import skills as sk

log = logging.getLogger(__name__)

GATEWAY_MCP_PREFIX = "/ai-gateway/mcp-services/"
REQUEST_TAGS_HEADER = "Databricks-Ai-Gateway-Request-Tags"  # MCP 호출에도 usage.request_tags 로 남음 (실측 12-16)
FULL_RE = re.compile(r"^[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+\.[a-zA-Z0-9_-]+$")
SCHEMA_RE = re.compile(r"^[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+$")
SERVICE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
SELECTOR_RE = re.compile(r"^[A-Za-z0-9_.\-]+\*?$")  # 정확한 이름 또는 끝 * 접두어 (get_*). 제외(!x) 불가
NO_AUTH_PLACEHOLDER = "no-auth"  # UC 가 bearer 칸을 요구 — 엉뚱한 머리글로 보내 서버가 인증으로 착각하지 않게 함
NO_AUTH_HEADER = "X-Agent-Studio-Unused"
MAX_RATE_LIMITS, MAX_GROUP_LIMITS = 20, 5  # 공식 Rate limits 제한

# Gateway 가 관리하는 여섯 가지 (화면 · 문서 공통 낱말)
GOVERN = ("권한", "허용 기능", "가드레일", "한도", "사용량", "예산")


# ═══════════════════════════════════════════════════════════════════════════════
# 1. 종류별 경로 — Agent Spec 도구 조각 → Gateway 경유 여부 · 관리 방법 · 빠지는 것
# ═══════════════════════════════════════════════════════════════════════════════
ROUTES: dict[str, dict] = {
    "system_mcp": {
        "via_gateway": True, "label": "Databricks 기본 제공 MCP",
        "managed_by": "Unity Gateway MCP 서비스 (system.ai) — EXECUTE · 서비스 정책 · 사용량 · 감사",
        "missing": ["한도(system.ai 서비스는 셸이 고칠 수 없음)", "허용 기능(system.ai 서비스는 고칠 수 없음 — Spec 허용 목록으로 좁힘)"],
        "note": "바깥 서비스(Slack · GitHub 등)는 사용자마다 처음 한 번 로그인"},
    "external_mcp": {
        "via_gateway": True, "label": "외부 MCP (과제 등록)",
        "managed_by": "Unity Gateway MCP 서비스 — EXECUTE · 허용 기능 · 서비스 정책(스키마 상속) · QPM 한도 · 사용량 · 감사",
        "missing": [], "note": "연결 자격 증명은 UC 연결에 두고, 부르는 사람의 Databricks 토큰은 바깥 서버로 가지 않음"},
    "dbsql": {
        "via_gateway": True, "label": "Databricks SQL MCP (system.ai.dbsql, Beta)",
        "managed_by": "Unity Gateway MCP 서비스 + 표 · 웨어하우스 UC 권한",
        "missing": ["한도(system.ai 서비스)"], "note": "옛 주소 /api/2.0/mcp/sql 은 Gateway 밖"},
    "uc_function": {
        "via_gateway": False, "label": "UC 함수 도구",
        "managed_by": "UC 함수 EXECUTE · 위험도 tag · system.access.audit · 하네스 트레이스",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "UC 함수 MCP(/api/2.0/mcp/functions)는 Gateway 를 거치지 않음 — MCP 서비스 원본으로 등록할 수 없음"},
    "http": {
        "via_gateway": False, "label": "HTTP 연결 → 함수 도구",
        "managed_by": "UC 연결 USE CONNECTION(만든 사람) + 함수 EXECUTE(쓰는 사람) · 감사 · 하네스 트레이스",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "REST API 는 MCP 서버가 아니라 MCP 서비스로 부를 수 없음 — UC 함수(http_request)로 부름. "
                  "바깥 쪽에 MCP 서버가 있으면 외부 MCP 로 등록해 Gateway 로 옮김"},
    "genie_agent": {
        "via_gateway": False, "label": "Genie Agent",
        "managed_by": "Genie Agent 권한(CAN RUN 등) + 표 UC 권한 · Genie 감사 · 하네스 트레이스",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "Genie Agent MCP 는 Gateway 를 거치지 않음 — 워크스페이스 전체 질문은 Genie One MCP(system.ai.genie_one_mcp)가 Gateway 경유"},
    "ai_search": {
        "via_gateway": False, "label": "AI Search 색인",
        "managed_by": "색인 UC 권한(SELECT) · 하네스 트레이스",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "AI Search MCP(/api/2.0/mcp/ai-search)는 Gateway 를 거치지 않음"},
    "legacy_sql": {
        "via_gateway": False, "label": "Databricks SQL (옛 주소)",
        "managed_by": "표 · 웨어하우스 UC 권한",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "옛 주소 /api/2.0/mcp/sql — system.ai.dbsql 로 바꾸면 Gateway 경유"},
    "app_mcp": {
        "via_gateway": False, "label": "Databricks Apps 위 맞춤 MCP",
        "managed_by": "앱 CAN USE · 앱 안 권한 검사 · 하네스 트레이스",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "Apps 원본을 MCP 서비스로 등록하는 것은 공식 미지원 — 앱 주소로 직접 부름"},
    "hub_agent": {
        "via_gateway": False, "label": "허브 에이전트 (하위 에이전트)",
        "managed_by": "허브 공개 범위 · 그 에이전트 Spec 의 도구 경로 · 모델 호출은 Gateway(요청 태그)",
        "missing": ["허용 기능", "가드레일(호출 자체)", "한도(호출 자체)"],
        "reason": "에이전트를 부르는 일은 MCP 가 아님 — 그 에이전트 안의 모델 · MCP 호출이 각각 Gateway 를 지남"},
    "external_a2a": {
        "via_gateway": False, "label": "외부 에이전트 (A2A)",
        "managed_by": "UC 연결 USE CONNECTION · 하네스 트레이스",
        "missing": ["허용 기능", "가드레일", "한도", "사용량", "예산"],
        "reason": "A2A 는 Gateway 가 다루는 프로토콜이 아님"},
    "skills_mcp": {
        "via_gateway": False, "label": "스킬 MCP",
        "managed_by": "UC 스킬 권한(스키마) · 하네스 트레이스",
        "missing": ["허용 기능(서비스 설정 없음 — Spec 허용 목록 load_skill · get_skill_files)", "가드레일", "한도", "사용량"],
        "reason": "/ai-gateway/skills 는 MCP 서비스가 아니라 서비스 정책 · 한도 · 사용량 행이 없음 (실측)"},
}


def route_kind(tool: dict) -> str:
    """Agent Spec ``tools[]`` 조각(또는 카탈로그 항목) → :data:`ROUTES` 키. 모르는 종류는 ``http`` 처럼 밖으로 셈."""
    k = (tool or {}).get("kind") or ""
    if k in ("mcp_service", "mcp"):
        svc = str(tool.get("service") or tool.get("full_name") or tool.get("key") or "")
        if svc == "system.ai.dbsql":
            return "dbsql"
        return "system_mcp" if svc.startswith("system.ai.") else "external_mcp"
    if k in ("uc_function", "fn"):
        return "uc_function"
    if k == "genie_agent":
        return "genie_agent"
    if k in ("ai_search", "vector_search", "knowledge"):
        return "ai_search"
    if k in ("a2a", "agent"):
        return "hub_agent" if str(tool.get("agent") or tool.get("key") or "").startswith("hub://") else "external_a2a"
    if k in ("skills", "skills_mcp"):
        return "skills_mcp"
    if k in ("app_mcp", "legacy_sql"):
        return k
    return "http"


def route_of(tool: dict) -> dict:
    """``{kind, via_gateway, label, managed_by, missing[], reason}`` — 트레이스 태그 · 문서 · 관리 카탈로그용."""
    k = route_kind(tool)
    r = ROUTES[k]
    return {"kind": k, "via_gateway": r["via_gateway"], "label": r["label"], "managed_by": r["managed_by"],
            "missing": list(r["missing"]), "reason": r.get("reason") or r.get("note") or ""}


def split_by_route(tools: list[dict]) -> dict[str, list[str]]:
    """Spec 도구 id 를 Gateway 경유 · 밖으로 나눔 (하네스 ``tool_paths`` 와 같은 규칙)."""
    out: dict[str, list[str]] = {"gateway": [], "outside": []}
    for t in tools or []:
        out["gateway" if route_of(t)["via_gateway"] else "outside"].append(t.get("id") or "")
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# 2. 주소 · 요청 본문 (순수 함수)
# ═══════════════════════════════════════════════════════════════════════════════
def check_full(full: str) -> str:
    if not FULL_RE.match(full or ""):
        raise Problem(400, "INVALID_NAME", "MCP 서비스 이름은 catalog.schema.name")
    return full


def mcp_path(full: str) -> str:
    return GATEWAY_MCP_PREFIX + check_full(full)


def mcp_url(host: str, full: str) -> str:
    return host.rstrip("/") + mcp_path(full)


def login_path(full: str) -> str:
    """사용자별 로그인(OAuth) MCP 의 로그인 쪽 — 앱이 사용자 대신 부를 때 그 사용자가 여기서 로그인."""
    return f"/mcp-service-login?name={check_full(full)}"


def request_tags_header(tags: dict[str, Any] | None) -> dict[str, str]:
    """모델 호출과 같은 요청 태그를 MCP 호출에도 — usage.request_tags 로 에이전트 · 과제별로 나눔 (예산 범위는 서비스 tag 만 셈)."""
    clean = {str(k): str(v)[:256] for k, v in (tags or {}).items() if v not in (None, "")}
    return {REQUEST_TAGS_HEADER: json.dumps(clean, ensure_ascii=False, separators=(",", ":"))} if clean else {}


def normalize_selectors(selectors: list[str] | None, *, allow_all: bool = False) -> list[str]:
    """허용 기능 목록 검사. **빈 목록 = 서버의 모든 기능(앞으로 생길 것 포함)** 이라 ``allow_all`` 없이는 막음."""
    out: list[str] = []
    for s in selectors or []:
        if not isinstance(s, str) or not s.strip():
            raise Problem(400, "INVALID_SELECTOR", "기능 이름이 비었습니다")
        s = s.strip()
        if s.startswith("!"):
            raise Problem(400, "INVALID_SELECTOR", "제외 형식(!이름)은 쓸 수 없습니다 — 허용할 기능만 적으세요")
        if not SELECTOR_RE.match(s):
            raise Problem(400, "INVALID_SELECTOR", f"기능 이름은 정확한 이름 또는 끝에 * 를 붙인 접두어: {s}")
        if s not in out:
            out.append(s)
    if not out and not allow_all:
        raise Problem(400, "SELECTORS_REQUIRED", "허용할 기능을 하나 이상 고르세요 (빈 목록은 모든 기능을 엽니다)")
    return out


def selector_allows(selectors: list[str], tool: str) -> bool:
    """Gateway 와 같은 규칙으로 기능 하나가 허용되는지 (빈 목록 = 모두)."""
    if not selectors:
        return True
    return any(tool == s or (s.endswith("*") and tool.startswith(s[:-1])) for s in selectors)


def connection_body(name: str, schema_full: str, url: str, *, auth: str = "none", bearer_token: str | None = None,
                    client_id: str | None = None, client_secret: str | None = None, token_endpoint: str | None = None,
                    oauth_scope: str | None = None, auth_header_name: str | None = None, comment: str = "") -> dict:
    """과제 스키마 아래 **스키마 단위** UC HTTP 연결 (공식 권장 — 'Use a schema-level connection for new MCPs').

    - 스키마 단위 연결에는 ``is_mcp_connection`` 을 붙일 수 없음(400) — MCP 서비스가 MCP 임을 나타냄 (실측)
    - 인증 없음: UC 가 bearer 칸을 요구 → 자리표시 값을 쓰지 않는 머리글로 보냄. ``Authorization`` 으로 보내면
      공개 MCP 가 "인증 불가"로 tools/call 을 거절함 (deepwiki 실측 12-16)
    - 비밀 값은 UC 로만 넘기고 여기 남기지 않음
    """
    if not SCHEMA_RE.match(schema_full or ""):
        raise Problem(400, "INVALID_SCHEMA", "스키마 이름은 catalog.schema")
    if not re.match(r"^[a-z][a-z0-9_]{1,62}$", name or ""):
        raise Problem(400, "INVALID_NAME", "연결 이름은 소문자로 시작, 소문자 · 숫자 · 밑줄")
    u = urlparse(url or "")
    if u.scheme != "https" or not u.hostname:
        raise Problem(400, "INVALID_URL", "https 주소만 등록할 수 있습니다")
    opts: dict[str, str] = {"host": f"https://{u.hostname}", "port": str(u.port or 443), "base_path": u.path or "/"}
    if auth == "none":
        opts |= {"bearer_token": NO_AUTH_PLACEHOLDER, "auth_header_name": NO_AUTH_HEADER}
    elif auth == "bearer":
        if not bearer_token:
            raise Problem(400, "TOKEN_REQUIRED", "토큰이 필요합니다")
        opts["bearer_token"] = bearer_token
        if auth_header_name:
            opts["auth_header_name"] = auth_header_name
    elif auth == "oauth_m2m":
        if not (client_id and client_secret and token_endpoint):
            raise Problem(400, "OAUTH_REQUIRED", "client id · secret · 토큰 주소가 필요합니다")
        opts |= {"client_id": client_id, "client_secret": client_secret, "token_endpoint": token_endpoint,
                 "oauth_scope": oauth_scope or ""}
    elif auth == "dcr":  # 서버가 동적 클라이언트 등록을 지원하면 주소만 — 사용자마다 로그인
        pass
    else:
        raise Problem(400, "AUTH_UNSUPPORTED", "인증은 none · bearer · oauth_m2m · dcr 중 하나 (사용자별 OAuth 앱은 Databricks 화면에서)")
    return {"name": name, "parent": f"schemas/{schema_full}", "connection_type": "HTTP", "options": opts,
            "comment": comment or "Agent Studio MCP connection"}


def rate_limits(*, service_qpm: int | None = None, user_qpm: int | None = None,
                users: dict[str, int] | None = None, groups: dict[str, int] | None = None,
                service_principals: dict[str, int] | None = None) -> list[dict]:
    """MCP 한도 = 분당 요청(QPM)만 (토큰 한도 없음) · tools/call 에만 · 넘으면 HTTP 429 (공식 + 실측)."""
    def one(key: str, n: int, principal: str | None = None) -> dict:
        if not isinstance(n, int) or n < 1:
            raise Problem(400, "INVALID_LIMIT", "한도는 1 이상 정수 (분당 호출 수)")
        d = {"key": key, "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": n}
        return d | ({"principal": principal} if principal else {})

    out: list[dict] = []
    if service_qpm is not None:
        out.append(one("RATE_LIMIT_KEY_SERVICE", service_qpm))
    if user_qpm is not None:
        out.append(one("RATE_LIMIT_KEY_USER_DEFAULT", user_qpm))
    out += [one("RATE_LIMIT_KEY_USER", n, p) for p, n in (users or {}).items()]
    out += [one("RATE_LIMIT_KEY_SERVICE_PRINCIPAL", n, p) for p, n in (service_principals or {}).items()]
    out += [one("RATE_LIMIT_KEY_USER_GROUP", n, p) for p, n in (groups or {}).items()]
    if len(out) > MAX_RATE_LIMITS or len(groups or {}) > MAX_GROUP_LIMITS:
        raise Problem(400, "TOO_MANY_LIMITS", f"한도는 서비스마다 {MAX_RATE_LIMITS}개, 그룹 한도는 {MAX_GROUP_LIMITS}개까지")
    return out


def service_body(connection_full: str, include_tools: list[str] | None, *, comment: str = "",
                 limits: list[dict] | None = None, allow_all: bool = False) -> dict:
    """MCP 서비스 만들기 본문. 연결 이름 = ``connections/<catalog>.<schema>.<name>`` (스키마 단위) 또는 ``connections/<name>``."""
    cfg: dict[str, Any] = {"source_connection": {"name": f"connections/{connection_full.removeprefix('connections/')}"},
                           "include_tool_selectors": normalize_selectors(include_tools, allow_all=allow_all)}
    if limits:
        cfg["rate_limits"] = limits
    return {"comment": comment or "Agent Studio MCP", "config": cfg}


def grant_plan(full: str, principal: str, privilege: str = "EXECUTE") -> dict:
    """MCP 서비스 권한 변경 본문. EXECUTE 만 — USE CONNECTION 은 허용 기능 · 정책을 건너뛰므로 거부.

    과제 그룹이 이미 과제 스키마 EXECUTE 를 가지면 그 스키마의 MCP 서비스 · 함수 · 모델 서비스에 상속됨 (실측) —
    서비스마다 줄 필요는 없지만, 전사 공개처럼 스키마 밖 사람에게 줄 때 이 함수를 씀."""
    check_full(full)
    if privilege != "EXECUTE":
        raise Problem(400, "PRIVILEGE_NOT_ALLOWED", "MCP 서비스에는 EXECUTE 만 줍니다 (연결 권한은 허용 기능 · 정책을 건너뜀)")
    if not principal:
        raise Problem(400, "PRINCIPAL_REQUIRED", "받을 사람 · 그룹이 필요합니다")
    return {"changes": [{"principal": principal, "add": ["EXECUTE"]}]}


def _already(e: Exception) -> bool:
    return "already exists" in str(e).lower()


def _redact(msg: str, *secrets: str | None) -> str:
    for s in secrets:
        if s:
            msg = msg.replace(s, "***")
    return msg


# ═══════════════════════════════════════════════════════════════════════════════
# 3. 등록 · 조회 · 허용 기능 · 한도 · 권한 · 정책 (부르는 사람 권한)
# ═══════════════════════════════════════════════════════════════════════════════
async def _do(token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None,
              sp_fallback: bool = False) -> Any:
    return await asyncio.to_thread(sk.DBX.do, token, method, path, query=query, body=body, sp_fallback=sp_fallback)


async def create_connection(token: str | None, body: dict) -> dict:
    """UC HTTP 연결 만들기 (CREATE CONNECTION on schema). 이미 있으면 409."""
    secrets = [body.get("options", {}).get(k) for k in ("bearer_token", "client_secret")]
    try:
        return await _do(token, "POST", "/api/2.1/unity-catalog/connections", body=body) or {}
    except Exception as e:  # noqa: BLE001
        msg = _redact(str(e), *secrets)
        if _already(e):
            raise Problem(409, "CONNECTION_EXISTS", "같은 이름의 연결이 이미 있습니다") from e
        raise Problem(502, "CONNECTION_FAILED", "연결을 만들지 못했습니다", msg[:300]) from e


async def register_mcp_service(token: str | None, schema_full: str, service_id: str, connection_full: str,
                               include_tools: list[str] | None, *, comment: str = "", limits: list[dict] | None = None,
                               allow_all: bool = False) -> dict:
    """MCP 서비스 등록 (USE CATALOG · USE SCHEMA · CREATE SERVICE + 연결 USE CONNECTION — 등록하는 사람만).
    같은 이름이 있으면 그대로 돌려줌. 돌려줌 = ``{full_name, created, service}``."""
    if not SCHEMA_RE.match(schema_full or ""):
        raise Problem(400, "INVALID_SCHEMA", "스키마 이름은 catalog.schema")
    if not SERVICE_ID_RE.match(service_id or ""):
        raise Problem(400, "INVALID_NAME", "서비스 이름은 소문자로 시작, 소문자 · 숫자 · 밑줄 (나중에 바꿀 수 없음)")
    full = f"{schema_full}.{service_id}"
    body = service_body(connection_full, include_tools, comment=comment, limits=limits, allow_all=allow_all)
    try:
        svc = await _do(token, "POST", "/api/2.1/unity-catalog/mcp-services",
                        query={"parent": f"schemas/{schema_full}", "mcp_service_id": service_id}, body=body)
        return {"full_name": full, "created": True, "service": svc or {}}
    except Exception as e:  # noqa: BLE001
        if _already(e):
            return {"full_name": full, "created": False, "service": await get_mcp_service(token, full)}
        if "permission" in str(e).lower() or "403" in str(e):
            raise Problem(403, "UC_PERMISSION", "MCP 서비스를 만들 권한이 없습니다 (스키마 CREATE SERVICE · 연결 USE CONNECTION)",
                          str(e)[:300]) from e
        raise Problem(502, "MCP_SERVICE_FAILED", "MCP 서비스를 등록하지 못했습니다", str(e)[:300]) from e


async def get_mcp_service(token: str | None, full: str) -> dict:
    try:
        return await _do(token, "GET", f"/api/2.1/unity-catalog/mcp-services/{check_full(full)}", sp_fallback=True) or {}
    except Exception as e:  # noqa: BLE001
        if "not found" in str(e).lower() or "does not exist" in str(e).lower():
            raise Problem(404, "NOT_FOUND", "MCP 서비스를 찾을 수 없습니다") from e
        raise Problem(502, "MCP_SERVICE_FAILED", "MCP 서비스를 읽지 못했습니다", str(e)[:300]) from e


async def list_mcp_services(token: str | None, schema_full: str, *, view: str = "FULL", max_pages: int = 20) -> list[dict]:
    """한 스키마의 MCP 서비스 (내가 볼 수 있는 것). 쪽 넘김 ``next_page_token`` 처리. 기본 제공 = ``system.ai``."""
    if not SCHEMA_RE.match(schema_full or ""):
        raise Problem(400, "INVALID_SCHEMA", "스키마 이름은 catalog.schema")
    out: list[dict] = []
    page = None
    for _ in range(max_pages):
        q = {"parent": f"schemas/{schema_full}", "view": view} | ({"page_token": page} if page else {})
        d = await _do(token, "GET", "/api/2.1/unity-catalog/mcp-services", query=q, sp_fallback=True) or {}
        out += d.get("mcp_services") or []
        page = d.get("next_page_token")
        if not page:
            break
    return out


def service_view(s: dict) -> dict:
    """MCP 서비스 응답 → 짧은 모양 (``full_name · connection · url · include_tools · all_tools · rate_limits``)."""
    cfg = s.get("config") or {}
    sel = list(cfg.get("include_tool_selectors") or [])
    conn = cfg.get("source_connection") or {}
    return {"full_name": (s.get("name") or "").removeprefix("mcp-services/"), "comment": s.get("comment") or "",
            "owner": s.get("effective_owner"), "connection": (conn.get("name") or "").removeprefix("connections/") or None,
            "url": conn.get("url"), "auth_kind": conn.get("securable_kind"), "include_tools": sel, "all_tools": not sel,
            "rate_limits": cfg.get("rate_limits") or [], "etag": s.get("etag")}


async def set_allowed_tools(token: str | None, full: str, include_tools: list[str], *, etag: str | None = None,
                            allow_all: bool = False) -> dict:
    """허용 기능 바꾸기 (MANAGE 또는 소유자). 고른 기능만 tools/list 에 나오고 나머지 호출은
    ``Tool not allowed by MCP service configuration`` (-32003). ``etag`` 를 주면 그 뒤 바뀌었을 때 실패."""
    sel = normalize_selectors(include_tools, allow_all=allow_all)
    q = {"update_mask": "config.include_tool_selectors"} | ({"etag": etag} if etag else {})
    try:
        return await _do(token, "PATCH", f"/api/2.1/unity-catalog/mcp-services/{check_full(full)}", query=q,
                         body={"config": {"include_tool_selectors": sel}}) or {}
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MCP_SERVICE_FAILED", "허용 기능을 바꾸지 못했습니다", str(e)[:300]) from e


async def set_rate_limits(token: str | None, full: str, limits: list[dict]) -> dict:
    """한도 바꾸기 (``rate_limits()`` 로 만든 목록, 빈 목록 = 한도 없음)."""
    try:
        return await _do(token, "PATCH", f"/api/2.1/unity-catalog/mcp-services/{check_full(full)}",
                         query={"update_mask": "config.rate_limits"}, body={"config": {"rate_limits": limits}}) or {}
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MCP_SERVICE_FAILED", "한도를 바꾸지 못했습니다", str(e)[:300]) from e


async def grant_execute(token: str | None, full: str, principal: str) -> dict:
    """EXECUTE 주기 (MCP 서비스 MANAGE 가 있는 사람 — 과제 오너 · 관리자). 상위 USE CATALOG · USE SCHEMA 는 따로."""
    body = grant_plan(full, principal)
    try:
        return await _do(token, "PATCH", f"/api/2.1/unity-catalog/permissions/mcp_service/{full}", body=body) or {}
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "GRANT_FAILED", "권한을 주지 못했습니다", str(e)[:300]) from e


async def revoke_execute(token: str | None, full: str, principal: str) -> dict:
    check_full(full)
    try:
        return await _do(token, "PATCH", f"/api/2.1/unity-catalog/permissions/mcp_service/{full}",
                         body={"changes": [{"principal": principal, "remove": ["EXECUTE"]}]}) or {}
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "GRANT_FAILED", "권한을 거두지 못했습니다", str(e)[:300]) from e


def callers_of(effective: dict) -> list[dict]:
    """effective-permissions 응답 → EXECUTE 를 가진 사람 · 그룹 (``inherited_from`` = 스키마 · 카탈로그 상속)."""
    out = []
    for a in (effective or {}).get("privilege_assignments") or []:
        for pr in a.get("privileges") or []:
            if pr.get("privilege") in ("EXECUTE", "ALL_PRIVILEGES"):
                out.append({"principal": a.get("principal"), "privilege": pr["privilege"],
                            "inherited_from": pr.get("inherited_from_name")})
    return out


async def execute_callers(token: str | None, full: str) -> list[dict]:
    d = await _do(token, "GET", f"/api/2.1/unity-catalog/effective-permissions/mcp_service/{check_full(full)}",
                  sp_fallback=True)
    return callers_of(d or {})


async def policies_on(token: str | None, full: str, *, include_inherited: bool = True) -> list[dict]:
    """MCP 서비스에 걸린 가드레일(서비스 정책) — 스키마 · 카탈로그에서 상속된 것 포함 (실측: 스키마 정책이 그 스키마의
    모든 MCP 서비스 tools/call 을 막음). 붙이기 · 바꾸기는 관리 › 정책(트랙 H)이 정책 API 로."""
    d = await _do(token, "GET", f"/api/2.1/unity-catalog/policies/MCP_SERVICE/{check_full(full)}",
                  query={"include_inherited": str(include_inherited).lower()}, sp_fallback=True) or {}
    return [{"name": p.get("name"), "on": p.get("on_securable_type"), "on_name": p.get("on_securable_fullname"),
             "inherited": (p.get("on_securable_type") or "").upper() != "MCP_SERVICE",
             "phases": ((p.get("service") or {}).get("phases") or []), "mode": (p.get("service") or {}).get("mode"),
             "to": p.get("to_principals") or []} for p in d.get("policies") or []]


# ═══════════════════════════════════════════════════════════════════════════════
# 4. 사용량 — system.ai_gateway.usage (일괄 적재, 실측 지연 5~10분) · 최근 것은 system.access.audit
# ═══════════════════════════════════════════════════════════════════════════════
STATUS_WORD = {200: "성공", 403: "가드레일 차단", 429: "한도 초과"}  # 실측: 정책 거부 403 · 한도 429 · 바깥 서버 오류 500


def usage_sql(services: list[str], *, days: int = 7, agent_tag: str = "agent_studio_agent") -> tuple[str, dict]:
    """MCP 서비스 tools/call 사용량 (서비스 · 기능 · 날짜 · 부른 사람 · 에이전트 요청 태그 · 상태). 이름은 매개변수로."""
    if not services:
        raise Problem(400, "SERVICES_REQUIRED", "MCP 서비스 이름이 필요합니다")
    for s in services:
        check_full(s)
    names = ", ".join(f":s{i}" for i in range(len(services)))
    stmt = (
        "SELECT date(event_time) AS day, service_name, mcp_metadata.tool_name AS tool, requester, "
        f"coalesce(request_tags[:agent_tag], '') AS agent, status_code, count(*) AS calls, "
        "avg(latency_ms) AS avg_latency_ms "
        "FROM system.ai_gateway.usage "
        "WHERE service_type = 'MCP_SERVICE' AND mcp_metadata.json_rpc_method = 'tools/call' "
        f"AND service_name IN ({names}) "
        "AND event_time >= current_timestamp() - make_interval(0, 0, 0, CAST(:days AS INT)) "
        "GROUP BY 1, 2, 3, 4, 5, 6")
    params = {f"s{i}": s for i, s in enumerate(services)} | {"days": str(max(1, min(int(days), 90))), "agent_tag": agent_tag}
    return stmt, params


def audit_sql(services: list[str], *, hours: int = 6) -> tuple[str, dict]:
    """사용량 표에 아직 안 들어온 최근 호출 — 감사 로그 ``mcpService · mcpCall`` (공식 예시 그대로)."""
    for s in services:
        check_full(s)
    names = ", ".join(f":s{i}" for i in range(len(services)))
    stmt = (
        "SELECT event_time, user_identity.email AS caller, request_params.fully_qualified_name AS service_name, "
        "request_params.tool_name AS tool, user_agent AS client, response.status_code AS status_code "
        "FROM system.access.audit WHERE service_name = 'mcpService' AND action_name = 'mcpCall' "
        "AND request_params.json_rpc_method = 'tools/call' "
        f"AND request_params.fully_qualified_name IN ({names}) "
        "AND event_date >= current_date() - INTERVAL 1 DAYS "
        "AND event_time >= current_timestamp() - make_interval(0, 0, 0, 0, CAST(:hours AS INT)) "
        "ORDER BY event_time DESC LIMIT 200")
    return stmt, {f"s{i}": s for i, s in enumerate(services)} | {"hours": str(max(1, min(int(hours), 48)))}


def summarize_usage(rows: list[dict]) -> dict:
    """사용량 행 → ``{calls, ok, blocked, limited, errors, by_service, by_tool, by_agent, by_day}`` (숫자는 문자열로 와도 됨)."""
    from collections import defaultdict

    def n(v) -> int:
        try:
            return int(float(v or 0))
        except (TypeError, ValueError):
            return 0

    tot = {"calls": 0, "ok": 0, "blocked": 0, "limited": 0, "errors": 0}
    by: dict[str, dict[str, int]] = {k: defaultdict(int) for k in ("service", "tool", "agent", "day")}
    for r in rows or []:
        c, sc = n(r.get("calls")), n(r.get("status_code"))
        tot["calls"] += c
        tot["ok" if sc < 400 else "blocked" if sc == 403 else "limited" if sc == 429 else "errors"] += c
        by["service"][r.get("service_name") or ""] += c
        by["tool"][f"{r.get('service_name')}:{r.get('tool')}"] += c
        by["agent"][r.get("agent") or ""] += c
        by["day"][str(r.get("day") or "")] += c
    srt = lambda d: [{"key": k, "calls": v} for k, v in sorted(d.items(), key=lambda kv: -kv[1])]  # noqa: E731
    return tot | {"by_service": srt(by["service"]), "by_tool": srt(by["tool"]), "by_agent": srt(by["agent"]),
                  "by_day": sorted(({"day": k, "calls": v} for k, v in by["day"].items()), key=lambda x: x["day"]),
                  "source": "system.ai_gateway.usage"}


def _run_sql(token: str | None, warehouse_id: str, stmt: str, params: dict) -> list[dict]:
    from databricks.sdk.service.sql import StatementParameterListItem

    w = sk.DBX._user(token)
    r = w.statement_execution.execute_statement(
        statement=stmt, warehouse_id=warehouse_id, wait_timeout="30s",
        parameters=[StatementParameterListItem(name=k, value=str(v)) for k, v in params.items()])
    t0 = time.time()
    while r.status and r.status.state and r.status.state.value in ("PENDING", "RUNNING") and time.time() - t0 < 90:
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    if not r.status or r.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"{r.status.state.value if r.status else '?'}: {getattr(getattr(r.status, 'error', None), 'message', '')}")
    cols = [c.name for c in (r.manifest.schema.columns or [])] if r.manifest and r.manifest.schema else []
    return [dict(zip(cols, row)) for row in ((r.result.data_array if r.result else None) or [])]


async def read_usage(token: str | None, warehouse_id: str, services: list[str], *, days: int = 7,
                     runner: Callable[..., list[dict]] | None = None) -> dict:
    """MCP 서비스 사용량 요약 — 부르는 사람 권한(시스템 표 SELECT 필요). 표는 일괄 적재라 최근 몇 분은 빠질 수 있음."""
    stmt, params = usage_sql(services, days=days)
    try:
        rows = await asyncio.to_thread(runner or _run_sql, token, warehouse_id, stmt, params)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "USAGE_QUERY_FAILED", "사용량을 조회하지 못했습니다 (system.ai_gateway.usage 읽기 권한 필요)",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    return summarize_usage(rows) | {"days": days, "services": services, "rows": rows}
