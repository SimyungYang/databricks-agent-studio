"""/api/connectors — external source gallery (UI v2 데이터 · 지식 › 외부 원천, ui-plan-v2 5.12.1).

The gallery lists 36 sources in six groups. Each source declares how it is connected — the screen shows only the
plain wording (복제 적재 · 실시간 조회 · 도구로 호출); the Databricks path lives in ``path``:

| method    | path         | Databricks feature (nothing re-implemented)                                         |
|-----------|--------------|--------------------------------------------------------------------------------------|
| replicate | lfc_saas     | Lakeflow Connect managed connector — UC connection (OAuth in Databricks) + ingestion pipeline |
| replicate | lfc_query    | Lakeflow Connect query-based connector — the same DB connection + ingestion pipeline |
| replicate | files        | UC volume / external location → the document ingest wizard (data module)            |
| replicate | sftp         | Lakeflow Connect SFTP — UC connection; Auto Loader pipeline is made in Databricks     |
| live      | federation   | Lakehouse Federation — UC connection; views over ``remote_query`` in the project schema |
| live      | sharing      | Delta Sharing / Marketplace — catalog from a share, or an existing shared catalog    |
| tool      | mcp          | UC HTTP connection + MCP service (``tools.register_external_mcp``)                    |
| tool      | http         | UC HTTP connection (a function tool is added in 과제 › 도구)                          |

Every Databricks call uses the **request user's** token (OBO). Nothing secret is stored here: passwords and tokens
go straight into the UC connection. A connected source is a ``data.connections`` row (kind ``external``) whose
config keeps the connector id, method and the Databricks object names — so it shows up in the data · 지식 list.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, MetaData, Table, Text, and_, desc, select, update
from sqlalchemy.dialects.postgresql import UUID

from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_builder
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/connectors", tags=["connectors"])

_md = MetaData()
T_REQ = Table(
    "requests", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("connector_id", Text), Column("source_name", Text),
    Column("category", Text), Column("purpose", Text), Column("project_id", UUID(as_uuid=True)),
    Column("requested_by", Text), Column("status", Text), Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)), Column("comment", Text),
    Column("created_at", DateTime(timezone=True)), schema="connectors")

# ═══════════════════════════════════════════════════════════════════════════════
# Catalog (pure data — unit tested)
# ═══════════════════════════════════════════════════════════════════════════════
CATEGORIES = [("collab", "협업 문서"), ("business", "업무 시스템"), ("message", "메시지 · 메일"),
              ("database", "데이터베이스"), ("files", "파일 저장소"), ("other", "기타")]
METHOD_LABEL = {"replicate": "복제 적재", "live": "실시간 조회", "tool": "도구로 호출"}
METHOD_HINT = {"replicate": "주기적으로 복사해 둡니다", "live": "원래 자리에서 바로 조회합니다",
               "tool": "에이전트가 기능을 부릅니다"}
PATH_FEATURE = {
    "lfc_saas": "Lakeflow Connect 관리형 커넥터", "lfc_query": "Lakeflow Connect 조회형 커넥터",
    "files": "UC 볼륨 · 외부 위치 + 문서 수집 Job", "sftp": "Lakeflow Connect SFTP (Auto Loader)",
    "federation": "Lakehouse Federation (remote_query 뷰)", "sharing": "Delta Sharing · Marketplace",
    "mcp": "UC HTTP 연결 + MCP 서비스", "http": "UC HTTP 연결 + 함수 도구",
}
# How the account step works per path: oauth_ui = made in Databricks (browser sign-in) then picked here;
# password = host · user · password typed here (goes into the UC connection); token = URL + token; none = no account
PATH_AUTH = {"lfc_saas": "oauth_ui", "lfc_query": "password", "federation": "password", "sftp": "password",
             "files": "none", "sharing": "none", "mcp": "token", "http": "token"}

# (id, name, category, [(method, path, uc_type)], agent use, release status)
_RAW: list[tuple] = [
    ("confluence", "Confluence", "collab", [("replicate", "lfc_saas", "CONFLUENCE")], "문서 검색", "GA (2026-04)"),
    ("sharepoint", "SharePoint", "collab", [("replicate", "lfc_saas", "SHAREPOINT")], "문서 검색", "Beta"),
    ("google_drive", "Google Drive", "collab", [("replicate", "lfc_saas", "GOOGLE_DRIVE")], "문서 검색", "GA (2026-08)"),
    ("onedrive", "OneDrive", "collab", [("replicate", "lfc_saas", "SHAREPOINT")], "문서 검색",
     "확인 필요 — SharePoint 커넥터 범위"),
    ("box", "Box", "collab", [("tool", "mcp", "HTTP")], "도구 — 파일 찾기 · 읽기", "확인 필요 — 외부 MCP"),
    ("notion", "Notion", "collab", [("tool", "mcp", "HTTP")], "도구 — 페이지 찾기 · 읽기", "확인 필요 — 외부 MCP"),
    ("salesforce", "Salesforce", "business", [("replicate", "lfc_saas", "SALESFORCE")], "표 질문 (고객 · 영업 기회)", "GA"),
    ("servicenow", "ServiceNow", "business", [("replicate", "lfc_saas", "SERVICENOW")],
     "표 질문 + 문서 검색 (지식 문서)", "GA (2025-08)"),
    ("workday", "Workday", "business", [("replicate", "lfc_saas", "WORKDAY_RAAS")], "표 질문 (인사 · 조직)",
     "보고서 Public Preview · HCM Beta"),
    ("jira", "Jira", "business", [("replicate", "lfc_saas", "JIRA")], "표 질문 (이슈 · 일정)", "Beta"),
    ("sap", "SAP", "business", [("live", "sharing", "")], "표 질문 (재무 · 구매)", "확인 필요 — SAP 데이터 공유"),
    ("hubspot", "HubSpot", "business", [("replicate", "lfc_saas", "HUBSPOT")], "표 질문 (마케팅 · 고객)",
     "GA (2026-05, Sage 확인)"),
    ("zendesk", "Zendesk", "business", [("replicate", "lfc_saas", "ZENDESK")], "문서 검색 (상담 티켓)", "Beta"),
    ("dynamics365", "Dynamics 365", "business", [("replicate", "lfc_saas", "DYNAMICS365")], "표 질문 (영업 · 고객)",
     "Public Preview"),
    ("netsuite", "NetSuite", "business", [("replicate", "lfc_saas", "NETSUITE")], "표 질문 (재무)", "GA (2026-08)"),
    ("slack", "Slack", "message", [("tool", "mcp", "HTTP")], "도구 — 채널 검색 · 메시지 보내기", "확인 필요 — 외부 MCP"),
    ("teams", "Teams", "message", [("tool", "mcp", "HTTP")], "도구 — 대화 검색 · 메시지 보내기", "확인 필요 — 외부 MCP"),
    ("gmail", "Gmail", "message", [("tool", "mcp", "HTTP")], "도구 — 메일 찾기 · 초안", "확인 필요 — 외부 MCP"),
    ("outlook", "Outlook", "message", [("replicate", "lfc_saas", "OUTLOOK")], "문서 검색 (메일) · 도구 (보내기)", "Beta"),
    ("oracle", "Oracle", "database", [("live", "federation", "ORACLE"), ("replicate", "lfc_query", "ORACLE")],
     "표 질문 — 복제 적재도 가능", "연합 GA (2025-07) · 조회형 GA (2026-05)"),
    ("sqlserver", "SQL Server", "database", [("live", "federation", "SQLSERVER"), ("replicate", "lfc_query", "SQLSERVER")],
     "표 질문 — 복제 적재도 가능", "연합 GA · 조회형 GA (2026-05) · CDC GA (2025-09)"),
    ("postgresql", "PostgreSQL", "database",
     [("live", "federation", "POSTGRESQL"), ("replicate", "lfc_query", "POSTGRESQL")],
     "표 질문 — 복제 적재도 가능", "연합 GA · 조회형 GA (2026-05) · CDC Public Preview"),
    ("mysql", "MySQL", "database", [("live", "federation", "MYSQL"), ("replicate", "lfc_query", "MYSQL")],
     "표 질문 — 복제 적재도 가능", "연합 GA · 조회형 GA (2026-05) · CDC GA (2026-10)"),
    ("snowflake", "Snowflake", "database", [("live", "federation", "SNOWFLAKE")], "표 질문", "연합 GA"),
    ("bigquery", "BigQuery", "database", [("live", "federation", "BIGQUERY")], "표 질문", "연합 GA"),
    ("redshift", "Redshift", "database", [("live", "federation", "REDSHIFT")], "표 질문", "연합 GA"),
    ("teradata", "Teradata", "database", [("live", "federation", "TERADATA"), ("replicate", "lfc_query", "TERADATA")],
     "표 질문", "연합 GA (2025-07) · 조회형 GA (2026-05)"),
    ("s3", "S3", "files", [("replicate", "files", "")], "문서 검색 · 표 질문", "확인 필요 — 외부 위치 · 볼륨"),
    ("adls", "ADLS", "files", [("replicate", "files", "")], "문서 검색 · 표 질문", "확인 필요 — 외부 위치 · 볼륨"),
    ("gcs", "GCS", "files", [("replicate", "files", "")], "문서 검색 · 표 질문", "확인 필요 — 외부 위치 · 볼륨"),
    ("sftp", "SFTP", "files", [("replicate", "sftp", "SFTP")], "문서 검색 · 표 질문",
     "Public Preview (FAQ) · GA (2026-07 릴리스 노트) 상충"),
    ("web", "웹 페이지", "other", [("replicate", "files", "")], "문서 검색 (사내 · 공개 웹)", "확인 필요 — 수집 Job"),
    ("glean", "Glean", "other", [("tool", "mcp", "HTTP")], "도구 — 사내 문서 · 위키 통합 검색", "확인 필요 — 외부 MCP"),
    ("rest_api", "REST API", "other", [("tool", "http", "HTTP")], "도구 — 정해진 조회 · 처리", "확인 필요"),
    ("mcp", "외부 MCP 서버", "other", [("tool", "mcp", "HTTP")], "도구 — 서버가 주는 기능 그대로", "확인 필요 — 실측 성공"),
    ("delta_sharing", "데이터 공유 받기", "other", [("live", "sharing", "")], "표 질문 (다른 회사 · 부서가 공유한 표)",
     "확인 필요 — 실측 (기존 공유 카탈로그 등록)"),
    ("marketplace", "데이터 마켓", "other", [("live", "sharing", "")], "표 질문 (외부 데이터 상품)", "확인 필요"),
]
# Sources that can be set up end-to-end from this screen today (others: account step deep-links to Databricks)
_GA_PREFIX = ("GA", "연합 GA")


def _gated(release: str) -> bool:
    """Beta · Preview · unconfirmed sources wait for a platform admin to open them (ui-plan-v2 5.12.1)."""
    return not release.startswith(_GA_PREFIX)


CONNECTORS: list[dict] = [
    {"id": i, "name": n, "category": c, "category_label": dict(CATEGORIES)[c],
     "methods": [{"method": m, "label": METHOD_LABEL[m], "path": p, "uc_type": t, "auth": PATH_AUTH[p],
                  "feature": PATH_FEATURE[p]} for m, p, t in ms],
     "method": ms[0][0], "method_label": METHOD_LABEL[ms[0][0]], "agent_use": use, "release": rel,
     "gated": _gated(rel)}
    for i, n, c, ms, use, rel in _RAW
]
BY_ID = {c["id"]: c for c in CONNECTORS}


def search_connectors(items: list[dict], q: str | None = None, category: str | None = None,
                      method: str | None = None) -> list[dict]:
    """Gallery filter: name / agent-use text contains ``q`` (case-insensitive), exact category, any method."""
    out = items
    if category:
        out = [c for c in out if c["category"] == category]
    if method:
        out = [c for c in out if any(m["method"] == method for m in c["methods"])]
    if q and q.strip():
        ql = q.strip().lower()
        out = [c for c in out if ql in (c["name"] + " " + c["agent_use"] + " " + c["category_label"]).lower()
               or ql in c["id"]]
    return out


def page_of(items: list, page: int, size: int) -> dict:
    size = max(1, min(size, 200))
    total = len(items)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    return {"items": items[(page - 1) * size: page * size], "total": total, "page": page, "size": size}


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks gateway (tests replace ``GW``) — the data module's OBO client
# ═══════════════════════════════════════════════════════════════════════════════
class Gateway:
    def _dbx(self):
        from backend.modules import data_connect

        return data_connect.DBX

    def do(self, token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None) -> Any:
        return self._dbx().do(token, method, path, query=query, body=body)

    def sql(self, token: str | None, statement: str) -> list[list]:
        return self._dbx().sql(token, statement)

    def connections(self, token: str | None) -> list[dict]:
        w = self._dbx().client(token)
        return [{"name": c.name, "type": getattr(c.connection_type, "value", str(c.connection_type)),
                 "owner": c.owner, "comment": c.comment, "options": {k: v for k, v in (c.options or {}).items()
                                                                     if k in ("host", "port", "base_path", "is_mcp_connection")}}
                for c in w.connections.list()]

    def me(self, token: str | None) -> str:
        return self._dbx().client(token).current_user.me().user_name or ""


GW = Gateway()


def workspace_url(path: str = "") -> str:
    from backend.modules import data_connect

    return data_connect.workspace_url(path)


def _redact(msg: str, secrets: list[str | None]) -> str:
    for s in secrets:
        if s:
            msg = msg.replace(s, "***")
    return msg


async def _call(fn, *a, secrets: list[str | None] | None = None, code: str = "DATABRICKS_FAILED",
                title: str = "Databricks 작업에 실패했습니다", **kw):
    """Thread + error mapping: permission → 403 with the reason, anything else → 502. Secrets never leak."""
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except Problem:
        raise
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 필요합니다", str(e)) from e
    except Exception as e:  # noqa: BLE001
        msg = _redact(str(e), secrets or [])[:400]
        low = msg.lower()
        if any(k in low for k in ("does not have", "permission", "forbidden", "not authorized", "403")):
            raise Problem(403, "DATABRICKS_PERMISSION", "Databricks 권한이 없습니다", msg) from e
        if "already exists" in low:
            raise Problem(409, "ALREADY_EXISTS", "같은 이름이 이미 있습니다", msg) from e
        raise Problem(502, code, title, msg) from e


# ═══════════════════════════════════════════════════════════════════════════════
# SQL builders (pure — unit tested)
# ═══════════════════════════════════════════════════════════════════════════════
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,38}[a-z0-9]$")
IDENT_RE = re.compile(r"^[A-Za-z0-9_$-]{1,128}$")
SRC_TABLE_RE = re.compile(r"^[A-Za-z0-9_$-]{1,128}\.[A-Za-z0-9_$-]{1,128}$")


def sql_str(s: str) -> str:
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def remote_view_sql(view_full: str, connection: str, uc_type: str, database: str | None, src_table: str,
                    columns: list[str] | None = None) -> str:
    """``CREATE OR REPLACE VIEW … AS SELECT * FROM remote_query(...)`` — live query through Lakehouse Federation
    (needs only USE CONNECTION; no foreign catalog / CREATE CATALOG)."""
    if not SRC_TABLE_RE.match(src_table):
        raise Problem(400, "INVALID_TABLE", "원천 표는 스키마.표 형식으로 적으세요", src_table)
    cols = ", ".join(columns) if columns else "*"
    if columns and not all(IDENT_RE.match(c) for c in columns):
        raise Problem(400, "INVALID_COLUMN", "컬럼 이름에 쓸 수 없는 문자가 있습니다")
    inner = f"SELECT {cols} FROM {src_table}"
    args = [sql_str(connection)]
    if database:
        if not IDENT_RE.match(database):
            raise Problem(400, "INVALID_DATABASE", "데이터베이스 이름이 올바르지 않습니다")
        args.append(f"database => {sql_str(database)}")
    args.append(f"query => {sql_str(inner)}")
    parts = view_full.split(".")
    return (f"CREATE OR REPLACE VIEW {'.'.join(f'`{p}`' for p in parts)} "
            f"COMMENT {sql_str('Agent Studio 외부 원천 (실시간 조회) · ' + uc_type)} "
            f"AS SELECT * FROM remote_query({', '.join(args)})")


def lfc_pipeline_body(name: str, connection: str, tables: list[str], catalog: str, schema: str, *,
                      database: str | None = None, cursor: str | None = None, prefix: str = "") -> dict:
    """Lakeflow Connect ingestion pipeline (triggered, serverless). Query-based sources need a cursor column."""
    objs = []
    for t in tables:
        if not SRC_TABLE_RE.match(t):
            raise Problem(400, "INVALID_TABLE", "가져올 항목은 스키마.표 형식으로 적으세요", t)
        s, tb = t.split(".", 1)
        o: dict[str, Any] = {"source_schema": s, "source_table": tb, "destination_catalog": catalog,
                             "destination_schema": schema,
                             "destination_table": f"{prefix}{tb}".lower()[:120] if prefix else None}
        if database:
            o["source_catalog"] = database
        if cursor:
            if not IDENT_RE.match(cursor):
                raise Problem(400, "INVALID_COLUMN", "기준 컬럼 이름이 올바르지 않습니다")
            o["table_configuration"] = {"query_based_connector_config": {"cursor_columns": [cursor]}}
        objs.append({"table": {k: v for k, v in o.items() if v is not None}})
    if not objs:
        raise Problem(400, "SCOPE_REQUIRED", "가져올 항목을 하나 이상 고르세요")
    return {"name": name, "catalog": catalog, "schema": schema, "serverless": True, "continuous": False,
            "ingestion_definition": {"connection_name": connection, "objects": objs}}


def handoff_pipeline(pb: dict) -> dict:
    """"Databricks 에서 마저 만들기": the ingestion pipeline the screen would have created — shown pre-filled with
    the Databricks screen link (no secrets: the account is already a UC connection)."""
    o = pb["ingestion_definition"]
    return {"link": workspace_url("/pipelines/create?type=ingestion"), "title": "수집 파이프라인 만들기",
            "values": [["이름", pb["name"]], ["연결", o["connection_name"]], ["저장 위치", f"{pb['catalog']}.{pb['schema']}"],
                       ["가져올 항목", ", ".join(f"{x['table']['source_schema']}.{x['table']['source_table']}"
                                            for x in o["objects"])]],
            "json": pb}


def connection_options(uc_type: str, new: "NewAccount") -> dict[str, str]:
    """UC connection options for password-style sources (federation · query-based · SFTP)."""
    if not new.host or not new.user or not new.password:
        raise Problem(400, "ACCOUNT_REQUIRED", "주소 · 사용자 · 비밀번호를 모두 적으세요")
    default_port = {"POSTGRESQL": "5432", "MYSQL": "3306", "SQLSERVER": "1433", "ORACLE": "1521",
                    "REDSHIFT": "5439", "TERADATA": "1025", "SFTP": "22", "SNOWFLAKE": "443"}.get(uc_type, "")
    opts = {"host": new.host.strip(), "port": str(new.port or default_port), "user": new.user,
            "password": new.password}
    if uc_type == "SNOWFLAKE":
        opts.pop("port", None)
        opts["sfWarehouse"] = new.warehouse or ""
    if uc_type == "ORACLE" and new.database:
        opts["service_name"] = new.database
    if uc_type == "SFTP" and new.key_fingerprint:
        opts["key_fingerprint"] = new.key_fingerprint
    return {k: v for k, v in opts.items() if v != ""}


# ═══════════════════════════════════════════════════════════════════════════════
# Gallery
# ═══════════════════════════════════════════════════════════════════════════════
async def _visible_projects(x: Ctx) -> dict:
    st = get_state()
    async with st.engine.connect() as conn:
        return {p["id"]: p for p in await repo.list_projects(conn) if project_roles(x, p)}


async def _connected(x: Ctx) -> dict[str, list[dict]]:
    """connector id → connected blocks (data.connections kind external) in the caller's projects."""
    from backend.modules.data_connect import T_CONN

    st = get_state()
    visible = await _visible_projects(x)
    if not visible:
        return {}
    async with st.engine.connect() as conn:
        rows = repo.rows((await conn.execute(select(T_CONN).where(and_(
            T_CONN.c.project_id.in_(list(visible)), T_CONN.c.kind == "external",
            T_CONN.c.status != "archived")))).all())
    out: dict[str, list[dict]] = {}
    for r in rows:
        cid = (r.get("config") or {}).get("connector")
        if cid:
            out.setdefault(cid, []).append({"id": r["id"], "display_name": r["display_name"],
                                            "project_key": visible[r["project_id"]]["key"]})
    return out


