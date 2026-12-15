"""/api/catalog — Unity Catalog explorer for the data · 지식 wizards (표 고르기 · 문서 폴더 고르기).

Everything is called with the **request user's** token (OBO) so a builder only sees what they can read in
Databricks — there is no app-SP fallback here on purpose. Heavy work runs in Databricks: searches and samples on the
SQL warehouse (``system.information_schema``), document reading with ``ai_parse_document`` on the warehouse, the
summary on the project model service.

| API | Databricks feature |
|---|---|
| catalogs · schemas · tables · volumes | UC REST (``catalogs`` · ``schemas`` · ``tables`` · ``volumes``) |
| search | ``system.information_schema`` tables · columns (+ ``table_tags``) on the SQL warehouse |
| table detail · sample · access | UC ``tables.get`` · ``SELECT … LIMIT 5`` · ``LIMIT 0`` probe |
| lineage | ``/api/2.0/lineage-tracking/table-lineage`` |
| files · folder preview · file preview | Files API ``list_directory_contents`` · ``ai_parse_document`` · project model |
| recommend | search candidates → project model service ranks them |
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden
from backend.state import get_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/catalog", tags=["catalog"])

PART = re.compile(r"^[A-Za-z0-9_-]{1,255}$")
VOL_PATH = re.compile(r"^/Volumes/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+(/[^\x00]*)?$")
PII_COLS = re.compile(r"(?i)(ssn|jumin|resident|주민|phone|mobile|tel|전화|휴대|email|e_mail|메일|address|addr|주소|"
                      r"birth|생년|card|카드|account_no|계좌|passport|여권|salary|급여|name$|성명|이름)")
DOC_TYPES = {".pdf": "PDF", ".docx": "워드", ".doc": "워드", ".pptx": "파워포인트", ".ppt": "파워포인트",
             ".png": "그림", ".jpg": "그림", ".jpeg": "그림", ".txt": "글", ".md": "글", ".html": "웹 문서",
             ".htm": "웹 문서", ".csv": "표", ".xlsx": "엑셀", ".hwp": "한글(HWP)"}
PARSEABLE = (".pdf", ".docx", ".doc", ".pptx", ".ppt", ".png", ".jpg", ".jpeg")


def _dbx():
    from backend.modules import data_connect

    return data_connect.DBX


def lit(s: str) -> str:
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def ident(full: str) -> str:
    parts = full.split(".")
    if not 1 <= len(parts) <= 3 or not all(PART.match(p) for p in parts):
        raise Problem(400, "INVALID_NAME", "이름에 쓸 수 없는 문자가 있습니다", full)
    return ".".join(f"`{p}`" for p in parts)


def page_of(items: list, page: int, size: int) -> dict:
    size = max(1, min(size, 200))
    total = len(items)
    pages = max(1, -(-total // size))
    page = min(max(1, page), pages)
    return {"items": items[(page - 1) * size: page * size], "total": total, "page": page, "size": size}


async def _call(fn, *a, **kw):
    try:
        return await asyncio.to_thread(fn, *a, **kw)
    except Problem:
        raise
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 필요합니다", str(e)) from e
    except Exception as e:  # noqa: BLE001
        msg = str(e)[:400]
        low = msg.lower()
        if any(k in low for k in ("permission", "does not have", "forbidden", "not authorized", "insufficient")):
            raise Problem(403, "DATABRICKS_PERMISSION", "이 항목을 볼 권한이 없습니다", msg) from e
        if any(k in low for k in ("does not exist", "not found", "not_found")):
            raise Problem(404, "NOT_FOUND", "찾을 수 없습니다", msg) from e
        raise Problem(502, "CATALOG_FAILED", "카탈로그를 읽지 못했습니다", msg) from e


def _user(token: str | None):
    return _dbx().user(token)


def _val(v: Any) -> Any:
    return getattr(v, "value", v)


# ═══════════════════════════════════════════════════════════════════════════════
# Tree
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/catalogs", operation_id="catalog_catalogs")
async def catalogs(page: int = 1, size: int = 100, x: Ctx = Depends(ctx)):
    def run():
        return [{"name": c.name, "type": _val(c.catalog_type), "comment": c.comment, "owner": c.owner}
                for c in _user(x.caller.user_token).catalogs.list() if not (c.name or "").startswith("__")]
    items = sorted(await _call(run), key=lambda c: (c["name"] in ("system", "__databricks_internal"), c["name"]))
    return page_of(items, page, size)


@router.get("/schemas", operation_id="catalog_schemas")
async def schemas(catalog: str, page: int = 1, size: int = 200, x: Ctx = Depends(ctx)):
    ident(catalog)

    def run():
        return [{"name": s.name, "full_name": s.full_name, "comment": s.comment}
                for s in _user(x.caller.user_token).schemas.list(catalog_name=catalog)]
    return page_of(sorted(await _call(run), key=lambda s: s["name"]), page, size)


def table_kind(table_type: str | None, data_source_format: str | None = None) -> str:
    t = (table_type or "").upper()
    if "METRIC" in t:
        return "metric_view"
    if t in ("VIEW", "MATERIALIZED_VIEW"):
        return "view"
    if t == "FOREIGN":
        return "foreign"
    return "table"


@router.get("/tables", operation_id="catalog_tables")
async def tables(catalog: str, schema: str, q: str | None = None, kind: str | None = None, page: int = 1,
                 size: int = 50, x: Ctx = Depends(ctx)):
    ident(f"{catalog}.{schema}")

    def run():
        out = []
        for t in _user(x.caller.user_token).tables.list(catalog_name=catalog, schema_name=schema):
            out.append({"name": t.full_name, "short": t.name, "kind": table_kind(_val(t.table_type)),
                        "comment": t.comment, "owner": t.owner, "updated_at": t.updated_at,
                        "columns": len(t.columns or [])})
        return out
    items = await _call(run)
    if kind:
        items = [i for i in items if i["kind"] == kind]
    if q:
        ql = q.lower()
        items = [i for i in items if ql in (i["short"] + " " + (i["comment"] or "")).lower()]
    return page_of(sorted(items, key=lambda i: i["short"]), page, size)


@router.get("/volumes", operation_id="catalog_volumes")
async def volumes(catalog: str | None = None, schema: str | None = None, project: str | None = None,
                  x: Ctx = Depends(ctx)):
    """Volumes of a schema (``project`` = that project's own schema). UC volumes API first; when the app has no
    UC scope for it, ``system.information_schema.volumes`` with the caller's identity (``sql`` scope). Folders inside a
    volume are listed with the Files API (``/files``)."""
    if project:
        from backend import repo

        async with get_state().engine.connect() as conn:
            p = await repo.get_project(conn, project)
        if p is None or not project_roles(x, p):
            raise forbidden("이 과제의 구성원만 볼 수 있습니다")
        catalog, schema = get_state().settings.catalog, get_state().settings.project_schema(p["key"])
    if not catalog or not schema:
        raise Problem(400, "SCHEMA_REQUIRED", "카탈로그 · 스키마를 고르세요")
    ident(f"{catalog}.{schema}")
    token = x.caller.user_token

    def uc():
        return [{"name": v.name, "full_name": v.full_name, "type": _val(v.volume_type), "comment": v.comment,
                 "path": f"/Volumes/{catalog}/{schema}/{v.name}", "is_dir": True}
                for v in _user(token).volumes.list(catalog_name=catalog, schema_name=schema)]

    def info_schema():
        rows = _dbx().sql(token, "SELECT volume_name, volume_type, comment FROM system.information_schema.volumes "
                                 f"WHERE volume_catalog = {lit(catalog)} AND volume_schema = {lit(schema)} ORDER BY volume_name")
        return [{"name": r[0], "full_name": f"{catalog}.{schema}.{r[0]}", "type": r[1], "comment": r[2],
                 "path": f"/Volumes/{catalog}/{schema}/{r[0]}", "is_dir": True} for r in rows]
    try:
        items = await _call(uc)
    except Problem:
        items = await _call(info_schema)  # no UC volumes scope → information_schema on the warehouse (sql scope)
    return {"items": sorted(items, key=lambda v: v["name"]), "catalog": catalog, "schema": schema}


# ═══════════════════════════════════════════════════════════════════════════════
# Search · detail · sample · lineage · access
# ═══════════════════════════════════════════════════════════════════════════════
def search_sql(term: str, catalog: str | None, limit: int = 200) -> str:
    """Tables whose name · comment · column name · column comment · tag matches (information_schema = only what
    the caller can see)."""
    like = lit(f"%{term.lower()}%")
    cat = f"AND t.table_catalog = {lit(catalog)}" if catalog else ""
    return f"""
WITH hits AS (
  SELECT t.table_catalog c, t.table_schema s, t.table_name n, t.table_type ty, t.comment cm, 'name' why
  FROM system.information_schema.tables t
  WHERE (lower(t.table_name) LIKE {like} OR lower(coalesce(t.comment, '')) LIKE {like}) {cat}
    AND t.table_schema <> 'information_schema' AND substr(t.table_name, 1, 2) <> '__'
  UNION ALL
  SELECT t.table_catalog, t.table_schema, t.table_name, t.table_type, t.comment, 'column:' || col.column_name
  FROM system.information_schema.columns col
  JOIN system.information_schema.tables t
    ON t.table_catalog = col.table_catalog AND t.table_schema = col.table_schema AND t.table_name = col.table_name
  WHERE (lower(col.column_name) LIKE {like} OR lower(coalesce(col.comment, '')) LIKE {like}) {cat}
    AND t.table_schema <> 'information_schema' AND substr(t.table_name, 1, 2) <> '__'
)
SELECT c, s, n, max(ty), max(cm), array_join(slice(collect_set(why), 1, 3), ', ')
FROM hits GROUP BY c, s, n ORDER BY min(CASE WHEN why = 'name' THEN 0 ELSE 1 END), n LIMIT {int(limit)}"""


@router.get("/search", operation_id="catalog_search")
async def search(q: str, catalog: str | None = None, page: int = 1, size: int = 20, x: Ctx = Depends(ctx)):
    term = q.strip()
    if len(term) < 2:
        raise Problem(400, "QUERY_TOO_SHORT", "두 글자 이상 적으세요")
    if catalog:
        ident(catalog)
    rows = await _call(_dbx().sql, x.caller.user_token, search_sql(term, catalog))
    items = [{"name": f"{r[0]}.{r[1]}.{r[2]}", "short": r[2], "kind": table_kind(r[3]), "comment": r[4],
              "matched": r[5]} for r in rows]
    return page_of(items, page, size)


def pii_columns(cols: list[dict]) -> list[str]:
    """Columns that look personal (name pattern or a pii · personal tag)."""
    out = []
    for c in cols:
        tags = " ".join(f"{k}={v}" for k, v in (c.get("tags") or {}).items()).lower()
        if PII_COLS.search(c["name"]) or any(k in tags for k in ("pii", "personal", "개인정보", "sensitive")):
            out.append(c["name"])
    return out


@router.get("/tables/{full}", operation_id="catalog_table")
async def table(full: str, x: Ctx = Depends(ctx)):
    ident(full)
    token = x.caller.user_token

    def run():
        t = _user(token).tables.get(full)
        props = t.properties or {}
        cols = [{"name": c.name, "type": c.type_text, "comment": c.comment} for c in (t.columns or [])]
        return {"name": t.full_name, "short": t.name, "kind": table_kind(_val(t.table_type)), "comment": t.comment,
                "owner": t.owner, "updated_at": t.updated_at, "created_at": t.created_at, "columns": cols,
                "rows": props.get("spark.sql.statistics.numRows") or props.get("numRows"),
                "format": _val(t.data_source_format)}
    d = await _call(run)
    cat, sch, name = full.split(".")
    try:
        tag_rows = await _call(_dbx().sql, token,
                               "SELECT column_name, tag_name, tag_value FROM system.information_schema.column_tags "
                               f"WHERE catalog_name = {lit(cat)} AND schema_name = {lit(sch)} AND table_name = {lit(name)}")
        ttags = await _call(_dbx().sql, token,
                            "SELECT tag_name, tag_value FROM system.information_schema.table_tags "
                            f"WHERE catalog_name = {lit(cat)} AND schema_name = {lit(sch)} AND table_name = {lit(name)}")
    except Problem:
        tag_rows, ttags = [], []
    by_col: dict[str, dict] = {}
    for c, k, v in tag_rows:
        by_col.setdefault(c, {})[k] = v
    for c in d["columns"]:
        c["tags"] = by_col.get(c["name"], {})
    return d | {"tags": {k: v for k, v in ttags}, "pii": pii_columns(d["columns"]),
                "described": sum(1 for c in d["columns"] if c.get("comment")),
                "link": _link(f"/explore/data/{cat}/{sch}/{name}")}


def _link(path: str) -> str:
    from backend.modules import data_connect

    return data_connect.workspace_url(path)


@router.get("/tables/{full}/sample", operation_id="catalog_sample")
async def sample(full: str, x: Ctx = Depends(ctx)):
    ident(full)
    from databricks.sdk.service.sql import StatementState

    def run():
        w = _user(x.caller.user_token)
        r = w.statement_execution.execute_statement(statement=f"SELECT * FROM {ident(full)} LIMIT 5",
                                                    warehouse_id=get_state().settings.warehouse_id, wait_timeout="30s")
        if r.status.state != StatementState.SUCCEEDED:
            raise RuntimeError((r.status.error.message if r.status.error else str(r.status.state))[:400])
        cols = [c.name for c in (r.manifest.schema.columns or [])] if r.manifest and r.manifest.schema else []
        return {"columns": cols, "rows": (r.result.data_array if r.result else None) or []}
    return await _call(run)


@router.get("/tables/{full}/access", operation_id="catalog_access")
async def access(full: str, x: Ctx = Depends(ctx)):
    """Can the caller read this table? (``LIMIT 0`` probe on the warehouse with their identity)."""
    ident(full)
    try:
        await _call(_dbx().sql, x.caller.user_token, f"SELECT * FROM {ident(full)} LIMIT 0")
        return {"can_read": True}
    except Problem as e:
        if e.status == 403:
            cat, sch, name = full.split(".")
            return {"can_read": False, "reason": e.detail, "request_link": _link(f"/explore/data/{cat}/{sch}/{name}")}
        raise


@router.get("/tables/{full}/lineage", operation_id="catalog_lineage")
async def lineage(full: str, x: Ctx = Depends(ctx)):
    ident(full)

    def run():
        d = _dbx().do(x.caller.user_token, "GET", "/api/2.0/lineage-tracking/table-lineage",
                      query={"table_name": full, "include_entity_lineage": "false"})
        def names(key):
            out = []
            for e in (d or {}).get(key, []) or []:
                ti = e.get("tableInfo") or e.get("table_info") or {}
                n = ".".join(p for p in (ti.get("catalog_name"), ti.get("schema_name"), ti.get("name")) if p)
                if n and n != full:
                    out.append(n)
            return sorted(set(out))[:20]
        return {"upstream": names("upstreams"), "downstream": names("downstreams")}
    try:
        return await _call(run)
    except Problem as e:
        return {"upstream": [], "downstream": [], "error": e.detail or e.title}


class RecommendIn(BaseModel):
    task: str = Field(min_length=3, max_length=1000)
    project: str
    catalog: str | None = None


def keywords(task: str) -> list[str]:
    """Search terms from a task sentence: words of 2+ characters, Korean particles trimmed, max 6."""
    words = re.findall(r"[A-Za-z0-9_]{3,}|[가-힣]{2,}", task)
    out: list[str] = []
    for w in words:
        w = re.sub(r"(은|는|이|가|을|를|의|에|에서|으로|로|과|와|별|들)$", "", w)
        if len(w) >= 2 and w.lower() not in ("보여줘", "알려줘", "찾아줘", "the", "and", "for") and w not in out:
            out.append(w)
    return out[:6]


@router.post("/recommend", operation_id="catalog_recommend")
async def recommend(body: RecommendIn, x: Ctx = Depends(ctx)):
    """질문으로 찾기: task → keyword search candidates → the project model ranks up to 5 with a reason."""
    from backend import repo
    from backend.modules import data_connect as dc

    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, body.project)
    if p is None or not project_roles(x, p):
        raise forbidden("이 과제의 구성원만 쓸 수 있습니다")
    if body.catalog:
        ident(body.catalog)
    cands: dict[str, dict] = {}
    for kw in keywords(body.task) or [body.task[:20]]:
        try:
            for r in await _call(dc.DBX.sql, x.caller.user_token, search_sql(kw, body.catalog, 15)):
                cands.setdefault(f"{r[0]}.{r[1]}.{r[2]}", {"name": f"{r[0]}.{r[1]}.{r[2]}", "comment": r[4],
                                                         "matched": r[5], "kind": table_kind(r[3])})
        except Problem:
            continue
    items = list(cands.values())[:30]
    if not items:
        return {"items": [], "keywords": keywords(body.task)}
    prompt = ("다음 할 일에 필요한 표를 후보 중에서 최대 5개 골라 JSON 배열로만 답하세요. "
              '형식: [{"name": "카탈로그.스키마.표", "reason": "한 문장"}]\n'
              f"할 일: {body.task}\n후보:\n" + "\n".join(f"- {c['name']}: {c['comment'] or ''} (맞은 곳 {c['matched']})"
                                                       for c in items))
    try:
        out = await _call(dc.DBX.chat, x.caller.user_token, dc._model(p), [{"role": "user", "content": prompt}], 800)
        m = re.search(r"\[.*\]", out, re.S)
        ranked = json.loads(m.group(0)) if m else []
        picked = [cands[r["name"]] | {"reason": r.get("reason", "")} for r in ranked if r.get("name") in cands][:5]
    except Exception as e:  # noqa: BLE001 — model unavailable → plain search order
        log.info("recommend ranking failed: %s", type(e).__name__)
        picked = [c | {"reason": f"'{c['matched']}' 에서 찾음"} for c in items[:5]]
    return {"items": picked, "keywords": keywords(body.task)}


# ═══════════════════════════════════════════════════════════════════════════════
# Volume files · folder preview (document wizard)
# ═══════════════════════════════════════════════════════════════════════════════
def _check_path(path: str) -> str:
    p = path.rstrip("/") or path
    if not VOL_PATH.match(p) or ".." in p:
        raise Problem(400, "INVALID_PATH", "볼륨 경로(/Volumes/카탈로그/스키마/볼륨/…)만 쓸 수 있습니다", path)
    return p


@router.get("/files", operation_id="catalog_files")
async def files(path: str, page: int = 1, size: int = 100, x: Ctx = Depends(ctx)):
    p = _check_path(path)

    def run():
        out = []
        for e in _user(x.caller.user_token).files.list_directory_contents(p):
            out.append({"name": e.name, "path": e.path.rstrip("/"), "is_dir": bool(e.is_directory),
                        "size": e.file_size, "modified": e.last_modified})
        return out
    items = await _call(run)
    items.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return page_of(items, page, size) | {"path": p}


def walk(token: str | None, root: str, limit: int = 2000, depth: int = 4) -> list[dict]:
    w = _user(token)
    out: list[dict] = []
    stack = [(root, 0)]
    while stack and len(out) < limit:
        d, lv = stack.pop()
        for e in w.files.list_directory_contents(d):
            if e.is_directory:
                if lv < depth:
                    stack.append((e.path.rstrip("/"), lv + 1))
            else:
                out.append({"path": e.path, "name": e.name, "size": e.file_size or 0, "modified": e.last_modified or 0})
                if len(out) >= limit:
                    break
    return out


def folder_stats(files: list[dict], now_ms: int, old_days: int = 730) -> dict:
    """문서 수 · 종류 · 크기 · 중복(이름 + 크기) · 오래된 문서 · 바로 못 읽는 형식 (pure)."""
    kinds: dict[str, int] = {}
    seen: dict[tuple, int] = {}
    old = unreadable = 0
    for f in files:
        ext = "." + f["name"].rsplit(".", 1)[-1].lower() if "." in f["name"] else ""
        label = DOC_TYPES.get(ext, "기타")
        kinds[label] = kinds.get(label, 0) + 1
        k = (f["name"].lower(), f["size"])
        seen[k] = seen.get(k, 0) + 1
        if f.get("modified") and now_ms - int(f["modified"]) > old_days * 86400_000:
            old += 1
        if ext in (".hwp",) or label == "기타":
            unreadable += 1
    return {"files": len(files), "bytes": sum(f["size"] for f in files), "kinds": kinds,
            "duplicates": sum(n - 1 for n in seen.values() if n > 1), "old": old, "unreadable": unreadable}


class PreviewIn(BaseModel):
    path: str
    project: str
    samples: int = Field(default=3, ge=1, le=5)


@router.post("/docs/preview", operation_id="catalog_docs_preview")
async def docs_preview(body: PreviewIn, x: Ctx = Depends(ctx)):
    """Folder preview before ingest: counts from the listing, then 1~5 samples read with ``ai_parse_document`` on the
    SQL warehouse (user identity) → topic summary · language · scan ratio · personal-data hints by the project model."""
    import time

    from backend import repo
    from backend.modules import data_connect as dc

    root = _check_path(body.path)
    async with get_state().engine.connect() as conn:
        p = await repo.get_project(conn, body.project)
    if p is None or not project_roles(x, p):
        raise forbidden("이 과제의 구성원만 쓸 수 있습니다")
    token = x.caller.user_token
    listed = await _call(walk, token, root)
    stats = folder_stats(listed, int(time.time() * 1000))
    parseable = [f for f in listed if f["name"].lower().endswith(PARSEABLE)]
    picks = sorted(parseable, key=lambda f: -f["size"])[: body.samples]
    samples: list[dict] = []
    for f in picks:
        path = f["path"]
        sql = ("WITH d AS (SELECT ai_parse_document(content, map('version', '2.0')) AS doc "
               f"FROM read_files({lit(path)}, format => 'binaryFile')) "
               "SELECT try_cast(doc:metadata:page_count AS INT) AS pages, "
               "substr(concat_ws('\\n', transform(try_cast(doc:document:elements AS ARRAY<STRING>), e -> "
               "get_json_object(e, '$.content'))), 1, 3000) AS text FROM d")
        try:
            rows = await _call(dc.DBX.sql, token, sql)
            pages, text = (rows[0] if rows else [None, ""])
            samples.append({"name": f["name"], "path": path, "pages": int(pages) if pages else None,
                            "text": (text or "")[:3000], "scanned": not (text or "").strip()})
        except Problem as e:
            samples.append({"name": f["name"], "path": path, "error": e.detail or e.title})
    summary: dict[str, Any] = {}
    readable = [s for s in samples if s.get("text")]
    if readable:
        prompt = ("아래는 한 폴더의 문서 표본입니다. JSON 으로만 답하세요: "
                  '{"topics": ["주제 3~5개"], "summary": "두 문장", "language": "주 언어", '
                  '"pii": ["개인정보로 보이는 종류(이름 · 연락처 · 주민번호 등) — 없으면 빈 배열"]}\n\n'
                  + "\n\n".join(f"[{s['name']}]\n{s['text'][:1500]}" for s in readable))
        try:
            out = await _call(dc.DBX.chat, token, dc._model(p), [{"role": "user", "content": prompt}], 700)
            m = re.search(r"\{.*\}", out, re.S)
            summary = json.loads(m.group(0)) if m else {"summary": out[:400]}
        except Exception as e:  # noqa: BLE001 — summary is optional
            summary = {"error": str(e)[:200]}
    scanned = sum(1 for s in samples if s.get("scanned"))
    return {"path": root, "stats": stats, "samples": [{k: v for k, v in s.items() if k != "text"} | {
        "excerpt": (s.get("text") or "")[:400]} for s in samples], "summary": summary,
        "scan_ratio": round(scanned / len(samples), 2) if samples else None}


@router.get("/files/preview", operation_id="catalog_file_preview")
async def file_preview(path: str, x: Ctx = Depends(ctx)):
    """One file: text files → first 3,000 characters; documents → ``ai_parse_document`` excerpt."""
    from backend.modules import data_connect as dc

    p = _check_path(path)
    token = x.caller.user_token
    if p.lower().endswith((".txt", ".md", ".csv", ".json", ".html", ".htm")):
        def read():
            r = _user(token).files.download(p)
            return r.contents.read(6000).decode("utf-8", "replace")[:3000]
        return {"path": p, "text": await _call(read)}
    if not p.lower().endswith(PARSEABLE):
        return {"path": p, "text": "", "note": "이 형식은 미리 볼 수 없습니다"}
    rows = await _call(dc.DBX.sql, token,
                       "WITH d AS (SELECT ai_parse_document(content, map('version', '2.0')) AS doc "
                       f"FROM read_files({lit(p)}, format => 'binaryFile')) "
                       "SELECT try_cast(doc:metadata:page_count AS INT), substr(concat_ws('\\n', transform("
                       "try_cast(doc:document:elements AS ARRAY<STRING>), e -> get_json_object(e, '$.content'))), 1, 3000) FROM d")
    pages, text = rows[0] if rows else (None, "")
    return {"path": p, "pages": pages, "text": text or ""}


# ═══════════════════════════════════════════════════════════════════════════════
# Existing data-question agents (Genie Agents) → a structured block of a project
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/genie/spaces", operation_id="catalog_genie_spaces")
async def genie_spaces(x: Ctx = Depends(ctx)):
    def run():
        d = _dbx().do(x.caller.user_token, "GET", "/api/2.0/genie/spaces", query={"page_size": 100})
        return [{"id": s.get("space_id"), "title": s.get("title"), "description": s.get("description")}
                for s in (d or {}).get("spaces", [])]
    return {"items": await _call(run)}


class GenieImportIn(BaseModel):
    project: str
    space_id: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    display_name: str = Field(min_length=1, max_length=200)


@router.post("/genie/import", status_code=201, operation_id="catalog_genie_import")
async def genie_import(body: GenieImportIn, x: Ctx = Depends(ctx)):
    """Register an existing Genie Agent the caller can open as a structured block (nothing is copied)."""
    import time as _t

    from backend.deps import require_builder
    from backend.modules import data_connect as dc

    space = await _call(_dbx().do, x.caller.user_token, "GET", f"/api/2.0/genie/spaces/{body.space_id}")
    st = get_state()
    name = f"genie_{int(_t.time()) % 10_000_000}"
    async with st.engine.begin() as conn:
        p = await dc._project(conn, body.project)
        require_builder(x, p)
        c = await dc._create_conn(conn, project=p, kind="genie", name=name, display_name=body.display_name,
                                  description=(space or {}).get("description") or "가져온 데이터 질문 에이전트",
                                  status="ready", resource_ref=body.space_id,
                                  config={"imported": True, "genie": {"tables": [], "sample_questions": []}}, x=x)
    return {"connection": dc._view(c)}


# ═══════════════════════════════════════════════════════════════════════════════
# 사내 데이터 찾기 · 권한 상태 · 권한 요청 (Unity Catalog Request for Access, Public Preview)
# ═══════════════════════════════════════════════════════════════════════════════
# information_schema shows every asset the caller can at least BROWSE, so assets without SELECT still "exist" in
# the results; reading is checked per asset with the caller's identity. Requests go to UC's own access-request
# feature (``/api/3.0/rfa/requests``) and are routed to that asset's destinations (owner · email · Slack …).
# UC has no API to list a requester's requests yet, so the shell keeps no request table: the screen remembers what
# it sent (browser state) and shows "승인됨" once the access probe succeeds.

def find_sql(term: str, catalog: str | None, limit: int = 200) -> str:
    """Tables · views · metric views (+ column matches) and volumes in one result."""
    like = lit(f"%{term.lower()}%")
    cat_t = f"AND t.table_catalog = {lit(catalog)}" if catalog else ""
    cat_v = f"AND v.volume_catalog = {lit(catalog)}" if catalog else ""
    return f"""
WITH t AS ({search_sql(term, catalog, limit)}),
v AS (
  SELECT v.volume_catalog c, v.volume_schema s, v.volume_name n, 'VOLUME' ty, v.comment cm, 'name' why
  FROM system.information_schema.volumes v
  WHERE (lower(v.volume_name) LIKE {like} OR lower(coalesce(v.comment, '')) LIKE {like}) {cat_v}
    AND substr(v.volume_name, 1, 2) <> '__' {cat_t and ''}
  LIMIT {int(limit)}
)
SELECT * FROM t UNION ALL SELECT c, s, n, ty, cm, why FROM v"""


def asset_kind(table_type: str | None) -> str:
    return "volume" if (table_type or "").upper() == "VOLUME" else table_kind(table_type)


@router.get("/find", operation_id="catalog_find")
async def find(q: str, catalog: str | None = None, kind: str | None = None, page: int = 1, size: int = 20,
               x: Ctx = Depends(ctx)):
    """사내 데이터 찾기: tables · views · metric views · volumes (name · comment · column), plus data-question agents
    (Genie) by title. Assets the caller can only BROWSE are included (their access shows as 권한 없음)."""
    term = q.strip()
    if len(term) < 2:
        raise Problem(400, "QUERY_TOO_SHORT", "두 글자 이상 적으세요")
    if catalog:
        ident(catalog)
    token = x.caller.user_token
    rows = await _call(_dbx().sql, token, find_sql(term, catalog))
    items = [{"name": f"{r[0]}.{r[1]}.{r[2]}", "short": r[2], "kind": asset_kind(r[3]), "comment": r[4],
              "matched": r[5]} for r in rows]
    if not kind or kind == "genie":
        try:
            d = await _call(_dbx().do, token, "GET", "/api/2.0/genie/spaces", query={"page_size": 100})
            tl = term.lower()
            items += [{"name": s.get("space_id"), "short": s.get("title"), "kind": "genie",
                       "comment": s.get("description"), "matched": "name"}
                      for s in (d or {}).get("spaces", []) if tl in f"{s.get('title', '')} {s.get('description') or ''}".lower()]
        except Problem:
            pass
    if kind:
        items = [i for i in items if i["kind"] == kind]
    counts: dict[str, int] = {}
    for i in items:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return page_of(items, page, size) | {"counts": counts}


def access_reason(err: str) -> dict:
    """Probe error → access state. Catalogs bound to another workspace cannot be requested from here."""
    low = err.lower()
    if "not accessible in current workspace" in low:
        return {"can_read": False, "requestable": False, "reason": "다른 작업 공간 전용"}
    if any(k in low for k in ("permission", "privilege", "does not have", "forbidden", "403")):
        return {"can_read": False, "requestable": True, "reason": "권한 없음"}
    return {"can_read": None, "requestable": False, "reason": "확인 못함"}


def securable_type(kind: str) -> str:
    return {"volume": "VOLUME", "schema": "SCHEMA", "catalog": "CATALOG"}.get(kind, "TABLE")


def read_permission(kind: str) -> str:
    return {"volume": "READ_VOLUME", "schema": "USE_SCHEMA", "catalog": "USE_CATALOG"}.get(kind, "SELECT")


class CheckIn(BaseModel):
    items: list[dict] = Field(min_length=1, max_length=25)  # [{name, kind}]


@router.post("/access/check", operation_id="catalog_access_check")
async def access_check(body: CheckIn, x: Ctx = Depends(ctx)):
    """읽기 가능 여부 (요청 사용자 권한): tables → ``LIMIT 0`` on the warehouse, volumes → list the root folder.
    Genie agents are opened through their own permissions and are reported as ``unknown``."""
    token = x.caller.user_token

    def probe(it: dict) -> dict:
        name, kind = str(it.get("name", "")), str(it.get("kind", "table"))
        try:
            if kind == "genie":
                return {"name": name, "can_read": None}
            ident(name)
            if kind == "volume":
                c, s, v = name.split(".")
                next(iter(_user(token).files.list_directory_contents(f"/Volumes/{c}/{s}/{v}")), None)
            else:
                _dbx().sql(token, f"SELECT * FROM {ident(name)} LIMIT 0")
            return {"name": name, "can_read": True}
        except Exception as e:  # noqa: BLE001
            return {"name": name} | access_reason(f"{type(e).__name__} {e}")
    results = await asyncio.gather(*[asyncio.to_thread(probe, it) for it in body.items])
    return {"items": list(results)}


@router.get("/access/destinations", operation_id="catalog_access_destinations")
async def access_destinations(name: str, kind: str = "table", x: Ctx = Depends(ctx)):
    """Where a request for this asset goes (UC access request destinations) — shown before sending."""
    ident(name)
    d = await _call(_dbx().do, x.caller.user_token, "GET", f"/api/3.0/rfa/destinations/{securable_type(kind)}/{name}")
    return {"destinations": [destination_text(t) for t in (d or {}).get("destinations", [])],
            "hidden": bool((d or {}).get("are_any_destinations_hidden"))}


def destination_text(dst: dict) -> str:
    sp = dst.get("special_destination") or ""
    if "OWNER" in sp:
        return f"소유자 ({dst.get('destination_id')})" if dst.get("destination_id") else "소유자"
    kind = {"EMAIL": "메일", "SLACK": "Slack", "MICROSOFT_TEAMS": "Teams", "GENERIC_WEBHOOK": "웹훅",
            "URL": "요청 페이지"}.get(dst.get("destination_type") or "", dst.get("destination_type") or "")
    return f"{kind} {dst.get('destination_id') or ''}".strip()


class AccessRequestIn(BaseModel):
    name: str
    kind: str = "table"
    permissions: list[str] | None = None
    comment: str = Field(default="", max_length=1000)
    for_project: str | None = None  # None → the caller; project key → that project's users group


def rfa_body(principal_id: str, principal_type: str, stype: str, name: str, perms: list[str], comment: str) -> dict:
    return {"requests": [{"behalf_of": {"id": principal_id, "principal_type": principal_type},
                          "securable_permissions": [{"securable": {"type": stype, "full_name": name},
                                                     "permissions": perms}],
                          "comment": comment}]}


@router.post("/access-requests", status_code=201, operation_id="catalog_access_request")
async def access_request(body: AccessRequestIn, x: Ctx = Depends(ctx)):
    """권한 요청 → Unity Catalog Request for Access (``POST /api/3.0/rfa/requests``) with the caller's identity.
    UC also asks for the missing USE CATALOG · USE SCHEMA on the parents and routes each to its approvers."""
    from backend import repo

    ident(body.name)
    token = x.caller.user_token
    perms = body.permissions or [read_permission(body.kind)]
    if not all(re.match(r"^[A-Z_]{3,40}$", p) for p in perms):
        raise Problem(400, "INVALID_PERMISSION", "권한 이름이 올바르지 않습니다")
    if body.for_project:
        async with get_state().engine.connect() as conn:
            p = await repo.get_project(conn, body.for_project)
        if p is None or not (project_roles(x, p) & {"owners", "developers", "admin"}):
            raise forbidden("과제 빌더 이상만 과제 이름으로 요청할 수 있습니다")
        group = f"agt-{p['key']}-users"

        def gid():
            gs = list(_user(token).groups.list(filter=f'displayName eq "{group}"', attributes="id,displayName"))
            if not gs:
                raise Problem(404, "GROUP_NOT_FOUND", "과제 사용자 그룹을 찾지 못했습니다", group)
            return gs[0].id
        principal, ptype, who = await _call(gid), "GROUP_PRINCIPAL", f"과제 {p['name']} 사용자 그룹"
    else:
        principal, ptype, who = await _call(lambda: _user(token).current_user.me().id), "USER_PRINCIPAL", "나"
    comment = body.comment.strip() or "Agent Studio 에서 에이전트 데이터 연결을 위해 요청합니다"
    r = await _call(_dbx().do, token, "POST", "/api/3.0/rfa/requests",
                    body=rfa_body(str(principal), ptype, securable_type(body.kind), body.name, perms, comment))
    routed = []
    for resp in (r or {}).get("responses", []):
        for rd in resp.get("request_destinations", []):
            routed.append({"securable": rd.get("full_name"), "type": rd.get("securable_type"),
                           "to": [destination_text(d) for d in rd.get("destinations", [])]})
    return {"requested": {"name": body.name, "permissions": perms, "for": who}, "routed": routed,
            "note": "승인되면 이 화면에서 바로 이어서 연결할 수 있습니다" if routed else
                    "이 자산에는 요청을 받을 곳이 지정돼 있지 않습니다 — 소유자에게 직접 알려 주세요"}
