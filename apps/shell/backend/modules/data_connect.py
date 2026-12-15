"""/api/data — data connections: structured (Genie Agent) · metric views · business terms · documents (RAG) ·
search options & comparison · external sources · combined presets.

The shell keeps screens, flow and minimal state (Lakebase schema ``data``). Every capability is a Databricks
native API, called with the **request user's** token (OBO) whenever the action reads or changes data:
- structured: Genie Agents API (space · permissions · conversation), built by the ``data_genie_builder`` job
- metric views · terms: SQL on the warehouse (``CREATE VIEW … WITH METRICS``, ``COMMENT``, ``SET TAGS``)
- documents: ``ai_parse_document`` · ``ai_prep_search`` · Databricks AI Search (``data_rag_ingest`` job)
- search: AI Search ``query_index`` through ``harness.knowledge`` (the same code the agent uses)
- comparison: ``data_search_eval`` job; drafts: project model service through Unity AI Gateway
Jobs run with the platform job identity and only print ``AGENT_STUDIO_RESULT``; this module applies results.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import zlib
from typing import Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import (Boolean, Column, DateTime, Integer, MetaData, Table, Text, and_, desc, select, update)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from backend import reconcile, repo
from backend.deps import Ctx, ctx, project_roles, require_builder
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.schema import audit_events
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/data", tags=["data"])

# ── tables (migration data_0001_connect) ──────────────────────────────────────────
_md = MetaData()
T_CONN = Table(
    "connections", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("project_id", UUID(as_uuid=True)),
    Column("kind", Text), Column("name", Text), Column("display_name", Text), Column("description", Text),
    Column("status", Text), Column("resource_ref", Text), Column("config", JSONB), Column("retrieval", JSONB),
    Column("created_by", Text), Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)), schema="data")
T_RUNS = Table(
    "ingest_runs", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("connection_id", UUID(as_uuid=True)),
    Column("job_run_id", UUID(as_uuid=True)), Column("kind", Text), Column("status", Text), Column("steps", JSONB),
    Column("result", JSONB), Column("applied", Boolean), Column("requested_by", Text),
    Column("started_at", DateTime(timezone=True)), Column("finished_at", DateTime(timezone=True)), schema="data")
T_CFG = Table(
    "search_configs", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("connection_id", UUID(as_uuid=True)),
    Column("label", Text), Column("retrieval", JSONB), Column("chosen", Boolean),
    Column("source_eval_id", UUID(as_uuid=True)), Column("created_by", Text),
    Column("created_at", DateTime(timezone=True)), schema="data")
T_EVAL = Table(
    "search_evals", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("connection_id", UUID(as_uuid=True)),
    Column("job_run_id", UUID(as_uuid=True)), Column("status", Text), Column("k", Integer), Column("combos", JSONB),
    Column("results", JSONB), Column("applied", Boolean), Column("created_by", Text),
    Column("created_at", DateTime(timezone=True)), Column("finished_at", DateTime(timezone=True)), schema="data")

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,46}[a-z0-9]$")
UC3_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
IDENT_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")
GROUP_RE = re.compile(r"^[A-Za-z0-9 ._@+-]{1,128}$")
VOLUME_PATH_RE = re.compile(r"^/Volumes/[A-Za-z0-9_]+/[A-Za-z0-9_]+/[A-Za-z0-9_]+(/[A-Za-z0-9 ._-]+)*/?$")
MAX_GENIE_SOURCES = 50  # POC-23
CHUNKINGS = ("semantic", "fixed_256", "fixed_512", "fixed_1024")
EMBEDDINGS = ("databricks-qwen3-embedding-0-6b",)
DEFAULT_COLUMNS = ["chunk_id", "path", "folder", "doc_code", "doc_title", "chunk_position", "chunk_to_retrieve",
                   "page_image"]


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks gateway (tests replace ``DBX``)
# ═══════════════════════════════════════════════════════════════════════════════
def _host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    if h and not h.startswith("http"):
        h = "https://" + h
    if not h:
        from databricks.sdk import WorkspaceClient

        h = WorkspaceClient().config.host
    return h.rstrip("/")


def _scope_or_auth(e: Exception) -> bool:
    s = f"{type(e).__name__} {e}".lower()
    return any(k in s for k in ("scope", "permission", "forbidden", "unauthenticated", "401", "403",
                                "no user token", "invalid access token", "not authorized"))


class Databricks:
    """User token (OBO) first; the app SP only for listing / status reads when the user scope is missing."""

    def user(self, token: str | None):
        from databricks.sdk import WorkspaceClient

        if not token:
            raise PermissionError("no user token")
        return WorkspaceClient(host=_host(), token=token, auth_type="pat")

    def sp(self):
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient()

    def client(self, token: str | None, *, sp_fallback: bool = False):
        try:
            return self.user(token)
        except PermissionError:
            if sp_fallback:
                return self.sp()
            raise

    def do(self, token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None,
           sp_fallback: bool = False) -> Any:
        try:
            return self.user(token).api_client.do(method, path, query=query, body=body)
        except Exception as e:  # noqa: BLE001
            if sp_fallback and _scope_or_auth(e):
                return self.sp().api_client.do(method, path, query=query, body=body)
            raise

    def sql(self, token: str | None, statement: str, params: list[dict] | None = None,
            timeout_s: int = 120) -> list[list]:
        """Statement Execution API with the user's identity (scope ``sql``)."""
        import time

        from databricks.sdk.service.sql import StatementParameterListItem, StatementState

        w = self.user(token)
        ps = [StatementParameterListItem(name=p["name"], value=p.get("value"), type=p.get("type"))
              for p in params or []] or None
        r = w.statement_execution.execute_statement(statement=statement, warehouse_id=get_state().settings.warehouse_id,
                                                    wait_timeout="30s", parameters=ps)
        t0 = time.time()
        while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
            if time.time() - t0 > timeout_s:
                w.statement_execution.cancel_execution(r.statement_id)
                raise TimeoutError("SQL timed out")
            time.sleep(1.5)
            r = w.statement_execution.get_statement(r.statement_id)
        if r.status.state != StatementState.SUCCEEDED:
            raise RuntimeError((r.status.error.message if r.status.error else r.status.state.value)[:800])
        return (r.result.data_array if r.result and r.result.data_array else []) or []

    def chat(self, token: str | None, model: str, messages: list[dict], max_tokens: int = 4000) -> str:
        import httpx

        if not token:
            raise PermissionError("no user token")
        r = httpx.post(f"{_host()}/ai-gateway/mlflow/v1/chat/completions", timeout=180,
                       headers={"Authorization": f"Bearer {token}"},
                       json={"model": model, "messages": messages, "max_tokens": max_tokens})
        if r.status_code >= 400:
            raise RuntimeError(f"model service HTTP {r.status_code}: {r.text[:200]}")
        c = r.json()["choices"][0]["message"]["content"]
        if isinstance(c, list):
            c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
        return c or ""

    def index_status(self, token: str | None, index: str) -> dict:
        try:
            idx = self.user(token).vector_search_indexes.get_index(index)
        except Exception as e:  # noqa: BLE001
            if not _scope_or_auth(e):
                raise
            idx = self.sp().vector_search_indexes.get_index(index)
        st = idx.status
        state = getattr(st, "detailed_state", None)
        rows = getattr(st, "indexed_row_count", None)
        # JSON-safe (stored in Lakebase config) — SDK enums / objects → plain values
        return {"ready": bool(getattr(st, "ready", False)), "indexed_rows": int(rows) if isinstance(rows, (int, float)) else None,
                "state": str(getattr(state, "value", state)) if state is not None else None,
                "message": str(getattr(st, "message", "") or "")[:300]}

    def search(self, token: str | None, block: dict, retrieval: dict, question: str, groups: list[str],
               model: str | None = None) -> list[dict]:
        """Same code path as the agent tool: ACL from verified groups, rewrite on the project model (user)."""
        from harness.knowledge import Block, hits_json, model_rewriter, search

        b = Block.from_dict(block)
        user = self.user(token)
        rw = model_rewriter(user, model) if model and (retrieval.get("query_rewrite") or "none") != "none" else None
        try:
            hits = search(user, b, retrieval, question, groups, rewriter=rw)
        except Exception as e:  # noqa: BLE001 — shell token without the vector-search scope
            if not _scope_or_auth(e):
                raise
            hits = search(self.sp(), b, retrieval, question, groups, rewriter=rw)
        return hits_json(hits)

    def genie_ask(self, token: str | None, space_id: str, question: str, conversation_id: str | None = None) -> dict:
        import time

        w = self.user(token)
        if conversation_id:
            m = w.api_client.do("POST", f"/api/2.0/genie/spaces/{space_id}/conversations/{conversation_id}/messages",
                                body={"content": question})
            conv, mid = conversation_id, m.get("message_id") or m.get("id")
        else:
            m = w.api_client.do("POST", f"/api/2.0/genie/spaces/{space_id}/start-conversation",
                                body={"content": question})
            conv, mid = m["conversation_id"], m["message_id"]
        t0, g = time.time(), {}
        while time.time() - t0 < 150:
            g = w.api_client.do("GET", f"/api/2.0/genie/spaces/{space_id}/conversations/{conv}/messages/{mid}")
            if g.get("status") in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED"):
                break
            time.sleep(2)
        out: dict[str, Any] = {"status": g.get("status", "TIMEOUT"), "conversation_id": conv,
                               "seconds": round(time.time() - t0, 1)}
        for a in g.get("attachments") or []:
            if a.get("text"):
                out["text"] = a["text"].get("content")
            if a.get("query"):
                out["sql"] = a["query"].get("query")
                out["description"] = a["query"].get("description")
                try:
                    qr = w.api_client.do("GET", f"/api/2.0/genie/spaces/{space_id}/conversations/{conv}/messages/"
                                                f"{mid}/attachments/{a['attachment_id']}/query-result")
                    sr = qr.get("statement_response") or {}
                    out["columns"] = [c.get("name") for c in ((sr.get("manifest") or {}).get("schema") or {}).get(
                        "columns", [])]
                    out["rows"] = ((sr.get("result") or {}).get("data_array") or [])[:20]
                except Exception as e:  # noqa: BLE001
                    out["rows_error"] = str(e)[:200]
        return out

    def upload(self, token: str | None, path: str, data: bytes) -> None:
        import io

        self.user(token).files.upload(path, io.BytesIO(data), overwrite=True)

    def run_now(self, job_id: int, params: dict[str, str], idem: str) -> int:
        return get_state().jobs.run_now(job_id, params, idem)

    def find_job(self, name: str) -> int | None:
        for j in self.sp().jobs.list(name=name):
            return int(j.job_id)
        return None

    def ensure_refresh_job(self, name: str, base_job_id: int, params: dict[str, str], cron: str | None) -> int | None:
        """Per-block scheduled refresh = a Lakeflow Job cloned from the ingest job's task (native scheduler)."""
        from databricks.sdk.service import jobs as J

        w = self.sp()
        existing = next(iter(w.jobs.list(name=name)), None)
        if not cron:
            if existing:
                w.jobs.delete(existing.job_id)
            return None
        base = w.jobs.get(base_job_id).settings
        task = base.tasks[0]
        args = [a for a in (task.spark_python_task.parameters or []) if not a.startswith(("--config_b64", "--connection_id"))]
        args = [a.replace("{{job.parameters.config_b64}}", "").replace("{{job.parameters.connection_id}}", "")
                for a in args]
        args += [f"--config_b64={params['config_b64']}", f"--connection_id={params['connection_id']}"]
        settings = J.JobSettings(
            name=name, tags={"agent_studio": "data-refresh"}, max_concurrent_runs=1,
            schedule=J.CronSchedule(quartz_cron_expression=cron, timezone_id="Asia/Seoul"),
            environments=base.environments,
            tasks=[J.Task(task_key="refresh", environment_key=task.environment_key,
                          spark_python_task=J.SparkPythonTask(python_file=task.spark_python_task.python_file,
                                                              parameters=args))])
        if existing:
            w.jobs.reset(existing.job_id, settings)
            return int(existing.job_id)
        return int(w.jobs.create(**settings.as_shallow_dict()).job_id)


DBX = Databricks()


def workspace_url(path: str = "") -> str:
    try:
        return _host() + path
    except Exception:  # noqa: BLE001
        return path


