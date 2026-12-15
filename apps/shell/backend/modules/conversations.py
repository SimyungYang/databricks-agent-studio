"""/api/agents/{id}/conversations — 에이전트별 질의 · 응답 기록 (운영 현황 › 대화 기록).

The shell keeps no copy. Two native sources, tried in order:

1. **UC trace view** ``<catalog>.agt_<project>.<agent>_trace_unified`` (MLflow traces stored in Unity Catalog) —
   read on the SQL warehouse with the **caller's token (OBO)**, so UC grants apply as-is (no SELECT → 403).
2. **MLflow experiment trace store** (current state on test workspace 2026-12-11: the UC views exist but are empty because
   the runtime still exports to the experiment store — ``docs/impl-quality-observe.md`` 4장). Read through
   ``observe`` (shell app identity, after the shell's project-role check). The response says which source served.

Privacy: lists carry the first ``PREVIEW_CHARS`` characters only. Full question · answer text is returned to
project owners and platform admins only, and each full view writes an audit row (``conversation.view_full``).
``SQL`` / ``observe.GW`` are the seams tests replace.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select

from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem
from backend.modules import observe as O
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/agents", tags=["conversations"])

PREVIEW_CHARS = 120
MASKED_DETAIL_CHARS = 300
PAGE_SIZE_MAX = 100
FALLBACK_LIMIT = 500
FEEDBACK_NAME = O.FEEDBACK_NAME


# ═══════════════════════════════════════════════════════════════════════════════
# Pure helpers (unit-tested)
# ═══════════════════════════════════════════════════════════════════════════════
def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", name.lower().replace("-", "_"))


def unified_view(catalog: str, schema: str, agent_name: str, trace_tables: list[str] | None = None) -> str:
    """``…_trace_unified`` view of the agent's UC trace location (from the publish result when known)."""
    spans = next((t for t in (trace_tables or []) if t.endswith("_otel_spans")), None)
    if spans:
        return spans[: -len("_otel_spans")] + "_trace_unified"
    return f"{catalog}.{schema}.{slug(agent_name)}_trace_unified"


def can_view_full(x: Ctx, project: dict) -> bool:
    return bool(x.is_admin or "owners" in project_roles(x, project))


def clip(s: str | None, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


def _content_text(c: Any) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):  # content parts [{type: text|output_text, text}]
        return "\n".join(str(p.get("text", "")) for p in c if isinstance(p, dict) and p.get("text"))
    return "" if c is None else str(c)


def extract_text(raw: Any, *, side: str) -> str:
    """Root-span inputs / outputs (JSON string or object) → the human question (side='q') or answer (side='a')."""
    if raw is None:
        return ""
    v = raw
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
        except ValueError:
            return raw
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        if side == "a":
            for k in ("answer", "content", "output_text", "text"):
                if isinstance(v.get(k), str):
                    return v[k]
            out = v.get("output")
            if isinstance(out, list):  # ResponsesAgent: [{type: message, content: [{text}]}]
                txt = "\n".join(_content_text(o.get("content")) for o in out if isinstance(o, dict))
                if txt.strip():
                    return txt
            ch = v.get("choices")
            if isinstance(ch, list) and ch and isinstance(ch[0], dict):
                return _content_text((ch[0].get("message") or {}).get("content"))
        msgs = v.get("messages") or v.get("input")
        if isinstance(msgs, list) and msgs:
            pick = [m for m in msgs if isinstance(m, dict) and m.get("role") == ("user" if side == "q" else "assistant")]
            m = (pick or [m for m in msgs if isinstance(m, dict)] or [{}])[-1]
            return _content_text(m.get("content"))
        if side == "q":
            for k in ("question", "query", "input", "prompt"):
                if isinstance(v.get(k), str):
                    return v[k]
    return json.dumps(v, ensure_ascii=False)[:4000]


