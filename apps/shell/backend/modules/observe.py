"""/api/observe — trace explorer · trace detail (span tree) · sessions · usage summary.

The shell keeps no trace copy: every read goes to MLflow on Databricks (the agent's experiment). The shared
runtime writes traces to the experiment trace store (root-span destination, POC-22), so search uses the
experiment store (REST v3) — ``mlflow.search_traces(locations=[id])`` on a UC-linked experiment reads the UC
tables instead. Calls run with the shell app identity (experiment CAN_READ from agent_publish); the shell checks
the caller's project role first. ``GW`` is the seam (tests replace it).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import statistics
import time
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/observe", tags=["observe"])

log = logging.getLogger(__name__)
FEEDBACK_NAME = "user_feedback"
EDITABLE_TAG_PREFIX = "agent_studio.label."


# ═══════════════════════════════════════════════════════════════════════════════
# MLflow gateway (sync; called through asyncio.to_thread)
# ═══════════════════════════════════════════════════════════════════════════════
class MlflowGateway:
    """Thin wrapper over native MLflow calls. Nothing here re-implements a feature."""

    def _mlflow(self):
        import mlflow

        mlflow.set_tracking_uri("databricks")
        return mlflow

    # traces ------------------------------------------------------------------
    def search(self, experiment_id: str, *, filter_string: str | None = None, max_results: int = 100,
               page_token: str | None = None) -> tuple[list, str | None]:
        self._mlflow()
        from mlflow.tracking._tracking_service.utils import _get_store

        store = _get_store()
        if hasattr(store, "_search_traces"):  # experiment trace store (REST v3)
            return store._search_traces(locations=[experiment_id], filter_string=filter_string,
                                        max_results=max_results, order_by=["timestamp_ms DESC"],
                                        page_token=page_token)
        from mlflow import MlflowClient

        res = MlflowClient().search_traces(locations=[experiment_id], filter_string=filter_string,
                                           max_results=max_results, page_token=page_token, include_spans=False)
        return [t.info for t in res], getattr(res, "token", None)

    def get_trace(self, trace_id: str):
        return self._mlflow().get_trace(trace_id, silent=True)

    def set_tag(self, trace_id: str, key: str, value: str) -> None:
        from mlflow import MlflowClient

        self._mlflow()
        MlflowClient().set_trace_tag(trace_id, key, value)

    def log_feedback(self, trace_id: str, *, name: str, value: Any, rationale: str | None, source_id: str) -> str:
        from mlflow.entities import AssessmentSource

        a = self._mlflow().log_feedback(trace_id=trace_id, name=name, value=value, rationale=rationale,
                                        source=AssessmentSource(source_type="HUMAN", source_id=source_id))
        return a.assessment_id

    def log_expectation(self, trace_id: str, *, name: str, value: Any, source_id: str) -> str:
        from mlflow.entities import AssessmentSource

        a = self._mlflow().log_expectation(trace_id=trace_id, name=name, value=value,
                                           source=AssessmentSource(source_type="HUMAN", source_id=source_id))
        return a.assessment_id

    # experiments · runs ------------------------------------------------------
    def experiment(self, experiment_id: str):
        from mlflow import MlflowClient

        self._mlflow()
        return MlflowClient().get_experiment(experiment_id)

    # evaluation datasets -------------------------------------------------------
    def dataset_get(self, uc_name: str):
        self._mlflow()
        import mlflow.genai.datasets as D

        try:
            return D.get_dataset(name=uc_name)
        except Exception as e:  # noqa: BLE001
            if "RESOURCE_DOES_NOT_EXIST" in str(e) or "does not exist" in str(e).lower() or "404" in str(e):
                return None
            raise

    def dataset_create(self, uc_name: str, experiment_id: str):
        self._mlflow()
        import mlflow.genai.datasets as D

        return D.create_dataset(name=uc_name, experiment_id=experiment_id)

    def dataset_records(self, uc_name: str) -> list[dict]:
        ds = self.dataset_get(uc_name)
        if ds is None:
            return []
        df = ds.to_df()
        return [_jsonable(r) for r in df.to_dict(orient="records")] if len(df) else []

    def dataset_merge(self, uc_name: str, records: list[dict]) -> None:
        ds = self.dataset_get(uc_name)
        if ds is None:
            raise Problem(404, "DATASET_NOT_FOUND", "평가 데이터셋이 없습니다", uc_name)
        ds.merge_records(records)

    def dataset_delete(self, uc_name: str, record_ids: list[str]) -> None:
        ds = self.dataset_get(uc_name)
        if ds is not None and record_ids:
            ds.delete_records(record_ids)

    def synthesize(self, docs: list[dict], num_evals: int, agent_description: str, guidelines: str) -> list[dict]:
        import pandas as pd
        from databricks.agents.evals import generate_evals_df

        df = generate_evals_df(pd.DataFrame(docs), num_evals=num_evals, agent_description=agent_description,
                               question_guidelines=guidelines)
        return [_jsonable(r) for r in df.to_dict(orient="records")]

    # scorers (read) ------------------------------------------------------------
    def list_scorers(self, experiment_id: str) -> list[dict]:
        self._mlflow()
        from mlflow.genai.scorers import list_scorers

        out = []
        for s in list_scorers(experiment_id=experiment_id):
            st = getattr(s, "status", None)
            out.append({"name": s.name, "sample_rate": getattr(s, "sample_rate", None),
                        "filter_string": getattr(s, "filter_string", None),
                        "status": getattr(st, "value", str(st)) if st is not None else None,
                        "version": getattr(s, "_scorer_version", None)})
        return out

    def dataset_versions(self, uc_name: str) -> list[dict]:
        """Immutable versions of an evaluation dataset (preview — raises when not enabled)."""
        ds = self.dataset_get(uc_name)
        if ds is None:
            return []
        return [{"version": v.version, "created_at": str(v.created_at) if v.created_at else None,
                 "created_by": v.created_by, "operation": v.operation} for v in ds.list_versions()]

    # prompts -------------------------------------------------------------------
    def prompt_register(self, name: str, template: str, commit_message: str, alias: str | None) -> int:
        mlflow = self._mlflow()
        mlflow.set_registry_uri("databricks-uc")
        p = mlflow.genai.register_prompt(name=name, template=template, commit_message=commit_message,
                                         tags={"agent_studio": "true"})
        if alias:
            mlflow.genai.set_prompt_alias(name=name, alias=alias, version=p.version)
        return int(p.version)

    def prompt_load(self, uri: str):
        mlflow = self._mlflow()
        mlflow.set_registry_uri("databricks-uc")
        return mlflow.genai.load_prompt(uri)

    # Issue Detection (Beta) — Issues REST (docs: analyze-traces#access-issues-using-the-rest-api) ------------
    def _api(self):
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient().api_client

    def issues_search(self, experiment_id: str, *, statuses: list[str] | None = None, page_size: int = 100) -> list[dict]:
        body: dict[str, Any] = {"parent": f"experiments/{experiment_id}", "page_size": page_size, "view": "FULL",
                                "sort_key": "LAST_SEEN_TIME", "sort_order": "DESCENDING"}
        if statuses:
            body["statuses"] = statuses
        r = self._api().do("POST", f"/api/2.0/mlflow/experiments/{experiment_id}/issues:search", body=body) or {}
        return list(r.get("issues") or [])

    def issue_update(self, experiment_id: str, issue_id: str, status: str) -> dict:
        return self._api().do("PATCH", f"/api/2.0/mlflow/experiments/{experiment_id}/issues/{issue_id}",
                              query={"update_mask": "status"}, body={"status": status}) or {}

    # review queues (Beta) ------------------------------------------------------
    def review_queues(self, experiment_id: str) -> list[dict]:
        self._mlflow()
        from mlflow.genai.databricks import review_queues as rq

        out = []
        for q in rq.list_review_queues(experiment_id=experiment_id):
            out.append({"id": q.queue_id, "name": q.display_name, "type": getattr(q.queue_type, "value", None),
                        "total": q.total_item_count, "pending": q.pending_item_count, "owner": q.owner})
        return out

    def review_queue_create(self, experiment_id: str, name: str) -> dict:
        self._mlflow()
        from mlflow.genai.databricks import review_queues as rq

        q = rq.create_review_queue(experiment_id=experiment_id, display_name=name)
        return {"id": q.queue_id, "name": q.display_name, "total": q.total_item_count, "pending": q.pending_item_count}

    def review_queue_add(self, experiment_id: str, queue_id: str, *, trace_ids: list[str] | None = None,
                         dataset_id: str | None = None, record_ids: list[str] | None = None) -> int:
        self._mlflow()
        from mlflow.genai.databricks import review_queues as rq

        items = rq.add_review_queue_items(experiment_id=experiment_id, queue_id=queue_id, trace_ids=trace_ids or None,
                                          dataset_id=dataset_id, dataset_record_ids=record_ids or None)
        return len(items)


    # labeling sessions (MLflow Review App — 전문가 검토) ------------------------------
    def labeling_sessions(self, experiment_id: str) -> list[dict]:
        self._mlflow()
        from mlflow.genai.labeling.stores import _get_labeling_store

        out = []
        for s in _get_labeling_store().get_labeling_sessions(experiment_id=experiment_id):
            out.append({"id": s.mlflow_run_id, "name": s.name, "assigned_users": list(s.assigned_users or []),
                        "label_schemas": list(s.label_schemas or []), "url": s.url})
        return out

    def label_schema_ensure(self, experiment_id: str, *, name: str, kind: str, title: str, input_kind: str,
                            categories: list[str] | None = None, instruction: str | None = None) -> str:
        """Built-in schema names (expected_facts · expected_response · guidelines) are used as they are."""
        self._mlflow()
        import mlflow.genai.label_schemas as L

        if name in (L.EXPECTED_FACTS, L.EXPECTED_RESPONSE, L.GUIDELINES):
            return name
        inp = {"yes_no": lambda: L.InputCategorical(options=["예", "아니오"]),
               "category": lambda: L.InputCategorical(options=categories or ["좋음", "보통", "나쁨"]),
               "number": lambda: L.InputNumeric(min_value=1, max_value=5),
               "text": lambda: L.InputText()}[input_kind]()
        from mlflow.genai.labeling.databricks_utils import get_databricks_review_app

        # the experiment's review app (mlflow.genai.label_schemas.create_label_schema would use the *active* experiment)
        get_databricks_review_app(experiment_id).create_label_schema(
            name=name, type=kind, title=title, input=inp._to_databricks_input(), instruction=instruction,
            enable_comment=True, overwrite=True)
        return name

    def labeling_session_create(self, experiment_id: str, *, name: str, users: list[str], schemas: list[str]) -> dict:
        self._mlflow()
        from mlflow.genai.labeling.stores import _get_labeling_store

        s = _get_labeling_store().create_labeling_session(name=name, assigned_users=users, agent=None,
                                                          label_schemas=schemas, experiment_id=experiment_id)
        return {"id": s.mlflow_run_id, "name": s.name, "assigned_users": list(s.assigned_users or []),
                "label_schemas": list(s.label_schemas or []), "url": s.url}

    def labeling_session_add(self, experiment_id: str, run_id: str, *, trace_ids: list[str] | None = None) -> int:
        """Traces only — dataset rows go in through their source trace (a session without a serving-endpoint agent
        cannot answer dataset rows that have no trace; our agents are Apps)."""
        mlflow = self._mlflow()
        from mlflow.genai.labeling.stores import _get_labeling_store

        store = _get_labeling_store()
        s = next((x for x in store.get_labeling_sessions(experiment_id=experiment_id) if x.mlflow_run_id == run_id), None)
        if s is None:
            raise LookupError(f"labeling session {run_id} not found")
        n = 0
        if trace_ids:
            traces = [t for t in (mlflow.get_trace(t, silent=True) for t in trace_ids) if t is not None]
            if traces:
                s.add_traces(traces)
                n += len(traces)
        return n

GW: Any = MlflowGateway()


def _jsonable(o: Any) -> Any:
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if hasattr(o, "tolist"):
        return _jsonable(o.tolist())
    if hasattr(o, "isoformat"):
        return o.isoformat()
    if isinstance(o, float) and o != o:  # NaN
        return None
    return o


# ═══════════════════════════════════════════════════════════════════════════════
# Pure helpers (unit-tested)
# ═══════════════════════════════════════════════════════════════════════════════
def _g(o: Any, k: str, default=None):
    return o.get(k, default) if isinstance(o, dict) else getattr(o, k, default)


def _tokens(meta: dict) -> dict[str, int] | None:
    raw = (meta or {}).get("mlflow.trace.tokenUsage")
    if not raw:
        return None
    try:
        u = json.loads(raw) if isinstance(raw, str) else raw
        return {k: int(u.get(k) or 0) for k in ("input_tokens", "output_tokens", "total_tokens")}
    except (ValueError, TypeError, AttributeError):
        return None


def _preview(meta: dict, key: str, fallback: Any = None) -> str:
    raw = (meta or {}).get(key)
    if raw is None:
        return str(fallback or "")[:300]
    try:
        v = json.loads(raw)
    except (ValueError, TypeError):
        return str(raw)[:300]
    if isinstance(v, dict):
        if isinstance(v.get("answer"), str):
            return v["answer"][:300]
        msgs = v.get("messages")
        if isinstance(msgs, list) and msgs:
            return str(msgs[-1].get("content", ""))[:300]
    return str(v)[:300]


def assessment_rows(info: Any) -> list[dict]:
    out = []
    for a in _g(info, "assessments") or []:
        src = _g(a, "source")
        fb, ex = _g(a, "feedback"), _g(a, "expectation")
        val = _g(fb or ex or a, "value")
        out.append({"id": _g(a, "assessment_id"), "name": _g(a, "name"), "value": _jsonable(val),
                    "kind": "expectation" if ex is not None else "feedback",
                    "source_type": str(_g(src, "source_type", "") or "").split(".")[-1],
                    "source_id": _g(src, "source_id"), "rationale": _g(a, "rationale"),
                    "time_ms": _g(a, "create_time_ms")})
    return out


def trace_row(info: Any) -> dict:
    """TraceInfo → list row (shape shared by the explorer, sessions and the issue inbox)."""
    meta = _g(info, "trace_metadata") or {}
    tags = _g(info, "tags") or {}
    state = str(_g(info, "state", "") or "").split(".")[-1].upper()
    assess = assessment_rows(info)
    fb = next((a for a in assess if a["name"] == FEEDBACK_NAME and a["kind"] == "feedback"), None)
    return {
        "trace_id": _g(info, "trace_id"), "time_ms": _g(info, "request_time"), "state": state,
        "ms": _g(info, "execution_duration"), "tokens": _tokens(meta),
        "question": _g(info, "request_preview") or _preview(meta, "mlflow.traceInputs"),
        "answer": _g(info, "response_preview") or _preview(meta, "mlflow.traceOutputs"),
        "user": meta.get("mlflow.trace.user"), "session": meta.get("mlflow.trace.session"),
        "agent_id": tags.get("agent_studio.agent_id"), "version": tags.get("agent_studio.version"),
        "channel": tags.get("agent_studio.channel"),
        "labels": {k[len(EDITABLE_TAG_PREFIX):]: v for k, v in tags.items() if k.startswith(EDITABLE_TAG_PREFIX)},
        "feedback": None if fb is None else {"value": fb["value"], "comment": fb["rationale"], "by": fb["source_id"]},
        "scores": {a["name"]: a["value"] for a in assess if a["kind"] == "feedback" and a["name"] != FEEDBACK_NAME},
        "expectations": {a["name"]: a["value"] for a in assess if a["kind"] == "expectation"},
    }


def _esc(v: str) -> str:
    return str(v).replace("'", "")


def server_filter(f: dict) -> str | None:
    """Filters the experiment trace store understands (attributes · tags · metadata, AND only)."""
    parts = []
    if f.get("since_h"):
        parts.append(f"attributes.timestamp_ms > {int((time.time() - float(f['since_h']) * 3600) * 1000)}")
    if f.get("status") in ("OK", "ERROR", "IN_PROGRESS"):
        parts.append(f"attributes.status = '{f['status']}'")
    if f.get("min_ms"):
        parts.append(f"attributes.execution_time_ms > {int(f['min_ms'])}")
    if f.get("user"):
        parts.append(f"metadata.`mlflow.trace.user` = '{_esc(f['user'])}'")
    if f.get("session"):
        parts.append(f"metadata.`mlflow.trace.session` = '{_esc(f['session'])}'")
    if f.get("channel"):
        parts.append(f"tags.`agent_studio.channel` = '{_esc(f['channel'])}'")
    if f.get("version"):
        parts.append(f"tags.`agent_studio.version` = '{_esc(f['version'])}'")
    if f.get("agent_id"):  # shared runtime trace location (UC) holds every agent → filter by the agent tag
        parts.append(f"tags.`agent_studio.agent_id` = '{_esc(f['agent_id'])}'")
    if f.get("tag") and "=" in f["tag"]:
        k, v = f["tag"].split("=", 1)
        parts.append(f"tags.`{EDITABLE_TAG_PREFIX}{_esc(k.strip())}` = '{_esc(v.strip())}'")
    return " AND ".join(parts) or None


def client_filter(rows: list[dict], f: dict) -> list[dict]:
    """Filters the store cannot do: feedback · tokens · free text · hide evaluation replays."""
    out = []
    for r in rows:
        fb = (r.get("feedback") or {}).get("value")
        if f.get("feedback") == "down" and fb is not False:
            continue
        if f.get("feedback") == "up" and fb is not True:
            continue
        if f.get("feedback") == "none" and fb is not None:
            continue
        if f.get("min_tokens") and ((r.get("tokens") or {}).get("total_tokens") or 0) < int(f["min_tokens"]):
            continue
        if f.get("q") and f["q"].lower() not in f"{r.get('question')} {r.get('answer')}".lower():
            continue
        if f.get("channel") and r.get("channel") != f["channel"]:
            continue
        if not f.get("channel") and not f.get("include_eval") and r.get("channel") == "eval":
            continue
        out.append(r)
    return out


def span_tree(trace: Any, *, max_spans: int = 400, max_chars: int = 2000) -> list[dict]:
    """Spans in start order with depth · offset · duration · token usage · retrieved documents."""
    spans = list(getattr(getattr(trace, "data", None), "spans", None) or [])[:max_spans]
    if not spans:
        return []
    t0 = min((s.start_time_ns for s in spans if getattr(s, "start_time_ns", None) is not None), default=0)
    by_id = {s.span_id: s for s in spans}
    depth_cache: dict[str, int] = {}

    def depth(s) -> int:
        if s.span_id in depth_cache:
            return depth_cache[s.span_id]
        p = by_id.get(getattr(s, "parent_id", None))
        d = 0 if p is None else depth(p) + 1
        depth_cache[s.span_id] = d
        return d

    def clip(v):
        if v is None:
            return None
        s = v if isinstance(v, str) else json.dumps(_jsonable(v), ensure_ascii=False, default=str)
        return s[:max_chars] + ("…" if len(s) > max_chars else "")

    out = []
    for s in sorted(spans, key=lambda x: x.start_time_ns or 0):
        attrs = getattr(s, "attributes", None) or {}
        typ = str(getattr(s, "span_type", "") or "")
        docs = None
        if typ == "RETRIEVER" and isinstance(getattr(s, "outputs", None), list):
            docs = [{"id": (d.get("id") if isinstance(d, dict) else None),
                     "uri": ((d.get("metadata") or {}).get("doc_uri") if isinstance(d, dict) else None),
                     "text": str(d.get("page_content") if isinstance(d, dict) else d)[:400]} for d in s.outputs[:10]]
        usage = attrs.get("mlflow.chat.tokenUsage")
        if isinstance(usage, str):
            try:
                usage = json.loads(usage)
            except ValueError:
                usage = None
        end = getattr(s, "end_time_ns", None)
        out.append({"id": s.span_id, "parent": getattr(s, "parent_id", None), "depth": depth(s), "name": s.name,
                    "type": typ, "start_ms": round((s.start_time_ns - t0) / 1e6, 1),
                    "ms": round((end - s.start_time_ns) / 1e6, 1) if end else None,
                    "status": str(getattr(getattr(s, "status", None), "status_code", "") or "").split(".")[-1],
                    "inputs": clip(getattr(s, "inputs", None)), "outputs": clip(getattr(s, "outputs", None)),
                    "tokens": usage if isinstance(usage, dict) else None, "documents": docs})
    return out


def group_sessions(rows: list[dict]) -> list[dict]:
    g: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("session"):
            g[r["session"]].append(r)
    out = []
    for sid, rs in g.items():
        rs.sort(key=lambda r: r.get("time_ms") or 0)
        fbs = [(r.get("feedback") or {}).get("value") for r in rs]
        out.append({"session": sid, "turns": len(rs), "user": rs[0].get("user"), "first_ms": rs[0].get("time_ms"),
                    "last_ms": rs[-1].get("time_ms"), "first_question": rs[0].get("question"),
                    "errors": sum(r.get("state") == "ERROR" for r in rs),
                    "thumbs_down": sum(v is False for v in fbs), "thumbs_up": sum(v is True for v in fbs),
                    "total_ms": sum(r.get("ms") or 0 for r in rs)})
    out.sort(key=lambda s: s["last_ms"] or 0, reverse=True)
    return out


def usage_summary(rows: list[dict]) -> dict:
    ms = sorted(r["ms"] for r in rows if r.get("ms"))
    by_day: dict[str, dict] = defaultdict(lambda: {"traces": 0, "errors": 0, "tokens": 0, "down": 0, "up": 0})
    users: dict[str, int] = defaultdict(int)
    for r in rows:
        day = time.strftime("%Y-%m-%d", time.gmtime((r.get("time_ms") or 0) / 1000))
        d = by_day[day]
        d["traces"] += 1
        d["errors"] += r.get("state") == "ERROR"
        d["tokens"] += (r.get("tokens") or {}).get("total_tokens") or 0
        fb = (r.get("feedback") or {}).get("value")
        d["down"] += fb is False
        d["up"] += fb is True
        if r.get("user"):
            users[r["user"]] += 1
    n = len(rows)
    return {
        "traces": n, "errors": sum(r.get("state") == "ERROR" for r in rows),
        "error_rate": round(sum(r.get("state") == "ERROR" for r in rows) / n, 4) if n else 0,
        "tokens": sum((r.get("tokens") or {}).get("total_tokens") or 0 for r in rows),
        "avg_ms": round(statistics.mean(ms)) if ms else None,
        "p90_ms": ms[min(len(ms) - 1, int(len(ms) * 0.9))] if ms else None,
        "sessions": len({r["session"] for r in rows if r.get("session")}), "users": len(users),
        "top_users": sorted(({"user": u, "traces": c} for u, c in users.items()), key=lambda x: -x["traces"])[:5],
        "thumbs_up": sum(d["up"] for d in by_day.values()), "thumbs_down": sum(d["down"] for d in by_day.values()),
        "by_day": [{"day": k, **v} for k, v in sorted(by_day.items())],
    }


# ═══════════════════════════════════════════════════════════════════════════════
# Access + cached search
# ═══════════════════════════════════════════════════════════════════════════════
def host() -> str:
    h = os.environ.get("DATABRICKS_HOST", "")
    return h if h.startswith("http") or not h else f"https://{h}"


def experiment_url(experiment_id: str | None, trace_id: str | None = None) -> str | None:
    if not experiment_id:
        return None
    base = f"{host()}/ml/experiments/{experiment_id}/traces"
    return f"{base}?selectedEvaluationId={trace_id}" if trace_id else base


_APP_EXP: dict[str, tuple[float, str | None]] = {}


async def _app_experiment(app_name: str) -> str | None:
    """Code app → its trace experiment id (app resource ``experiment`` or env), cached 5 min."""
    hit = _APP_EXP.get(app_name)
    if hit and time.time() - hit[0] < 300:
        return hit[1]

    def go():
        from databricks.sdk import WorkspaceClient

        from backend.modules.authoring import _resolve_app, _resolve_experiment

        ref = _resolve_app(WorkspaceClient(), app_name).get("experiment_id")
        return _resolve_experiment(ref).get("id") if ref else None
    try:
        exp = await asyncio.to_thread(go)
    except Exception:  # noqa: BLE001
        exp = None
    _APP_EXP[app_name] = (time.time(), exp)
    return exp


def experiment_from(a: dict, pl: dict | None, v: dict | None) -> str | None:
    """에이전트 기록 실험 — 에이전트 행 → 게시 배치 → 게시본 compiled 순 (코드 방식 · 가져온 앱은 배치 · 버전에만 있음 — L-09, pure)."""
    return (a.get("experiment_id") or (pl or {}).get("experiment_id")
            or ((v or {}).get("compiled") or {}).get("experiment_id") or None)


async def observable_agent(x: Ctx, agent_id: str, *, roles=frozenset({"owners", "developers"})) -> tuple[dict, dict]:
    """(agent, project) when the caller is admin or an owner/developer of the agent's project."""
    async with get_state().engine.connect() as conn:
        try:
            a = await repo.get_agent(conn, agent_id)
        except Exception:  # noqa: BLE001 — malformed id
            a = None
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project(conn, a["project_key"])
        if not a.get("experiment_id"):
            try:
                from backend.modules.hub import hub_placement

                pl = await hub_placement(conn, a["id"])
                v = await repo.get_version(conn, pl["agent_version_id"]) if pl and pl.get("agent_version_id") else None
                exp = experiment_from(a, pl, v)
                app = ((v or {}).get("compiled") or {}).get("app_name")
                if not exp and app:  # 가져온 코드 앱 — 앱의 실험 리소스(MLflow experiment) · env 에서
                    exp = await _app_experiment(app)
                a = {**a, "experiment_id": exp, "code_app": app}
            except Exception:  # noqa: BLE001 — keep the 409 "not traced yet" path
                log.debug("experiment lookup failed", exc_info=True)
    if not (x.is_admin or project_roles(x, p) & set(roles)):
        raise forbidden("과제 오너 · 개발자만 볼 수 있습니다")
    return a, p


