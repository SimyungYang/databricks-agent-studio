"""/api/knowledge · /api/pick/knowledge — 데이터 · 지식 메뉴 (구현 3차, 트랙 G).

Screens: 준비된 지식 (기본) · 찾기 · 카탈로그 · 검토 · 업무 지도, and the knowledge picker the agent 구성 screen uses.
Every number and state comes from Databricks, read with the **request user's** token (OBO), so a person only sees
what they can use in Databricks:

| API | Databricks feature |
|---|---|
| ready | Genie Agents (``/api/2.0/genie/spaces``) · Vector Search indexes (status) · UC metric views (``tables.list``) + the
|       | blocks the shell registered (Lakebase ``data.connections``, state only) |
| pick | the same list, only what the caller can open → Spec fragment (``genie_agent`` tool · ``knowledge`` ref) |
| review | UC table · column description drafts (project model service) → ``COMMENT`` with the saver's identity |
| map | Databricks deep links (Pages · Genie) · metric conflicts (metric view YAML ``view_definition``) →
|     | ``system.certification_status`` tag · test question (Genie conversation API) |

The shell keeps no copy of catalog metadata. Lakebase keeps only the review state of description drafts
(``data.comment_drafts``, migration ``data_0002_review``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, MetaData, Table, Text, and_, desc, select, update
from sqlalchemy.dialects.postgresql import JSONB, UUID

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["knowledge"])

_md = MetaData()
T_DRAFTS = Table(
    "comment_drafts", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("project_id", UUID(as_uuid=True)),
    Column("table_fq", Text), Column("column_name", Text), Column("before_text", Text), Column("draft_text", Text),
    Column("source", Text), Column("sensitive", JSONB), Column("status", Text), Column("created_by", Text),
    Column("created_at", DateTime(timezone=True)), Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)), Column("memo", Text), schema="data")

UC3 = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
COL_RE = re.compile(r"^[A-Za-z0-9_]{1,255}$")
SPACE_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
KINDS = ("genie", "search", "metric_view", "terms")
KIND_LABEL = {"genie": "데이터 질문", "search": "문서 검색", "metric_view": "지표", "terms": "업무 용어"}
STATUS_LABEL = {"ready": "사용 가능", "preparing": "준비 중", "failed": "갱신 실패", "locked": "권한 없음"}
VS_ENDPOINT = os.environ.get("AS_VS_ENDPOINT", "agent-studio-vs")
CERT_TAG = "system.certification_status"
PII_HINT = re.compile(r"(?i)(ssn|jumin|resident|주민|phone|mobile|전화|휴대|email|메일|address|주소|birth|생년|card|카드|"
                      r"account_no|계좌|passport|여권|salary|급여)")


def _dc():
    from backend.modules import data_connect

    return data_connect


async def _call(fn, *a, **kw):
    return await _dc()._in_thread(fn, *a, **kw)


def lit(s: str) -> str:
    return "'" + str(s).replace("\\", "\\\\").replace("'", "\\'") + "'"


def ident(full: str) -> str:
    parts = full.split(".")
    if not all(re.match(r"^[A-Za-z0-9_-]{1,255}$", p) for p in parts):
        raise Problem(400, "INVALID_NAME", "이름에 쓸 수 없는 문자가 있습니다", full)
    return ".".join(f"`{p}`" for p in parts)


# ═══════════════════════════════════════════════════════════════════════════════
# Pure helpers (unit tested)
# ═══════════════════════════════════════════════════════════════════════════════
def status_of(kind: str, conn_status: str | None, *, open_: bool, index: dict | None = None,
              last_error: str | None = None) -> str:
    """One status vocabulary for every kind: ready · preparing · failed · locked."""
    if not open_:
        return "locked"
    if last_error and conn_status in ("building", "failed") and not (index or {}).get("ready"):
        return "failed"  # first build failed: the block keeps 'building' (resource_ref is set at create)
    if kind == "search" and index is not None:
        st = (index.get("state") or "").upper()
        if "FAIL" in st:
            return "failed"
        if index.get("ready"):
            return "failed" if last_error and conn_status == "failed" else "ready"
        return "preparing"
    if conn_status in ("draft", "building", "indexing"):
        return "preparing"
    if conn_status == "failed":
        return "failed"
    return "ready"


def space_project(title: str | None, keys: list[str]) -> str | None:
    """Genie Agents built by the data-genie Job are titled ``<과제 키> · <이름>``."""
    t = (title or "").strip()
    for k in sorted(keys, key=len, reverse=True):
        if t.startswith(f"{k} · "):
            return k
    return None


def parse_metric_yaml(text: str | None) -> dict:
    """Metric view YAML (UC ``view_definition``) → source · dimensions · measures {name: expr}."""
    import yaml

    try:
        d = yaml.safe_load(text or "") or {}
    except Exception:  # noqa: BLE001
        return {"source": None, "dimensions": [], "measures": {}}
    if not isinstance(d, dict):
        return {"source": None, "dimensions": [], "measures": {}}
    ms = {}
    for m in d.get("measures") or []:
        if isinstance(m, dict) and m.get("name"):
            ms[str(m["name"])] = str(m.get("expr") or "").strip()
    dims = [str(x.get("name")) for x in d.get("dimensions") or [] if isinstance(x, dict) and x.get("name")]
    return {"source": d.get("source"), "dimensions": dims, "measures": ms}


def _norm_expr(e: str) -> str:
    return re.sub(r"\s+", " ", (e or "").strip().strip('"')).lower()


def metric_conflicts(views: list[dict]) -> list[dict]:
    """Same measure name in two or more metric views with different expressions → one conflict per name.
    ``views`` = [{fq, measures: {name: expr}, cert}]"""
    by: dict[str, list[dict]] = {}
    for v in views:
        for name, expr in (v.get("measures") or {}).items():
            by.setdefault(name.lower(), []).append({"mv": v["fq"], "measure": name, "expr": expr,
                                                    "cert": v.get("cert")})
    out = []
    for name, sides in sorted(by.items()):
        if len({s["mv"] for s in sides}) < 2 or len({_norm_expr(s["expr"]) for s in sides}) < 2:
            continue
        resolved = [s["mv"] for s in sides if s.get("cert") == "certified"]
        out.append({"name": sides[0]["measure"], "sides": sides,
                    "resolved": resolved[0] if len(resolved) == 1 else None})
    return out


def comment_sql(table: str, column: str | None, text: str) -> str:
    q = lit(text)
    if column:
        if not COL_RE.match(column):
            raise Problem(400, "INVALID_NAME", "열 이름이 올바르지 않습니다", column)
        return f"ALTER TABLE {ident(table)} ALTER COLUMN `{column}` COMMENT {q}"
    return f"COMMENT ON TABLE {ident(table)} IS {q}"


def cert_sql(full: str, value: str) -> str:
    if value not in ("certified", "deprecated"):
        raise Problem(400, "INVALID_TAG", "certified 또는 deprecated")
    return f"SET TAG ON TABLE {ident(full)} `{CERT_TAG}` = `{value}`"


def sensitive_hits(column: str | None, text: str) -> list[str]:
    """Draft text that names personal data columns is flagged so the saver checks it on its own."""
    hits = []
    if column and PII_HINT.search(column):
        hits.append(f"개인정보로 보이는 열: {column}")
    if re.search(r"\b\d{6}-\d{7}\b|\b01[016789]-?\d{3,4}-?\d{4}\b|[\w.+-]+@[\w-]+\.[\w.]+", text or ""):
        hits.append("설명에 개인정보처럼 보이는 값이 있습니다")
    return hits


def draft_prompt(table: dict, columns: list[dict], sample: list[list] | None = None) -> str:
    cols = "\n".join(f"- {c['name']} ({c.get('type') or ''}): {c.get('comment') or '(설명 없음)'}" for c in columns)
    smp = "\n".join(" | ".join(str(v)[:30] for v in r) for r in (sample or [])[:3])
    return (
        "다음 Unity Catalog 표의 설명이 비어 있는 곳에 한국어 설명 초안을 쓰세요. 업무 담당자가 읽는 쉬운 말, 한 문장, "
        "80자 이내. 값이나 개인정보를 적지 마세요. JSON 으로만 답하세요: "
        '{"table": "표 설명 (비어 있을 때만, 아니면 null)", "columns": [{"name": "열 이름", "comment": "설명"}]}\n\n'
        f"표: {table['name']}\n표 설명: {table.get('comment') or '(없음)'}\n열:\n{cols}\n"
        + (f"\n예시 행:\n{smp}\n" if smp else ""))


def parse_drafts(text: str, empty_cols: set[str], table_empty: bool) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except Exception:  # noqa: BLE001
        d = {}
    out: dict[str, Any] = {"table": None, "columns": []}
    if table_empty and isinstance(d.get("table"), str) and d["table"].strip():
        out["table"] = d["table"].strip()[:300]
    for c in d.get("columns") or []:
        if isinstance(c, dict) and c.get("name") in empty_cols and str(c.get("comment") or "").strip():
            out["columns"].append({"name": c["name"], "comment": str(c["comment"]).strip()[:300]})
    return out


def attach_fragment(it: dict) -> dict:
    """Spec fragment the agent 구성 screen merges into the draft (same shape as data_connect.spec_fragment)."""
    ref = it.get("ref")
    if it["kind"] == "genie" and ref:
        slug = re.sub(r"[^a-z0-9_]+", "_", (it.get("name_key") or "data").lower()).strip("_") or "data"
        return {"tools": [{"kind": "genie_agent", "id": f"genie_{slug}"[:40], "space_id": ref, "auth": "user",
                           "risk": "read", "description": f"{it['name']} — 표 데이터 질문(건수 · 합계 · 추이)에 답한다"}],
                "knowledge": []}
    if it["kind"] == "search" and ref:
        k: dict[str, Any] = {"block": ref, "answer": {"citation": "required", "no_evidence": "say_unknown"},
                             "acl": {"mode": "group_filter", "column": "allowed_groups", "run_as": "user"}}
        if it.get("retrieval"):
            k["retrieval"] = it["retrieval"]
        return {"tools": [], "knowledge": [k]}
    if it["kind"] == "metric_view" and ref:
        return {"tools": [], "knowledge": [], "genie_sources": [ref]}
    return {"tools": [], "knowledge": []}


def search_text(it: dict) -> str:
    return f"{it.get('name', '')} {it.get('source', '')} {it.get('project_key', '')} {it.get('ref', '')}".lower()


def filter_items(items: list[dict], *, kind: str | None = None, q: str | None = None,
                 status: str | None = None) -> list[dict]:
    t = (q or "").strip().lower()
    return [i for i in items if (not kind or i["kind"] == kind) and (not status or i["status"] == status)
            and (not t or t in search_text(i))]


def source_of(c: dict) -> tuple[str, str]:
    """(원본, 한 줄 요약) of a registered block."""
    cfg = c.get("config") or {}
    if c["kind"] == "genie":
        g = cfg.get("genie") or {}
        ts = g.get("tables") or []
        sch = ".".join(ts[0].split(".")[:2]) if ts else ""
        return (f"표 {len(ts)}개" + (f" · {sch}" if sch else "") if ts else "가져온 데이터 질문 에이전트",
                f"표 {len(ts)}개 · 예제 SQL {len(g.get('examples') or [])}개" if ts else "")
    if c["kind"] == "search":
        src = (cfg.get("ingest") or {}).get("source") or ""
        n = []
        if cfg.get("documents") is not None:
            n.append(f"문서 {int(cfg['documents']):,}건")
        if cfg.get("chunks") is not None:
            n.append(f"조각 {int(cfg['chunks']):,}개")
        return (f"볼륨 {src}" if src else "문서 폴더", " · ".join(n))
    if c["kind"] == "metric_view":
        return (f"메트릭 뷰 {c.get('resource_ref') or ''}".strip(), "")
    if c["kind"] == "terms":
        return ("UC Pages · 열 설명", f"용어 {len(cfg.get('items') or [])}개")
    return ("", "")


def row_perms(c: dict, roles: set[str], me: str) -> dict:
    """Row menu (목업 RowMenu kind 'know'): 고치기 · 다시 갱신 · 보관 · 되살리기 = 빌더 이상,
    삭제(실제 Genie 공간 · 색인 지우기) = 만든 사람 · 과제 오너 · 관리자."""
    builder = bool(roles & {"owners", "developers", "admin"})
    mine = (c.get("created_by") or "").lower() == (me or "").lower() and bool(me)
    lock = None if builder else "과제의 만드는 사람 · 과제 오너만 고칩니다"
    return {"can_edit": builder, "can_refresh": builder and c["kind"] in ("genie", "search"),
            "can_archive": builder, "can_delete": (mine and bool(roles)) or bool(roles & {"owners", "admin"}),
            "lock": lock, "mine": mine}


def merge_ready(*, projects: list[dict], member_keys: set[str], conns: list[dict], usage: dict[str, int],
                spaces: dict[str, dict] | None, assets: dict[str, dict], index_status: dict[str, dict],
                links: dict[str, str], roles: dict[str, set[str]] | None = None, me: str = "",
                progress: dict[str, dict] | None = None) -> list[dict]:
    """Registered blocks + what Databricks has in each member project's schema → one list.

    spaces       = Genie Agents the caller can open (None = could not list → not used to lock)
    assets[key]  = {"metric_views": [{fq, comment, updated_at, measures, dimensions}], "indexes": [fq], "error": …}
    index_status = {index fq: {ready, state, indexed_rows}}"""
    by_id = {p["id"]: p for p in projects}
    out: list[dict] = []
    seen: set[str] = set()
    for c in conns:
        p = by_id.get(c["project_id"])
        if not p or c["kind"] not in KINDS or (c.get("config") or {}).get("deleted"):
            continue  # 지운 지식은 보관 보기에도 없음
        archived = c.get("status") == "archived"
        member = p["key"] in member_keys
        ref = c.get("resource_ref")
        if c["kind"] == "genie":
            open_ = (ref in spaces) if (spaces is not None and ref) else member
        else:
            open_ = member and not (assets.get(p["key"]) or {}).get("error")
        idx = index_status.get(ref) if c["kind"] == "search" and ref else None
        cfg = c.get("config") or {}
        st = status_of(c["kind"], cfg.get("archived_from") if archived else c.get("status"), open_=open_, index=idx,
                       last_error=cfg.get("last_error"))
        src, detail = source_of(c)
        if c["kind"] == "search" and idx and idx.get("indexed_rows") is not None and not detail:
            detail = f"조각 {idx['indexed_rows']:,}개"
        out.append({"id": str(c["id"]), "connection_id": str(c["id"]), "kind": c["kind"],
                    "kind_label": KIND_LABEL[c["kind"]], "name": c["display_name"], "name_key": c.get("name"),
                    "description": c.get("description") or "", "project_key": p["key"], "project_name": p.get("name"),
                    "member": member, "source": src, "detail": detail, "status": st,
                    "status_label": STATUS_LABEL[st], "updated_at": c.get("updated_at"),
                    "used_by": usage.get(str(c["id"]), 0), "ref": ref, "registered": True,
                    "retrieval": c.get("retrieval"), "link": _link_for(c["kind"], ref, links),
                    "error": (cfg.get("last_error") or "")[:300] or None, "archived": archived,
                    "created_by": c.get("created_by"), "progress": (progress or {}).get(str(c["id"])),
                    "reason": _dc().failure_reason(cfg.get("last_error")) if st == "failed" else None}
                   | row_perms(c, (roles or {}).get(p["key"], set()), me))
        if ref:
            seen.add(ref)
    keys = [p["key"] for p in projects]
    for sid, s in (spaces or {}).items():
        k = space_project(s.get("title"), keys)
        if not k or sid in seen or k not in member_keys:
            continue
        p = next(pp for pp in projects if pp["key"] == k)
        out.append({"id": f"genie:{sid}", "connection_id": None, "kind": "genie", "kind_label": KIND_LABEL["genie"],
                    "name": (s.get("title") or "").split(" · ", 1)[-1], "name_key": None,
                    "description": s.get("description") or "", "project_key": k, "project_name": p.get("name"),
                    "member": True, "source": "Genie 에이전트", "detail": "", "status": "ready",
                    "status_label": STATUS_LABEL["ready"], "updated_at": None, "used_by": usage.get(sid, 0), "ref": sid,
                    "registered": False, "retrieval": None, "link": _link_for("genie", sid, links), "error": None})
        seen.add(sid)
    for k, a in assets.items():
        p = next((pp for pp in projects if pp["key"] == k), None)
        if not p or a.get("error"):
            continue
        for mv in a.get("metric_views") or []:
            if mv["fq"] in seen:
                continue
            out.append({"id": f"metric_view:{mv['fq']}", "connection_id": None, "kind": "metric_view",
                        "kind_label": KIND_LABEL["metric_view"], "name": mv.get("comment") or mv["fq"].split(".")[-1],
                        "name_key": mv["fq"].split(".")[-1], "description": mv.get("comment") or "",
                        "project_key": k, "project_name": p.get("name"), "member": True,
                        "source": f"메트릭 뷰 {mv['fq']}",
                        "detail": f"측정값 {len(mv.get('measures') or {})}개 · 나눠 보기 {len(mv.get('dimensions') or [])}개",
                        "status": "ready", "status_label": STATUS_LABEL["ready"], "updated_at": mv.get("updated_at"),
                        "used_by": usage.get(mv["fq"], 0), "ref": mv["fq"], "registered": False, "retrieval": None,
                        "link": _link_for("metric_view", mv["fq"], links), "error": None,
                        "certified": mv.get("cert"), "measures": mv.get("measures") or {}})
            seen.add(mv["fq"])
        for fq in a.get("indexes") or []:
            if fq in seen:
                continue
            idx = index_status.get(fq)
            st = status_of("search", None, open_=True, index=idx or {"ready": False})
            out.append({"id": f"search:{fq}", "connection_id": None, "kind": "search",
                        "kind_label": KIND_LABEL["search"], "name": fq.split(".")[-1], "name_key": fq.split(".")[-1],
                        "description": "", "project_key": k, "project_name": p.get("name"), "member": True,
                        "source": f"검색 색인 {fq}",
                        "detail": f"조각 {idx['indexed_rows']:,}개" if idx and idx.get("indexed_rows") is not None else "",
                        "status": st, "status_label": STATUS_LABEL[st], "updated_at": None,
                        "used_by": usage.get(fq, 0), "ref": fq, "registered": False, "retrieval": None,
                        "link": _link_for("search", fq, links), "error": None})
            seen.add(fq)
    for i in out:  # 과제 스키마에서 찾은 것 — 셸이 만든 것이 아니라 줄 메뉴 없음 (Databricks 화면에서)
        i.setdefault("archived", False)
        i.setdefault("created_by", None)
        i.setdefault("progress", None)
        i.setdefault("reason", None)
        for k in ("can_edit", "can_refresh", "can_archive", "can_delete", "mine"):
            i.setdefault(k, False)
        i.setdefault("lock", None if i["registered"] else "Databricks 에서 찾은 지식 — Databricks 화면에서 고칩니다")
    rank = {"ready": 0, "preparing": 1, "failed": 2, "locked": 3}
    out.sort(key=lambda i: (rank[i["status"]], not i["member"], str(i.get("updated_at") or "") == "",
                            -_ts_key(i.get("updated_at")), i["name"]))
    return out


def _ts_key(v) -> float:
    try:
        return v.timestamp() if hasattr(v, "timestamp") else float(v or 0) / (1000 if float(v or 0) > 1e11 else 1)
    except Exception:  # noqa: BLE001
        return 0.0


def _link_for(kind: str, ref: str | None, links: dict[str, str]) -> str | None:
    host = links.get("host", "")
    if not ref:
        return None
    if kind == "genie":
        return f"{host}/genie/rooms/{ref}"
    if kind in ("search", "metric_view"):
        return f"{host}/explore/data/" + ref.replace(".", "/")
    return None


def usage_by_ref(agents: list[dict]) -> dict[str, int]:
    """Agents whose draft Spec points at a Genie space · index block · metric view (counted by reference)."""
    out: dict[str, int] = {}
    for a in agents:
        s = ((a.get("draft_spec") or {}).get("spec")) or {}
        refs = {k.get("block") for k in s.get("knowledge") or []}
        refs |= {t.get("space_id") for t in s.get("tools") or [] if t.get("kind") == "genie_agent"}
        for r in refs:
            if r:
                out[r] = out.get(r, 0) + 1
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks reads (user token; tests replace ``LIVE``)
# ═══════════════════════════════════════════════════════════════════════════════
class Live:
    def spaces(self, token: str | None) -> dict[str, dict] | None:
        """Genie Agents the caller can open (paged). None when the list itself is not readable."""
        dbx = _dc().DBX
        out: dict[str, dict] = {}
        try:
            q: dict[str, Any] = {"page_size": 100}
            for _ in range(10):
                d = dbx.do(token, "GET", "/api/2.0/genie/spaces", query=q) or {}
                for s in d.get("spaces") or []:
                    if s.get("space_id"):
                        out[s["space_id"]] = {"title": s.get("title"), "description": s.get("description")}
                if not d.get("next_page_token"):
                    break
                q["page_token"] = d["next_page_token"]
        except Exception as e:  # noqa: BLE001
            log.info("genie list failed: %s", str(e)[:200])
            return None
        return out

    def schema_assets(self, token: str | None, catalog: str, schema: str) -> dict:
        """Metric views (with their YAML) of one project schema, read with the caller's identity."""
        try:
            w = _dc().DBX.user(token)
            mvs = []
            for t in w.tables.list(catalog_name=catalog, schema_name=schema):
                tt = str(getattr(t.table_type, "value", t.table_type) or "")
                if "METRIC" in tt.upper():
                    m = parse_metric_yaml(t.view_definition)
                    mvs.append({"fq": t.full_name, "comment": t.comment, "updated_at": t.updated_at,
                                "measures": m["measures"], "dimensions": m["dimensions"], "source": m["source"]})
            return {"metric_views": mvs}
        except Exception as e:  # noqa: BLE001
            return {"metric_views": [], "error": str(e)[:200]}

    def indexes(self, token: str | None, endpoint: str) -> list[str]:
        dbx = _dc().DBX
        try:
            w = dbx.user(token)
            return [i.name for i in w.vector_search_indexes.list_indexes(endpoint_name=endpoint) if i.name]
        except Exception as e:  # noqa: BLE001 — no vector-search user scope → list names with the app identity
            if not _dc()._scope_or_auth(e):
                log.info("index list failed: %s", str(e)[:200])
                return []
            try:
                return [i.name for i in dbx.sp().vector_search_indexes.list_indexes(endpoint_name=endpoint) if i.name]
            except Exception:  # noqa: BLE001
                return []

    def index_status(self, token: str | None, name: str) -> dict | None:
        try:
            return _dc().DBX.index_status(token, name)
        except Exception:  # noqa: BLE001
            return None

    def cert_tags(self, token: str | None, catalog: str, schemas: list[str]) -> dict[str, str]:
        if not schemas:
            return {}
        inn = ", ".join(lit(s) for s in schemas)
        try:
            rows = _dc().DBX.sql(token, "SELECT schema_name, table_name, tag_value FROM system.information_schema.table_tags "
                                        f"WHERE catalog_name = {lit(catalog)} AND schema_name IN ({inn}) "
                                        f"AND tag_name = {lit(CERT_TAG)}")
        except Exception:  # noqa: BLE001
            return {}
        return {f"{catalog}.{r[0]}.{r[1]}": r[2] for r in rows}