def parse_range(frm: str | None, to: str | None, *, default_days: int = 7) -> tuple[datetime, datetime]:
    """ISO dates/datetimes → [from, to) in UTC. ``to`` as a bare date is inclusive (end of that day)."""
    def p(s: str) -> datetime:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    now = datetime.now(timezone.utc)
    try:
        end = p(to) + (timedelta(days=1) if to and len(to) == 10 else timedelta(0)) if to else now
        start = p(frm) if frm else end - timedelta(days=default_days)
    except ValueError as e:
        raise Problem(400, "BAD_RANGE", "기간 형식이 올바르지 않습니다", "YYYY-MM-DD 로 넣어 주세요") from e
    if start >= end:
        raise Problem(400, "BAD_RANGE", "시작이 끝보다 늦습니다", f"{start.isoformat()} ≥ {end.isoformat()}")
    if end - start > timedelta(days=90):
        raise Problem(400, "RANGE_TOO_LONG", "기간은 90일까지 볼 수 있습니다")
    return start, end


def build_list_sql(view: str, f: dict, *, page: int, size: int) -> tuple[str, list[dict]]:
    """List query on the UC trace view — every value is a named parameter, the view goes through IDENTIFIER()."""
    params = [{"name": "view", "value": view}, {"name": "t0", "value": f["from"].isoformat()},
              {"name": "t1", "value": f["to"].isoformat()}, {"name": "fb", "value": FEEDBACK_NAME}]
    where = ["request_time >= CAST(:t0 AS TIMESTAMP)", "request_time < CAST(:t1 AS TIMESTAMP)",
             "coalesce(tags['agent_studio.channel'], '') <> 'eval'"]
    if f.get("status") in ("OK", "ERROR", "IN_PROGRESS"):
        where.append("state = :status")
        params.append({"name": "status", "value": f["status"]})
    if f.get("user"):
        where.append("trace_metadata:['mlflow.trace.user']::string = :user")
        params.append({"name": "user", "value": f["user"]})
    if f.get("q"):
        where.append("(request ILIKE :q OR response ILIKE :q)")
        params.append({"name": "q", "value": f"%{f['q']}%"})
    fb = "get(filter(assessments, a -> a.assessment_name = :fb), 0)"
    if f.get("feedback") == "up":
        where.append(f"lower({fb}.feedback.value) IN ('true', '\"true\"')")
    elif f.get("feedback") == "down":
        where.append(f"lower({fb}.feedback.value) IN ('false', '\"false\"')")
    elif f.get("feedback") == "none":
        where.append(f"{fb} IS NULL")
    size = max(1, min(int(size), PAGE_SIZE_MAX))
    offset = (max(1, int(page)) - 1) * size
    sql = f"""
      SELECT trace_id, request_time, state, execution_duration_ms,
             substr(request, 1, 4000) AS request, substr(response, 1, 4000) AS response,
             trace_metadata:['mlflow.trace.user']::string AS user,
             trace_metadata:['mlflow.trace.session']::string AS session,
             trace_metadata:['mlflow.trace.tokenUsage']::string AS token_usage,
             tags['agent_studio.channel'] AS channel, tags['agent_studio.version'] AS version,
             {fb}.feedback.value AS feedback, {fb}.rationale AS feedback_comment,
             count(*) OVER () AS total
      FROM IDENTIFIER(:view)
      WHERE {' AND '.join(where)}
      ORDER BY request_time DESC
      LIMIT {size} OFFSET {offset}"""
    return sql, params


DETAIL_SQL = """
  SELECT trace_id, request_time, state, execution_duration_ms, request, response,
         to_json(trace_metadata) AS trace_metadata, to_json(tags) AS tags,
         to_json(transform(assessments, a -> named_struct('name', a.assessment_name, 'source', a.source.source_type,
                 'by', a.source.source_id, 'value', coalesce(a.feedback.value, a.expectation.value),
                 'rationale', a.rationale, 'kind', CASE WHEN a.expectation IS NOT NULL THEN 'expectation' ELSE 'feedback' END)))
           AS assessments,
         to_json(transform(filter(spans, s -> s.attributes:['mlflow.spanType']::string IN ('TOOL', 'RETRIEVER')),
                 s -> named_struct('name', s.name, 'type', s.attributes:['mlflow.spanType']::string,
                                   'inputs', substr(s.attributes:['mlflow.spanInputs']::string, 1, 2000),
                                   'outputs', substr(s.attributes:['mlflow.spanOutputs']::string, 1, 4000),
                                   'ms', (s.end_time_unix_nano - s.start_time_unix_nano) / 1000000))) AS steps
  FROM IDENTIFIER(:view)
  WHERE trace_id = :tid OR concat('trace:/', :loc, '/', trace_id) = :tid
  LIMIT 1"""