async def observable_agents(x: Ctx) -> list[dict]:
    async with get_state().engine.connect() as conn:
        ps = await repo.list_projects(conn)
        mine = [p for p in ps if x.is_admin or project_roles(x, p) & {"owners", "developers"}]
        agents = await repo.list_agents(conn, [p["id"] for p in mine]) if mine else []
    return [{"id": str(a["id"]), "name": a["name"], "display_name": a["display_name"], "project_key": a["project_key"],
             "experiment_id": a.get("experiment_id"), "hub_status": a.get("hub_status")} for a in agents]


_CACHE: dict[tuple, tuple[float, Any]] = {}
CACHE_S = 15.0


async def search_rows(experiment_id: str, f: dict, *, limit: int = 200, fresh: bool = False) -> list[dict]:
    key = (experiment_id, json.dumps({k: v for k, v in f.items() if k not in ("q", "feedback", "min_tokens",
                                                                             "include_eval")}, sort_keys=True), limit)
    hit = _CACHE.get(key)
    if hit and not fresh and time.time() - hit[0] < CACHE_S:
        rows = hit[1]
    else:
        out, token = [], None
        try:
            while len(out) < limit:
                infos, token = await asyncio.to_thread(GW.search, experiment_id, filter_string=server_filter(f),
                                                       max_results=min(100, limit - len(out)), page_token=token)
                out.extend(trace_row(i) for i in infos)
                if not token or not infos:
                    break
        except Problem:
            raise
        except Exception as e:  # noqa: BLE001
            raise Problem(502, "TRACE_SEARCH_FAILED", "트레이스를 찾지 못했습니다",
                          f"{type(e).__name__}: {str(e)[:300]}") from e
        rows = out
        _CACHE[key] = (time.time(), rows)
        if len(_CACHE) > 200:
            _CACHE.pop(next(iter(_CACHE)))
    return client_filter(rows, f)