# ═══════════════════════════════════════════════════════════════════════════════
# Pure helpers (unit tested)
# ═══════════════════════════════════════════════════════════════════════════════
def encode_payload(obj: Any) -> str:
    return base64.b64encode(zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"), 9)).decode()


def decode_payload(s: str) -> Any:
    return json.loads(zlib.decompress(base64.b64decode(s)).decode("utf-8"))


def q(s: str) -> str:
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def ident(name: str) -> str:
    """Backtick-quote each part of a UC name."""
    parts = name.split(".")
    if not all(re.match(r"^[A-Za-z0-9_ -]{1,255}$", p) for p in parts):
        raise Problem(400, "INVALID_NAME", "이름에 쓸 수 없는 문자가 있습니다", name)
    return ".".join(f"`{p}`" for p in parts)


def index_name(catalog: str, schema: str, block: str) -> str:
    return f"{catalog}.{schema}.kb_{block}_idx"


def validate_retrieval(r: dict | None) -> dict:
    from agent_spec.v1 import Retrieval

    try:
        return Retrieval.model_validate(r or {}).model_dump(mode="json")
    except Exception as e:  # noqa: BLE001
        raise Problem(422, "INVALID_RETRIEVAL", "검색 옵션이 올바르지 않습니다", str(e)[:400]) from e


def retrieval_label(r: dict) -> str:
    parts = [{"hybrid": "하이브리드", "ann": "벡터", "full_text": "키워드"}.get(r.get("mode", "hybrid"), "하이브리드")]
    if r.get("rerank"):
        parts.append("리랭커")
    if r.get("code_match", True):
        parts.append("코드 일치")
    rw = r.get("query_rewrite") or "none"
    if rw != "none":
        parts.append({"rewrite": "질의 재작성", "hyde": "가상 답변", "multi_query": "다중 질의"}.get(rw, rw))
    if r.get("synonyms_block"):
        parts.append("동의어")
    return " + ".join(parts)


DEFAULT_COMBOS = [
    {"mode": "ann", "code_match": False, "query_rewrite": "none"},
    {"mode": "hybrid", "code_match": False, "query_rewrite": "none"},
    {"mode": "hybrid", "code_match": True, "query_rewrite": "none"},
    {"mode": "hybrid", "rerank": True, "code_match": True, "query_rewrite": "none"},
    {"mode": "full_text", "code_match": True, "query_rewrite": "none"},
]


# N60: AI Search's built-in retrieval quality evaluation (Beta, "Evaluate search quality" on the index page — UI only,
# no API in the docs) already compares ANN · hybrid · full-text × reranker with DCG@10. The app Job keeps only the axes
# Databricks does not evaluate: code-exact match · query rewrite · synonyms · chunk window · engine comparison.
NATIVE_AXES = ("mode", "rerank")


def app_only(r: dict) -> bool:
    """True when a combo differs from a plain search on an axis AI Search evaluation does not cover."""
    rw = r.get("query_rewrite") or "none"
    return bool(r.get("code_match")) or rw != "none" or bool(r.get("synonyms_block")) or \
        (r.get("expand") or "none") != "none" or bool(r.get("recency_field")) or bool(r.get("static_filters")) or \
        r.get("engine") not in (None, "ai_search")


def split_combos(combos: list[dict], native_on: bool) -> tuple[list[dict], list[dict]]:
    """→ (app Job combos, combos left to AI Search evaluation). With the Beta off everything stays in the app Job."""
    if not native_on:
        return combos, []
    keep = [c for c in combos if app_only(c["retrieval"])]
    return keep, [c for c in combos if not app_only(c["retrieval"])]


def native_eval_info(c: dict) -> dict | None:
    if c.get("kind") != "search" or not c.get("resource_ref"):
        return None
    return {"label": "AI Search 검색 품질 평가 (Beta)", "url": workspace_url("/explore/data/" + c["resource_ref"].replace(".", "/")),
            "how": "색인 화면의 'Evaluate search quality' — 벡터 · 하이브리드 · 키워드 × 리랭커를 DCG@10 으로 비교",
            "requires": "관리형 Delta Sync 색인", "covers": list(NATIVE_AXES)}


def genie_draft_prompt(tables: list[dict], terms: list[dict]) -> str:
    lines = ["다음 표로 사내 데이터 질문에 답하는 Genie Agent 를 만듭니다. 한국어 사용자용입니다.",
             "아래 JSON 만 출력하세요 (설명 없이):",
             '{"instructions": "지시문(한국어, 10줄 이내: 지표 계산 규칙 · 표 연결 방법 · 답변 형식)",',
             ' "examples": [{"question": "...", "sql": "SELECT ..."}],  // 3~5개, 실제 컬럼만, 전체 이름(카탈로그.스키마.표)',
             ' "sample_questions": ["..."],  // 3~5개',
             ' "benchmarks": [{"question": "...", "sql": "SELECT ..."}],  // 3개',
             ' "column_descriptions": {"카탈로그.스키마.표": {"컬럼": "뜻"}}}', "", "## 표"]
    for t in tables:
        cols = ", ".join(f"{c['name']} {c['type']}" + (f" -- {c['comment']}" if c.get("comment") else "")
                         for c in t["columns"][:60])
        lines.append(f"- {t['name']}" + (f" ({t['comment']})" if t.get("comment") else "") + f": {cols}")
    if terms:
        lines += ["", "## 업무 용어"] + [f"- {x['term']}: {x.get('description', '')}" for x in terms[:50]]
    return "\n".join(lines)


def parse_json_block(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise Problem(502, "DRAFT_UNPARSEABLE", "초안을 읽지 못했습니다. 다시 시도하세요")
    raw = re.sub(r"//[^\n]*", "", m.group(0))
    try:
        d = json.loads(raw)
    except json.JSONDecodeError as e:
        raise Problem(502, "DRAFT_UNPARSEABLE", "초안을 읽지 못했습니다. 다시 시도하세요", str(e)[:200]) from e
    return d


def clean_draft(d: dict, allowed_tables: list[str]) -> dict:
    ex = [{"question": str(e.get("question", ""))[:300], "sql": str(e.get("sql", ""))[:4000]}
          for e in d.get("examples") or [] if isinstance(e, dict) and e.get("question") and e.get("sql")][:8]
    bm = [{"question": str(e.get("question", ""))[:300], "sql": str(e.get("sql") or "")[:4000]}
          for e in d.get("benchmarks") or [] if isinstance(e, dict) and e.get("question")][:10]
    cd = {t: {str(c): str(v)[:300] for c, v in (cols or {}).items()}
          for t, cols in (d.get("column_descriptions") or {}).items() if t in allowed_tables and isinstance(cols, dict)}
    return {"instructions": str(d.get("instructions") or "")[:8000], "examples": ex,
            "sample_questions": [str(x)[:200] for x in d.get("sample_questions") or [] if str(x).strip()][:8],
            "benchmarks": bm, "column_descriptions": cd}


def metric_view_yaml(source: str, comment: str, dimensions: list[dict], measures: list[dict],
                     filter_expr: str | None = None) -> str:
    import yaml

    body: dict[str, Any] = {"version": 1.1, "source": source}
    if comment:
        body["comment"] = comment
    if filter_expr:
        body["filter"] = filter_expr
    body["dimensions"] = [{"name": d["name"], "expr": d["expr"], **({"comment": d["comment"]} if d.get("comment") else {})}
                          for d in dimensions]
    body["measures"] = [{"name": m["name"], "expr": m["expr"], **({"comment": m["comment"]} if m.get("comment") else {}),
                         **({"synonyms": m["synonyms"]} if m.get("synonyms") else {})} for m in measures]
    return yaml.safe_dump(body, allow_unicode=True, sort_keys=False)


def term_statements(item: dict) -> list[str]:
    """One business term → native UC metadata: column comment + tag ``business_term`` (table comment if no column)."""
    table, column = item.get("table"), item.get("column")
    term, desc_ = str(item["term"])[:100], str(item.get("description") or "")[:1000]
    if not table:
        return []
    t = ident(table)
    text = f"{term}: {desc_}" if desc_ else term
    if item.get("synonyms"):
        text += f" (같은 말: {', '.join(item['synonyms'][:10])})"
    if column:
        c = ident(column)
        return [f"ALTER TABLE {t} ALTER COLUMN {c} COMMENT {q(text)}",
                f"ALTER TABLE {t} ALTER COLUMN {c} SET TAGS ({q('business_term')} = {q(term)})"]
    return [f"COMMENT ON TABLE {t} IS {q(text)}", f"ALTER TABLE {t} SET TAGS ({q('business_term')} = {q(term)})"]


def spec_fragment(genie: list[dict], docs: list[dict]) -> dict:
    """Combined preset: Genie blocks → ``genie_agent`` tools, document blocks → ``knowledge`` refs."""
    tools = [{"kind": "genie_agent", "id": f"genie_{g['name']}"[:40], "space_id": g["resource_ref"], "auth": "user",
              "risk": "read", "description": f"{g['display_name']} — 표 데이터 질문(건수 · 합계 · 추이)에 답한다"}
             for g in genie if g.get("resource_ref")]
    knowledge = [{"block": d["resource_ref"], **({"retrieval": d["retrieval"]} if d.get("retrieval") else {}),
                  "answer": {"citation": "required", "no_evidence": "say_unknown"},
                  "acl": {"mode": "group_filter", "column": "allowed_groups", "run_as": "user"}}
                 for d in docs if d.get("resource_ref")]
    hint = []
    if tools:
        hint.append("숫자 · 집계 · 목록 질문은 " + ", ".join(t["id"] for t in tools) + " 도구로 데이터를 조회한다.")
    if knowledge:
        hint.append("규정 · 절차 질문은 search_documents 도구로 근거 문서를 찾고 문서 제목을 인용한다.")
    if tools and knowledge:
        hint.append("두 종류가 섞인 질문은 두 도구를 모두 쓰고 답을 합친다.")
    return {"tools": tools, "knowledge": knowledge, "instructions_hint": "\n".join(hint)}


# ── 진행 · 실패 원인 · 다시 시도 · 지울 권한 (T190G2) ──────────────────────────────────────
STEP_LABEL = {"files": "파일 확인", "parse": "읽기", "chunk": "조각 · 메타", "acl": "문서 권한", "index": "색인",
              "evalset": "평가 질문", "validate": "예제 SQL 점검", "space": "데이터 질문 에이전트", "grant": "그룹 권한",
              "test": "시험 질문"}
RUN_STEPS = {"rag_ingest": ["files", "parse", "chunk", "acl", "index", "evalset"],
             "rag_refresh": ["files", "parse", "chunk", "acl", "index"],
             "genie_build": ["validate", "space", "grant", "test"]}
# 안내용 예상 시간 (초) — 첫 색인 약 25분 (화면 안내 그대로), 갱신 · 데이터 질문은 짧음
RUN_EXPECTED_S = {"rag_ingest": 25 * 60, "rag_refresh": 10 * 60, "genie_build": 5 * 60}
FAILURE_RULES: list[tuple[str, str, str]] = [
    (r"permission|forbidden|not authorized|does not have|403|insufficient|USER_TOKEN_REQUIRED",
     "권한이 없어 멈췄습니다", "문서 폴더 · 표 읽기 권한과 과제 저장 공간 쓰기 권한을 확인한 뒤 다시 시도하세요"),
    (r"NullType|UNSUPPORTED_DATA_TYPE|ai_prep_search",
     "문서 조각을 나누지 못했습니다", "다시 시도하세요 — 같은 오류가 계속되면 관리자에게 알려 주세요"),
    (r"no files|0 files|NO_FILES|PATH_NOT_FOUND|FileNotFound|does not exist|not found",
     "문서 · 표를 찾지 못했습니다", "고른 폴더 · 표가 그대로 있는지 확인한 뒤 다시 시도하세요"),
    (r"endpoint|quota|RESOURCE_EXHAUSTED|rate limit|429",
     "검색 색인 서버를 쓸 수 없었습니다", "잠시 뒤 다시 시도하세요 — 사용량 한도에 걸렸을 수 있습니다"),
    (r"timed? ?out|TimeoutError|deadline",
     "시간 안에 끝나지 않았습니다", "다시 시도하세요 — 문서가 많으면 오래 걸립니다"),
    (r"warehouse", "SQL 웨어하우스가 준비되지 않았습니다", "웨어하우스가 켜졌는지 확인한 뒤 다시 시도하세요"),
    (r"submit failed|JOB_NOT_CONFIGURED|run_now", "작업을 시작하지 못했습니다", "잠시 뒤 다시 시도하세요"),
]


def failure_reason(error: str | None, steps: list[dict] | None = None) -> dict | None:
    """Job error text → plain reason · what to do · the failed step (the raw text stays in ``detail``)."""
    if not error:
        return None
    failed = next((s for s in steps or [] if s.get("status") == "failed"), None)
    title, hint = "작업이 끝나지 못했습니다", "다시 시도하세요 — 계속되면 자세한 오류를 관리자에게 전해 주세요"
    for pat, t, h in FAILURE_RULES:
        if re.search(pat, error, re.I):
            title, hint = t, h
            break
    return {"title": title, "hint": hint, "step": failed.get("step") if failed else None,
            "step_label": STEP_LABEL.get(failed.get("step"), failed.get("step")) if failed else None,
            "detail": error[:1000]}


def _secs(a, b) -> float | None:
    """Seconds from a to b — repo rows carry ISO strings, tests pass datetimes."""
    from datetime import datetime

    try:
        a = datetime.fromisoformat(a) if isinstance(a, str) else a
        b = datetime.fromisoformat(b) if isinstance(b, str) else b
        return max(0.0, (b - a).total_seconds())
    except Exception:  # noqa: BLE001
        return None


def progress_of(c: dict, runs: list[dict], now, *, run_url: str | None = None) -> dict:
    """One progress card for the detail head: running (elapsed vs expected) · indexing · failed (reason) · done.
    ``runs`` = ingest_runs rows, newest first."""
    last = runs[0] if runs else None
    cfg = c.get("config") or {}
    base: dict[str, Any] = {"phase": "done", "kind": last.get("kind") if last else None, "run_url": run_url,
                            "steps": [], "pct": 100, "eta": None, "error": None, "can_retry": False}
    if last:
        names = RUN_STEPS.get(last.get("kind"), [])
        done = {s.get("step"): s for s in last.get("steps") or []}
        base["steps"] = [{"step": n, "label": STEP_LABEL.get(n, n), "status": (done.get(n) or {}).get("status") or "waiting",
                          "seconds": (done.get(n) or {}).get("seconds")} for n in names]
    if last and last.get("status") in ("queued", "running"):
        el = _secs(last.get("started_at"), now) or 0.0
        kind = "rag_ingest" if last.get("kind") == "rag_refresh" and cfg.get("chunks") is None else last.get("kind")
        exp = RUN_EXPECTED_S.get(kind, 600)
        left = exp - el
        base.update(phase="running", elapsed_s=round(el), expected_s=exp, pct=min(95, max(3, round(el / exp * 100))),
                    eta=(f"약 {max(1, round(left / 60))}분 남음" if left > 60 else "곧 끝납니다" if left > 0
                         else "예상보다 오래 걸리고 있습니다 — 계속 진행 중"),
                    queued=last.get("status") == "queued")
        return base
    if last and last.get("status") == "failed":
        res = last.get("result") or {}
        base.update(phase="failed", pct=0, error=failure_reason(res.get("error") or cfg.get("last_error") or "작업 실패",
                                                               last.get("steps")), can_retry=True)
        if not last.get("steps"):  # 단계 기록이 없는 옛 실패 — 원인만 보임
            base["steps"] = []
        return base
    if c.get("status") == "indexing":
        idx = cfg.get("index_status") or {}
        base.update(phase="indexing", pct=90, eta="색인을 채우는 중 — 끝나면 저절로 '사용 가능'으로 바뀝니다",
                    index={"state": idx.get("state"), "rows": idx.get("indexed_rows")})
        return base
    if c.get("status") in ("building", "failed") and cfg.get("last_error"):
        base.update(phase="failed", pct=0, error=failure_reason(cfg["last_error"]), can_retry=True)
    return base


def is_deleted(c: dict) -> bool:
    """지운 지식 (Databricks 자원을 지움) — 앱 행은 status 'archived' + config.deleted 로 남김 (감사 · 이력)."""
    return bool((c.get("config") or {}).get("deleted"))


def can_delete(x: Ctx, project: dict, c: dict) -> bool:
    """실제 Genie 공간 · 색인 지우기 = 만든 사람 · 과제 오너 · 관리자만 (보관은 빌더)."""
    return (c.get("created_by") or "").lower() == x.email.lower() or bool(project_roles(x, project) & {"owners", "admin"})


HISTORY_LABEL = {"create": "처음 만듦", "archive": "보관", "restore": "되살림", "delete": "삭제",
                 "genie_build.ok": "데이터 질문 에이전트 반영", "genie_build.failed": "데이터 질문 에이전트 반영 실패",
                 "rag_ingest.ok": "첫 색인 끝남", "rag_ingest.failed": "첫 색인 실패", "rag_refresh.ok": "다시 갱신 끝남",
                 "rag_refresh.failed": "다시 갱신 실패", "retrieval": "검색 설정 바꿈", "retry": "다시 시도",
                 "refresh": "다시 갱신 시작", "rebuild": "지시문 · 표 바꿈", "choose": "검색 설정 바꿈",
                 "benchmark": "정답률 재기 시작"}


def history_rows(events: list[dict]) -> list[dict]:
    """core.audit_events of one block (newest first) → 갱신 이력 줄 {what, by, at}. ``system:data`` = 작업 결과."""
    out = []
    for e in events:
        act = str(e.get("action") or "")
        tail = act.split(".", 1)[1] if act.startswith("data.") else act
        kind = tail.split(".", 1)[0]
        key = tail if tail in HISTORY_LABEL else (tail.rsplit(".", 1)[-1] if tail.rsplit(".", 1)[-1] in HISTORY_LABEL else kind)
        label = HISTORY_LABEL.get(key) or HISTORY_LABEL.get(kind)
        if not label:
            continue
        by = e.get("actor") or ""
        out.append({"what": label, "by": "작업 결과" if by.startswith("system:") else by, "at": e.get("at"),
                    "action": act, "memo": str((e.get("detail") or {}).get("why") or (e.get("detail") or {}).get("label") or "")[:200]
                    or None})
    return out


def passthrough_spec(project_key: str, owner_group: str, g: dict, model: str) -> dict:
    """Publish a Genie block alone: no-model passthrough wrapper (+0.8 s, hub trace · feedback kept)."""
    return {"api_version": "agentstudio/v1", "kind": "Agent",
            "metadata": {"name": g["name"].replace("_", "-")[:40], "display_name": g["display_name"],
                         "project": project_key, "owner_group": owner_group,
                         "description": g.get("description") or "표 데이터 질문에 Genie Agent 가 바로 답합니다"},
            "spec": {"model": {"service": model}, "instructions": {"text": "Genie Agent 의 답을 그대로 전달한다."},
                     "tools": [{"kind": "genie_agent", "id": f"genie_{g['name']}"[:40], "space_id": g["resource_ref"],
                                "auth": "user", "risk": "read"}],
                     "harness": {"profile": "readonly@1", "mode": "passthrough"}, "channels": ["hub-chat"]}}


# ═══════════════════════════════════════════════════════════════════════════════
# Lakebase helpers · access
# ═══════════════════════════════════════════════════════════════════════════════
def _view(c: dict) -> dict:
    return {k: c.get(k) for k in ("id", "project_id", "kind", "name", "display_name", "description", "status",
                                  "resource_ref", "config", "retrieval", "created_by", "created_at", "updated_at")}


async def _get_conn(conn, cid: str) -> dict:
    try:
        r = repo.row((await conn.execute(select(T_CONN).where(T_CONN.c.id == cid))).first())
    except Exception as e:  # noqa: BLE001 — malformed uuid
        raise not_found("연결") from e
    if r is None:
        raise not_found("연결")
    return r


async def _project(conn, key: str) -> dict:
    p = await repo.get_project(conn, key)
    if p is None:
        raise not_found("과제")
    return p


def _require_member(x: Ctx, project: dict) -> set[str]:
    roles = project_roles(x, project)
    if not roles:
        raise forbidden(f"과제 {project['key']} 의 구성원만 볼 수 있습니다")
    return roles


def _schema(project: dict) -> str:
    return get_state().settings.project_schema(project["key"])


def _model(project: dict) -> str:
    s = get_state().settings
    return f"{s.catalog}.{s.project_schema(project['key'])}.llm"


def _groups(project: dict) -> dict[str, str]:
    k = project["key"]
    return {"owners": f"agt-{k}-owners", "developers": f"agt-{k}-developers", "users": f"agt-{k}-users"}


async def _in_thread(fn, *a, **kw):
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except Problem:
        raise
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 필요합니다", str(e)) from e
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if _scope_or_auth(e):
            raise Problem(403, "DATABRICKS_PERMISSION", "Databricks 권한이 없습니다", msg[:400]) from e
        raise Problem(502, "DATABRICKS_ERROR", "Databricks 호출이 실패했습니다", msg[:400]) from e


# ── jobs ─────────────────────────────────────────────────────────────────────────
JOB_NAMES = {"data_genie_builder": ("AS_DATA_GENIE_JOB_ID", "agent-studio-data-genie-builder"),
             "data_rag_ingest": ("AS_DATA_INGEST_JOB_ID", "agent-studio-data-rag-ingest"),
             "data_search_eval": ("AS_DATA_SEARCH_EVAL_JOB_ID", "agent-studio-data-search-eval")}
_JOB_IDS: dict[str, int] = {}


async def _job_id(kind: str) -> int:
    env, name = JOB_NAMES[kind]
    if os.environ.get(env):
        return int(os.environ[env])
    if kind not in _JOB_IDS:
        try:
            jid = await asyncio.to_thread(DBX.find_job, name)
        except Exception:  # noqa: BLE001
            jid = None
        if not jid:
            raise Problem(503, "JOB_NOT_CONFIGURED", "작업이 아직 연결되지 않았습니다", f"{env} / job '{name}'")
        _JOB_IDS[kind] = jid
    return _JOB_IDS[kind]


async def _submit(job_kind: str, subject_type: str, subject_id, params: dict[str, str], x: Ctx, key: str) -> dict:
    """core.job_runs row first (idempotency), then run_now; returns the job_run row."""
    st = get_state()
    job_id = await _job_id(job_kind)
    async with st.engine.begin() as conn:
        existing = await repo.job_run_by_key(conn, key)
        if existing:
            return existing
        jr = await repo.create_job_run(conn, job_kind=job_kind, job_id=job_id, subject_type=subject_type,
                                       subject_id=subject_id, idempotency_key=key, submitted_by=x.email)
    try:
        run_id = await asyncio.to_thread(DBX.run_now, job_id, params, jr["id"].replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
        raise Problem(502, "JOB_SUBMIT_FAILED", "작업을 시작하지 못했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
        return await repo.get_job_run(conn, jr["id"])


async def _refresh(cid: str, token: str | None) -> None:
    """Apply finished job runs of this connection (idempotent) + index readiness."""
    st = get_state()
    async with st.engine.connect() as conn:
        runs = repo.rows((await conn.execute(select(T_RUNS).where(and_(
            T_RUNS.c.connection_id == cid, T_RUNS.c.applied.is_(False))))).all())
        evals = repo.rows((await conn.execute(select(T_EVAL).where(and_(
            T_EVAL.c.connection_id == cid, T_EVAL.c.applied.is_(False))))).all())
    for jid in [r["job_run_id"] for r in runs + evals if r.get("job_run_id")]:
        async with st.engine.connect() as conn:
            jr = await repo.get_job_run(conn, jid)
        if jr and jr["state"] in ("queued", "running"):
            try:
                await reconcile.reconcile_one(st, jr)
            except Exception:  # noqa: BLE001
                log.exception("reconcile failed for %s", jid)
    async with st.engine.begin() as conn:
        await apply_job_results(conn, cid)
        c = await _get_conn(conn, cid)
    if c["kind"] == "search" and c["status"] == "indexing" and c.get("resource_ref"):
        try:
            s = await asyncio.to_thread(DBX.index_status, token, c["resource_ref"])
        except Exception:  # noqa: BLE001 — keep the last known state
            return
        if s["ready"]:
            async with st.engine.begin() as conn:
                await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(
                    status="ready", updated_at=repo.now(),
                    config=(c.get("config") or {}) | {"index_status": s}))


async def apply_job_results(conn, cid: str) -> None:
    c = await _get_conn(conn, cid)
    runs = repo.rows((await conn.execute(select(T_RUNS).where(and_(
        T_RUNS.c.connection_id == cid, T_RUNS.c.applied.is_(False))))).all())
    for r in runs:
        jr = await repo.get_job_run(conn, r["job_run_id"]) if r.get("job_run_id") else None
        if not jr:
            continue
        if jr["state"] == "running" and r["status"] == "queued":
            await conn.execute(update(T_RUNS).where(T_RUNS.c.id == r["id"]).values(status="running"))
        if jr["state"] not in ("succeeded", "failed"):
            continue
        res = jr.get("result") or {}
        ok = jr["state"] == "succeeded" and bool(res.get("ok"))
        await conn.execute(update(T_RUNS).where(T_RUNS.c.id == r["id"]).values(
            status="succeeded" if ok else "failed", steps=res.get("steps") or [], applied=True,
            result=res or {"error": (jr.get("error") or "")[:2000]}, finished_at=repo.now()))
        cfg = dict(c.get("config") or {})
        values: dict[str, Any] = {"updated_at": repo.now()}
        if ok:  # 다시 시도가 성공하면 지난 실패 원인을 지움 (이력에는 남음)
            cfg.pop("last_error", None)
        if ok and r["kind"] == "genie_build":
            cfg.update({"space_url": res.get("url"), "tests": res.get("tests"), "dropped": res.get("dropped"),
                        "space_id": res.get("space_id")})
            values.update(status="ready", resource_ref=res.get("space_id"), config=cfg)
        elif ok:  # rag_ingest · rag_refresh
            idx = res.get("index") or {}
            cfg.update({"index_status": idx, "chunks": res.get("chunks"), "documents": res.get("documents"),
                        "evalset": res.get("evalset"), **(res.get("connection") or {})})
            values.update(status="ready" if idx.get("ready") else "indexing",
                          resource_ref=(res.get("connection") or {}).get("index") or c.get("resource_ref"), config=cfg)
        else:
            cfg["last_error"] = (res.get("error") or jr.get("error") or "작업 실패")[:1000]
            values.update(status="failed" if not c.get("resource_ref") else c["status"], config=cfg)
        await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(**values))
        c = await _get_conn(conn, cid)
        await audit.record(conn, actor="system:data", action=f"data.{r['kind']}.{'ok' if ok else 'failed'}",
                           target_type="data_connection", target_id=cid, project_id=c["project_id"])
    evals = repo.rows((await conn.execute(select(T_EVAL).where(and_(
        T_EVAL.c.connection_id == cid, T_EVAL.c.applied.is_(False))))).all())
    for e in evals:
        jr = await repo.get_job_run(conn, e["job_run_id"]) if e.get("job_run_id") else None
        if not jr:
            continue
        if jr["state"] == "running" and e["status"] == "queued":
            await conn.execute(update(T_EVAL).where(T_EVAL.c.id == e["id"]).values(status="running"))
        if jr["state"] not in ("succeeded", "failed"):
            continue
        res = jr.get("result") or {}
        ok = jr["state"] == "succeeded" and bool(res.get("ok"))
        await conn.execute(update(T_EVAL).where(T_EVAL.c.id == e["id"]).values(
            status="succeeded" if ok else "failed", applied=True, finished_at=repo.now(),
            results=res or {"error": (jr.get("error") or "")[:2000]}))


async def _start_run(cid: str, kind: str, job_kind: str, params: dict[str, str], x: Ctx, key: str) -> dict:
    jr = await _submit(job_kind, "data_connection", cid, params, x, key)
    st = get_state()
    async with st.engine.begin() as conn:
        exists = (await conn.execute(select(T_RUNS.c.id).where(T_RUNS.c.job_run_id == jr["id"]))).first()
        if not exists:
            await conn.execute(T_RUNS.insert().values(id=uuid7(), connection_id=cid, job_run_id=jr["id"], kind=kind,
                                                      status="queued", steps=[], applied=False,
                                                      requested_by=x.email, started_at=repo.now()))
    return jr


async def _create_conn(conn, *, project: dict, kind: str, name: str, display_name: str, description: str,
                       status: str, config: dict, x: Ctx, resource_ref: str | None = None,
                       retrieval: dict | None = None) -> dict:
    if not NAME_RE.match(name):
        raise Problem(400, "INVALID_NAME", "이름은 영문 소문자 · 숫자 · _ 3~48자 (영문으로 시작)")
    dup = (await conn.execute(select(T_CONN.c.id).where(and_(T_CONN.c.project_id == project["id"],
                                                              T_CONN.c.name == name)))).first()
    if dup:
        raise Problem(409, "CONNECTION_EXISTS", "같은 이름의 연결이 이미 있습니다", name)
    cid = uuid7()
    await conn.execute(T_CONN.insert().values(
        id=cid, project_id=project["id"], kind=kind, name=name, display_name=display_name[:200],
        description=description[:1000], status=status, resource_ref=resource_ref, config=config,
        retrieval=retrieval, created_by=x.email, created_at=repo.now(), updated_at=repo.now()))
    await audit.record(conn, actor=x.email, action=f"data.{kind}.create", target_type="data_connection",
                       target_id=str(cid), project_id=project["id"], detail={"name": name})
    return await _get_conn(conn, str(cid))


# ═══════════════════════════════════════════════════════════════════════════════
# Catalog (DC-01 · DC-02)
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/connections", operation_id="data_connections")
async def connections(project: str | None = None, kind: str | None = None, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        projects = await repo.list_projects(conn)
        visible = {p["id"]: p for p in projects if project_roles(x, p) and (not project or p["key"] == project)}
        if not visible:
            return {"items": []}
        qy = select(T_CONN).where(and_(T_CONN.c.project_id.in_(list(visible)),
                                       T_CONN.c.status != "archived"))
        if kind:
            qy = qy.where(T_CONN.c.kind == kind)
        items = repo.rows((await conn.execute(qy.order_by(desc(T_CONN.c.updated_at)))).all())
        agents = await repo.list_agents(conn, list(visible))
    usage = _usage_counts(items, agents)
    return {"items": [_view(c) | {"project_key": visible[c["project_id"]]["key"], "used_by": usage.get(c["id"], 0)}
                      for c in items]}


def _refs_of(spec: dict | None) -> set[str]:
    s = (spec or {}).get("spec") or {}
    refs = {k.get("block") for k in s.get("knowledge") or []}
    refs |= {t.get("space_id") for t in s.get("tools") or [] if t.get("kind") == "genie_agent"}
    return {r for r in refs if r}


def _usage_counts(items: list[dict], agents: list[dict]) -> dict[str, int]:
    by_ref = {c["resource_ref"]: c["id"] for c in items if c.get("resource_ref")}
    out: dict[str, int] = {}
    for a in agents:
        for ref in _refs_of(a.get("draft_spec")):
            if ref in by_ref:
                out[by_ref[ref]] = out.get(by_ref[ref], 0) + 1
    return out


@router.get("/connections/{cid}", operation_id="data_connection")
async def connection(cid: str, x: Ctx = Depends(ctx)):
    await _refresh(cid, x.caller.user_token)
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        roles = _require_member(x, p)
        runs = repo.rows((await conn.execute(select(T_RUNS).where(T_RUNS.c.connection_id == cid).order_by(
            desc(T_RUNS.c.started_at)).limit(20))).all())
        cfgs = repo.rows((await conn.execute(select(T_CFG).where(T_CFG.c.connection_id == cid).order_by(
            desc(T_CFG.c.created_at)))).all())
        evals = repo.rows((await conn.execute(select(T_EVAL).where(T_EVAL.c.connection_id == cid).order_by(
            desc(T_EVAL.c.created_at)).limit(10))).all())
        projects = await repo.list_projects(conn)
        users = await _users_of(conn, c, projects, x)
        events = repo.rows((await conn.execute(select(audit_events).where(and_(
            audit_events.c.target_type == "data_connection", audit_events.c.target_id == str(cid))).order_by(
            desc(audit_events.c.at)).limit(50))).all())
        jr = await repo.get_job_run(conn, runs[0]["job_run_id"]) if runs and runs[0].get("job_run_id") else None
    links = {}
    if c["kind"] == "genie" and c.get("resource_ref"):
        links["genie"] = workspace_url(f"/genie/rooms/{c['resource_ref']}")
    if c["kind"] == "search" and c.get("resource_ref"):
        links["index"] = workspace_url("/explore/data/" + c["resource_ref"].replace(".", "/"))
    run_url = (workspace_url(f"/jobs/{jr['databricks_job_id']}/runs/{jr['run_id']}")
               if jr and jr.get("run_id") and jr.get("databricks_job_id") else None)
    genie_eval = None
    if c["kind"] == "genie" and c.get("resource_ref") and not is_deleted(c):
        genie_eval = await asyncio.to_thread(_latest_eval_run, x.caller.user_token, c["resource_ref"])
    can_edit = bool(roles & {"owners", "developers", "admin"})
    return {"native_search_eval": native_eval_info(c), "connection": _view(c), "project_key": p["key"],
            "project_name": p.get("name"), "can_edit": can_edit, "can_delete": can_delete(x, p, c),
            "runs": runs, "search_configs": cfgs, "evals": evals, "links": links,
            "progress": _with_retry(progress_of(c, runs, repo.now(), run_url=run_url), can_edit),
            "history": history_rows(events), "genie_eval": genie_eval, "deleted": is_deleted(c),
            "used_by": users["visible"], "used_by_other": users["other"]}


def _kn_clear() -> None:
    """준비된 지식 목록의 짧은 기억(사람마다 20초)을 비움 — 보관 · 되살리기 · 삭제 · 다시 시도 뒤."""
    try:
        from backend.modules import knowledge_hub

        knowledge_hub._cache_clear()
    except Exception:  # noqa: BLE001
        pass


def _with_retry(pg: dict, can_edit: bool) -> dict:
    return pg | {"can_retry": bool(pg.get("can_retry")) and can_edit}


async def _users_of(conn, c: dict, projects: list[dict], x: Ctx) -> dict:
    """Agents whose draft Spec points at this block — any project. Names only for projects the caller is in."""
    ref = c.get("resource_ref")
    if not ref:
        return {"visible": [], "other": 0}
    by_id = {p["id"]: p for p in projects}
    agents = [a for a in await repo.list_agents(conn, list(by_id)) if ref in _refs_of(a.get("draft_spec"))]
    vis, other = [], 0
    for a in agents:
        p = by_id.get(a.get("project_id")) or {}
        if p and project_roles(x, p):
            vis.append({"id": a["id"], "name": a["name"], "display_name": a["display_name"], "project_key": p.get("key"),
                        "project_name": p.get("name"), "hub_status": a.get("hub_status") or "private",
                        "same_project": a.get("project_id") == c["project_id"]})
        else:
            other += 1
    return {"visible": vis, "other": other}


def _latest_eval_run(token: str | None, space_id: str) -> dict | None:
    """Genie benchmark evaluation (native) — latest run summary → 정답률. None when not readable (needs CAN EDIT)."""
    try:
        d = DBX.user(token).api_client.do("GET", f"/api/2.0/genie/spaces/{space_id}/eval-runs",
                                          query={"page_size": 5}) or {}
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)[:200]}
    runs = sorted(d.get("eval_runs") or [], key=lambda r: -int(r.get("created_timestamp") or 0))
    return eval_summary(runs[0]) if runs else {"none": True}


def eval_summary(r: dict) -> dict:
    """Genie 벤치마크 실행 요약. 응답이 0 인 칸을 빼고 오므로 끝난 실행의 num_done 이 없으면 문항 수로 셈 (실측 12-16)."""
    st = str(r.get("eval_run_status") or "")
    q = int(r.get("num_questions") or 0)
    done = int(r["num_done"]) if r.get("num_done") is not None else (q if st == "DONE" else 0)
    ok = int(r.get("num_correct") or 0)
    return {"id": r.get("eval_run_id"), "status": st, "running": st not in ("DONE", "EVALUATION_CANCELLED",
                                                                            "EVALUATION_TIMEOUT"),
            "questions": q, "done": done, "correct": ok,
            "needs_review": int(r.get("num_needs_review") or 0), "pct": round(ok / done * 100) if done else None,
            "at": r.get("last_updated_timestamp") or r.get("created_timestamp")}


@router.post("/genie/{cid}/benchmark", status_code=202, operation_id="data_genie_benchmark")
async def genie_benchmark(cid: str, x: Ctx = Depends(ctx)):
    """정답률 재기 — Genie 벤치마크 평가 실행 (그 공간의 벤치마크 질문 전부, 내 권한 · CAN EDIT 필요)."""
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
    require_builder(x, p)
    if c["kind"] != "genie" or not c.get("resource_ref"):
        raise Problem(409, "NOT_READY", "데이터 질문 에이전트가 아직 준비되지 않았습니다")
    r = await _in_thread(lambda: DBX.user(x.caller.user_token).api_client.do(
        "POST", f"/api/2.0/genie/spaces/{c['resource_ref']}/eval-runs", body={}))
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="data.benchmark", target_type="data_connection",
                           target_id=cid, project_id=p["id"], detail={"eval_run_id": (r or {}).get("eval_run_id")})
    return {"eval": eval_summary(r or {})}


