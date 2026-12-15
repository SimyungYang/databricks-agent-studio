"""/api/semantics — 업무 의미 연결 (UI v2 데이터 · 지식 › 업무 의미). Unity Catalog semantics, used as-is.

Pages (business terms · official definitions, ``/api/2.0/knowledge/pages``), table wikis
(``/api/2.0/knowledge/tables/{table}/page``), table · column comments and tags, metric views. Genie Ontology reads
these first, and agents reach them through the Genie One MCP — so this module never keeps a copy of definitions:
the block (data.connections kind ``terms``) stores only page names and the tables it covers.

1. coverage — how much meaning the project's tables already carry (comments · tags · wikis · metric views)
2. draft    — term candidates from table · column metadata (+ optional document text) by the project model service
3. publish  — reviewed terms → Pages (one page per term, linked assets) + column comments (``POST /api/data/terms``)

All calls use the request user's token (OBO).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.deps import Ctx, ctx, require_builder
from backend.errors import Problem
from backend.state import get_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/semantics", tags=["semantics"])
UC3 = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")


def _dc():
    from backend.modules import data_connect

    return data_connect


async def _call(fn, *a, **kw):
    from backend.modules.catalog_browse import _call as c

    return await c(fn, *a, **kw)


def lit(s: str) -> str:
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def coverage_score(t: dict) -> int:
    """0~100: table comment 20 · column comments 50 (by ratio) · tags 10 · wiki 20."""
    cols = max(1, t.get("columns", 0))
    return round(20 * bool(t.get("comment")) + 50 * min(1.0, t.get("described", 0) / cols)
                 + 10 * bool(t.get("tags")) + 20 * bool(t.get("wiki")))


@router.get("/coverage", operation_id="semantics_coverage")
async def coverage(project: str, tables: str | None = None, x: Ctx = Depends(ctx)):
    """Per table: comment · described columns · tags · wiki · metric view. ``tables`` = comma list; default = the
    project schema."""
    dc = _dc()
    st = get_state()
    async with st.engine.connect() as conn:
        p = await dc._project(conn, project)
    dc._require_member(x, p)
    token = x.caller.user_token
    cat, sch = st.settings.catalog, st.settings.project_schema(p["key"])
    names = [t.strip() for t in (tables or "").split(",") if UC3.match(t.strip())]
    where = (" OR ".join(f"(t.table_catalog = {lit(n.split('.')[0])} AND t.table_schema = {lit(n.split('.')[1])} "
                         f"AND t.table_name = {lit(n.split('.')[2])})" for n in names)
             if names else f"t.table_catalog = {lit(cat)} AND t.table_schema = {lit(sch)}")
    sql = f"""
SELECT t.table_catalog, t.table_schema, t.table_name, t.table_type, t.comment,
       count(c.column_name), count(c.comment)
FROM system.information_schema.tables t
LEFT JOIN system.information_schema.columns c
  ON c.table_catalog = t.table_catalog AND c.table_schema = t.table_schema AND c.table_name = t.table_name