@router.get("", operation_id="connectors_gallery")
async def gallery(q: str | None = None, category: str | None = None, method: str | None = None,
                  page: int = 1, size: int = 100, x: Ctx = Depends(ctx)):
    connected = await _connected(x)
    base = search_connectors(CONNECTORS, q, None, method)
    counts = {c: sum(1 for i in base if i["category"] == c) for c, _ in CATEGORIES}
    items = search_connectors(base, None, category, None)
    items = [i | {"connected": connected.get(i["id"], [])} for i in items]
    return page_of(items, page, size) | {
        "counts": counts, "all": len(base), "categories": [{"id": c, "label": l} for c, l in CATEGORIES],
        "methods": [{"id": k, "label": v, "hint": METHOD_HINT[k]} for k, v in METHOD_LABEL.items()]}


@router.get("/requests", operation_id="connectors_requests")
async def requests(status: str | None = None, page: int = 1, size: int = 50, x: Ctx = Depends(ctx)):
    """Admins see every request (작업함 › 관리자); others see their own."""
    st = get_state()
    async with st.engine.connect() as conn:
        qy = select(T_REQ)
        if not x.is_admin:
            qy = qy.where(T_REQ.c.requested_by == x.email)
        if status:
            qy = qy.where(T_REQ.c.status == status)
        rows = repo.rows((await conn.execute(qy.order_by(desc(T_REQ.c.created_at)).limit(500))).all())
        projects = {p["id"]: p["key"] for p in await repo.list_projects(conn)}
    return page_of([r | {"project_key": projects.get(r["project_id"])} for r in rows], page, size)