@router.delete("/connections/{cid}", operation_id="data_archive")
async def archive(cid: str, x: Ctx = Depends(ctx)):
    """보관 = 앱 상태만 (새로 붙이기 목록에서 빠짐). Databricks 의 Genie 에이전트 · 색인 · 표는 그대로."""
    st = get_state()
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        if c["status"] == "archived":
            raise Problem(409, "ALREADY_ARCHIVED", "이미 보관했거나 지운 지식입니다")
        await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(
            status="archived", updated_at=repo.now(), config=(c.get("config") or {}) | {"archived_from": c["status"]}))
        await audit.record(conn, actor=x.email, action="data.archive", target_type="data_connection",
                           target_id=cid, project_id=p["id"])
    _kn_clear()
    return {"ok": True}


@router.post("/connections/{cid}/restore", operation_id="data_restore")
async def restore(cid: str, x: Ctx = Depends(ctx)):
    """되살리기 — 보관 전 상태로."""
    st = get_state()
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        if c["status"] != "archived" or is_deleted(c):
            raise Problem(409, "NOT_ARCHIVED", "보관한 지식만 되살립니다 (지운 지식은 되살릴 수 없습니다)")
        cfg = dict(c.get("config") or {})
        prev = cfg.pop("archived_from", None) or ("ready" if c.get("resource_ref") else "draft")
        await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(status=prev, config=cfg,
                                                                           updated_at=repo.now()))
        await audit.record(conn, actor=x.email, action="data.restore", target_type="data_connection",
                           target_id=cid, project_id=p["id"])
    _kn_clear()
    return {"ok": True, "status": prev}