WHERE ({where}) GROUP BY 1, 2, 3, 4, 5 ORDER BY 3 LIMIT 200"""
    rows = await _call(dc.DBX.sql, token, sql)
    tag_rows: list = []
    try:
        tag_where = where.replace("t.table_catalog", "catalog_name").replace("t.table_schema", "schema_name") \
                         .replace("t.table_name", "table_name")
        tag_rows = await _call(dc.DBX.sql, token, "SELECT catalog_name, schema_name, table_name, count(*) FROM "
                               f"system.information_schema.column_tags WHERE {tag_where} GROUP BY 1, 2, 3")
    except Problem:
        pass
    tagged = {f"{r[0]}.{r[1]}.{r[2]}": int(r[3]) for r in tag_rows}

    def wiki(full: str) -> bool:
        try:
            dc.DBX.do(token, "GET", f"/api/2.0/knowledge/tables/{full}/page")
            return True
        except Exception:  # noqa: BLE001 — "No page found" → no wiki
            return False
    out = []
    for r in [r for r in rows if not str(r[2]).startswith("__")]:  # internal index / materialization tables
        full = f"{r[0]}.{r[1]}.{r[2]}"
        out.append({"name": full, "short": r[2], "kind": "metric_view" if "METRIC" in (r[3] or "").upper() else "table",
                    "comment": r[4], "columns": int(r[5] or 0), "described": int(r[6] or 0), "tags": tagged.get(full, 0)})
    wikis = await asyncio.gather(*[asyncio.to_thread(wiki, t["name"]) for t in out[:40]])
    for t, w in zip(out, wikis):
        t["wiki"] = w
    for t in out:
        t["score"] = coverage_score(t)
    pages = await pages_list(token)
    return {"tables": out, "pages": len(pages), "score": round(sum(t["score"] for t in out) / len(out)) if out else 0,
            "links": {"pages": dc.workspace_url("/explore/pages"), "ontology": dc.workspace_url("/genie/ontology")}}


async def pages_list(token: str | None) -> list[dict]:
    try:
        d = await _call(_dc().DBX.do, token, "GET", "/api/2.0/knowledge/pages")
        return (d or {}).get("pages", [])
    except Problem:
        return []


class DraftIn(BaseModel):
    project: str
    tables: list[str] = Field(min_length=1, max_length=20)
    document_text: str | None = Field(default=None, max_length=20000)
    max_terms: int = Field(default=15, ge=3, le=40)


def draft_prompt(meta: list[dict], doc: str | None, n: int) -> str:
    lines = []
    for t in meta:
        cols = ", ".join(f"{c['name']}({c.get('comment') or ''})" for c in t["columns"][:40])
        lines.append(f"- {t['name']}: {t.get('comment') or ''}\n  열: {cols}")
    return (f"제조 현장 업무 용어집을 만듭니다. 아래 표 · 열 정보{' 와 문서' if doc else ''}에서 사람들이 질문에 쓰는 업무 용어를 최대 {n}개 뽑아 "
            "JSON 배열로만 답하세요. 형식: [{\"term\": \"용어\", \"definition\": \"한두 문장\", \"synonyms\": [\"같은 말\"], "
            "\"tables\": [\"카탈로그.스키마.표\"], \"columns\": [\"표.열\"], \"confidence\": 0~1}]. 근거 없는 내용은 지어내지 마세요.\n\n"
            + "\n".join(lines) + (f"\n\n문서:\n{doc[:8000]}" if doc else ""))


def parse_terms(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for it in arr if isinstance(arr, list) else []:
        if not isinstance(it, dict) or not str(it.get("term", "")).strip():
            continue
        out.append({"term": str(it["term"]).strip()[:100], "definition": str(it.get("definition") or "")[:1000],
                    "synonyms": [str(s)[:60] for s in it.get("synonyms") or []][:10],
                    "tables": [t for t in it.get("tables") or [] if UC3.match(str(t))][:10],
                    "columns": [str(c)[:200] for c in it.get("columns") or []][:10],
                    "confidence": float(it.get("confidence") or 0.5)})
    return out


@router.post("/draft", operation_id="semantics_draft")
async def draft(body: DraftIn, x: Ctx = Depends(ctx)):
    """Term candidates (not saved): table · column metadata read with the user's identity → project model."""
    dc = _dc()
    st = get_state()
    async with st.engine.connect() as conn:
        p = await dc._project(conn, body.project)
    require_builder(x, p)
    token = x.caller.user_token

    def meta():
        w = dc.DBX.user(token)
        out = []
        for n in body.tables:
            if not UC3.match(n):
                continue
            t = w.tables.get(n)
            out.append({"name": n, "comment": t.comment, "columns": [{"name": c.name, "comment": c.comment}
                                                                    for c in (t.columns or [])]})
        return out
    tables = await _call(meta)
    out = await _call(dc.DBX.chat, token, dc._model(p),
                      [{"role": "user", "content": draft_prompt(tables, body.document_text, body.max_terms)}], 3000)
    return {"items": parse_terms(out), "tables": [t["name"] for t in tables]}


class TermIn(BaseModel):
    term: str = Field(min_length=1, max_length=100)
    definition: str = Field(default="", max_length=1000)
    synonyms: list[str] = []
    tables: list[str] = []
    columns: list[str] = []


class PublishIn(BaseModel):
    project: str
    display_name: str = "업무 의미"
    items: list[TermIn] = Field(min_length=1, max_length=60)
    to_pages: bool = True
    to_comments: bool = True
    page_state: str = "PUBLISHED"