@router.get("/{connector_id}", operation_id="connectors_detail")
async def detail(connector_id: str, x: Ctx = Depends(ctx)):
    c = BY_ID.get(connector_id)
    if not c:
        raise not_found("원천")
    connected = await _connected(x)
    return c | {"connected": connected.get(connector_id, []),
                "links": {"create_connection": workspace_url("/explore/connections"),
                          "marketplace": workspace_url("/marketplace"),
                          "marketplace_mcp": workspace_url("/marketplace?assetType=MCP"),
                          "docs": "https://docs.databricks.com/aws/en/ingestion/lakeflow-connect/"}}


@router.get("/{connector_id}/accounts", operation_id="connectors_accounts")
async def accounts(connector_id: str, method: str | None = None, x: Ctx = Depends(ctx)):
    """Account step: UC connections of the matching type the caller can use (theirs first), or — for data
    sharing — providers and existing shared catalogs."""
    c = BY_ID.get(connector_id)
    if not c:
        raise not_found("원천")
    m = next((m for m in c["methods"] if not method or m["method"] == method), c["methods"][0])
    token = x.caller.user_token
    out: dict[str, Any] = {"method": m, "links": {"create_connection": workspace_url("/explore/connections"),
                                                  "marketplace": workspace_url("/marketplace")}}
    if m["path"] == "sharing":
        def shared():
            rows = GW.sql(token, "SELECT catalog_name, catalog_owner, comment FROM system.information_schema.catalogs "
                                 "ORDER BY catalog_name LIMIT 1000")
            return rows

        try:
            provs = await _call(GW.do, token, "GET", "/api/2.1/unity-catalog/providers")
        except Problem as e:
            provs = {"error": e.detail or e.title}
        try:
            w = await _call(_shared_catalogs, token)
        except Problem as e:
            w = {"error": e.detail or e.title}
        out["providers"] = [{"name": p.get("name"), "type": p.get("authentication_type")}
                            for p in (provs or {}).get("providers", [])][:300] if isinstance(provs, dict) and "error" not in provs else provs
        out["shared_catalogs"] = w
        return out
    if m["path"] == "files":
        return out | {"hint": "과제 볼륨이나 외부 위치에 연결된 볼륨 경로를 고르면 문서 연결 마법사로 이어집니다"}
    me = (x.email or "").lower()
    try:
        conns = await _call(GW.connections, token)
    except Problem as e:
        return out | {"connections": [], "error": e.detail or e.title}
    want = m["uc_type"]
    items = [k | {"mine": (k.get("owner") or "").lower() == me} for k in conns
             if want and k["type"] == want]
    items.sort(key=lambda k: (not k["mine"], k["name"]))
    return out | {"connections": items[:200], "total": len(items)}


def _shared_catalogs(token: str | None) -> list[dict]:
    rows = GW.sql(token, "SELECT catalog_name, catalog_owner, comment FROM system.information_schema.catalogs "
                         "WHERE catalog_name NOT IN ('system', 'samples') ORDER BY catalog_name LIMIT 1000")
    from backend.modules import data_connect

    w = data_connect.DBX.client(token)
    out = []
    for r in rows:
        try:
            info = w.catalogs.get(r[0])
        except Exception:  # noqa: BLE001
            continue
        if getattr(info.catalog_type, "value", "") == "DELTASHARING_CATALOG":
            out.append({"name": r[0], "owner": r[1], "provider": info.provider_name, "share": info.share_name,
                        "comment": r[2]})
    return out


@router.get("/sharing/providers/{provider}/shares", operation_id="connectors_shares")
async def shares(provider: str, x: Ctx = Depends(ctx)):
    d = await _call(GW.do, x.caller.user_token, "GET", f"/api/2.1/unity-catalog/providers/{provider}/shares")
    return {"items": [{"name": s.get("name")} for s in (d or {}).get("shares", [])]}