def trace_sources(a: dict) -> list[tuple[str, dict]]:
    """Where an agent's traces live → [(experiment id, extra filter)].

    Decision 2026-12-11 (traces in UC): the runtime experiment bound to the UC trace location
    (``AS_TRACE_EXPERIMENT_ID``) holds every agent, told apart by ``agent_studio.agent_id``. Until the switch — and
    for older traces after it — the agent's own experiment is read too."""
    out: list[tuple[str, dict]] = []
    rt = os.environ.get("AS_TRACE_EXPERIMENT_ID", "").strip()
    if rt:
        out.append((rt, {"agent_id": str(a["id"])}))
    if a.get("experiment_id") and a["experiment_id"] != rt:
        out.append((a["experiment_id"], {}))
    return out


async def search_agent_rows(a: dict, f: dict, *, limit: int = 200, fresh: bool = False) -> list[dict]:
    """``search_rows`` over every trace source of the agent, newest first, de-duplicated by trace id."""
    srcs = trace_sources(a)
    if not srcs:
        _need_experiment(a)
    if len(srcs) == 1:
        exp, extra = srcs[0]
        return await search_rows(exp, {**f, **extra}, limit=limit, fresh=fresh)
    parts = await asyncio.gather(*(search_rows(exp, {**f, **extra}, limit=limit, fresh=fresh) for exp, extra in srcs))
    seen, rows = set(), []
    for r in sorted((r for p in parts for r in p), key=lambda r: -(r.get("time_ms") or 0)):
        if r.get("trace_id") in seen:
            continue
        seen.add(r.get("trace_id"))
        rows.append(r)
    return rows[:limit]