def delete_plan(c: dict) -> list[dict]:
    """What a real delete removes in Databricks (원본 볼륨 · 표 · 외부 문서는 그대로)."""
    cfg = c.get("config") or {}
    ref = c.get("resource_ref")
    out: list[dict] = []
    if c["kind"] == "genie" and ref:
        out.append({"what": "genie_space", "label": "데이터 질문 에이전트 (Genie)", "name": ref})
    elif c["kind"] == "search":
        ing = cfg.get("ingest") or {}
        if ref:
            out.append({"what": "index", "label": "검색 색인", "name": ref})
        if ing.get("catalog") and ing.get("schema") and ing.get("block"):
            for suf, label in (("chunks", "조각 표"), ("parsed", "읽은 문서 표"), ("evalset", "평가 질문 표")):
                out.append({"what": "table", "label": label, "name": f"{ing['catalog']}.{ing['schema']}.kb_{ing['block']}_{suf}"})
        if (cfg.get("schedule") or {}).get("job_id"):
            out.append({"what": "job", "label": "자동 갱신 작업", "name": str(cfg["schedule"]["job_id"])})
    elif c["kind"] == "metric_view" and ref:
        out.append({"what": "view", "label": "메트릭 뷰", "name": ref})
    for o in out:
        if o["what"] in ("index", "table", "view") and not UC3_RE.match(o["name"]):
            raise Problem(400, "INVALID_NAME", "지울 이름이 올바르지 않습니다", o["name"])
    return out