# ═══════════════════════════════════════════════════════════════════════════════
# Setup (account → scope → confirm)
# ═══════════════════════════════════════════════════════════════════════════════
class NewAccount(BaseModel):
    host: str | None = None
    port: int | None = None
    user: str | None = None
    password: str | None = Field(default=None, repr=False)
    database: str | None = None
    warehouse: str | None = None
    key_fingerprint: str | None = None
    url: str | None = None
    token: str | None = Field(default=None, repr=False)


class Scope(BaseModel):
    tables: list[str] = Field(default=[], max_length=50)   # schema.table (replicate · live)
    database: str | None = None
    cursor: str | None = None                             # query-based replicate
    columns: list[str] | None = None
    catalog: str | None = None                            # sharing: an existing shared catalog
    provider: str | None = None                           # sharing: make a catalog from provider · share
    share: str | None = None
    path: str | None = None                               # files: volume path
    tools: list[str] = []                                 # mcp: allowed tools (empty = all)
    run_now: bool = True


class SetupIn(BaseModel):
    project: str
    display_name: str = Field(min_length=1, max_length=200)
    name: str | None = None
    method: str | None = None
    connection_name: str | None = None                    # existing UC connection
    new_account: NewAccount | None = None
    scope: Scope = Scope()
    description: str = ""


def slug(s: str, fallback: str) -> str:
    v = re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")
    v = re.sub(r"^[^a-z]+", "", v)[:40].rstrip("_")
    return v if NAME_RE.match(v or "") else fallback


async def _approved_request(project_id, connector_id: str) -> bool:
    st = get_state()
    async with st.engine.connect() as conn:
        r = (await conn.execute(select(T_REQ.c.id).where(and_(
            T_REQ.c.connector_id == connector_id, T_REQ.c.project_id == project_id,
            T_REQ.c.status.in_(["approved", "done"]))))).first()
    return bool(r)


@router.post("/{connector_id}/setup", status_code=201, operation_id="connectors_setup")
async def setup(connector_id: str, body: SetupIn, x: Ctx = Depends(ctx)):
    from backend.modules import data_connect as dc

    c = BY_ID.get(connector_id)
    if not c:
        raise not_found("원천")
    m = next((m for m in c["methods"] if not body.method or m["method"] == body.method), None)
    if m is None:
        raise Problem(400, "METHOD_UNSUPPORTED", "이 원천은 그 연결 방식을 쓰지 않습니다")
    st = get_state()
    async with st.engine.connect() as conn:
        p = await dc._project(conn, body.project)
    require_builder(x, p)
    if c["gated"] and not x.is_admin and not await _approved_request(p["id"], connector_id):
        raise Problem(403, "ADMIN_APPROVAL_REQUIRED", "관리자가 이 원천을 열어 준 뒤 연결할 수 있습니다",
                      "갤러리에서 '요청하기'로 관리자에게 보내세요")
    token = x.caller.user_token
    name = slug(body.name or body.display_name, f"{connector_id}_{uuid7().hex[:6]}")
    catalog, schema = st.settings.catalog, st.settings.project_schema(p["key"])
    secrets = [body.new_account.password if body.new_account else None,
               body.new_account.token if body.new_account else None]
    created: list[dict] = []
    resource_ref = None
    config: dict[str, Any] = {"connector": connector_id, "method": m["method"], "path": m["path"],
                              "source_name": c["name"], "agent_use": c["agent_use"]}
    status = "ready"

    async def ensure_connection() -> str:
        if body.connection_name:
            return body.connection_name
        if not body.new_account:
            raise Problem(400, "ACCOUNT_REQUIRED", "쓸 계정(연결)을 고르거나 새로 적으세요")
        if m["auth"] == "oauth_ui":
            raise Problem(400, "OAUTH_IN_DATABRICKS", "이 원천의 계정 연결은 Databricks 화면에서 로그인해 만듭니다",
                          workspace_url("/explore/connections"))
        cname = f"agt_{p['key'].replace('-', '_')}_{name}"[:60]
        cbody = {"name": cname, "connection_type": m["uc_type"],
                 "options": connection_options(m["uc_type"], body.new_account),
                 "comment": f"Agent Studio {c['name']} ({p['key']})"}
        await _call(GW.do, token, "POST", "/api/2.1/unity-catalog/connections", body=cbody, secrets=secrets,
                    code="CONNECTION_FAILED", title="계정 연결을 만들지 못했습니다")
        created.append({"kind": "connection", "name": cname, "link": workspace_url(f"/explore/connections/{cname}")})
        return cname

    path = m["path"]
    if path == "federation":
        cname = await ensure_connection()
        if not body.scope.tables:
            raise Problem(400, "SCOPE_REQUIRED", "조회할 표를 하나 이상 적으세요 (스키마.표)")
        views = []
        for t in body.scope.tables:
            vname = f"ext_{name}_{t.split('.')[-1]}".lower()
            vname = re.sub(r"[^a-z0-9_]", "_", vname)[:120]
            full = f"{catalog}.{schema}.{vname}"
            stmt = remote_view_sql(full, cname, m["uc_type"], body.scope.database, t, body.scope.columns)
            await _call(GW.sql, token, stmt, code="VIEW_FAILED", title="실시간 조회 뷰를 만들지 못했습니다")
            views.append(full)
            created.append({"kind": "view", "name": full, "link": workspace_url(f"/explore/data/{catalog}/{schema}/{vname}")})
        rows = await _call(GW.sql, token, f"SELECT count(*) FROM {'.'.join(f'`{s}`' for s in views[0].split('.'))}",
                           code="VIEW_CHECK_FAILED", title="만든 뷰를 조회하지 못했습니다")
        config |= {"connection": cname, "database": body.scope.database, "tables": views, "check_rows": rows[0][0]}
        resource_ref = views[0]
    elif path in ("lfc_saas", "lfc_query"):
        cname = await ensure_connection()
        pname = f"agt-{p['key']}-{name}".replace("_", "-")[:100]
        pb = lfc_pipeline_body(pname, cname, body.scope.tables, catalog, schema,
                               database=body.scope.database if path == "lfc_query" else None,
                               cursor=body.scope.cursor if path == "lfc_query" else None, prefix=f"ext_{name}_")
        tables = [o["table"].get("destination_table") or o["table"]["source_table"] for o in
                  pb["ingestion_definition"]["objects"]]
        config |= {"connection": cname, "tables": [f"{catalog}.{schema}.{t}" for t in tables]}
        try:
            r = await _call(GW.do, token, "POST", "/api/2.0/pipelines", body=pb, code="PIPELINE_FAILED",
                            title="수집 파이프라인을 만들지 못했습니다")
        except Problem as e:
            if e.status != 403:
                raise
            # the app has no pipelines user scope yet (리드 2026-12-11: SP 대행 보류) → finish in Databricks with
            # the values the user already entered (screen shows them + a deep link)
            r = None
            config |= {"handoff": handoff_pipeline(pb), "next": "Databricks 에서 수집 파이프라인을 마저 만드세요 (값은 미리 채워 둠)"}
            status = "draft"
            resource_ref = cname
        if r is not None:
            pid = r.get("pipeline_id")
            created.append({"kind": "pipeline", "name": pname, "id": pid, "link": workspace_url(f"/pipelines/{pid}")})
            update_id = None
            if body.scope.run_now and pid:
                u = await _call(GW.do, token, "POST", f"/api/2.0/pipelines/{pid}/updates", body={},
                                code="PIPELINE_START_FAILED", title="첫 수집을 시작하지 못했습니다")
                update_id = (u or {}).get("update_id")
            config |= {"pipeline_id": pid, "update_id": update_id}
            resource_ref = pid
            status = "building" if update_id else "ready"
    elif path == "sharing":
        if body.scope.catalog:
            rows = await _call(GW.sql, token, f"SELECT count(*) FROM `{body.scope.catalog}`.information_schema.tables",
                               code="SHARE_READ_FAILED", title="공유 카탈로그를 읽지 못했습니다")
            config |= {"catalog": body.scope.catalog, "check_tables": rows[0][0]}
            resource_ref = body.scope.catalog
        elif body.scope.provider and body.scope.share:
            cat = f"agt_{p['key'].replace('-', '_')}_{name}"[:60]
            await _call(GW.do, token, "POST", "/api/2.1/unity-catalog/catalogs",
                        body={"name": cat, "provider_name": body.scope.provider, "share_name": body.scope.share,
                              "comment": f"Agent Studio {c['name']} ({p['key']})"},
                        code="SHARE_CATALOG_FAILED", title="공유 데이터를 카탈로그로 받지 못했습니다")
            created.append({"kind": "catalog", "name": cat, "link": workspace_url(f"/explore/data/{cat}")})
            config |= {"catalog": cat, "provider": body.scope.provider, "share": body.scope.share}
            resource_ref = cat
        else:
            raise Problem(400, "SCOPE_REQUIRED", "받은 공유 카탈로그를 고르거나 제공자 · 공유를 고르세요")
    elif path == "mcp":
        from backend.modules import tools

        na = body.new_account or NewAccount()
        if not na.url or not na.token:
            raise Problem(400, "ACCOUNT_REQUIRED", "MCP 서버 주소와 토큰을 적으세요",
                          "사용자별 로그인이 필요한 서버는 Databricks 마켓플레이스에서 연결합니다")
        r = await tools.register_external_mcp(tools.ExternalMcpIn(
            project_key=p["key"], name=name, url=na.url, auth="bearer", bearer_token=na.token,
            description=body.description or f"{c['name']} (외부 원천 갤러리)", risk="external",
            include_tools=body.scope.tools), x)
        created.append({"kind": "mcp_service", "name": r["full_name"], "link": r["links"]["connection"]})
        config |= {"connection": r["connection"], "mcp_service": r["full_name"],
                   "tools": [t.get("name") for t in r.get("tools") or []], "tools_error": r.get("tools_error")}
        resource_ref = r["full_name"]
    elif path == "http":
        na = body.new_account or NewAccount()
        if not na.url or not na.token:
            raise Problem(400, "ACCOUNT_REQUIRED", "API 주소와 토큰을 적으세요")
        from urllib.parse import urlparse

        u = urlparse(na.url)
        if u.scheme != "https" or not u.hostname:
            raise Problem(400, "INVALID_URL", "https 주소만 등록할 수 있습니다")
        cname = f"agt_{p['key'].replace('-', '_')}_{name}"[:60]
        await _call(GW.do, token, "POST", "/api/2.1/unity-catalog/connections", body={
            "name": cname, "connection_type": "HTTP",
            "options": {"host": f"https://{u.hostname}", "port": str(u.port or 443), "base_path": u.path or "/",
                        "bearer_token": na.token}, "comment": f"Agent Studio REST API ({p['key']})"},
            secrets=secrets, code="CONNECTION_FAILED", title="API 연결을 만들지 못했습니다")
        created.append({"kind": "connection", "name": cname, "link": workspace_url(f"/explore/connections/{cname}")})
        config |= {"connection": cname, "next": "과제 › 도구에서 이 연결을 쓰는 함수 도구를 만드세요"}
        resource_ref = cname
    elif path == "sftp":
        cname = await ensure_connection()
        config |= {"connection": cname, "next": "수집 파이프라인(Auto Loader)은 Databricks 화면에서 만듭니다"}
        resource_ref = cname
        status = "draft"
    elif path == "files":
        if not body.scope.path or not body.scope.path.startswith("/Volumes/"):
            raise Problem(400, "SCOPE_REQUIRED", "볼륨 경로(/Volumes/…)를 고르세요")
        return {"handoff": f"/knowledge/new/docs?source={body.scope.path}", "created": []}
    else:  # pragma: no cover — catalog is static
        raise Problem(400, "METHOD_UNSUPPORTED", "지원하지 않는 연결 방식입니다")

    async with st.engine.begin() as conn:
        row = await dc._create_conn(conn, project=p, kind="external", name=name, display_name=body.display_name,
                                    description=body.description or f"{c['name']} · {m['label']}", status=status,
                                    resource_ref=resource_ref, config=config | {"created": created}, x=x)
        await audit.record(conn, actor=x.email, action="connector.setup", target_type="data_connection",
                           target_id=str(row["id"]), project_id=p["id"],
                           detail={"connector": connector_id, "path": path, "created": [k["name"] for k in created]})
    return {"connection": dc._view(row), "created": created}