def _need_experiment(a: dict) -> str:
    if not a.get("experiment_id"):
        if a.get("code_app"):  # L-09: 게시된 코드 에이전트인데 앱에 기록 실험이 연결되지 않음
            raise Problem(409, "CODE_APP_NO_EXPERIMENT", "코드 에이전트 앱에 기록 실험이 연결되지 않았습니다",
                          f"앱 {a['code_app']} 에 MLflow 실험 리소스(또는 MLFLOW_EXPERIMENT_ID)를 연결하면 기록이 보입니다")
        raise Problem(409, "NOT_TRACED_YET", "아직 게시되지 않아 기록이 없습니다", "에이전트를 게시하면 추적이 켜집니다")
    return a["experiment_id"]


# ═══════════════════════════════════════════════════════════════════════════════
# Routes
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/agents", operation_id="observe_agents")
async def agents(x: Ctx = Depends(ctx)):
    return {"items": await observable_agents(x)}


@router.get("/agents/{agent_id}/traces", operation_id="observe_traces")
async def traces(agent_id: str, since_h: float | None = 168, status: str | None = None, min_ms: int | None = None,
                 min_tokens: int | None = None, user: str | None = None, session: str | None = None,
                 feedback: str | None = None, tag: str | None = None, channel: str | None = None,
                 version: str | None = None, q: str | None = None, include_eval: bool = False,
                 limit: int = Query(100, ge=1, le=500), x: Ctx = Depends(ctx)):
    a, _ = await observable_agent(x, agent_id)
    exp = _need_experiment(a)
    f = {k: v for k, v in dict(since_h=since_h, status=status, min_ms=min_ms, min_tokens=min_tokens, user=user,
                               session=session, feedback=feedback, tag=tag, channel=channel, version=version, q=q,
                               include_eval=include_eval).items() if v not in (None, "")}
    rows = await search_agent_rows(a, f, limit=limit)
    return {"agent": {k: a[k] for k in ("name", "display_name", "project_key", "experiment_id")},
            "filters": f, "items": rows, "experiment_url": experiment_url(exp)}