LIVE = Live()


# ═══════════════════════════════════════════════════════════════════════════════
# 준비된 지식 · 고르기
# ═══════════════════════════════════════════════════════════════════════════════
_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
CACHE_S = float(os.environ.get("AS_KNOWLEDGE_CACHE_S", "20"))


def _cache_clear() -> None:
    _CACHE.clear()


async def ready_items(x: Ctx, project: str | None = None, *, fresh: bool = False) -> list[dict]:
    """Short per-person cache (Databricks reads take a few seconds); writes in this module clear it."""
    import time

    key = (x.email.lower(), project)
    hit = _CACHE.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    items = await _ready_items(x, project)
    _CACHE[key] = (time.monotonic(), items)
    return items


async def _ready_items(x: Ctx, project: str | None = None) -> list[dict]:
    dc = _dc()
    st = get_state()
    async with st.engine.connect() as conn:
        projects = [p for p in await repo.list_projects(conn) if p.get("status") == "active"]
        if project:
            projects = [p for p in projects if p["key"] == project]
        member_keys = {p["key"] for p in projects if project_roles(x, p) - {"admin"}}
        if not projects:
            return []
        ids = [p["id"] for p in projects]
        conns = repo.rows((await conn.execute(select(dc.T_CONN).where(and_(
            dc.T_CONN.c.project_id.in_(ids),
            dc.T_CONN.c.kind.in_(list(KINDS)))).order_by(desc(dc.T_CONN.c.updated_at)))).all())
        busy = [c["id"] for c in conns if c.get("status") in ("building", "indexing")
                or (c.get("config") or {}).get("last_error")]
        runs = repo.rows((await conn.execute(select(dc.T_RUNS).where(dc.T_RUNS.c.connection_id.in_(busy)).order_by(
            desc(dc.T_RUNS.c.started_at)))).all()) if busy else []
        agents = await repo.list_agents(conn, [p["id"] for p in projects if p["key"] in member_keys]) \
            if member_keys else []
    token = x.caller.user_token
    s = st.settings
    members = [p for p in projects if p["key"] in member_keys]
    sch = {p["key"]: s.project_schema(p["key"]) for p in members}

    spaces_t = asyncio.to_thread(LIVE.spaces, token)
    assets_t = [asyncio.to_thread(LIVE.schema_assets, token, s.catalog, sch[p["key"]]) for p in members]
    idx_t = asyncio.to_thread(LIVE.indexes, token, VS_ENDPOINT) if members else asyncio.sleep(0, result=[])
    certs_t = asyncio.to_thread(LIVE.cert_tags, token, s.catalog, list(sch.values()))
    spaces, idx_names, certs, *assets_l = await asyncio.gather(spaces_t, idx_t, certs_t, *assets_t)
    assets: dict[str, dict] = {}
    for p, a in zip(members, assets_l):
        pre = f"{s.catalog}.{sch[p['key']]}."
        for mv in a.get("metric_views") or []:
            mv["cert"] = certs.get(mv["fq"])
        assets[p["key"]] = a | {"indexes": [n for n in idx_names if n.startswith(pre)]}
    want = {c["resource_ref"] for c in conns if c["kind"] == "search" and c.get("resource_ref")
            and c.get("project_id") in {p["id"] for p in members}}
    want |= {n for a in assets.values() for n in a.get("indexes") or []}
    sts = await asyncio.gather(*[asyncio.to_thread(LIVE.index_status, token, n) for n in sorted(want)])
    index_status = {n: v for n, v in zip(sorted(want), sts) if v}
    usage = usage_by_ref(agents)
    by_ref = {c["resource_ref"]: str(c["id"]) for c in conns if c.get("resource_ref")}
    usage |= {by_ref[r]: n for r, n in list(usage.items()) if r in by_ref}
    latest: dict[str, list[dict]] = {}
    for r in runs:
        latest.setdefault(str(r["connection_id"]), []).append(r)
    now = repo.now()
    progress = {}
    for c in conns:
        if str(c["id"]) in latest or c.get("status") in ("building", "indexing"):
            pg = dc.progress_of(c, latest.get(str(c["id"]), [])[:1], now)
            progress[str(c["id"])] = {k: pg.get(k) for k in ("phase", "pct", "eta", "queued")} | {
                "error": (pg.get("error") or {}).get("title")}
    return merge_ready(projects=projects, member_keys=member_keys, conns=conns, usage=usage, spaces=spaces,
                       assets=assets, index_status=index_status, links={"host": dc.workspace_url("")},
                       roles={p["key"]: project_roles(x, p) for p in projects}, me=x.email, progress=progress)