@router.get("/setups/{cid}/status", operation_id="connectors_setup_status")
async def setup_status(cid: str, x: Ctx = Depends(ctx)):
    """Replicate setups: latest pipeline update state → block status (ready · failed)."""
    from backend.modules import data_connect as dc

    st = get_state()
    async with st.engine.connect() as conn:
        row = await dc._get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, row["project_id"])
    if not project_roles(x, p):
        raise forbidden("이 과제의 구성원만 볼 수 있습니다")
    cfg = row.get("config") or {}
    pid, uid = cfg.get("pipeline_id"), cfg.get("update_id")
    if not pid or not uid:
        return {"status": row["status"], "state": None}
    u = await _call(GW.do, x.caller.user_token, "GET", f"/api/2.0/pipelines/{pid}/updates/{uid}")
    state = ((u or {}).get("update") or {}).get("state")
    new = {"COMPLETED": "ready", "FAILED": "failed", "CANCELED": "failed"}.get(state or "", row["status"])
    if new != row["status"]:
        async with st.engine.begin() as conn:
            await conn.execute(update(dc.T_CONN).where(dc.T_CONN.c.id == row["id"]).values(
                status=new, updated_at=repo.now()))
    return {"status": new, "state": state}


# ═══════════════════════════════════════════════════════════════════════════════
# Requests (없는 원천 · 관리자 승인 원천)
# ═══════════════════════════════════════════════════════════════════════════════
class RequestIn(BaseModel):
    source_name: str = Field(min_length=1, max_length=200)
    connector_id: str | None = None
    category: str | None = None
    purpose: str = Field(default="", max_length=2000)
    project: str | None = None


@router.post("/requests", status_code=201, operation_id="connectors_request")
async def request(body: RequestIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        pid = None
        if body.project:
            p = await repo.get_project(conn, body.project)
            if p is None:
                raise not_found("과제")
            if not project_roles(x, p):
                raise forbidden("이 과제의 구성원만 요청할 수 있습니다")
            pid = p["id"]
        rid = uuid7()
        await conn.execute(T_REQ.insert().values(
            id=rid, connector_id=body.connector_id, source_name=body.source_name, category=body.category,
            purpose=body.purpose, project_id=pid, requested_by=x.email, status="pending", created_at=repo.now()))
        await audit.record(conn, actor=x.email, action="connector.request", target_type="connector_request",
                           target_id=str(rid), project_id=pid, detail={"source": body.source_name})
        r = repo.row((await conn.execute(select(T_REQ).where(T_REQ.c.id == rid))).first())
    return {"request": r}


class DecideIn(BaseModel):
    decision: str  # approved | rejected | done
    comment: str | None = None


@router.post("/requests/{rid}/decide", operation_id="connectors_request_decide")
async def decide(rid: str, body: DecideIn, x: Ctx = Depends(ctx)):
    if not x.is_admin:
        raise forbidden("플랫폼 관리자만 결정할 수 있습니다")
    if body.decision not in ("approved", "rejected", "done"):
        raise Problem(400, "INVALID_DECISION", "approved · rejected · done 중 하나")
    st = get_state()
    async with st.engine.begin() as conn:
        try:
            r = repo.row((await conn.execute(select(T_REQ).where(T_REQ.c.id == rid))).first())
        except Exception as e:  # noqa: BLE001 — malformed uuid
            raise not_found("요청") from e
        if r is None:
            raise not_found("요청")
        await conn.execute(update(T_REQ).where(T_REQ.c.id == rid).values(
            status=body.decision, decided_by=x.email, decided_at=repo.now(), comment=body.comment))
        await audit.record(conn, actor=x.email, action=f"connector.request.{body.decision}",
                           target_type="connector_request", target_id=rid, project_id=r["project_id"])
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════════════════════
# 자격 증명 (1층 "연결" › 자격 증명) — the credential itself is a Unity Catalog connection (native secret store).
# The app keeps nothing: names · owners · types come from UC, the screen-only meta (범위 · 만료 · 호출 한도 · 캐시) is a
# small JSON line in the connection comment. Secret values are sent once to UC and never echoed back or logged.
# No "rotate accounts to dodge a site's limits" feature (사용자 지시).
# ═══════════════════════════════════════════════════════════════════════════════
import json as _json

META_TAG = "[agent-studio]"
CRED_TYPES = {"HTTP": "웹 · API · MCP", "POSTGRESQL": "PostgreSQL", "MYSQL": "MySQL", "SQLSERVER": "SQL Server",
              "SNOWFLAKE": "Snowflake", "ORACLE": "Oracle", "REDSHIFT": "Redshift", "SFTP": "SFTP"}
SCOPE_LABEL = {"company": "전사", "project": "과제", "team": "팀", "personal": "개인"}


def cred_meta(comment: str | None) -> dict:
    """Screen-only meta stored after ``[agent-studio]`` in the UC connection comment."""
    c = comment or ""
    if META_TAG not in c:
        return {}
    try:
        return _json.loads(c.split(META_TAG, 1)[1].strip())
    except Exception:  # noqa: BLE001
        return {}


def cred_comment(text: str, meta: dict) -> str:
    return f"{text.strip()[:200]} {META_TAG} {_json.dumps(meta, ensure_ascii=False, separators=(',', ':'))}".strip()


def cred_view(c: dict, me: str, projects: dict[str, str]) -> dict:
    meta = cred_meta(c.get("comment"))
    name = c["name"]
    proj = next((k for k in projects if name.startswith(f"agt_{k.replace('-', '_')}_")), None)
    scope = meta.get("scope") or ("project" if proj else "personal" if (c.get("owner") or "").lower() == me else "company")
    return {"name": name, "type": c["type"], "type_label": CRED_TYPES.get(c["type"], c["type"]),
            "source": meta.get("source") or (c.get("options") or {}).get("host") or "",
            "display_name": meta.get("display_name") or name, "scope": scope, "scope_label": SCOPE_LABEL.get(scope, scope),
            "project_key": meta.get("project") or proj, "owner": c.get("owner"), "mine": (c.get("owner") or "").lower() == me,
            "expires": meta.get("expires"), "limits": meta.get("limits") or {},
            "mcp": (c.get("options") or {}).get("is_mcp_connection") == "true", "created_by_studio": bool(meta)}


@router.get("/credentials/list", operation_id="connectors_credentials")
async def credentials(q: str | None = None, scope: str | None = None, type: str | None = None, mine: bool = False,
                      page: int = 1, size: int = 20, x: Ctx = Depends(ctx)):
    """Credentials the caller can see (UC connections). Values are never part of the response."""
    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["key"]: p["name"] for p in await repo.list_projects(conn) if project_roles(x, p)}
    conns = await _call(GW.connections, x.caller.user_token)
    me = (x.email or "").lower()
    items = [cred_view(c, me, projects) for c in conns if c["type"] in CRED_TYPES]
    if mine:
        items = [i for i in items if i["mine"]]
    if scope:
        items = [i for i in items if i["scope"] == scope]
    if type:
        items = [i for i in items if i["type"] == type]
    if q and q.strip():
        ql = q.strip().lower()
        items = [i for i in items if ql in f"{i['name']} {i['display_name']} {i['source']} {i['owner']}".lower()]
    items.sort(key=lambda i: (not i["mine"], not i["created_by_studio"], i["display_name"].lower()))
    by_source: dict[str, int] = {}
    for i in items:
        if i["source"]:
            by_source[i["source"]] = by_source.get(i["source"], 0) + 1
    for i in items:
        i["same_source"] = by_source.get(i["source"], 0)
    return page_of(items, page, size)