async def read_trace(x: Ctx, trace_id: str, agent_id: str | None = None) -> tuple[Any, dict]:
    """Trace + the agent it belongs to, after the caller's access check (agent tag must match)."""
    try:
        t = await asyncio.to_thread(GW.get_trace, trace_id)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "TRACE_READ_FAILED", "트레이스를 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    if t is None:
        raise Problem(404, "TRACE_NOT_READY", "트레이스가 아직 기록되지 않았습니다 — 잠시 후 다시 시도하세요")
    tag_agent = (t.info.tags or {}).get("agent_studio.agent_id")
    if agent_id and tag_agent and tag_agent != agent_id:
        raise forbidden("다른 에이전트의 트레이스입니다")
    aid = tag_agent or agent_id
    if not aid:
        raise forbidden("플랫폼 에이전트의 트레이스가 아닙니다")
    try:
        a, _ = await observable_agent(x, aid)
    except Problem as e:
        user = (t.info.trace_metadata or {}).get("mlflow.trace.user") or ""
        if e.status == 403 and user.lower() == x.email.lower():  # own conversation
            async with get_state().engine.connect() as conn:
                a = await repo.get_agent(conn, aid)
        else:
            raise
    return t, a


@router.get("/traces/{trace_id}", operation_id="observe_trace")
async def trace_detail(trace_id: str, agent_id: str | None = None, x: Ctx = Depends(ctx)):
    t, a = await read_trace(x, trace_id, agent_id)
    row = trace_row(t.info)
    spans = span_tree(t)
    docs = [d for s in spans for d in (s.get("documents") or [])]
    return row | {"agent": {"id": str(a["id"]), "name": a["name"], "display_name": a["display_name"],
                            "project_key": a["project_key"]},
                  "assessments": assessment_rows(t.info), "spans": spans, "documents": docs,
                  "tags": {k: v for k, v in (t.info.tags or {}).items() if k.startswith("agent_studio.")},
                  "experiment_url": experiment_url(a.get("experiment_id"), trace_id)}


class TagIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    value: str = Field(max_length=200)


@router.put("/traces/{trace_id}/labels", operation_id="observe_set_label")
async def set_label(trace_id: str, body: TagIn, x: Ctx = Depends(ctx)):
    t, a = await read_trace(x, trace_id)
    await observable_agent(x, str(a["id"]))  # editing needs owner/developer even for own traces
    try:
        await asyncio.to_thread(GW.set_tag, trace_id, EDITABLE_TAG_PREFIX + body.key, body.value)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "TRACE_WRITE_FAILED", "태그를 저장하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="trace.label", target_type="trace", target_id=trace_id,
                           detail={"key": body.key, "value": body.value})
    _CACHE.clear()
    return {"ok": True, "trace_id": trace_id, "key": body.key, "value": body.value}


@router.get("/agents/{agent_id}/sessions", operation_id="observe_sessions")
async def sessions(agent_id: str, since_h: float = 168, x: Ctx = Depends(ctx)):
    a, _ = await observable_agent(x, agent_id)
    _need_experiment(a)
    rows = await search_agent_rows(a, {"since_h": since_h}, limit=500)
    return {"items": group_sessions(rows)}


@router.get("/agents/{agent_id}/sessions/{session_id}", operation_id="observe_session")
async def session_detail(agent_id: str, session_id: str, x: Ctx = Depends(ctx)):
    a, _ = await observable_agent(x, agent_id)
    _need_experiment(a)
    rows = await search_agent_rows(a, {"session": session_id, "include_eval": True}, limit=200)
    rows.sort(key=lambda r: r.get("time_ms") or 0)
    return {"session": session_id, "summary": (group_sessions(rows) or [None])[0], "turns": rows}


@router.get("/agents/{agent_id}/usage", operation_id="observe_usage")
async def usage(agent_id: str, days: int = Query(7, ge=1, le=90), x: Ctx = Depends(ctx)):
    a, _ = await observable_agent(x, agent_id)
    _need_experiment(a)
    rows = await search_agent_rows(a, {"since_h": days * 24}, limit=500)
    return {"days": days, **usage_summary(rows), "experiment_url": experiment_url(a.get("experiment_id"))}