@router.get("/knowledge/ready", operation_id="knowledge_ready")
async def ready(project: str | None = None, kind: str | None = None, q: str | None = None,
                status: str | None = None, fresh: bool = False, archived: bool = False, x: Ctx = Depends(ctx)):
    """준비된 지식: 과제가 만든 데이터 질문 · 문서 검색 · 지표 · 업무 용어 — 내 권한으로 상태를 읽음.
    다른 과제의 지식은 이름만 보이고 '권한 없음'. ``archived=true`` = 보관한 것만 (보관 보기)."""
    every = await ready_items(x, project, fresh=fresh)
    n_arch = sum(1 for i in every if i["archived"])
    items = [i for i in every if i["archived"] == archived]
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in KINDS}
    shown = filter_items(items, kind=kind, q=q, status=status)
    return {"items": shown, "total": len(items), "counts": counts,
            "status_counts": {k: sum(1 for i in items if i["status"] == k) for k in STATUS_LABEL},
            "kinds": [{"id": k, "label": KIND_LABEL[k]} for k in KINDS], "archived": n_arch}


@router.get("/pick/knowledge", operation_id="pick_knowledge")
async def pick(project: str | None = None, kind: str | None = None, q: str | None = None, x: Ctx = Depends(ctx)):
    """에이전트 구성 › 데이터 고르기: 그 사람이 쓸 수 있는 지식만 (권한 없음 · 갱신 실패 제외).
    ``project`` = the agent's project → same-project items first. ``attach`` = Spec fragment to merge."""
    items = await ready_items(x, None)
    usable = [i for i in items if i["status"] in ("ready", "preparing") and not i["archived"]
              and i["kind"] in ("genie", "search", "metric_view")]
    usable = filter_items(usable, kind=kind, q=q)
    usable.sort(key=lambda i: (i["project_key"] != project, i["status"] != "ready", i["name"]))
    return {"items": [{k: i[k] for k in ("id", "connection_id", "kind", "kind_label", "name", "description",
                                         "project_key", "project_name", "source", "detail", "status", "status_label",
                                         "used_by", "ref", "link")}
                      | {"same_project": i["project_key"] == project, "attach": attach_fragment(i),
                         "can_test": bool(i.get("connection_id")) and i["status"] == "ready"
                         and i["kind"] in ("genie", "search")}
                      for i in usable],
            "test": {"genie": "/api/data/genie/{connection_id}/ask", "search": "/api/data/documents/{connection_id}/search"}}