def page_body(t: TermIn) -> str:
    parts = [t.definition.strip() or t.term]
    if t.synonyms:
        parts.append("\n\n**같은 말** — " + ", ".join(t.synonyms))
    if t.tables:
        parts.append("\n\n**관련 표** — " + ", ".join(f"`{n}`" for n in t.tables))
    if t.columns:
        parts.append("\n\n**관련 열** — " + ", ".join(f"`{c}`" for c in t.columns))
    return "".join(parts)


@router.post("/publish", operation_id="semantics_publish")
async def publish(body: PublishIn, x: Ctx = Depends(ctx)):
    """Reviewed terms → UC Pages (+ related-asset links) and column comments; the block keeps page names only."""
    dc = _dc()
    st = get_state()
    async with st.engine.connect() as conn:
        p = await dc._project(conn, body.project)
    require_builder(x, p)
    token = x.caller.user_token
    name = f"meaning_{p['key'].replace('-', '_')}"[:48]
    results: list[dict[str, Any]] = []
    for t in body.items:
        r: dict[str, Any] = {"term": t.term}
        if body.to_pages:
            try:
                pg = await _call(dc.DBX.do, token, "POST", "/api/2.0/knowledge/pages",
                                 body={"display_name": t.term, "body": page_body(t), "state": body.page_state})
                r["page"] = (pg or {}).get("name")
                for n in t.tables[:5]:
                    try:
                        await _call(dc.DBX.do, token, "POST",
                                    f"/api/2.0/knowledge/{r['page']}/asset-link-categories/RELATED_ASSETS/asset-links",
                                    body={"asset": {"table": {"name": n}}})
                    except Problem as e:
                        r.setdefault("link_errors", []).append((e.detail or e.title)[:200])
            except Problem as e:
                r["page_error"] = (e.detail or e.title)[:300]
                if e.status == 403:  # no Pages user scope yet (SP 대행 보류) → finish in Databricks, values pre-filled
                    r["handoff"] = {"link": dc.workspace_url("/explore/pages"), "title": "업무 용어 페이지 만들기",
                                    "values": [["제목", t.term], ["본문", page_body(t)]]}
        results.append(r)
    applied: list = []
    if body.to_comments:
        items = []
        for t in body.items:
            for c in t.columns:
                tbl, _, col = c.rpartition(".")
                full = tbl if UC3.match(tbl) else next((n for n in t.tables if n.endswith("." + tbl)), None)
                if full and col:
                    items.append({"term": t.term, "description": t.definition, "synonyms": t.synonyms,
                                  "table": full, "column": col})
        if items:
            r = await dc.terms(dc.TermsIn(project=body.project, name=name,
                                          display_name=body.display_name, items=items, apply=True), x)
            applied = r.get("applied", [])
    # the block: page names + tables only (definitions live in Pages)
    refs = [{"term": r["term"], "page": r.get("page")} for r in results]
    tables = sorted({n for t in body.items for n in t.tables})
    from sqlalchemy import and_, select, update

    from backend import repo
    async with st.engine.begin() as conn:
        ex = repo.row((await conn.execute(select(dc.T_CONN).where(and_(
            dc.T_CONN.c.project_id == p["id"], dc.T_CONN.c.name == name)))).first())
        cfg = {"semantics": True, "pages": refs, "tables": tables, "items": [{"term": r["term"]} for r in refs]}
        if ex:
            old = ex.get("config") or {}
            cfg["pages"] = (old.get("pages") or []) + refs
            cfg["items"] = [{"term": r["term"]} for r in cfg["pages"]]
            cfg["tables"] = sorted(set(old.get("tables") or []) | set(tables))
            await conn.execute(update(dc.T_CONN).where(dc.T_CONN.c.id == ex["id"]).values(
                config=cfg, status="ready", updated_at=repo.now()))
            c = await dc._get_conn(conn, str(ex["id"]))
        else:
            c = await dc._create_conn(conn, project=p, kind="terms", name=name, display_name=body.display_name,
                                      description="Unity Catalog Pages · 열 설명으로 게시한 업무 의미", status="ready",
                                      config=cfg, x=x)
    return {"connection": dc._view(c), "results": results, "applied": applied,
            "links": {"pages": dc.workspace_url("/explore/pages"), "ontology": dc.workspace_url("/genie/ontology")}}