class CredentialIn(BaseModel):
    display_name: str = Field(min_length=2, max_length=80)
    type: str = "HTTP"
    scope: str = "personal"           # company (관리자) · project · team · personal
    project: str | None = None
    team: str | None = Field(default=None, max_length=80)
    url: str | None = None             # HTTP
    host: str | None = None            # DB · SFTP
    port: int | None = None
    user: str | None = None
    secret: str | None = Field(default=None, repr=False)   # token or password — sent to UC only
    auth: str = "bearer"               # bearer | basic(user+secret) | none
    mcp: bool = False
    expires: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    per_minute: int | None = Field(default=None, ge=1, le=100000)
    cache_minutes: int | None = Field(default=None, ge=0, le=10080)
    note: str = Field(default="", max_length=200)


def credential_body(name: str, b: CredentialIn) -> dict:
    """UC connection request (secret goes straight into UC options)."""
    from urllib.parse import urlparse

    if b.type not in CRED_TYPES:
        raise Problem(400, "TYPE_UNSUPPORTED", "지원하지 않는 종류입니다")
    if b.type == "HTTP":
        u = urlparse(b.url or "")
        if u.scheme != "https" or not u.hostname:
            raise Problem(400, "INVALID_URL", "https 주소만 등록할 수 있습니다")
        opts = {"host": f"https://{u.hostname}", "port": str(u.port or 443), "base_path": u.path or "/"}
        if b.auth == "bearer":
            if not b.secret:
                raise Problem(400, "SECRET_REQUIRED", "토큰을 적으세요")
            opts["bearer_token"] = b.secret
        elif b.auth == "none":
            opts["bearer_token"] = "none"
        else:
            raise Problem(400, "AUTH_UNSUPPORTED", "개인 로그인(OAuth)은 Databricks 화면에서 연결합니다",
                          workspace_url("/explore/connections"))
        if b.mcp:
            opts["is_mcp_connection"] = "true"
        source = u.hostname
    else:
        opts = connection_options(b.type, NewAccount(host=b.host, port=b.port, user=b.user, password=b.secret))
        source = b.host or ""
    meta = {"display_name": b.display_name, "source": source, "scope": b.scope, "project": b.project, "team": b.team,
            "expires": b.expires, "limits": {k: v for k, v in (("per_minute", b.per_minute), ("cache_minutes", b.cache_minutes)) if v is not None}}
    return {"name": name, "connection_type": b.type, "options": opts,
            "comment": cred_comment(b.note or f"Agent Studio 자격 증명 · {b.display_name}", {k: v for k, v in meta.items() if v not in (None, {}, "")})}


@router.post("/credentials", status_code=201, operation_id="connectors_credential_create")
async def credential_create(body: CredentialIn, x: Ctx = Depends(ctx)):
    """Register a credential = create a UC connection with the caller's identity. 범위: 개인 · 팀 = 만든 사람,
    과제 = 과제 빌더 이상(이름에 과제 접두사), 전사 = 플랫폼 관리자."""
    if body.scope not in SCOPE_LABEL:
        raise Problem(400, "INVALID_SCOPE", "범위는 전사 · 과제 · 팀 · 개인 중 하나")
    if body.scope == "company" and not x.is_admin:
        raise forbidden("전사 자격 증명은 플랫폼 관리자가 등록합니다")
    prefix = "agt_cred"
    if body.scope == "project":
        st = get_state()
        async with st.engine.connect() as conn:
            p = await repo.get_project(conn, body.project or "")
        if p is None:
            raise not_found("과제")
        require_builder(x, p)
        prefix = f"agt_{p['key'].replace('-', '_')}"
    name = f"{prefix}_{slug(body.display_name, 'cred')}_{uuid7().hex[-4:]}"[:60]
    cb = credential_body(name, body)
    await _call(GW.do, x.caller.user_token, "POST", "/api/2.1/unity-catalog/connections", body=cb, secrets=[body.secret],
                code="CONNECTION_FAILED", title="자격 증명을 저장하지 못했습니다")
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="credential.create", target_type="uc_connection", target_id=name,
                           detail={"type": body.type, "scope": body.scope})  # no secret in audit
    return {"name": name, "link": workspace_url(f"/explore/connections/{name}")}


def test_sql(name: str, ctype: str) -> str:
    n = "'" + name.replace("'", "") + "'"
    if ctype == "HTTP":
        return f"SELECT http_request(conn => {n}, method => 'GET', path => '').status_code"
    return f"SELECT * FROM remote_query({n}, query => 'SELECT 1')"


@router.post("/credentials/{name}/test", operation_id="connectors_credential_test")
async def credential_test(name: str, x: Ctx = Depends(ctx)):
    """연결 시험 with the caller's identity: HTTP → ``http_request`` (UC), DB → ``remote_query('SELECT 1')``."""
    if not re.match(r"^[A-Za-z0-9_-]{1,128}$", name):
        raise Problem(400, "INVALID_NAME", "이름이 올바르지 않습니다")
    conns = await _call(GW.connections, x.caller.user_token)
    c = next((k for k in conns if k["name"] == name), None)
    if c is None:
        raise not_found("자격 증명")
    import time as _t

    t0 = _t.time()
    try:
        rows = await _call(GW.sql, x.caller.user_token, test_sql(name, c["type"]))
        val = rows[0][0] if rows and rows[0] else None
        ok = c["type"] != "HTTP" or (val is not None and str(val).startswith(("2", "3", "4")) and str(val) not in ("401", "403"))
        return {"ok": ok, "result": f"응답 {val}" if c["type"] == "HTTP" else "조회 성공", "ms": int((_t.time() - t0) * 1000)}
    except Problem as e:
        return {"ok": False, "result": "시험에 실패했습니다", "detail": (e.detail or e.title)[:300], "ms": int((_t.time() - t0) * 1000)}