def _delete_one(token: str | None, o: dict) -> dict:
    """User identity first; objects the shell's jobs created (owner = shell SP) fall back to the app identity
    after the app-level check (만든 사람 · 과제 오너 · 관리자)."""
    def run(w):
        if o["what"] == "genie_space":
            w.genie.trash_space(o["name"])
        elif o["what"] == "index":
            w.vector_search_indexes.delete_index(o["name"])
        elif o["what"] in ("table", "view"):
            kw = "VIEW" if o["what"] == "view" else "TABLE"
            r = w.statement_execution.execute_statement(statement=f"DROP {kw} IF EXISTS {ident(o['name'])}",
                                                        warehouse_id=get_state().settings.warehouse_id,
                                                        wait_timeout="30s")
            if r.status and r.status.error:
                raise RuntimeError(r.status.error.message)
        elif o["what"] == "job":
            w.jobs.delete(int(o["name"]))
    by = "user"
    try:
        try:
            if o["what"] == "job":
                raise PermissionError("job created by the app")
            run(DBX.user(token))
        except Exception as e:  # noqa: BLE001
            if not (isinstance(e, PermissionError) or _scope_or_auth(e)):
                raise
            by = "app"
            run(DBX.sp())
        return o | {"ok": True, "by": by}
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        gone = re.search(r"does not exist|not found|RESOURCE_DOES_NOT_EXIST|404|been trashed", msg, re.I)
        return o | {"ok": bool(gone), "by": by, "error": None if gone else msg[:300], "already_gone": bool(gone)}


class DeleteIn(BaseModel):
    confirm: str = Field(min_length=1, max_length=200)
    why: str = Field(default="", max_length=500)


@router.post("/connections/{cid}/delete", operation_id="data_delete")
async def delete(cid: str, body: DeleteIn, x: Ctx = Depends(ctx)):
    """삭제 — Databricks 의 Genie 에이전트 · 검색 색인 · 만든 표를 실제로 지움. 만든 사람 · 과제 오너 · 관리자만,
    이름을 그대로 적어 확인. 쓰는 에이전트가 있으면 막음. 원본 볼륨 · 표 · 외부 문서는 그대로."""
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        projects = await repo.list_projects(conn)
        users = await _users_of(conn, c, projects, x)
    if is_deleted(c):
        raise Problem(409, "ALREADY_DELETED", "이미 지운 지식입니다")
    if c["kind"] not in ("genie", "search", "metric_view", "terms"):
        raise Problem(400, "NOT_DELETABLE", "외부 원천 연결은 연결 화면에서 끊습니다")
    if not can_delete(x, p, c):
        raise forbidden("지식 삭제는 만든 사람 · 과제 오너 · 관리자가 합니다")
    if body.confirm.strip() != c["display_name"].strip():
        raise Problem(400, "CONFIRM_MISMATCH", "확인 칸에 지식 이름을 그대로 적으세요", c["display_name"])
    n = len(users["visible"]) + users["other"]
    if n:
        raise Problem(409, "IN_USE", f"쓰는 에이전트 {n}개 — 먼저 에이전트에서 떼세요",
                      ", ".join(a["display_name"] for a in users["visible"])[:300])
    plan = delete_plan(c)
    results = [await asyncio.to_thread(_delete_one, x.caller.user_token, o) for o in plan]
    ok = all(r["ok"] for r in results)
    async with st.engine.begin() as conn:
        cur = await _get_conn(conn, cid)
        await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(
            # 지운 것 = status 'archived' + config.deleted (상태 CHECK 에 'deleted' 없음 — 마이그레이션 없이), 같은 이름으로 다시 만들 수 있게
            status="archived" if ok else cur["status"], updated_at=repo.now(),
            name=f"{cur['name']}__deleted_{str(cid)[-6:]}" if ok else cur["name"],
            config=(cur.get("config") or {}) | {"deleted": {"by": x.email, "results": results}}))
        await audit.record(conn, actor=x.email, action="data.delete" if ok else "data.delete.failed",
                           target_type="data_connection", target_id=cid, project_id=p["id"],
                           detail={"why": body.why, "results": results})
    _kn_clear()
    return {"ok": ok, "results": results}


@router.post("/connections/{cid}/retry", status_code=202, operation_id="data_retry")
async def retry(cid: str, x: Ctx = Depends(ctx)):
    """다시 시도 · 다시 갱신 — 문서 검색은 수집을 다시 (실패한 첫 색인이면 처음부터), 데이터 질문은 같은 설정으로 다시 반영."""
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        last = repo.row((await conn.execute(select(T_RUNS).where(T_RUNS.c.connection_id == cid).order_by(
            desc(T_RUNS.c.started_at)).limit(1))).first())
    require_builder(x, p)
    if last and last["status"] in ("queued", "running"):
        raise Problem(409, "RUN_IN_PROGRESS", "이미 진행 중인 작업이 있습니다")
    first_failed = bool((c.get("config") or {}).get("last_error")) and not (c.get("config") or {}).get("chunks")
    if c["kind"] == "search":
        out = await documents_refresh(cid, RefreshIn(rebuild=first_failed), x)
    elif c["kind"] == "genie":
        out = await genie_rebuild(cid, GenieUpdateIn(), x)
    else:
        raise Problem(400, "NOT_REFRESHABLE", "문서 검색 · 데이터 질문만 다시 갱신합니다")
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="data.retry" if (c.get("config") or {}).get("last_error")
                           else "data.refresh", target_type="data_connection", target_id=cid, project_id=p["id"])
    _kn_clear()
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# Sources (tables · volumes) — SQL with the user's identity
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/sources/tables", operation_id="data_source_tables")
async def source_tables(catalog: str, schema: str, x: Ctx = Depends(ctx)):
    if not (IDENT_RE.match(catalog) and IDENT_RE.match(schema)):
        raise Problem(400, "INVALID_NAME", "카탈로그 · 스키마 이름이 올바르지 않습니다")
    rows = await _in_thread(DBX.sql, x.caller.user_token,
                            f"SELECT table_name, table_type, comment FROM {ident(catalog)}.information_schema.tables "
                            f"WHERE table_schema = :s ORDER BY table_name LIMIT 500",
                            [{"name": "s", "value": schema}])
    return {"items": [{"name": f"{catalog}.{schema}.{r[0]}", "type": r[1], "comment": r[2],
                       "is_metric_view": (r[1] or "").upper() == "METRIC_VIEW"} for r in rows]}


async def _table_columns(token: str | None, tables: list[str]) -> list[dict]:
    out = []
    for t in tables:
        c, s, n = t.split(".")
        rows = await _in_thread(DBX.sql, token,
                                f"SELECT column_name, data_type, comment FROM {ident(c)}.information_schema.columns "
                                f"WHERE table_schema = :s AND table_name = :n ORDER BY ordinal_position",
                                [{"name": "s", "value": s}, {"name": "n", "value": n}])
        if not rows:
            raise Problem(403, "TABLE_NOT_VISIBLE", "표를 볼 수 없습니다 (없거나 권한 없음)", t)
        trow = await _in_thread(DBX.sql, token, f"SELECT comment FROM {ident(c)}.information_schema.tables "
                                                f"WHERE table_schema = :s AND table_name = :n",
                                [{"name": "s", "value": s}, {"name": "n", "value": n}])
        out.append({"name": t, "comment": trow[0][0] if trow else None,
                    "columns": [{"name": r[0], "type": r[1], "comment": r[2]} for r in rows]})
    return out


@router.get("/sources/volumes", operation_id="data_source_volumes")
async def source_volumes(project: str, path: str | None = None, x: Ctx = Depends(ctx)):
    """Volumes of the project schema, or the folders · files under ``path`` (SQL ``LIST``)."""
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, project)
    _require_member(x, p)
    if not path:
        rows = await _in_thread(DBX.sql, x.caller.user_token,
                                f"SELECT volume_name, volume_type FROM {ident(st.settings.catalog)}.information_schema."
                                f"volumes WHERE volume_schema = :s ORDER BY volume_name",
                                [{"name": "s", "value": _schema(p)}])
        return {"items": [{"path": f"/Volumes/{st.settings.catalog}/{_schema(p)}/{r[0]}", "name": r[0],
                           "type": r[1], "is_dir": True} for r in rows]}
    if not VOLUME_PATH_RE.match(path):
        raise Problem(400, "INVALID_PATH", "볼륨 경로가 올바르지 않습니다")
    rows = await _in_thread(DBX.sql, x.caller.user_token, f"LIST {q(path.rstrip('/') + '/')}")
    return {"items": [{"path": r[0].replace("dbfs:", "").rstrip("/"), "name": r[1].rstrip("/"),
                       "size": int(r[2] or 0), "is_dir": str(r[1]).endswith("/")} for r in rows]}