def _bool_fb(v: Any) -> bool | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip().strip('"').lower()
    return True if s == "true" else False if s == "false" else None


def _tokens_json(raw: Any) -> dict | None:
    return O._tokens({"mlflow.trace.tokenUsage": raw}) if raw else None


def _ms(v: Any) -> int | None:
    try:
        return None if v is None else int(round(float(v)))
    except (TypeError, ValueError):
        return None


def _time_ms(v: Any) -> int | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    try:
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def row_from_uc(r: dict) -> dict:
    return {"trace_id": r.get("trace_id"), "time_ms": _time_ms(r.get("request_time")), "state": r.get("state"),
            "ms": _ms(r.get("execution_duration_ms")), "user": r.get("user"), "session": r.get("session"),
            "question": extract_text(r.get("request"), side="q"), "answer": extract_text(r.get("response"), side="a"),
            "tokens": _tokens_json(r.get("token_usage")), "channel": r.get("channel"), "version": r.get("version"),
            "feedback": None if _bool_fb(r.get("feedback")) is None
            else {"value": _bool_fb(r.get("feedback")), "comment": r.get("feedback_comment")}}


def present(row: dict, *, experiment_id: str | None) -> dict:
    """Common list row shape (both sources). Question · answer are always previews here."""
    return {"trace_id": row.get("trace_id"), "time_ms": row.get("time_ms"), "user": row.get("user"),
            "session": row.get("session"), "state": row.get("state"), "ms": row.get("ms"),
            "question": clip(row.get("question"), PREVIEW_CHARS), "answer": clip(row.get("answer"), PREVIEW_CHARS),
            "tokens": (row.get("tokens") or {}).get("total_tokens"), "cost_usd": None,
            "feedback": (row.get("feedback") or {}).get("value"), "channel": row.get("channel"),
            "trace_url": O.experiment_url(experiment_id, row.get("trace_id"))}


def fallback_filter(rows: list[dict], f: dict) -> list[dict]:
    """Experiment-store rows → same filters the UC SQL applies (time · user · status · q · feedback, no eval)."""
    t0, t1 = f["from"].timestamp() * 1000, f["to"].timestamp() * 1000
    out = []
    for r in rows:
        t = r.get("time_ms") or 0
        if not (t0 <= t < t1):
            continue
        if f.get("user") and (r.get("user") or "").lower() != f["user"].lower():
            continue
        if f.get("status") and r.get("state") != f["status"]:
            continue
        out.append(r)
    return O.client_filter(out, {k: f.get(k) for k in ("q", "feedback")})


def _json(raw: Any, default):
    if raw is None:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


SKILL_SPANS = ("skill.load", "skill.auto_load", "load_skill", "get_skill_files")


def _skill_name(inputs: Any) -> str | None:
    v = _json(inputs, inputs)
    if isinstance(v, dict):
        for k in ("name", "skill", "skill_name", "ref"):
            if isinstance(v.get(k), str):
                return v[k]
    return None