def usage_sql(name: str, days: int = 30) -> str:
    """Last use of a UC connection from the account audit log (system.access.audit) — requires the caller to read
    system tables; otherwise the screen shows '—'."""
    n = "'" + name.replace("'", "") + "'"
    return ("SELECT max(event_time), count(*), count(DISTINCT user_identity.email) FROM system.access.audit "
            f"WHERE event_date >= current_date() - INTERVAL {int(days)} DAYS AND service_name = 'unityCatalog' "
            f"AND (request_params['name'] = {n} OR request_params['connection_name'] = {n} "
            f"OR request_params['securable_full_name'] = {n} OR request_params['conn'] = {n})")


@router.get("/credentials/{name}/last-use", operation_id="connectors_credential_last_use")
async def credential_last_use(name: str, days: int = 7, x: Ctx = Depends(ctx)):
    """마지막 사용 (system.access.audit, caller's identity). Slow on large audit logs — the screen loads it lazily."""
    if not re.match(r"^[A-Za-z0-9_-]{1,128}$", name):
        raise Problem(400, "INVALID_NAME", "이름이 올바르지 않습니다")
    try:
        rows = await _call(GW.sql, x.caller.user_token, usage_sql(name, min(max(days, 1), 30)))
        r = rows[0] if rows and rows[0] else [None, 0, 0]
        return {"at": r[0], "calls": int(r[1] or 0), "users": int(r[2] or 0), "days": days}
    except Problem as e:
        return {"error": "감사 기록을 읽을 권한이 없습니다" if e.status == 403 else "감사 기록을 읽지 못했습니다"}


@router.get("/credentials/{name}/detail", operation_id="connectors_credential_detail")
async def credential_detail(name: str, x: Ctx = Depends(ctx)):
    """연결 상세: 개요(값 제외) · 기능(MCP 서비스 tools/list) · 권한(UC) · 사용처(에이전트) · 이력(앱 감사 + UC 감사)."""
    from backend.modules import skills as sk
    from backend.modules import tools as tl
    from platform_core.schema import audit_events

    if not re.match(r"^[A-Za-z0-9_-]{1,128}$", name):
        raise Problem(400, "INVALID_NAME", "이름이 올바르지 않습니다")
    token = x.caller.user_token
    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["key"]: p["name"] for p in await repo.list_projects(conn) if project_roles(x, p)}
        hist = repo.rows((await conn.execute(select(audit_events).where(audit_events.c.target_id == name)
                                             .order_by(desc(audit_events.c.at)).limit(20))).all())
        agents = await repo.list_agents(conn)
    conns = await _call(GW.connections, token)
    c = next((k for k in conns if k["name"] == name), None)
    if c is None:
        raise not_found("연결")
    view = cred_view(c, (x.email or "").lower(), projects)
    # MCP services that use this connection: only the schema the connection belongs to (agt_<project>_…)
    keys = [k for k in projects if name.startswith(f"agt_{k.replace('-', '_')}_")] if view["mcp"] or name.startswith("agt_") else []
    lists = await asyncio.gather(*[tl._list_mcp(x, f"{st.settings.catalog}.{st.settings.project_schema(k)}", "project")
                                   for k in keys[:3]])
    services: list[dict] = [s for lst in lists for s in lst if s.get("connection") == name]
    tools: list[dict] = []
    tools_error = None
    for s in services[:3]:
        try:
            tools += [{"service": s["full_name"], **t} for t in await asyncio.to_thread(
                sk.DBX.mcp_tools, token, tl._mcp_path(s["full_name"]))]
        except Exception as e:  # noqa: BLE001 — server not answering / account link needed
            tools_error = str(e)[:200]
    refs = {s["full_name"] for s in services} | {name}
    used = [{"id": a["id"], "display_name": a["display_name"], "project_key": a.get("project_key")} for a in agents
            if refs & {str(t.get("server") or t.get("full_name") or t.get("connection") or t.get("id") or "")
                       for t in (((a.get("draft_spec") or {}).get("spec") or {}).get("tools") or [])}]
    async def last_use():
        try:
            rows = await _call(GW.sql, token, usage_sql(name, 7))
            return {"at": rows[0][0], "calls_7d": int(rows[0][1] or 0), "users_7d": int(rows[0][2] or 0)} if rows and rows[0] else None
        except Problem as e:
            return {"error": "감사 기록을 읽을 권한이 없습니다" if e.status == 403 else "감사 기록을 읽지 못했습니다"}

    async def grants_of():
        try:
            g = await _call(GW.do, token, "GET", f"/api/2.1/unity-catalog/permissions/connection/{name}")
            return [{"principal": a.get("principal"), "privileges": a.get("privileges") or []}
                    for a in (g or {}).get("privilege_assignments", [])]
        except Problem:
            return None
    grants = await grants_of()
    last = None  # loaded separately (system.access.audit scan is slow) — GET …/last-use
    return {"connection": view | {"options": c.get("options") or {}, "comment": (c.get("comment") or "").split(META_TAG)[0].strip()},
            "services": services, "tools": tools, "tools_error": tools_error, "used_by": used, "last_use": last,
            "grants": grants, "history": [{"at": h["at"], "actor": h["actor"], "action": h["action"]} for h in hist],
            "links": {"connection": workspace_url(f"/explore/connections/{name}")}}


# ═══════════════════════════════════════════════════════════════════════════════
# 자격 증명 풀 — several accounts of one source, each kept within its own limits (리드 조건 2026-12-11)
#  · pooling needs a platform admin's approval with a terms-of-service confirmation; before that: one account only
#  · per-account per-minute / per-day limits are honoured; when every account is at its limit the caller waits
#  · a 429 / block / warning from the source pauses that account at once and notifies owner + admins (audit → 작업함)
#  · every call is recorded (account · caller · result) — no IP / proxy / fingerprint / captcha features at all
# ═══════════════════════════════════════════════════════════════════════════════
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func

# tables + pick/report rules live in platform_core.pools (shared with the runtime harness HTTP tool wrapper)
from platform_core.pools import ACCOUNTS as T_PACC  # noqa: E402
from platform_core.pools import POOLS as T_POOL  # noqa: E402
from platform_core.pools import USAGE as T_PUSE  # noqa: E402
from platform_core.pools import BLOCK_CODES, PoolStore, pick_account, remaining, should_pause  # noqa: E402,F401


async def _pool(conn, pid: str) -> dict:
    try:
        p = repo.row((await conn.execute(select(T_POOL).where(T_POOL.c.id == pid))).first())
    except Exception as e:  # noqa: BLE001
        raise not_found("풀") from e
    if p is None:
        raise not_found("풀")
    return p


async def _usage(conn, pid, now: datetime) -> dict[str, tuple[int, int]]:
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (await conn.execute(select(T_PUSE.c.connection_name,
                                      func.count().filter(T_PUSE.c.at >= now - timedelta(minutes=1)),
                                      func.count()).where(and_(T_PUSE.c.pool_id == pid, T_PUSE.c.at >= day0,
                                                               T_PUSE.c.status != "cache_hit"))
                              .group_by(T_PUSE.c.connection_name))).all()
    return {r[0]: (int(r[1]), int(r[2])) for r in rows}


def _can_see_pool(x: Ctx, p: dict, projects: dict) -> bool:
    return x.is_admin or p["created_by"] == x.email or (p.get("project_id") in projects)


@router.get("/pools", operation_id="connectors_pools")
async def pools(x: Ctx = Depends(ctx)):
    st = get_state()
    now = datetime.now(timezone.utc)
    async with st.engine.connect() as conn:
        projects = {p["id"]: p["key"] for p in await repo.list_projects(conn) if project_roles(x, p)}
        rows = [p for p in repo.rows((await conn.execute(select(T_POOL).where(T_POOL.c.status != "archived")
                                                          .order_by(desc(T_POOL.c.created_at)))).all())
                if _can_see_pool(x, p, projects)]
        out = []
        for p in rows:
            accs = repo.rows((await conn.execute(select(T_PACC).where(T_PACC.c.pool_id == p["id"]))).all())
            use = await _usage(conn, p["id"], now)
            out.append(p | {"project_key": projects.get(p["project_id"]), "accounts": [
                a | {"used_min": use.get(a["connection_name"], (0, 0))[0], "used_day": use.get(a["connection_name"], (0, 0))[1]}
                for a in sorted(accs, key=lambda a: a["position"])]})
    return {"items": out}


class PoolAccountIn(BaseModel):
    connection_name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    per_minute: int | None = Field(default=None, ge=1, le=100000)
    per_day: int | None = Field(default=None, ge=1, le=10_000_000)


class PoolIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    source: str = Field(min_length=2, max_length=200)
    project: str | None = None
    strategy: str = "round_robin"
    cache_days: int = Field(default=0, ge=0, le=365)
    accounts: list[PoolAccountIn] = Field(min_length=1, max_length=50)
    request_pool_mode: bool = False
    tos_url: str | None = Field(default=None, max_length=500)