try:  # form uploads need python-multipart; without it the rest of the module must still load
    import python_multipart  # noqa: F401
    _HAS_MULTIPART = True
except ImportError:  # pragma: no cover
    _HAS_MULTIPART = False


async def _upload(project: str, folder: str, files: list, x: Ctx):
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, project)
    require_builder(x, p)
    base = f"/Volumes/{st.settings.catalog}/{_schema(p)}/knowledge/"
    folder = folder.strip("/")
    if not VOLUME_PATH_RE.match(base + folder) or ".." in folder:
        raise Problem(400, "INVALID_PATH", "폴더 이름이 올바르지 않습니다")
    done = []
    for f in files[:50]:
        name = os.path.basename(f.filename or "")
        if not re.match(r"^[A-Za-z0-9 ._()가-힣-]{1,200}\.(pdf|docx?|pptx?|png|jpe?g|tiff?)$", name, re.I):
            raise Problem(400, "INVALID_FILE", "PDF · 워드 · 파워포인트 · 이미지 파일만 올릴 수 있습니다", name)
        data = await f.read()
        if len(data) > 100 * 1024 * 1024:
            raise Problem(413, "FILE_TOO_LARGE", "파일은 100MB 이하만 됩니다", name)
        await _in_thread(DBX.upload, x.caller.user_token, f"{base}{folder}/{name}", data)
        done.append(f"{base}{folder}/{name}")
    return {"uploaded": done, "folder": f"{base}{folder}"}


if _HAS_MULTIPART:
    @router.post("/sources/upload", operation_id="data_upload")
    async def upload(project: str = Form(...), folder: str = Form(...), files: list[UploadFile] = File(...),
                     x: Ctx = Depends(ctx)):
        return await _upload(project, folder, files, x)
else:  # pragma: no cover
    @router.post("/sources/upload", operation_id="data_upload")
    async def upload(x: Ctx = Depends(ctx)):
        raise Problem(501, "UPLOAD_UNAVAILABLE", "파일 올리기를 쓸 수 없습니다 (python-multipart 필요)")


# ═══════════════════════════════════════════════════════════════════════════════
# Structured data — Genie Agent (DC-03)
# ═══════════════════════════════════════════════════════════════════════════════
class GenieDraftIn(BaseModel):
    project: str
    tables: list[str] = Field(min_length=1, max_length=MAX_GENIE_SOURCES)
    terms_block: str | None = None  # connection id of a terms block (descriptions feed the draft)


@router.post("/genie/draft", operation_id="data_genie_draft")
async def genie_draft(body: GenieDraftIn, x: Ctx = Depends(ctx)):
    """Instructions · example SQL · sample questions · benchmarks drafted by the project model service."""
    bad = [t for t in body.tables if not UC3_RE.match(t)]
    if bad:
        raise Problem(400, "INVALID_TABLE", "표 이름은 카탈로그.스키마.표 형식이어야 합니다", ", ".join(bad))
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, body.project)
        terms = []
        if body.terms_block:
            tb = await _get_conn(conn, body.terms_block)
            terms = (tb.get("config") or {}).get("items") or []
    require_builder(x, p)
    tables = await _table_columns(x.caller.user_token, body.tables)
    text = await _in_thread(DBX.chat, x.caller.user_token, _model(p),
                            [{"role": "user", "content": genie_draft_prompt(tables, terms)}])
    draft = clean_draft(parse_json_block(text), body.tables)
    return {"draft": draft, "tables": tables, "model": _model(p)}


class GenieIn(BaseModel):
    project: str
    name: str
    display_name: str
    description: str = ""
    tables: list[str] = []
    metric_views: list[str] = []
    instructions: str = ""
    examples: list[dict] = []
    sample_questions: list[str] = []
    benchmarks: list[dict] = []
    column_descriptions: dict[str, dict[str, str]] = {}
    test_questions: list[str] = []
    terms_block: str | None = None


def _genie_config(body: GenieIn, project: dict, terms: list[dict]) -> dict:
    srcs = list(dict.fromkeys(body.tables)) + list(dict.fromkeys(body.metric_views))
    if not srcs:
        raise Problem(400, "NO_TABLES", "표 · 메트릭 뷰를 하나 이상 고르세요")
    if len(srcs) > MAX_GENIE_SOURCES:
        raise Problem(400, "TOO_MANY_TABLES", f"표 · 메트릭 뷰는 {MAX_GENIE_SOURCES}개까지입니다")
    bad = [t for t in srcs if not UC3_RE.match(t)]
    if bad:
        raise Problem(400, "INVALID_TABLE", "표 이름은 카탈로그.스키마.표 형식이어야 합니다", ", ".join(bad))
    g = _groups(project)
    synonyms: dict[str, dict[str, list[str]]] = {}
    descs = {t: dict(v) for t, v in body.column_descriptions.items()}
    for it in terms:  # terms block → Genie column descriptions · synonyms
        if it.get("table") in srcs and it.get("column"):
            descs.setdefault(it["table"], {}).setdefault(it["column"], f"{it['term']}: {it.get('description', '')}")
            if it.get("synonyms"):
                synonyms.setdefault(it["table"], {})[it["column"]] = [it["term"], *it["synonyms"]][:10]
    return {"title": f"{project['key']} · {body.display_name}"[:200], "description": body.description,
            "warehouse_id": get_state().settings.warehouse_id, "tables": list(dict.fromkeys(body.tables)),
            "metric_views": list(dict.fromkeys(body.metric_views)), "instructions": body.instructions,
            "examples": body.examples[:20], "sample_questions": body.sample_questions[:10],
            "benchmarks": body.benchmarks[:20], "column_descriptions": descs, "column_synonyms": synonyms,
            "users_groups": [g["users"]], "developer_groups": [g["developers"]],
            "test_questions": (body.test_questions or body.sample_questions)[:3]}


@router.post("/genie", status_code=202, operation_id="data_genie_create")
async def genie_create(body: GenieIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        p = await _project(conn, body.project)
        require_builder(x, p)
        terms = []
        if body.terms_block:
            terms = ((await _get_conn(conn, body.terms_block)).get("config") or {}).get("items") or []
        cfg = _genie_config(body, p, terms)
        c = await _create_conn(conn, project=p, kind="genie", name=body.name, display_name=body.display_name,
                               description=body.description, status="building", config={"genie": cfg}, x=x)
    jr = await _start_run(c["id"], "genie_build", "data_genie_builder",
                          {"config_b64": encode_payload(cfg), "connection_id": c["id"]}, x, f"genie:{c['id']}:1")
    return {"connection": _view(c), "job_run": jr["id"], "run_id": jr.get("run_id")}


class GenieUpdateIn(BaseModel):
    instructions: str | None = None
    examples: list[dict] | None = None
    sample_questions: list[str] | None = None
    benchmarks: list[dict] | None = None
    tables: list[str] | None = None
    metric_views: list[str] | None = None
    test_questions: list[str] | None = None


@router.post("/genie/{cid}/rebuild", status_code=202, operation_id="data_genie_rebuild")
async def genie_rebuild(cid: str, body: GenieUpdateIn, x: Ctx = Depends(ctx)):
    """Edit instructions / examples / tables and update the same Genie Agent (space_id kept)."""
    st = get_state()
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        if c["kind"] != "genie":
            raise Problem(400, "NOT_GENIE", "정형 데이터 연결이 아닙니다")
        cfg = dict((c.get("config") or {}).get("genie") or {})
        for k, v in body.model_dump(exclude_none=True).items():
            cfg[k] = v
        if len(cfg.get("tables", [])) + len(cfg.get("metric_views", [])) > MAX_GENIE_SOURCES:
            raise Problem(400, "TOO_MANY_TABLES", f"표 · 메트릭 뷰는 {MAX_GENIE_SOURCES}개까지입니다")
        if c.get("resource_ref"):
            cfg["space_id"] = c["resource_ref"]
        n = (await conn.execute(select(T_RUNS.c.id).where(T_RUNS.c.connection_id == cid))).all()
        await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(
            config=(c.get("config") or {}) | {"genie": cfg}, updated_at=repo.now(),
            status="building" if not c.get("resource_ref") else c["status"]))
    jr = await _start_run(cid, "genie_build", "data_genie_builder",
                          {"config_b64": encode_payload(cfg), "connection_id": cid}, x, f"genie:{cid}:{len(n) + 1}")
    changed = sorted(body.model_dump(exclude_none=True))
    if changed:
        async with st.engine.begin() as conn:
            await audit.record(conn, actor=x.email, action="data.rebuild", target_type="data_connection",
                               target_id=cid, project_id=p["id"], detail={"fields": changed})
    return {"job_run": jr["id"], "run_id": jr.get("run_id")}


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = None


@router.post("/genie/{cid}/ask", operation_id="data_genie_ask")
async def genie_ask(cid: str, body: AskIn, x: Ctx = Depends(ctx)):
    """Test question with the caller's own permissions (Genie conversation API, OBO)."""
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
    _require_member(x, p)
    if c["kind"] != "genie" or not c.get("resource_ref"):
        raise Problem(409, "NOT_READY", "Genie Agent 가 아직 준비되지 않았습니다")
    return await _in_thread(DBX.genie_ask, x.caller.user_token, c["resource_ref"], body.question, body.conversation_id)


# ── metric views (DC-04) ─────────────────────────────────────────────────────────
class MetricViewIn(BaseModel):
    project: str
    name: str
    display_name: str
    source: str
    comment: str = ""
    filter: str | None = None
    dimensions: list[dict] = Field(min_length=1, max_length=50)
    measures: list[dict] = Field(min_length=1, max_length=50)
    preview_only: bool = False


@router.post("/metric-views", operation_id="data_metric_view")
async def metric_view(body: MetricViewIn, x: Ctx = Depends(ctx)):
    """Metric view wizard: YAML from the form → ``CREATE OR REPLACE VIEW … WITH METRICS`` (user identity),
    preview with ``MEASURE()``. Registered as a ``metric_view`` block; add it to a Genie block afterwards."""
    if not UC3_RE.match(body.source):
        raise Problem(400, "INVALID_TABLE", "원천 표 이름은 카탈로그.스키마.표 형식이어야 합니다")
    if not NAME_RE.match(body.name):
        raise Problem(400, "INVALID_NAME", "이름은 영문 소문자 · 숫자 · _ 3~48자")
    for d in body.dimensions + body.measures:
        if not str(d.get("name", "")).strip() or not str(d.get("expr", "")).strip():
            raise Problem(400, "INVALID_FIELD", "지표 · 차원마다 이름과 식이 필요합니다")
        if ";" in str(d["expr"]) or "$$" in str(d["expr"]):
            raise Problem(400, "INVALID_EXPR", "식에 ; 또는 $$ 를 쓸 수 없습니다", d["name"])
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, body.project)
    require_builder(x, p)
    full = f"{st.settings.catalog}.{_schema(p)}.{body.name}"
    y = metric_view_yaml(body.source, body.comment, body.dimensions, body.measures, body.filter)
    dims = ", ".join(f"`{d['name']}`" for d in body.dimensions[:3])
    meas = ", ".join(f"MEASURE(`{m['name']}`) AS `{m['name']}`" for m in body.measures[:5])
    preview_sql = f"SELECT {dims}, {meas} FROM {ident(full)} GROUP BY ALL ORDER BY 1 LIMIT 20"
    if body.preview_only:
        return {"yaml": y, "name": full, "preview_sql": preview_sql}
    await _in_thread(DBX.sql, x.caller.user_token,
                     f"CREATE OR REPLACE VIEW {ident(full)} WITH METRICS LANGUAGE YAML AS $$\n{y}$$")
    rows = await _in_thread(DBX.sql, x.caller.user_token, preview_sql)
    async with st.engine.begin() as conn:
        existing = repo.row((await conn.execute(select(T_CONN).where(and_(
            T_CONN.c.project_id == p["id"], T_CONN.c.name == body.name)))).first())
        cfg = {"yaml": y, "source": body.source, "dimensions": body.dimensions, "measures": body.measures}
        if existing:
            await conn.execute(update(T_CONN).where(T_CONN.c.id == existing["id"]).values(
                config=cfg, status="ready", resource_ref=full, updated_at=repo.now()))
            c = await _get_conn(conn, existing["id"])
        else:
            c = await _create_conn(conn, project=p, kind="metric_view", name=body.name,
                                   display_name=body.display_name, description=body.comment, status="ready",
                                   config=cfg, x=x, resource_ref=full)
    return {"connection": _view(c), "yaml": y, "preview": rows, "preview_sql": preview_sql,
            "link": workspace_url("/explore/data/" + full.replace(".", "/"))}