def steps_summary(steps: list[dict]) -> dict:
    """TOOL · RETRIEVER spans → tools used, skills loaded, sources (retrieved documents)."""
    tools: dict[str, int] = {}
    skills: list[str] = []
    sources: list[dict] = []
    for s in steps:
        name, typ = s.get("name") or "", (s.get("type") or "").upper()
        if name in SKILL_SPANS:
            n = _skill_name(s.get("inputs"))
            if n and n not in skills:
                skills.append(n)
            continue
        if typ == "RETRIEVER":
            docs = s.get("documents")
            if docs is None:
                out = _json(s.get("outputs"), [])
                docs = [{"id": d.get("id"), "uri": (d.get("metadata") or {}).get("doc_uri"),
                         "text": str(d.get("page_content") or "")[:400]} for d in out if isinstance(d, dict)] \
                    if isinstance(out, list) else []
            for d in docs[:10]:
                key = d.get("uri") or d.get("id") or d.get("text", "")[:40]
                if key and all((x.get("uri") or x.get("id") or x.get("text", "")[:40]) != key for x in sources):
                    sources.append({"title": d.get("uri") or d.get("id") or "문서", "uri": d.get("uri"),
                                    "excerpt": clip(d.get("text"), 240)})
            continue
        if typ == "TOOL":
            tools[name] = tools.get(name, 0) + 1
    return {"tools": [{"name": k, "calls": v} for k, v in tools.items()], "skills": skills, "sources": sources[:10]}


def classify_sql_error(msg: str) -> str:
    m = msg.upper()
    if any(k in m for k in ("PERMISSION_DENIED", "INSUFFICIENT_PERMISSIONS", "USER DOES NOT HAVE", "NOT AUTHORIZED")):
        return "denied"
    if any(k in m for k in ("TABLE_OR_VIEW_NOT_FOUND", "SCHEMA_NOT_FOUND", "CATALOG_NOT_FOUND", "DOES NOT EXIST")):
        return "missing"
    return "other"


def denied(view: str) -> Problem:
    cat, sch, tbl = (view.split(".") + ["", "", ""])[:3]
    return Problem(403, "UC_PERMISSION_DENIED", "대화 기록 표를 볼 권한이 없습니다",
                   f"{view} 에 SELECT 권한이 필요합니다. 과제 오너에게 요청하거나 "
                   f"{O.host()}/explore/data/{cat}/{sch}/{tbl} 에서 권한 요청을 보내세요")


# ═══════════════════════════════════════════════════════════════════════════════
# SQL gateway (caller's token — UC grants apply). Tests replace ``SQL``.
# ═══════════════════════════════════════════════════════════════════════════════
class SqlGateway:
    def run(self, user_token: str | None, caller, sql: str, params: list[dict]) -> list[dict]:
        from backend.modules.ops import _run_sql
        from platform_core.identity import user_client_from

        return _run_sql(user_client_from(caller), get_state().settings.warehouse_id, sql, params, timeout_s=60)


SQL: Any = SqlGateway()
_POPULATED: dict[str, tuple[float, bool]] = {}
POPULATED_S = 300.0


async def _sql(x: Ctx, sql: str, params: list[dict]) -> list[dict]:
    return await asyncio.to_thread(SQL.run, x.caller.user_token, x.caller, sql, params)


async def uc_populated(x: Ctx, view: str) -> bool:
    """Does the UC view hold any trace at all? (cached 5 min). Raises Problem 403 when UC denies the caller."""
    hit = _POPULATED.get(view)
    if hit and time.time() - hit[0] < POPULATED_S:
        return hit[1]
    try:
        rows = await _sql(x, "SELECT 1 AS one FROM IDENTIFIER(:view) LIMIT 1", [{"name": "view", "value": view}])
        ok = bool(rows)
    except Exception as e:  # noqa: BLE001
        kind = classify_sql_error(str(e))
        if kind == "denied":
            raise denied(view) from e
        if kind != "missing":
            raise Problem(502, "CONVERSATION_QUERY_FAILED", "대화 기록을 조회하지 못했습니다",
                          f"{type(e).__name__}: {str(e)[:300]}") from e
        ok = False
    _POPULATED[view] = (time.time(), ok)
    return ok