# ═══════════════════════════════════════════════════════════════════════════════
# 업무 지도 — 딥링크 · 시험 질문 · 지표 충돌
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/knowledge/map", operation_id="knowledge_map")
async def map_view(project: str | None = None, x: Ctx = Depends(ctx)):
    dc = _dc()
    items = await ready_items(x, project)
    items = [i for i in items if not i["archived"]]
    views = [{"fq": i["ref"], "measures": i.get("measures"), "cert": i.get("certified")} for i in items
             if i["kind"] == "metric_view" and i["status"] == "ready"]
    token = x.caller.user_token
    need = [v for v in views if v["measures"] is None]  # registered metric_view blocks: read the YAML
    defs = await asyncio.gather(*[asyncio.to_thread(_mv_measures, token, v["fq"]) for v in need])
    for v, m in zip(need, defs):
        v["measures"] = m
    host = dc.workspace_url("")
    return {"links": {"pages": f"{host}/explore/pages", "ontology": f"{host}/genie/ontology",
                      "genie": f"{host}/genie", "catalog": f"{host}/explore/data"},
            "ask_targets": [{"id": i["id"], "connection_id": i.get("connection_id"), "space_id": i["ref"],
                             "name": i["name"], "project_key": i["project_key"]}
                            for i in items if i["kind"] == "genie" and i["status"] == "ready"],
            "metric_views": [{"fq": v["fq"], "measures": v["measures"], "cert": v.get("cert")} for v in views],
            "conflicts": metric_conflicts(views)}