# ── business terms · ontology (DC-05) ────────────────────────────────────────────
class TermsIn(BaseModel):
    project: str
    name: str = "business_terms"
    display_name: str = "업무 용어"
    items: list[dict] = Field(min_length=1, max_length=200)
    apply: bool = True


@router.post("/terms", operation_id="data_terms")
async def terms(body: TermsIn, x: Ctx = Depends(ctx)):
    """Terms · descriptions · relations → UC column comments + ``business_term`` tags (native metadata that
    Genie and Genie Ontology read). Relations (``related``) are kept in the block and fed to Genie drafts."""
    items = []
    for it in body.items:
        if not str(it.get("term", "")).strip():
            continue
        if it.get("table") and not UC3_RE.match(it["table"]):
            raise Problem(400, "INVALID_TABLE", "표 이름은 카탈로그.스키마.표 형식이어야 합니다", it["table"])
        items.append({"term": str(it["term"]).strip()[:100], "description": str(it.get("description") or "")[:1000],
                      "synonyms": [str(s)[:60] for s in it.get("synonyms") or []][:10],
                      "table": it.get("table") or None, "column": it.get("column") or None,
                      "related": [str(s)[:100] for s in it.get("related") or []][:10]})
    st = get_state()
    async with st.engine.connect() as conn:
        p = await _project(conn, body.project)
    require_builder(x, p)
    applied = []
    if body.apply:
        for it in items:
            for s in term_statements(it):
                try:
                    await _in_thread(DBX.sql, x.caller.user_token, s)
                    applied.append({"term": it["term"], "ok": True, "statement": s.split(" SET ")[0][:200]})
                except Problem as e:
                    applied.append({"term": it["term"], "ok": False, "error": (e.detail or e.title)[:300]})
    async with st.engine.begin() as conn:
        existing = repo.row((await conn.execute(select(T_CONN).where(and_(
            T_CONN.c.project_id == p["id"], T_CONN.c.name == body.name)))).first())
        cfg = {"items": items, "applied": applied}
        if existing:
            await conn.execute(update(T_CONN).where(T_CONN.c.id == existing["id"]).values(
                config=cfg, status="ready", updated_at=repo.now()))
            c = await _get_conn(conn, existing["id"])
        else:
            c = await _create_conn(conn, project=p, kind="terms", name=body.name, display_name=body.display_name,
                                   description="업무 용어 · 설명 · 관계", status="ready", config=cfg, x=x)
    return {"connection": _view(c), "applied": applied, "ontology_link": workspace_url("/genie/ontology")}


# ═══════════════════════════════════════════════════════════════════════════════
# Documents — RAG wizard (DC-06)
# ═══════════════════════════════════════════════════════════════════════════════
class DocumentsIn(BaseModel):
    project: str
    name: str
    display_name: str
    description: str = ""
    source: str
    parse_figures: bool = True
    page_images: bool = False
    chunking: str = "semantic"
    meta_fields: list[dict] = []
    embedding: str = "databricks-qwen3-embedding-0-6b"
    schedule: str | None = "0 0 3 * * ?"  # Quartz cron, Asia/Seoul — None = manual only
    folder_groups: dict[str, list[str]] = {}
    extra_groups: list[str] = []
    evalset_n: int = Field(default=30, ge=0, le=100)
    retrieval: dict | None = None


def _ingest_config(body: DocumentsIn, project: dict, rebuild: bool = False) -> dict:
    st = get_state()
    if not VOLUME_PATH_RE.match(body.source):
        raise Problem(400, "INVALID_PATH", "문서 위치는 /Volumes/카탈로그/스키마/볼륨/폴더 형식이어야 합니다")
    if body.chunking not in CHUNKINGS:
        raise Problem(400, "INVALID_CHUNKING", f"청킹은 {', '.join(CHUNKINGS)} 중 하나")
    if body.embedding not in EMBEDDINGS:
        raise Problem(400, "INVALID_EMBEDDING", "지원하는 임베딩 모델이 아닙니다")
    for f in body.meta_fields:
        if not re.match(r"^[a-z][a-z0-9_]{0,30}$", str(f.get("name", ""))):
            raise Problem(400, "INVALID_FIELD", "메타데이터 필드 이름은 영문 소문자 · 숫자 · _", str(f.get("name")))
    groups = [*body.extra_groups, *[g for gs in body.folder_groups.values() for g in gs]]
    if any(not GROUP_RE.match(g) for g in groups):
        raise Problem(400, "INVALID_GROUP", "그룹 이름이 올바르지 않습니다")
    g = _groups(project)
    return {"catalog": st.settings.catalog, "schema": _schema(project), "block": body.name, "source": body.source,
            "warehouse_id": st.settings.warehouse_id, "chunking": body.chunking, "parse_figures": body.parse_figures,
            "page_images": body.page_images, "meta_fields": body.meta_fields[:20], "embedding": body.embedding,
            "endpoint": os.environ.get("AS_VS_ENDPOINT", "agent-studio-vs"),
            "default_groups": sorted({g["users"], *body.extra_groups}),
            "folder_groups": {k: sorted(set(v)) for k, v in body.folder_groups.items() if v},
            "model": _model(project), "evalset_n": body.evalset_n, "rebuild": rebuild}


async def _schedule(c: dict, cfg: dict, cron: str | None) -> dict:
    try:
        base = await _job_id("data_rag_ingest")
        jid = await asyncio.to_thread(
            DBX.ensure_refresh_job, f"agent-studio-data-refresh-{cfg['schema']}-{cfg['block']}"[:100], base,
            {"config_b64": encode_payload(cfg | {"evalset_n": 0}), "connection_id": c["id"]}, cron)
        return {"cron": cron, "job_id": jid}
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001 — the block works without a schedule; show why
        log.warning("refresh schedule failed: %s", e)
        return {"cron": cron, "error": str(e)[:300]}


@router.post("/documents", status_code=202, operation_id="data_documents_create")
async def documents_create(body: DocumentsIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        p = await _project(conn, body.project)
        require_builder(x, p)
        cfg = _ingest_config(body, p)
        retrieval = validate_retrieval(body.retrieval)
        c = await _create_conn(conn, project=p, kind="search", name=body.name, display_name=body.display_name,
                               description=body.description, status="building",
                               config={"ingest": cfg, "schedule": {"cron": body.schedule}},
                               resource_ref=index_name(cfg["catalog"], cfg["schema"], body.name), x=x,
                               retrieval=retrieval)
        await conn.execute(T_CFG.insert().values(id=uuid7(), connection_id=c["id"], label=retrieval_label(retrieval),
                                                 retrieval=retrieval, chosen=True, created_by=x.email,
                                                 created_at=repo.now()))
    jr = await _start_run(c["id"], "rag_ingest", "data_rag_ingest",
                          {"config_b64": encode_payload(cfg), "connection_id": c["id"]}, x, f"ingest:{c['id']}:1")
    sched = await _schedule(c, cfg, body.schedule) if body.schedule else {"cron": None}
    async with st.engine.begin() as conn:
        await conn.execute(update(T_CONN).where(T_CONN.c.id == c["id"]).values(
            config={"ingest": cfg, "schedule": sched}))
    return {"connection": _view(c), "job_run": jr["id"], "run_id": jr.get("run_id"), "schedule": sched,
            "notice": "첫 색인은 약 25분 걸립니다. 다른 작업을 하셔도 됩니다"}


class RefreshIn(BaseModel):
    rebuild: bool = False
    chunking: str | None = None
    schedule: str | None = None
    folder_groups: dict[str, list[str]] | None = None


@router.post("/documents/{cid}/refresh", status_code=202, operation_id="data_documents_refresh")
async def documents_refresh(cid: str, body: RefreshIn, x: Ctx = Depends(ctx)):
    """Re-run ingest now (only changed files). ``chunking`` change rebuilds chunks; ``schedule`` updates the job."""
    st = get_state()
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        if c["kind"] != "search" or "ingest" not in (c.get("config") or {}):
            raise Problem(400, "NOT_DOCUMENTS", "문서 연결이 아닙니다")
        cfg = dict(c["config"]["ingest"])
        rebuild = body.rebuild
        if body.chunking and body.chunking != cfg.get("chunking"):
            if body.chunking not in CHUNKINGS:
                raise Problem(400, "INVALID_CHUNKING", f"청킹은 {', '.join(CHUNKINGS)} 중 하나")
            cfg["chunking"], rebuild = body.chunking, True
        if body.folder_groups is not None:
            cfg["folder_groups"] = {k: sorted(set(v)) for k, v in body.folder_groups.items() if v}
        cfg["rebuild"] = rebuild
        n = (await conn.execute(select(T_RUNS.c.id).where(T_RUNS.c.connection_id == cid))).all()
        await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(
            config=c["config"] | {"ingest": cfg | {"rebuild": False}}, updated_at=repo.now()))
    jr = await _start_run(cid, "rag_refresh", "data_rag_ingest",
                          {"config_b64": encode_payload(cfg | {"evalset_n": 0} if not rebuild else cfg),
                           "connection_id": cid}, x, f"ingest:{cid}:{len(n) + 1}")
    out = {"job_run": jr["id"], "run_id": jr.get("run_id")}
    if body.schedule is not None:
        sched = await _schedule(c, cfg | {"rebuild": False}, body.schedule or None)
        async with st.engine.begin() as conn:
            cur = await _get_conn(conn, cid)
            await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(
                config=(cur.get("config") or {}) | {"schedule": sched}))
        out["schedule"] = sched
    return out


def _block_of(c: dict) -> dict:
    meta = [f"meta_{f['name']}" for f in ((c.get("config") or {}).get("ingest") or {}).get("meta_fields") or []]
    cols = (c.get("config") or {}).get("columns") or (DEFAULT_COLUMNS + meta)
    return {"name": c["name"], "index": c["resource_ref"], "columns": cols, "display_name": c["display_name"]}