@router.post("/pools", status_code=201, operation_id="connectors_pool_create")
async def pool_create(body: PoolIn, x: Ctx = Depends(ctx)):
    """Group the caller's visible credentials of one source. Starts in single-account mode; asking for pool mode
    puts it in the admin's queue (커넥터 승인)."""
    if body.strategy not in ("round_robin", "most_remaining"):
        raise Problem(400, "INVALID_STRATEGY", "나누는 방식은 순서대로 · 남은 한도 많은 순 중 하나")
    visible = {c["name"]: c for c in await _call(GW.connections, x.caller.user_token)}
    missing = [a.connection_name for a in body.accounts if a.connection_name not in visible]
    if missing:
        raise Problem(400, "ACCOUNT_NOT_FOUND", "볼 수 없는 자격 증명이 있습니다", ", ".join(missing))
    st = get_state()
    async with st.engine.begin() as conn:
        pid = None
        if body.project:
            p = await repo.get_project(conn, body.project)
            if p is None:
                raise not_found("과제")
            require_builder(x, p)
            pid = p["id"]
        new = uuid7()
        await conn.execute(T_POOL.insert().values(
            id=new, name=body.name, source=body.source, project_id=pid, mode="single", strategy=body.strategy,
            cache_days=body.cache_days, status="pending_approval" if body.request_pool_mode else "active",
            tos_url=body.tos_url, tos_confirmed=False, created_by=x.email, created_at=repo.now()))
        for i, a in enumerate(body.accounts):
            await conn.execute(T_PACC.insert().values(
                pool_id=new, connection_name=a.connection_name, owner=visible[a.connection_name].get("owner") or x.email,
                per_minute=a.per_minute, per_day=a.per_day, position=i, paused=False))
        await audit.record(conn, actor=x.email, action="credential.pool.create", target_type="credential_pool",
                           target_id=str(new), project_id=pid, detail={"accounts": len(body.accounts),
                                                                      "request_pool_mode": body.request_pool_mode})
    return {"id": new, "mode": "single", "status": "pending_approval" if body.request_pool_mode else "active"}


class PoolApproveIn(BaseModel):
    decision: str = "approved"   # approved | rejected
    tos_confirmed: bool = False
    tos_url: str | None = Field(default=None, max_length=500)
    comment: str | None = Field(default=None, max_length=500)


@router.post("/pools/{pid}/approve", operation_id="connectors_pool_approve")
async def pool_approve(pid: str, body: PoolApproveIn, x: Ctx = Depends(ctx)):
    """Pool mode = platform admin only, with an explicit confirmation that the source's terms allow several
    accounts and automated lookups (who · when · terms link are recorded)."""
    if not x.is_admin:
        raise forbidden("풀 모드는 플랫폼 관리자가 승인합니다")
    st = get_state()
    async with st.engine.begin() as conn:
        p = await _pool(conn, pid)
        if body.decision == "approved":
            if not body.tos_confirmed or not (body.tos_url or p.get("tos_url")):
                raise Problem(400, "TOS_CONFIRMATION_REQUIRED", "원천 약관이 여러 계정 · 자동 조회를 허용하는지 확인하고 약관 링크를 적으세요")
            await conn.execute(update(T_POOL).where(T_POOL.c.id == p["id"]).values(
                mode="pool", status="active", tos_confirmed=True, tos_url=body.tos_url or p.get("tos_url"),
                approved_by=x.email, approved_at=repo.now()))
        else:
            await conn.execute(update(T_POOL).where(T_POOL.c.id == p["id"]).values(mode="single", status="active"))
        await audit.record(conn, actor=x.email, action=f"credential.pool.{body.decision}", target_type="credential_pool",
                           target_id=str(p["id"]), project_id=p.get("project_id"),
                           detail={"tos_url": body.tos_url or p.get("tos_url"), "tos_confirmed": body.tos_confirmed,
                                   "comment": body.comment})
    return {"ok": True}


class PickIn(BaseModel):
    cache_key: str | None = Field(default=None, max_length=500)


@router.post("/pools/{pid}/pick", operation_id="connectors_pool_pick")
async def pool_pick(pid: str, body: PickIn, x: Ctx = Depends(ctx)):
    """Which account the next call uses (for the HTTP tool · harness). Records the use; ``cache_key`` within the
    pool's cache window returns ``cache_hit`` so the same key is not looked up again."""
    st = get_state()
    now = datetime.now(timezone.utc)
    async with st.engine.begin() as conn:
        projects = {p["id"]: p["key"] for p in await repo.list_projects(conn) if project_roles(x, p)}
        p = await _pool(conn, pid)
        if not _can_see_pool(x, p, projects):
            raise forbidden("이 풀을 쓸 수 없습니다")
        r = await conn.run_sync(lambda c: PoolStore(c).pick(p["id"], x.email, body.cache_key, now))
    return r


class ReportIn(BaseModel):
    use_id: str
    status_code: int | None = None
    warning: str | None = Field(default=None, max_length=300)


@router.post("/pools/{pid}/report", operation_id="connectors_pool_report")
async def pool_report(pid: str, body: ReportIn, x: Ctx = Depends(ctx)):
    """Result of a call. 429 · 403 · block · warning → that account is paused at once; owner + admins are notified
    through the audit trail (작업함)."""
    st = get_state()
    async with st.engine.begin() as conn:
        p = await _pool(conn, pid)
        try:
            uid = uuid.UUID(body.use_id)
        except ValueError as e:
            raise not_found("사용 기록") from e
        r = await conn.run_sync(lambda c: PoolStore(c).report(p["id"], uid, body.status_code, body.warning))
        if not r["found"]:
            raise not_found("사용 기록")
        if r["paused"]:
            await audit.record(conn, actor=x.email, action="credential.pool.account_paused", target_type="credential_pool",
                               target_id=str(p["id"]), project_id=p.get("project_id"),
                               detail={"account": r["account"], "owner": r["owner"], "status_code": body.status_code,
                                       "notify": ["owner", "admins"]})
    return {"paused": r["paused"]}


class ResumeIn(BaseModel):
    connection_name: str


@router.post("/pools/{pid}/resume", operation_id="connectors_pool_resume")
async def pool_resume(pid: str, body: ResumeIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        p = await _pool(conn, pid)
        acc = repo.row((await conn.execute(select(T_PACC).where(and_(T_PACC.c.pool_id == p["id"],
                                                                     T_PACC.c.connection_name == body.connection_name)))).first())
        if acc is None:
            raise not_found("계정")
        if not x.is_admin:  # 기획 5.15.1: 원천 경고로 멈춘 계정은 관리자 승인으로만 다시 켬
            raise forbidden("멈춘 계정은 플랫폼 관리자가 다시 켭니다")
        await conn.execute(update(T_PACC).where(and_(T_PACC.c.pool_id == p["id"], T_PACC.c.connection_name == body.connection_name))
                           .values(paused=False, paused_reason=None, paused_at=None))
        await audit.record(conn, actor=x.email, action="credential.pool.account_resumed", target_type="credential_pool",
                           target_id=str(p["id"]), project_id=p.get("project_id"), detail={"account": body.connection_name})
    return {"ok": True}


@router.get("/pools/{pid}/usage", operation_id="connectors_pool_usage")
async def pool_usage(pid: str, days: int = 7, x: Ctx = Depends(ctx)):
    """누가 어느 계정으로 몇 번 조회했는지 (account × caller × result)."""
    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["id"]: p["key"] for p in await repo.list_projects(conn) if project_roles(x, p)}
        p = await _pool(conn, pid)
        if not _can_see_pool(x, p, projects):
            raise forbidden("이 풀을 볼 수 없습니다")
        rows = (await conn.execute(select(T_PUSE.c.connection_name, T_PUSE.c.caller, T_PUSE.c.status, func.count())
                                   .where(and_(T_PUSE.c.pool_id == p["id"], T_PUSE.c.at >= datetime.now(timezone.utc) - timedelta(days=days)))
                                   .group_by(T_PUSE.c.connection_name, T_PUSE.c.caller, T_PUSE.c.status))).all()
    return {"items": [{"account": r[0], "caller": r[1], "status": r[2], "count": int(r[3])} for r in rows], "days": days}


# Route order: the catch-all ``GET /{connector_id}`` must come after every fixed one-segment path (``/pools``,
# ``/requests`` …) or it swallows them (리뷰 5회차 R40-x). Move it to the end of the router.
_catch = [r for r in router.routes if getattr(r, "path", "") == "/api/connectors/{connector_id}" and "GET" in getattr(r, "methods", set())]
for _r in _catch:
    router.routes.remove(_r)
    router.routes.append(_r)