def _mv_measures(token: str | None, fq: str) -> dict:
    try:
        t = _dc().DBX.user(token).tables.get(fq)
        return parse_metric_yaml(t.view_definition)["measures"]
    except Exception:  # noqa: BLE001
        return {}


class AskIn(BaseModel):
    space_id: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    question: str = Field(min_length=2, max_length=1000)


@router.post("/knowledge/ask", operation_id="knowledge_ask")
async def ask(body: AskIn, x: Ctx = Depends(ctx)):
    """시험 질문: 고른 데이터 질문(Genie 에이전트)에 내 권한으로 묻습니다 (Genie 가 권한을 다시 확인)."""
    r = await _call(_dc().DBX.genie_ask, x.caller.user_token, body.space_id, body.question)
    return r


class ResolveIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    chosen: str
    others: list[str] = Field(default_factory=list, max_length=10)


@router.post("/knowledge/map/conflicts/resolve", operation_id="knowledge_conflict_resolve")
async def resolve_conflict(body: ResolveIn, x: Ctx = Depends(ctx)):
    """공식 정의로 정하기: 고른 메트릭 뷰에 certified, 나머지에 deprecated 태그 (내 권한 — APPLY TAG · 태그 ASSIGN).
    과제 오너만. 권한이 없으면 실패한 곳을 그대로 돌려줍니다."""
    for n in [body.chosen, *body.others]:
        if not UC3.match(n):
            raise Problem(400, "INVALID_NAME", "메트릭 뷰 전체 이름(카탈로그.스키마.이름)", n)
    st = get_state()
    s = st.settings
    async with st.engine.connect() as conn:
        projects = [p for p in await repo.list_projects(conn) if p.get("status") == "active"]
    owned = {f"{s.catalog}.{s.project_schema(p['key'])}" for p in projects if "owners" in project_roles(x, p)}
    sch = ".".join(body.chosen.split(".")[:2])
    if sch not in owned and not x.is_admin:
        raise forbidden("이 지표가 있는 과제의 과제 오너만 공식 정의를 정할 수 있습니다")
    results = []
    for n, v in [(body.chosen, "certified"), *[(o, "deprecated") for o in body.others]]:
        try:
            await _call(_dc().DBX.sql, x.caller.user_token, cert_sql(n, v))
            results.append({"name": n, "tag": v, "ok": True})
        except Problem as e:
            results.append({"name": n, "tag": v, "ok": False, "error": (e.detail or e.title)[:300]})
    _cache_clear()
    async with st.engine.begin() as conn:
        p = next((pp for pp in projects if f"{s.catalog}.{s.project_schema(pp['key'])}" == sch), None)
        await audit.record(conn, actor=x.email, action="knowledge.metric.certify", target_type="metric_view",
                           target_id=body.chosen, project_id=p["id"] if p else None,
                           detail={"name": body.name, "results": results})
    return {"results": results, "ok": all(r["ok"] for r in results)}


# ═══════════════════════════════════════════════════════════════════════════════
# 검토 — UC 표 · 열 설명 초안 → 확인 후 COMMENT
# ═══════════════════════════════════════════════════════════════════════════════
def _draft_view(d: dict, projects: dict, x: Ctx) -> dict:
    p = projects.get(d["project_id"]) or {}
    roles = project_roles(x, p) if p else set()
    mine = d["created_by"].lower() == x.email.lower()
    sql = comment_sql(d["table_fq"], d.get("column_name"), d["draft_text"]) if d["status"] == "pending" else None
    return {"id": str(d["id"]), "project_key": p.get("key"), "project_name": p.get("name"), "table": d["table_fq"],
            "column": d.get("column_name"), "target": d["table_fq"] + (f".{d['column_name']}" if d.get("column_name") else ""),
            "kind": "column" if d.get("column_name") else "table", "before": d.get("before_text"),
            "draft": d["draft_text"], "source": d["source"], "sensitive": d.get("sensitive") or [],
            "status": d["status"], "created_by": d["created_by"], "created_at": d["created_at"], "mine": mine,
            "decided_by": d.get("decided_by"), "decided_at": d.get("decided_at"), "memo": d.get("memo"),
            "sql": sql, "can_decide": d["status"] == "pending" and bool(roles & {"owners", "admin"}),
            "can_cancel": d["status"] == "pending" and mine,
            "link": _dc().workspace_url("/explore/data/" + d["table_fq"].replace(".", "/"))}