@router.get("/documents/{cid}/evalset", operation_id="data_evalset")
async def evalset(cid: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
    _require_member(x, p)
    table = ((c.get("config") or {}).get("evalset") or {}).get("table") or (
        f"{st.settings.catalog}.{_schema(p)}.kb_{c['name']}_evalset")
    rows = await _in_thread(DBX.sql, x.caller.user_token,
                            f"SELECT id, question, expected_doc, kind, reviewed FROM {ident(table)} "
                            f"ORDER BY created_at, id LIMIT 200")
    return {"table": table, "items": [{"id": r[0], "question": r[1], "expected_doc": r[2], "kind": r[3],
                                       "reviewed": r[4] in (True, "true")} for r in rows]}


class EvalItemsIn(BaseModel):
    add: list[dict] = []  # [{question, expected_doc, kind}]
    remove: list[str] = []
    reviewed: list[str] = []


@router.post("/documents/{cid}/evalset", operation_id="data_evalset_edit")
async def evalset_edit(cid: str, body: EvalItemsIn, x: Ctx = Depends(ctx)):
    """People review the generated questions: add · remove · mark reviewed (Delta table, user identity)."""
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
    require_builder(x, p)
    table = ident(f"{st.settings.catalog}.{_schema(p)}.kb_{c['name']}_evalset")
    for i, it in enumerate(body.add[:50]):
        if not str(it.get("question", "")).strip():
            continue
        await _in_thread(DBX.sql, x.caller.user_token,
                         f"INSERT INTO {table} VALUES (uuid(), :q, NULL, :d, :k, true, current_timestamp())",
                         [{"name": "q", "value": str(it["question"])[:500]},
                          {"name": "d", "value": str(it.get("expected_doc") or "")[:500]},
                          {"name": "k", "value": str(it.get("kind") or "manual")[:20]}])
    if body.remove:
        await _in_thread(DBX.sql, x.caller.user_token, f"DELETE FROM {table} WHERE id IN ("
                         + ", ".join(f":r{i}" for i in range(len(body.remove[:200]))) + ")",
                         [{"name": f"r{i}", "value": v} for i, v in enumerate(body.remove[:200])])
    if body.reviewed:
        await _in_thread(DBX.sql, x.caller.user_token, f"UPDATE {table} SET reviewed = true WHERE id IN ("
                         + ", ".join(f":v{i}" for i in range(len(body.reviewed[:200]))) + ")",
                         [{"name": f"v{i}", "value": v} for i, v in enumerate(body.reviewed[:200])])
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════════════════════
# Search options · test · comparison (DC-07 · DC-08)
# ═══════════════════════════════════════════════════════════════════════════════
class SearchIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    retrieval: dict | None = None


@router.post("/documents/{cid}/search", operation_id="data_search_test")
async def search_test(cid: str, body: SearchIn, x: Ctx = Depends(ctx)):
    """Live search with the caller's verified groups (what the agent would retrieve for this person)."""
    import time

    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
    _require_member(x, p)
    if c["kind"] != "search" or not c.get("resource_ref"):
        raise Problem(400, "NOT_DOCUMENTS", "문서 연결이 아닙니다")
    r = validate_retrieval(body.retrieval if body.retrieval is not None else c.get("retrieval"))
    t0 = time.time()
    hits = await _in_thread(DBX.search, x.caller.user_token, _block_of(c), r, body.question, sorted(x.groups),
                            _model(p))
    return {"hits": hits, "groups_used": sorted(x.groups), "ms": round((time.time() - t0) * 1000),
            "label": retrieval_label(r), "skipped": not x.groups}


class RetrievalIn(BaseModel):
    retrieval: dict
    label: str | None = None


@router.put("/documents/{cid}/retrieval", operation_id="data_save_retrieval")
async def save_retrieval(cid: str, body: RetrievalIn, x: Ctx = Depends(ctx)):
    st = get_state()
    r = validate_retrieval(body.retrieval)
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        await _choose(conn, cid, r, body.label or retrieval_label(r), x, None)
    return {"retrieval": r}


async def _choose(conn, cid: str, r: dict, label: str, x: Ctx, eval_id) -> None:
    await conn.execute(update(T_CFG).where(T_CFG.c.connection_id == cid).values(chosen=False))
    await conn.execute(T_CFG.insert().values(id=uuid7(), connection_id=cid, label=label[:200], retrieval=r,
                                             chosen=True, source_eval_id=eval_id, created_by=x.email,
                                             created_at=repo.now()))
    await conn.execute(update(T_CONN).where(T_CONN.c.id == cid).values(retrieval=r, updated_at=repo.now()))
    await audit.record(conn, actor=x.email, action="data.retrieval.choose", target_type="data_connection",
                       target_id=cid, detail={"label": label})


class EvalIn(BaseModel):
    combos: list[dict] = []
    k: int = Field(default=5, ge=1, le=20)
    max_questions: int = Field(default=100, ge=1, le=300)


@router.post("/documents/{cid}/evals", status_code=202, operation_id="data_search_eval")
async def search_eval(cid: str, body: EvalIn, x: Ctx = Depends(ctx)):
    st = get_state()
    combos = body.combos or [{"retrieval": r} for r in DEFAULT_COMBOS]
    if len(combos) > 8:
        raise Problem(400, "TOO_MANY_COMBOS", "조합은 8개까지 비교합니다")
    norm = []
    for cb in combos:
        r = validate_retrieval(cb.get("retrieval") or cb)
        norm.append({"label": cb.get("label") or retrieval_label(r), "retrieval": r})
    from backend.modules.policy import beta_flags

    norm, to_native = split_combos(norm, (await beta_flags()).get("ai_search_eval", False))
    if not norm:
        async with st.engine.connect() as conn:
            c0 = await _get_conn(conn, cid)
        raise Problem(409, "USE_NATIVE_EVAL", "이 비교는 AI Search 검색 품질 평가가 합니다",
                      "색인 화면에서 'Evaluate search quality' 를 누르세요 — 앱 평가는 코드 일치 · 질의 재작성 등 남는 축만 돕니다",
                      native=native_eval_info(c0))
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        if c["kind"] != "search" or not c.get("resource_ref"):
            raise Problem(400, "NOT_DOCUMENTS", "문서 연결이 아닙니다")
        eid = uuid7()
        await conn.execute(T_EVAL.insert().values(id=eid, connection_id=cid, status="queued", k=body.k, combos=norm,
                                                  applied=False, created_by=x.email, created_at=repo.now()))
    cfg_ = c.get("config") or {}
    payload = {"block": _block_of(c), "k": body.k, "combos": norm, "max_questions": body.max_questions,
               "warehouse_id": st.settings.warehouse_id, "model": _model(p),
               "evalset_table": (cfg_.get("evalset") or {}).get("table")
               or f"{st.settings.catalog}.{_schema(p)}.kb_{c['name']}_evalset",
               "chunks_table": cfg_.get("chunks_table") or f"{st.settings.catalog}.{_schema(p)}.kb_{c['name']}_chunks"}
    jr = await _submit("data_search_eval", "search_eval", eid,
                       {"config_b64": encode_payload(payload), "eval_id": str(eid)}, x, f"searcheval:{eid}")
    async with st.engine.begin() as conn:
        await conn.execute(update(T_EVAL).where(T_EVAL.c.id == eid).values(job_run_id=jr["id"]))
    return {"eval_id": str(eid), "job_run": jr["id"], "combos": norm,
            "native": {"combos": to_native, **(native_eval_info(c) or {})} if to_native else None}


class ChooseIn(BaseModel):
    combo: int = Field(ge=0, le=7)


@router.post("/documents/{cid}/evals/{eid}/choose", operation_id="data_choose_combo")
async def choose_combo(cid: str, eid: str, body: ChooseIn, x: Ctx = Depends(ctx)):
    """"이 설정 쓰기" — the compared combination becomes the block's retrieval settings."""
    st = get_state()
    async with st.engine.begin() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
        require_builder(x, p)
        e = repo.row((await conn.execute(select(T_EVAL).where(and_(T_EVAL.c.id == eid,
                                                                    T_EVAL.c.connection_id == cid)))).first())
        if e is None:
            raise not_found("검색 비교")
        if body.combo >= len(e["combos"]):
            raise Problem(400, "INVALID_COMBO", "없는 조합입니다")
        combo = e["combos"][body.combo]
        await _choose(conn, cid, combo["retrieval"], combo["label"], x, eid)
    return {"retrieval": combo["retrieval"], "label": combo["label"]}


# ═══════════════════════════════════════════════════════════════════════════════
# External sources (DC-09) — MCP connectors · federated tables · existing indexes
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/external", operation_id="data_external")
async def external(x: Ctx = Depends(ctx)):
    """Listing + deep links. MCP connectors are attached as tools (스킬 · 도구 menu), federated tables through the
    structured (Genie) path, existing AI Search indexes as document blocks."""
    async def safe(fn):
        try:
            return await _in_thread(fn)
        except Problem as e:
            return {"error": e.detail or e.title}

    def conns():
        w = DBX.client(x.caller.user_token, sp_fallback=True)
        return [{"name": c.name, "type": getattr(c.connection_type, "value", str(c.connection_type)),
                 "comment": c.comment} for c in w.connections.list()][:200]

    def catalogs():
        rows = DBX.sql(x.caller.user_token, "SELECT catalog_name, comment FROM system.information_schema.catalogs "
                                             "ORDER BY catalog_name LIMIT 500")
        return [{"name": r[0], "comment": r[1]} for r in rows]

    def indexes():
        w = DBX.client(x.caller.user_token, sp_fallback=True)
        ep = os.environ.get("AS_VS_ENDPOINT", "agent-studio-vs")
        return [{"name": i.name, "endpoint": ep} for i in w.vector_search_indexes.list_indexes(ep)][:200]

    return {"connections": await safe(conns), "catalogs": await safe(catalogs), "indexes": await safe(indexes),
            "links": {"connections": workspace_url("/explore/connections"),
                      "marketplace_mcp": workspace_url("/marketplace?assetType=MCP"),
                      "federation": workspace_url("/explore/data?o=foreign")}}


class ExternalIn(BaseModel):
    project: str
    kind: str  # index | federated | mcp
    ref: str
    name: str
    display_name: str
    columns: list[str] | None = None


@router.post("/external", status_code=201, operation_id="data_external_register")
async def external_register(body: ExternalIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        p = await _project(conn, body.project)
        require_builder(x, p)
        if body.kind == "index":
            if not UC3_RE.match(body.ref):
                raise Problem(400, "INVALID_INDEX", "색인 이름은 카탈로그.스키마.이름 형식")
            r = validate_retrieval(None)
            c = await _create_conn(conn, project=p, kind="search", name=body.name, display_name=body.display_name,
                                   description="기존 AI Search 색인", status="ready", resource_ref=body.ref,
                                   config={"external": True, "columns": body.columns or DEFAULT_COLUMNS}, x=x,
                                   retrieval=r)
        elif body.kind in ("federated", "mcp"):
            c = await _create_conn(conn, project=p, kind="external", name=body.name, display_name=body.display_name,
                                   description={"federated": "페더레이션 표 (정형 연결로 사용)",
                                                "mcp": "MCP 커넥터 (도구로 사용)"}[body.kind],
                                   status="ready", resource_ref=body.ref, config={"source": body.kind}, x=x)
        else:
            raise Problem(400, "INVALID_KIND", "kind 는 index · federated · mcp")
    return {"connection": _view(c)}


# ═══════════════════════════════════════════════════════════════════════════════
# Presets — structured + documents in one agent; Genie block published alone
# ═══════════════════════════════════════════════════════════════════════════════
class PresetIn(BaseModel):
    connections: list[str] = Field(min_length=1, max_length=10)


@router.post("/presets/combined", operation_id="data_preset_combined")
async def preset_combined(body: PresetIn, x: Ctx = Depends(ctx)):
    """Spec fragment (tools + knowledge + instruction hint) the builder merges into an agent draft."""
    st = get_state()
    async with st.engine.connect() as conn:
        items = []
        for cid in body.connections:
            c = await _get_conn(conn, cid)
            p = await repo.get_project_by_id(conn, c["project_id"])
            _require_member(x, p)
            items.append(c)
    not_ready = [c["display_name"] for c in items if c["status"] not in ("ready", "indexing")]
    if not_ready:
        raise Problem(409, "NOT_READY", "아직 준비되지 않은 연결이 있습니다", ", ".join(not_ready))
    return spec_fragment([c for c in items if c["kind"] == "genie"], [c for c in items if c["kind"] == "search"])


@router.post("/presets/genie-agent/{cid}", operation_id="data_preset_genie_agent")
async def preset_genie_agent(cid: str, x: Ctx = Depends(ctx)):
    """Whole Agent Spec for publishing a Genie block alone (passthrough wrapper). Add instructions or skills
    in the builder and it becomes a normal (model) harness agent."""
    st = get_state()
    async with st.engine.connect() as conn:
        c = await _get_conn(conn, cid)
        p = await repo.get_project_by_id(conn, c["project_id"])
    require_builder(x, p)
    if c["kind"] != "genie" or not c.get("resource_ref"):
        raise Problem(409, "NOT_READY", "Genie Agent 가 아직 준비되지 않았습니다")
    spec = passthrough_spec(p["key"], _groups(p)["owners"], c, _model(p))
    from agent_spec import AgentSpec

    AgentSpec.model_validate(spec)  # R16 passthrough rule
    return {"spec": spec}


async def resolve_knowledge(conn, project_id, refs: list[str]) -> list[dict]:
    """For publish (integration): Spec knowledge refs (index names) → block metadata of this project."""
    rows = repo.rows((await conn.execute(select(T_CONN).where(and_(
        T_CONN.c.project_id == project_id, T_CONN.c.kind == "search", T_CONN.c.resource_ref.in_(refs))))).all())
    return [_block_of(c) | {"retrieval": c.get("retrieval")} for c in rows]