async def agent_source(a: dict, p: dict) -> dict:
    """Where this agent's conversations live: UC view name + experiment (deep links · fallback)."""
    st = get_state()
    tables: list[str] = []
    try:
        from platform_core.schema import agent_versions

        async with st.engine.connect() as conn:
            r = (await conn.execute(select(agent_versions.c.compiled).where(agent_versions.c.agent_id == a["id"])
                                    .where(agent_versions.c.status == "published")
                                    .order_by(desc(agent_versions.c.created_at)).limit(1))).first()
        tables = list(((r[0] if r else None) or {}).get("trace_tables") or [])
    except Exception:  # noqa: BLE001 — naming rule below is the documented default
        tables = []
    view = unified_view(st.settings.catalog, st.settings.project_schema(p["key"]), a["name"], tables)
    return {"view": view, "location": view[: -len("_trace_unified")], "experiment_id": a.get("experiment_id")}


FALLBACK_NOTE = ("Unity Catalog 트레이스 표가 아직 비어 있어 MLflow 실험 트레이스를 보여 줍니다. "
                 "에이전트별 앱으로 다시 게시하면 UC 표에서 읽습니다.")


# ═══════════════════════════════════════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/{agent_id}/conversations", operation_id="conversations_list")
async def list_conversations(agent_id: str, q: str | None = None, user: str | None = None,
                             from_: str | None = Query(None, alias="from"), to: str | None = None,
                             feedback: str | None = Query(None, pattern="^(up|down|none)$"),
                             status: str | None = Query(None, pattern="^(OK|ERROR|IN_PROGRESS)$"),
                             page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=PAGE_SIZE_MAX),
                             x: Ctx = Depends(ctx)):
    a, p = await O.observable_agent(x, agent_id)
    start, end = parse_range(from_, to)
    f = {"q": (q or "").strip() or None, "user": (user or "").strip() or None, "from": start, "to": end,
         "feedback": feedback, "status": status}
    src = await agent_source(a, p)
    base = {"agent": {"id": str(a["id"]), "name": a["name"], "display_name": a.get("display_name"),
                      "project_key": p["key"]},
            "filters": {**f, "from": start.isoformat(), "to": end.isoformat()}, "page": page, "size": size,
            "can_view_full": can_view_full(x, p), "preview_chars": PREVIEW_CHARS,
            "experiment_url": O.experiment_url(src["experiment_id"])}
    if x.caller.user_token and await uc_populated(x, src["view"]):
        sql, params = build_list_sql(src["view"], f, page=page, size=size)
        try:
            rows = await _sql(x, sql, params)
        except Exception as e:  # noqa: BLE001
            if classify_sql_error(str(e)) == "denied":
                raise denied(src["view"]) from e
            raise Problem(502, "CONVERSATION_QUERY_FAILED", "대화 기록을 조회하지 못했습니다",
                          f"{type(e).__name__}: {str(e)[:300]}") from e
        total = int(rows[0].get("total") or 0) if rows else 0
        return {**base, "source": "uc_trace_table", "table": src["view"], "note": None, "total": total,
                "items": [present(row_from_uc(r), experiment_id=src["experiment_id"]) for r in rows]}
    if not O.trace_sources(a):
        return {**base, "source": "none", "table": src["view"], "note": "아직 게시되지 않아 대화 기록이 없습니다",
                "total": 0, "items": []}
    since_h = max(1.0, (time.time() - start.timestamp()) / 3600)
    rows = fallback_filter(await O.search_agent_rows(a, {"since_h": since_h}, limit=FALLBACK_LIMIT), f)
    pg = rows[(page - 1) * size: page * size]
    return {**base, "source": "mlflow_experiment", "table": src["view"], "note": FALLBACK_NOTE, "total": len(rows),
            "truncated": len(rows) >= FALLBACK_LIMIT,
            "items": [present(r, experiment_id=src["experiment_id"]) for r in pg]}


