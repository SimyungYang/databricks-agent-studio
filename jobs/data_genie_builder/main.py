"""data_genie_builder — create or update a Genie Agent for a structured-data block (DC-03), then test it.

Steps (reported in ``steps``):
  1 validate — every example SQL / benchmark SQL is checked with ``EXPLAIN`` on the SQL warehouse; failing ones
               are dropped (reported, not fatal)
  2 space    — Genie Agents API: create (``POST /api/2.0/genie/spaces``) or update (``PATCH``) with the
               serialized space (tables · metric views · text instruction · example SQL · sample questions ·
               benchmarks)
  3 grant    — permissions: users groups CAN_RUN, developers groups CAN_EDIT (POC-23)
  4 test     — each test question through the Conversation API; status · SQL · first rows · seconds

Idempotent: with ``space_id`` set the same space is updated (re-run safe). Last line ``AGENT_STUDIO_RESULT=<json>``.
Parameters: --root --config_b64 (base64 JSON, see ``build_space``) --connection_id
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import re
import sys
import time
import zlib
from typing import Any

log = logging.getLogger("data_genie_builder")
UC3 = re.compile(r"^[A-Za-z0-9_`-]+\.[A-Za-z0-9_`-]+\.[A-Za-z0-9_`-]+$")
GROUP_RE = re.compile(r"^[A-Za-z0-9 ._@+-]{1,128}$")
MAX_SOURCES = 50  # POC-23


def hid(*parts: str) -> str:
    """Deterministic 32-hex id → re-running with the same content keeps the same ids."""
    return hashlib.md5("\x1f".join(parts).encode()).hexdigest()


def build_space(cfg: dict) -> dict:
    """serialized_space v2 (sorted id arrays, ``benchmarks`` top level)."""
    tables = sorted({t for t in cfg.get("tables") or []})
    mvs = sorted({t for t in cfg.get("metric_views") or []})
    if not tables and not mvs:
        raise ValueError("at least one table or metric view is required")
    if len(tables) + len(mvs) > MAX_SOURCES:
        raise ValueError(f"at most {MAX_SOURCES} tables · metric views")
    for t in tables + mvs:
        if not UC3.match(t):
            raise ValueError(f"invalid table name {t!r}")
    col_desc: dict[str, dict[str, str]] = cfg.get("column_descriptions") or {}
    synonyms: dict[str, dict[str, list[str]]] = cfg.get("column_synonyms") or {}

    def source(ident: str) -> dict:
        d: dict[str, Any] = {"identifier": ident}
        cols = set(col_desc.get(ident, {})) | set(synonyms.get(ident, {}))
        if cols:
            d["column_configs"] = sorted(
                [{"column_name": c, **({"description": [col_desc[ident][c]]} if col_desc.get(ident, {}).get(c) else {}),
                  **({"synonyms": synonyms[ident][c]} if synonyms.get(ident, {}).get(c) else {})} for c in cols],
                key=lambda x: x["column_name"])
        return d

    ds: dict[str, Any] = {}
    if tables:
        ds["tables"] = [source(t) for t in tables]
    if mvs:
        ds["metric_views"] = [source(t) for t in mvs]
    space: dict[str, Any] = {"version": 2, "data_sources": ds}
    samples = [q for q in (cfg.get("sample_questions") or []) if q.strip()][:10]
    if samples:
        space["config"] = {"sample_questions": sorted(
            [{"id": hid("sample", q), "question": [q]} for q in samples], key=lambda x: x["id"])}
    ins: dict[str, Any] = {}
    text = (cfg.get("instructions") or "").strip()
    if text:
        ins["text_instructions"] = [{"id": hid("text", "main"), "content": [text[:20000]]}]
    ex = [e for e in cfg.get("examples") or [] if e.get("question") and e.get("sql")]
    if ex:
        ins["example_question_sqls"] = sorted(
            [{"id": hid("ex", e["question"]), "question": [e["question"]], "sql": [e["sql"]]} for e in ex],
            key=lambda x: x["id"])
    if ins:
        space["instructions"] = ins
    bm = [b for b in cfg.get("benchmarks") or [] if b.get("question")]
    if bm:
        sample_ids = {s["id"] for s in space.get("config", {}).get("sample_questions", [])}
        qs = []
        for b in bm:
            i = hid("bench", b["question"])
            if i in sample_ids:
                i = hid("bench2", b["question"])
            qs.append({"id": i, "question": [b["question"]],
                       "answer": [{"format": "SQL", "content": [b["sql"]] if b.get("sql") else []}]})
        space["benchmarks"] = {"questions": sorted(qs, key=lambda x: x["id"])}
    return space


def acl(cfg: dict) -> list[dict]:
    out = []
    for g in cfg.get("users_groups") or []:
        if GROUP_RE.match(g):
            out.append({"group_name": g, "permission_level": "CAN_RUN"})
    for g in cfg.get("developer_groups") or []:
        if GROUP_RE.match(g):
            out.append({"group_name": g, "permission_level": "CAN_EDIT"})
    return out


class Api:
    def __init__(self, w) -> None:
        self.w = w

    def do(self, method: str, path: str, body: Any = None, query: dict | None = None) -> dict:
        return self.w.api_client.do(method, path, body=body, query=query) or {}


def explain_ok(w, warehouse_id: str, sql: str) -> str | None:
    """None when the SQL compiles on the warehouse, else the error message."""
    from databricks.sdk.service.sql import StatementState

    if not re.match(r"(?is)^\s*(with|select)\b", sql or ""):
        return "SELECT · WITH 문만 예제로 쓸 수 있습니다"
    r = w.statement_execution.execute_statement(statement=f"EXPLAIN {sql}", warehouse_id=warehouse_id,
                                                wait_timeout="50s")
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state != StatementState.SUCCEEDED:
        return (r.status.error.message if r.status.error else r.status.state.value)[:300]
    rows = r.result.data_array if r.result and r.result.data_array else []
    plan = " ".join(str(x[0]) for x in rows)
    if "AnalysisException" in plan or "Error occurred" in plan:
        return plan[:300]
    return None


def ask(api: Api, space_id: str, question: str, timeout_s: int = 180) -> dict:
    t0 = time.time()
    m = api.do("POST", f"/api/2.0/genie/spaces/{space_id}/start-conversation", {"content": question})
    conv, mid = m["conversation_id"], m["message_id"]
    g: dict = {}
    while time.time() - t0 < timeout_s:
        g = api.do("GET", f"/api/2.0/genie/spaces/{space_id}/conversations/{conv}/messages/{mid}")
        if g.get("status") in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED"):
            break
        time.sleep(3)
    out: dict[str, Any] = {"question": question, "status": g.get("status", "TIMEOUT"),
                           "seconds": round(time.time() - t0, 1), "conversation_id": conv}
    for a in g.get("attachments") or []:
        if a.get("text"):
            out["text"] = (a["text"].get("content") or "")[:800]
        if a.get("query"):
            out["sql"] = (a["query"].get("query") or "")[:2000]
            try:
                qr = api.do("GET", f"/api/2.0/genie/spaces/{space_id}/conversations/{conv}/messages/{mid}"
                                   f"/attachments/{a['attachment_id']}/query-result")
                res = (qr.get("statement_response") or {}).get("result") or {}
                out["rows"] = (res.get("data_array") or [])[:5]
            except Exception as e:  # noqa: BLE001
                out["rows_error"] = str(e)[:200]
    return out


def run(w, cfg: dict) -> dict[str, Any]:
    api = Api(w)
    steps: list[dict] = []

    def step(name, fn):
        t0 = time.time()
        try:
            d = fn()
            steps.append({"step": name, "status": "succeeded", "seconds": round(time.time() - t0, 1), "detail": d})
            return d
        except Exception as e:
            steps.append({"step": name, "status": "failed", "seconds": round(time.time() - t0, 1),
                          "detail": str(e)[:800]})
            try:
                e.steps = list(steps)  # the result line shows which step failed
            except Exception:  # noqa: BLE001
                pass
            raise

    def validate():
        dropped = []
        for key in ("examples", "benchmarks"):
            keep = []
            for e in cfg.get(key) or []:
                if not e.get("sql"):
                    keep.append(e)
                    continue
                err = explain_ok(w, cfg["warehouse_id"], e["sql"])
                if err:
                    dropped.append({"kind": key, "question": e.get("question"), "error": err})
                else:
                    keep.append(e)
            cfg[key] = keep
        return {"examples": len(cfg.get("examples") or []), "benchmarks": len(cfg.get("benchmarks") or []),
                "dropped": dropped}

    def space():
        ser = json.dumps(build_space(cfg), ensure_ascii=False)
        body = {"title": cfg["title"][:200], "description": (cfg.get("description") or "")[:1000],
                "warehouse_id": cfg["warehouse_id"], "serialized_space": ser}
        sid = cfg.get("space_id")
        if sid:
            api.do("PATCH", f"/api/2.0/genie/spaces/{sid}", body)
            return {"space_id": sid, "action": "updated"}
        if cfg.get("parent_path"):
            body["parent_path"] = cfg["parent_path"]
        r = api.do("POST", "/api/2.0/genie/spaces", body)
        cfg["space_id"] = r["space_id"]
        return {"space_id": r["space_id"], "action": "created"}

    def grant():
        lst = acl(cfg)
        if not lst:
            return {"granted": []}
        r = api.do("PATCH", f"/api/2.0/permissions/genie/{cfg['space_id']}", {"access_control_list": lst})
        got = [(a.get("group_name") or a.get("user_name") or a.get("service_principal_name"),
                [p["permission_level"] for p in a.get("all_permissions", [])])
               for a in r.get("access_control_list", [])]
        return {"granted": lst, "effective": got}

    def test():
        out = [ask(api, cfg["space_id"], q) for q in (cfg.get("test_questions") or [])[:5]]
        return {"tests": out, "passed": sum(1 for t in out if t["status"] == "COMPLETED" and (t.get("sql") or t.get("text")))}

    v = step("validate", validate)
    sp = step("space", space)
    step("grant", grant)
    t = step("test", test)
    host = w.config.host.rstrip("/")
    return {"ok": True, "space_id": sp["space_id"], "action": sp["action"],
            "url": f"{host}/genie/rooms/{sp['space_id']}", "dropped": v["dropped"], "tests": t["tests"],
            "tests_passed": t["passed"], "steps": steps}


def decode_config(b64: str) -> dict:
    raw = base64.b64decode(b64)
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    return json.loads(raw.decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    ap.add_argument("--config_b64", required=True)
    ap.add_argument("--connection_id", default="")
    a, _ = ap.parse_known_args(argv)
    if a.root:
        sys.path.insert(0, f"{a.root.rstrip('/')}/packages/platform-core/src")
    logging.basicConfig(level=logging.INFO)
    from databricks.sdk import WorkspaceClient

    try:
        from platform_core.jobs import emit_result
    except ImportError:
        def emit_result(r):
            print("AGENT_STUDIO_RESULT=" + json.dumps(r, ensure_ascii=False, default=str, separators=(",", ":")),
                  flush=True)
    try:
        out = run(WorkspaceClient(), decode_config(a.config_b64))
        out["connection_id"] = a.connection_id
        emit_result(out)
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("genie build failed")
        emit_result({"ok": False, "connection_id": a.connection_id, "error": str(e)[:2000],
                     "steps": getattr(e, "steps", [])})
        raise


if __name__ == "__main__":
    main()  # no sys.exit: serverless marks SystemExit(0) as a failed run