@router.get("/knowledge/review", operation_id="knowledge_review")
async def review_list(state: str = "pending", project: str | None = None, x: Ctx = Depends(ctx)):
    """검토 대기 (pending) · 처리한 것 (done). 쓰는 사람은 내 초안만, 과제 오너는 그 과제 전부."""
    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["id"]: p for p in await repo.list_projects(conn)}
        mine_or_owned = [pid for pid, p in projects.items()
                         if project_roles(x, p) and (not project or p["key"] == project)]
        if not mine_or_owned:
            return {"items": [], "counts": {"pending": 0, "done": 0}}
        rows = repo.rows((await conn.execute(select(T_DRAFTS).where(
            T_DRAFTS.c.project_id.in_(mine_or_owned)).order_by(desc(T_DRAFTS.c.created_at)).limit(1000))).all())
    visible = [d for d in rows if d["created_by"].lower() == x.email.lower()
               or project_roles(x, projects[d["project_id"]]) & {"owners", "admin"}]
    pend = [d for d in visible if d["status"] == "pending"]
    done = [d for d in visible if d["status"] != "pending"]
    pick_ = pend if state == "pending" else done
    return {"items": [_draft_view(d, projects, x) for d in pick_], "counts": {"pending": len(pend), "done": len(done)}}


class DraftsIn(BaseModel):
    project: str
    table: str
    columns: list[str] | None = None  # None = every empty column (+ the table comment when empty)


@router.post("/knowledge/review/drafts", status_code=201, operation_id="knowledge_review_drafts")
async def make_drafts(body: DraftsIn, x: Ctx = Depends(ctx)):
    """빈 설명 찾기 → 과제 모델 서비스로 초안 → 검토 대기열에 올림 (UC 에는 아직 쓰지 않음)."""
    dc = _dc()
    if not UC3.match(body.table):
        raise Problem(400, "INVALID_NAME", "표 전체 이름(카탈로그.스키마.이름)", body.table)
    st = get_state()
    async with st.engine.connect() as conn:
        p = await dc._project(conn, body.project)
    if not project_roles(x, p):
        raise forbidden(f"과제 {p['key']} 의 구성원만 초안을 만들 수 있습니다")
    token = x.caller.user_token

    def meta():
        w = dc.DBX.user(token)
        t = w.tables.get(body.table)
        cols = [{"name": c.name, "type": c.type_text, "comment": c.comment} for c in (t.columns or [])]
        return {"name": t.full_name, "comment": t.comment}, cols
    table, cols = await _call(meta)
    want = set(body.columns) if body.columns else None
    empty = [c for c in cols if not (c.get("comment") or "").strip() and (want is None or c["name"] in want)]
    table_empty = not (table.get("comment") or "").strip() and want is None
    if not empty and not table_empty:
        return {"created": [], "skipped": "설명이 빈 곳이 없습니다"}
    try:
        sample = await _call(dc.DBX.sql, token, f"SELECT * FROM {ident(body.table)} LIMIT 3")
    except Problem:
        sample = []
    text = await _call(dc.DBX.chat, token, dc._model(p),
                       [{"role": "user", "content": draft_prompt(table, empty, sample)}], 2000)
    d = parse_drafts(text, {c["name"] for c in empty}, table_empty)
    rows = ([{"column_name": None, "before": table.get("comment"), "text": d["table"]}] if d["table"] else []) + \
        [{"column_name": c["name"], "before": None, "text": c["comment"]} for c in d["columns"]]
    created = []
    async with st.engine.begin() as conn:
        for r in rows:
            exists = (await conn.execute(select(T_DRAFTS.c.id).where(and_(
                T_DRAFTS.c.table_fq == body.table, T_DRAFTS.c.status == "pending",
                (T_DRAFTS.c.column_name == r["column_name"]) if r["column_name"] else T_DRAFTS.c.column_name.is_(None)
            )))).first()
            if exists:
                continue
            did = uuid7()
            await conn.execute(T_DRAFTS.insert().values(
                id=did, project_id=p["id"], table_fq=body.table, column_name=r["column_name"], before_text=r["before"],
                draft_text=r["text"], source="model", sensitive=sensitive_hits(r["column_name"], r["text"]),
                status="pending", created_by=x.email, created_at=repo.now()))
            created.append(str(did))
        await audit.record(conn, actor=x.email, action="knowledge.review.draft", target_type="table",
                           target_id=body.table, project_id=p["id"], detail={"drafts": len(created)})
    return {"created": created, "table": body.table, "empty_columns": len(empty), "table_empty": table_empty}


async def _get_draft(conn, did: str) -> dict:
    try:
        d = repo.row((await conn.execute(select(T_DRAFTS).where(T_DRAFTS.c.id == did))).first())
    except Exception as e:  # noqa: BLE001
        raise not_found("초안") from e
    if not d:
        raise not_found("초안")
    return d


class SaveIn(BaseModel):
    text: str | None = Field(default=None, max_length=1000)  # edited text (None = the draft as is)


@router.post("/knowledge/review/{did}/save", operation_id="knowledge_review_save")
async def review_save(did: str, body: SaveIn, x: Ctx = Depends(ctx)):
    """UC 에 저장: COMMENT 를 저장하는 사람(과제 오너) 권한으로 실행 — UC 가 MODIFY · 소유 권한을 다시 확인."""
    st = get_state()
    async with st.engine.connect() as conn:
        d = await _get_draft(conn, did)
        p = await repo.get_project_by_id(conn, d["project_id"])
    if d["status"] != "pending":
        raise Problem(409, "REVIEW_DONE", "이미 처리한 초안입니다")
    if not project_roles(x, p) & {"owners", "admin"}:
        raise forbidden("UC 에 저장은 과제 오너가 합니다")
    text = (body.text if body.text is not None else d["draft_text"]).strip()
    if not text:
        raise Problem(400, "EMPTY_TEXT", "설명을 적으세요")
    sql = comment_sql(d["table_fq"], d.get("column_name"), text)
    await _call(_dc().DBX.sql, x.caller.user_token, sql)
    async with st.engine.begin() as conn:
        await conn.execute(update(T_DRAFTS).where(T_DRAFTS.c.id == did).values(
            status="saved", draft_text=text, decided_by=x.email, decided_at=repo.now()))
        await audit.record(conn, actor=x.email, action="knowledge.review.save", target_type="table",
                           target_id=d["table_fq"] + (f".{d['column_name']}" if d.get("column_name") else ""),
                           project_id=p["id"], detail={"sql": sql[:500]})
    return {"ok": True, "sql": sql}


class ReturnIn(BaseModel):
    memo: str = Field(min_length=2, max_length=500)