async def _detail_uc(x: Ctx, src: dict, trace_id: str) -> dict | None:
    try:
        rows = await _sql(x, DETAIL_SQL, [{"name": "view", "value": src["view"]}, {"name": "tid", "value": trace_id},
                                          {"name": "loc", "value": src["location"]}])
    except Exception as e:  # noqa: BLE001
        if classify_sql_error(str(e)) == "denied":
            raise denied(src["view"]) from e
        raise Problem(502, "CONVERSATION_QUERY_FAILED", "대화 기록을 조회하지 못했습니다",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    if not rows:
        return None
    r = rows[0]
    md, tags = _json(r.get("trace_metadata"), {}), _json(r.get("tags"), {})
    assess = _json(r.get("assessments"), [])
    fb = next((s for s in assess if s.get("name") == FEEDBACK_NAME and s.get("kind") == "feedback"), None)
    return {"trace_id": r.get("trace_id"), "time_ms": _time_ms(r.get("request_time")), "state": r.get("state"),
            "ms": _ms(r.get("execution_duration_ms")), "user": md.get("mlflow.trace.user"),
            "session": md.get("mlflow.trace.session"), "channel": tags.get("agent_studio.channel"),
            "version": tags.get("agent_studio.version"),
            "question": extract_text(r.get("request"), side="q"), "answer": extract_text(r.get("response"), side="a"),
            "tokens": _tokens_json(md.get("mlflow.trace.tokenUsage")), "steps": _json(r.get("steps"), []),
            "feedback": None if fb is None else {"value": _bool_fb(fb.get("value")), "comment": fb.get("rationale"),
                                                 "by": fb.get("by")},
            "scores": [{"name": s.get("name"), "value": _json(s.get("value"), s.get("value")), "source": s.get("source")}
                       for s in assess if s.get("kind") == "feedback" and s.get("name") != FEEDBACK_NAME]}


async def _detail_experiment(x: Ctx, agent_id: str, trace_id: str) -> dict:
    t, _ = await O.read_trace(x, trace_id, agent_id)
    row = O.trace_row(t.info)
    data = getattr(t, "data", None)
    q = extract_text(getattr(data, "request", None), side="q") or row.get("question")
    ans = extract_text(getattr(data, "response", None), side="a") or row.get("answer")
    steps = [{"name": s["name"], "type": s["type"], "inputs": s["inputs"], "outputs": s["outputs"], "ms": s["ms"],
              "documents": s["documents"]} for s in O.span_tree(t) if s["type"] in ("TOOL", "RETRIEVER")]
    return {**row, "question": q, "answer": ans, "steps": steps,
            "scores": [{"name": k, "value": v} for k, v in (row.get("scores") or {}).items()]}


@router.get("/{agent_id}/conversations/{trace_id:path}", operation_id="conversations_detail")
async def conversation_detail(agent_id: str, trace_id: str, x: Ctx = Depends(ctx)):
    a, p = await O.observable_agent(x, agent_id)
    src = await agent_source(a, p)
    d = None
    source = "mlflow_experiment"
    if x.caller.user_token and await uc_populated(x, src["view"]):
        d = await _detail_uc(x, src, trace_id)
        source = "uc_trace_table"
    if d is None:
        d = await _detail_experiment(x, agent_id, trace_id)
        source = "mlflow_experiment"
    full = can_view_full(x, p)
    summary = steps_summary(d.get("steps") or [])
    out = {"trace_id": d.get("trace_id") or trace_id, "time_ms": d.get("time_ms"), "user": d.get("user"),
           "session": d.get("session"), "state": d.get("state"), "ms": d.get("ms"), "channel": d.get("channel"),
           "version": d.get("version"), "tokens": d.get("tokens"), "cost_usd": None,
           "question": d.get("question") if full else clip(d.get("question"), MASKED_DETAIL_CHARS),
           "answer": d.get("answer") if full else clip(d.get("answer"), MASKED_DETAIL_CHARS),
           "masked": not full, **summary, "feedback": d.get("feedback"), "scores": d.get("scores") or [],
           "source": source, "table": src["view"],
           "trace_url": O.experiment_url(src["experiment_id"], d.get("trace_id") or trace_id)}
    if full:
        try:
            async with get_state().engine.begin() as conn:
                await audit.record(conn, actor=x.email, action="conversation.view_full", target_type="trace",
                                   target_id=out["trace_id"], project_id=p.get("id"),
                                   detail={"agent_id": str(a["id"]), "source": source})
        except Exception:  # noqa: BLE001 — audit write must not hide the record from its owner
            out["audit"] = "failed"
    return out