@router.post("/knowledge/review/{did}/return", operation_id="knowledge_review_return")
async def review_return(did: str, body: ReturnIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        d = await _get_draft(conn, did)
        p = await repo.get_project_by_id(conn, d["project_id"])
        if d["status"] != "pending":
            raise Problem(409, "REVIEW_DONE", "이미 처리한 초안입니다")
        if not project_roles(x, p) & {"owners", "admin"}:
            raise forbidden("반려는 과제 오너가 합니다")
        await conn.execute(update(T_DRAFTS).where(T_DRAFTS.c.id == did).values(
            status="returned", decided_by=x.email, decided_at=repo.now(), memo=body.memo))
        await audit.record(conn, actor=x.email, action="knowledge.review.return", target_type="table",
                           target_id=d["table_fq"], project_id=p["id"], detail={"memo": body.memo})
    return {"ok": True}


@router.post("/knowledge/review/{did}/cancel", operation_id="knowledge_review_cancel")
async def review_cancel(did: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.begin() as conn:
        d = await _get_draft(conn, did)
        if d["status"] != "pending":
            raise Problem(409, "REVIEW_DONE", "이미 처리한 초안입니다")
        if d["created_by"].lower() != x.email.lower():
            raise forbidden("내가 만든 초안만 취소할 수 있습니다")
        await conn.execute(update(T_DRAFTS).where(T_DRAFTS.c.id == did).values(
            status="canceled", decided_by=x.email, decided_at=repo.now()))
    return {"ok": True}


class EditIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@router.put("/knowledge/review/{did}", operation_id="knowledge_review_edit")
async def review_edit(did: str, body: EditIn, x: Ctx = Depends(ctx)):
    """초안 고치기 (만든 사람 · 과제 오너). 저장 전까지 UC 는 그대로."""
    st = get_state()
    async with st.engine.begin() as conn:
        d = await _get_draft(conn, did)
        p = await repo.get_project_by_id(conn, d["project_id"])
        if d["status"] != "pending":
            raise Problem(409, "REVIEW_DONE", "이미 처리한 초안입니다")
        if d["created_by"].lower() != x.email.lower() and not project_roles(x, p) & {"owners", "admin"}:
            raise forbidden("만든 사람 · 과제 오너만 고칠 수 있습니다")
        await conn.execute(update(T_DRAFTS).where(T_DRAFTS.c.id == did).values(
            draft_text=body.text.strip(), sensitive=sensitive_hits(d.get("column_name"), body.text)))
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════════════════════
# 에이전트에 붙이기 (지식 쪽) — 붙일 수 있는 에이전트 = 그 사람이 고칠 수 있는 초안 (T190G2)
# 저장은 트랙 C 의 구성 API (GET · PUT /api/builder/agents/{id}/draft) — 화면이 ``attach`` 조각을 합쳐 저장
# ═══════════════════════════════════════════════════════════════════════════════
ATTACH_KINDS = ("genie", "search")


def attach_rows(agents: list[dict], projects: dict[str, dict], ref: str, item_project: str, x: Ctx) -> list[dict]:
    """Agents the caller may change (빌더 이상 · '나만' 초안은 만든 사람 · 과제 오너 · 관리자), newest first,
    same project first. ``attached`` = the draft Spec already points at ``ref``."""
    from backend.modules.builder import can_see_draft, visibility_of

    out = []
    for a in agents:
        p = projects.get(a.get("project_key"))
        if not p or p.get("status") != "active" or a.get("hub_status") == "retired":
            continue
        roles = project_roles(x, p)
        if not (roles & {"owners", "developers"} or x.is_admin) or not can_see_draft(x, p, a):
            continue
        md = (a.get("draft_spec") or {}).get("metadata") or {}
        mode = md.get("authoring_mode") or "nocode"
        refs = _refs(a.get("draft_spec"))
        why = None if mode in ("nocode", "skill") else "코드로 만든 에이전트는 코드에서 붙입니다"
        out.append({"id": str(a["id"]), "name": a["name"], "display_name": a["display_name"],
                    "project_key": p["key"], "project_name": p.get("name"), "same_project": p["key"] == item_project,
                    "visibility": visibility_of(a), "hub_status": a.get("hub_status") or "private",
                    "authoring_mode": mode, "attached": ref in refs, "can_attach": why is None and ref not in refs,
                    "why": why or ("이미 붙어 있음" if ref in refs else None),
                    "updated_at": a.get("draft_updated_at") or a.get("created_at")})
    out.sort(key=lambda r: (not r["same_project"], r["attached"], -_ts_key(r.get("updated_at"))))
    return out


def _refs(spec: dict | None) -> set[str]:
    s = (spec or {}).get("spec") or {}
    refs = {k.get("block") for k in s.get("knowledge") or []}
    refs |= {t.get("space_id") for t in s.get("tools") or [] if t.get("kind") == "genie_agent"}
    return {r for r in refs if r}


@router.get("/knowledge/attach/targets", operation_id="knowledge_attach_targets")
async def attach_targets(item: str, x: Ctx = Depends(ctx)):
    """붙일 지식(준비된 지식 id) + 붙일 수 있는 에이전트 목록 + 초안 Spec 에 합칠 조각."""
    items = await ready_items(x, None)
    it = next((i for i in items if i["id"] == item or i.get("connection_id") == item), None)
    if it is None:
        raise not_found("지식")
    if it["kind"] not in ATTACH_KINDS:
        raise Problem(409, "NOT_ATTACHABLE", "지표는 데이터 질문(Genie)에 넣어 씁니다 — 데이터 질문을 만들 때 고르세요")
    if it["archived"] or it["status"] not in ("ready", "preparing") or not it.get("ref"):
        raise Problem(409, "NOT_READY", "사용 가능한 지식만 붙입니다", it["status_label"])
    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["key"]: p for p in await repo.list_projects(conn)}
        keys = [p["id"] for p in projects.values() if project_roles(x, p) & {"owners", "developers"} or x.is_admin]
        agents = await repo.list_agents(conn, keys) if keys else []
    rows = attach_rows(agents, projects, it["ref"], it["project_key"], x)
    return {"item": {k: it.get(k) for k in ("id", "connection_id", "kind", "kind_label", "name", "project_key",
                                            "project_name", "ref", "status")},
            "attach": attach_fragment(it), "items": rows,
            "save": "PUT /api/builder/agents/{id}/draft — 초안 Spec 에 attach.tools · attach.knowledge 를 더해 저장"}


# ═══════════════════════════════════════════════════════════════════════════════
# 검토 › 품질 문제함 빈틈 — 트랙 F 의 문제함 (앱 규칙 문제 · MLflow Issue Detection) 에서 '지식 빈틈'만
# ═══════════════════════════════════════════════════════════════════════════════
GAP_CAUSES = {"retrieval_miss": ("문서 · 용어 빈틈", "문서에서 근거를 찾지 못해 답하지 못함 — 문서를 더하거나 업무 용어 정의를 넣으세요"),
              "data_misread": ("표 · 열 설명 빈틈", "표 · 열의 뜻을 잘못 읽음 — 표 · 열 설명이나 지표 정의를 채우세요")}
GAP_HINT = re.compile(r"(?i)(retriev|knowledge|context|document|grounded|missing (info|data)|no (answer|information)|"
                      r"hallucinat|unknown term|definition|근거|검색|문서|정의|용어|모르)")
MAX_NATIVE_AGENTS = int(os.environ.get("AS_GAP_NATIVE_MAX", "12"))


def is_gap_native(i: dict) -> bool:
    """MLflow Issue Detection 문제 가운데 지식이 모자라 생긴 것 (분류 · 제목 · 설명의 낱말로 판정)."""
    return bool(GAP_HINT.search(" ".join(str(i.get(k) or "") for k in ("category", "title", "description"))))


def gap_view(src: str, row: dict, agent: dict, project: dict) -> dict:
    aid = str(agent["id"])
    if src == "app":
        lab, why = GAP_CAUSES.get(row.get("cause_label") or "", ("지식 빈틈", ""))
        return {"id": f"app:{row['id']}", "source": "app", "source_label": "앱 규칙 문제", "issue_id": str(row["id"]),
                "agent_id": aid, "agent_name": agent.get("display_name"), "project_key": project["key"],
                "project_name": project.get("name"), "title": lab, "hint": why,
                "rationale": (row.get("cause_rationale") or "")[:500] or None, "trace_ids": [row.get("trace_id")],
                "count": 1, "status": row.get("status"), "seen": row.get("last_seen") or row.get("trace_time"),
                "cause": row.get("cause_label"), "to": f"/agents/{aid}/quality", "href": None}
    return {"id": f"native:{aid}:{row['id']}", "source": "native", "source_label": "Issue Detection",
            "issue_id": row["id"], "agent_id": aid, "agent_name": agent.get("display_name"),
            "project_key": project["key"], "project_name": project.get("name"), "title": row.get("title") or "지식 빈틈",
            "hint": GAP_CAUSES["retrieval_miss"][1], "rationale": (row.get("description") or "")[:500] or None,
            "trace_ids": row.get("trace_ids") or [], "count": row.get("trace_count") or 0, "status": row.get("status"),
            "seen": row.get("last_seen"), "cause": row.get("category"), "to": f"/agents/{aid}/quality",
            "href": row.get("url")}


def merge_gaps(groups: list[list[dict]]) -> list[dict]:
    """App-rule issues of one agent with the same cause → one row (근거 트레이스 수만 늘림)."""
    out: list[dict] = []
    by: dict[tuple, dict] = {}
    for g in groups:
        for r in g:
            if r["source"] != "app":
                out.append(r)
                continue
            k = (r["agent_id"], r["cause"])
            if k in by:
                by[k]["count"] += 1
                by[k]["trace_ids"] = (by[k]["trace_ids"] + r["trace_ids"])[:50]
                by[k]["issue_ids"].append(r["issue_id"])
                continue
            by[k] = r | {"issue_ids": [r["issue_id"]]}
            out.append(by[k])
    for r in out:
        if r["source"] == "app":
            r["id"] = "app:" + ",".join(r["issue_ids"][:50])
    out.sort(key=lambda r: str(r.get("seen") or ""), reverse=True)
    return out


@router.get("/knowledge/review/gaps", operation_id="knowledge_review_gaps")
async def review_gaps(project: str | None = None, x: Ctx = Depends(ctx)):
    """품질 문제함에서 '지식 빈틈' — 내가 만드는 사람 · 과제 오너인 과제의 에이전트만. 원본은 트랙 F 문제함."""
    from backend.modules import quality

    st = get_state()
    async with st.engine.connect() as conn:
        projects = {p["id"]: p for p in await repo.list_projects(conn)
                    if project_roles(x, p) & {"owners", "developers"} and (not project or p["key"] == project)}
        if not projects:
            return {"items": [], "native": {"checked": 0, "available": None}}
        agents = {str(a["id"]): a for a in await repo.list_agents(conn, list(projects))}
        rows = repo.rows((await conn.execute(select(quality.T_ISSUES).where(and_(
            quality.T_ISSUES.c.agent_id.in_(list(agents)), quality.T_ISSUES.c.status.in_(("open", "labeled", "fixing")),
            quality.T_ISSUES.c.cause_label.in_(list(GAP_CAUSES)))).order_by(
            desc(quality.T_ISSUES.c.trace_time)).limit(500))).all()) if agents else []
    app = [gap_view("app", r, agents[str(r["agent_id"])], projects[agents[str(r["agent_id"])]["project_id"]])
           for r in rows if str(r["agent_id"]) in agents]
    with_exp = [a for a in agents.values() if a.get("experiment_id")][:MAX_NATIVE_AGENTS]

    async def native(a):
        try:
            r = await quality.issues_native(str(a["id"]), status="PENDING", x=x)
        except Exception as e:  # noqa: BLE001 — Issue Detection off · no experiment access
            return None, str(e)[:200]
        if not r.get("available"):
            return None, r.get("reason")
        return [gap_view("native", i, a, projects[a["project_id"]]) for i in r["items"] if is_gap_native(i)], None
    res = await asyncio.gather(*[native(a) for a in with_exp])
    nat = [g for g, _ in res if g]
    return {"items": merge_gaps([app, *nat]),
            "native": {"checked": len(with_exp), "available": sum(1 for g, _ in res if g is not None),
                       "skipped": max(0, sum(1 for a in agents.values() if a.get("experiment_id")) - len(with_exp))},
            "causes": {k: v[0] for k, v in GAP_CAUSES.items()}}


class GapStatusIn(BaseModel):
    status: str = Field(pattern=r"^(fixing|fixed|dismissed)$")


@router.post("/knowledge/review/gaps/{gid}/status", operation_id="knowledge_review_gap_status")
async def review_gap_status(gid: str, body: GapStatusIn, x: Ctx = Depends(ctx)):
    """처리 — 트랙 F 문제함 API 로 상태를 바꿉니다 (앱 규칙 문제 = fixing · fixed · dismissed,
    Issue Detection = 해결됨 · 문제 아님)."""
    from backend.modules import quality

    if gid.startswith("app:"):
        ids = [i for i in gid[4:].split(",") if i][:50]
        for iid in ids:
            await quality.issue_status(iid, quality.IssueStatusIn(status=body.status), x=x)
        return {"ok": True, "n": len(ids)}
    m = re.match(r"^native:([0-9a-f-]{36}):([A-Za-z0-9_-]{1,80})$", gid)
    if not m:
        raise Problem(400, "BAD_GAP_ID", "빈틈 ID 가 올바르지 않습니다")
    native = {"fixing": None, "fixed": "RESOLVED", "dismissed": "NOT_AN_ISSUE"}[body.status]
    if native is None:
        return {"ok": True, "n": 0, "note": "Issue Detection 문제는 해결됨 · 문제 아님만 정합니다"}
    await quality.issue_native_status(m.group(1), m.group(2), quality.NativeStatusIn(status=native), x=x)
    return {"ok": True, "n": 1}


# ═══════════════════════════════════════════════════════════════════════════════
# 업무 지도 › 시험 질문을 Genie One 으로도 — 트랙 I 의 호출(system.ai.genie_one_mcp · 묻는 사람 권한) 재사용
# ═══════════════════════════════════════════════════════════════════════════════
class AskOneIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    conversation_id: str | None = Field(default=None, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")


def _assistant():
    try:
        from backend.modules import assistant
    except Exception as e:  # noqa: BLE001 — 도우미 모듈이 실리지 않은 배포
        raise Problem(503, "GENIE_ONE_UNAVAILABLE", "Genie One 연결이 아직 준비되지 않았습니다", str(e)[:200]) from e
    return assistant


@router.post("/knowledge/ask-one", operation_id="knowledge_ask_one")
async def ask_one(body: AskOneIn, x: Ctx = Depends(ctx)):
    """Genie One 에 묻기 시작 → ``{conversation_id, response_id}`` (화면이 GET 으로 이어 받음)."""
    return await _assistant().genie_ask(x, body.question, body.conversation_id)


@router.get("/knowledge/ask-one", operation_id="knowledge_ask_one_poll")
async def ask_one_poll(conversation_id: str = Query(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$"),
                       response_id: str = Query(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$"),
                       x: Ctx = Depends(ctx)):
    """Genie One 답 이어 받기 — ``pending`` 이면 아직, 아니면 본문 · 근거 · Genie One 링크."""
    a = await _assistant().genie_poll(x, conversation_id, response_id)
    return {k: a.get(k) for k in ("text", "sources", "actions", "pending", "progress", "conversation_id")}
