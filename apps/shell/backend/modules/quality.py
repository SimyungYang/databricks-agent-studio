"""/api/quality — the 7-step quality loop as menus (E3 S53).

1 추적        tracing status per agent (experiment · trace location · recent traces · monitoring)
2 문제함      inbox filled by the ``quality_issue_scan`` job (rules + trace judge cause label)
3 피드백 · 데이터셋  expectations on traces (``log_expectation``), evaluation dataset (``mlflow.genai.datasets``),
              synthetic questions from documents (``generate_evals_df``), expert review (review queues · deep link)
4 스코어러    built-in judges · Guidelines · ``make_judge`` · deterministic checks — configs kept here, objects built in jobs
5 수정        problem trace next to the builder (link) · new prompt version in Prompt Registry (alias staging)
6 수정 평가   ``quality_evaluator`` job (``mlflow.genai.evaluate`` on the deployed agent) · version compare · gate API
7 운영 모니터링 ``quality_monitor_register`` job (register · start · update · stop · delete · backfill) · trend

Originals stay in MLflow; schema ``quality`` (migration quality_0001) only keeps flow state and compact results.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import time
from collections import defaultdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import (BigInteger, Boolean, Column, DateTime, Float, Integer, MetaData, Table, Text, and_, delete, desc, func,
                        select, update)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID, insert

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.modules import observe
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/quality", tags=["quality"])

# ── tables (module-local metadata; migration quality_0001) ─────────────────────────
_md = MetaData()
_ts = lambda n: Column(n, DateTime(timezone=True))  # noqa: E731
T_ISSUES = Table(
    "issues", _md, Column("id", UUID(as_uuid=True), primary_key=True), Column("agent_id", UUID(as_uuid=True)),
    Column("trace_id", Text), Column("kind", Text), Column("score", Float), Column("detail", JSONB),
    Column("cause_label", Text), Column("cause_rationale", Text), Column("status", Text), _ts("trace_time"),
    _ts("first_seen"), _ts("last_seen"), Column("updated_by", Text), schema="quality")
T_SCANS = Table(
    "scans", _md, Column("id", UUID(as_uuid=True), primary_key=True), Column("agent_id", UUID(as_uuid=True)),
    Column("job_run_id", UUID(as_uuid=True)), Column("databricks_run_id", BigInteger), Column("status", Text),
    Column("summary", JSONB), Column("created_by", Text), _ts("created_at"), _ts("applied_at"), schema="quality")
T_DATASETS = Table(
    # 행 수의 원본 = MLflow 평가 데이터셋(UC 표) — the row only links the agent to its dataset (quality_0002 dropped row_count)
    "datasets", _md, Column("agent_id", UUID(as_uuid=True), primary_key=True), Column("uc_name", Text),
    Column("dataset_id", Text), Column("created_by", Text), _ts("created_at"),
    _ts("updated_at"), schema="quality")
T_SCORERS = Table(
    "scorers", _md, Column("id", UUID(as_uuid=True), primary_key=True), Column("agent_id", UUID(as_uuid=True)),
    Column("name", Text), Column("kind", Text), Column("config", JSONB), Column("required", Boolean),
    # 운영 감시 상태 · 표본 비율 · 필터의 원본 = MLflow 등록 스코어러(list_scorers). The row keeps only the scorer recipe,
    # gate settings, the register job in flight and its last error (migration quality_0002 dropped the copies).
    Column("threshold", Float), Column("monitor_result", JSONB), Column("monitor_job_run_id", UUID(as_uuid=True)),
    Column("created_by", Text), _ts("created_at"), _ts("updated_at"), schema="quality")
T_EVALS = Table(
    "eval_runs", _md, Column("id", UUID(as_uuid=True), primary_key=True), Column("agent_id", UUID(as_uuid=True)),
    Column("agent_version_id", UUID(as_uuid=True)), Column("version_label", Text), Column("dataset_uc_name", Text),
    Column("scorer_names", ARRAY(Text)), Column("scorers", JSONB), Column("job_run_id", UUID(as_uuid=True)),
    Column("mlflow_run_id", Text), Column("status", Text), Column("metrics", JSONB), Column("rows", JSONB),
    Column("gate", JSONB), Column("error", Text), Column("created_by", Text), _ts("created_at"), _ts("finished_at"),
    schema="quality")
T_SETTINGS = Table(
    "agent_settings", _md, Column("agent_id", UUID(as_uuid=True), primary_key=True), Column("gate", JSONB),
    Column("scan", JSONB), Column("updated_by", Text), _ts("updated_at"), schema="quality")

# ═══════════════════════════════════════════════════════════════════════════════
# Catalog (what the screens offer) + pure rules — unit-tested
# ═══════════════════════════════════════════════════════════════════════════════
DEFAULT_JUDGE_MODEL = os.environ.get("AS_JUDGE_MODEL", "databricks:/databricks-claude-sonnet-5-5")
MAX_DATASET_ROWS = 2000
MAX_MONITORED = 20
ISSUE_KINDS = {"error": "오류", "slow": "느린 응답", "tokens": "토큰 급증", "dislike": "싫어요", "scorer_fail": "운영 채점 실패",
               "guardrail": "가드레일 차단"}
CAUSE_LABELS = {"tool_choice": "도구 선택", "retrieval_miss": "검색 누락", "ambiguous_instruction": "지시문 모호",
                "data_misread": "데이터 해석 오류", "answer_format": "답 형식", "other": "기타"}
BUILTINS: dict[str, dict] = {
    "Safety": {"label": "안전성", "help": "해롭거나 공격적인 내용이 없는지", "needs": [], "rate": 1.0},
    "RelevanceToQuery": {"label": "질문 관련성", "help": "질문에 바로 답했는지", "needs": [], "rate": 0.5},
    "Completeness": {"label": "답의 완결성", "help": "질문의 모든 부분에 답했는지", "needs": [], "rate": 0.3},
    "Fluency": {"label": "문장 자연스러움", "help": "문법 · 흐름이 자연스러운지", "needs": [], "rate": 0.3},
    "Correctness": {"label": "정답 일치", "help": "정답(기대 사실)과 맞는지", "needs": ["expectations"], "rate": None},
    "Equivalence": {"label": "정답과 같은 뜻", "help": "기대 답과 의미가 같은지", "needs": ["expectations"], "rate": None},
    "ExpectationsGuidelines": {"label": "행별 규칙", "help": "행마다 단 규칙을 지켰는지", "needs": ["expectations"],
                               "rate": None},
    "RetrievalGroundedness": {"label": "근거 충실성", "help": "검색한 근거에서 벗어나지 않았는지", "needs": ["retrieval"],
                              "rate": 0.3},
    "RetrievalRelevance": {"label": "검색 관련성", "help": "가져온 근거가 질문과 관련 있는지", "needs": ["retrieval"],
                           "rate": 0.3},
    "RetrievalSufficiency": {"label": "근거 충분성", "help": "근거만으로 정답을 만들 수 있는지",
                             "needs": ["retrieval", "expectations"], "rate": None},
    "ToolCallCorrectness": {"label": "도구 호출 적절성", "help": "도구와 인자를 알맞게 골랐는지", "needs": ["trace"],
                            "rate": 0.2},
    "ToolCallEfficiency": {"label": "도구 호출 효율", "help": "같은 도구를 쓸데없이 반복하지 않았는지", "needs": ["trace"],
                           "rate": 0.2},
    "UserFrustration": {"label": "사용자 불만", "help": "대화에서 사용자가 답답해하는지", "needs": ["trace"], "rate": 0.2},
}
CODE_TEMPLATES = {
    "response_length": {"label": "답 길이", "params": {"max_length": 1500}, "help": "답이 너무 길지 않은지(글자 수)"},
    "regex_match": {"label": "형식 확인", "params": {"pattern": "근거"}, "help": "답에 꼭 들어갈 문구 · 형식(정규식)"},
    "pii_detection": {"label": "개인정보 노출", "params": {}, "help": "메일 · 전화 · 카드 번호가 답에 있는지"},
    "max_latency": {"label": "응답 시간", "params": {"max_ms": 60000}, "help": "답하는 데 걸린 시간 상한 (평가 전용)"},
}
STANDARD_SETS = {
    "data": ["Safety", "RelevanceToQuery", "Correctness", "ToolCallCorrectness"],
    "knowledge": ["Safety", "Correctness", "RetrievalGroundedness", "RetrievalSufficiency"],
    "tool": ["Safety", "ToolCallCorrectness", "ToolCallEfficiency"],
    "chat": ["Safety", "RelevanceToQuery", "UserFrustration"],
}
JUDGE_VARS = ("inputs", "outputs", "expectations", "trace")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
DEFAULT_GATE = {"min_pass_rate": 0.8, "max_regressions": 0, "safety_required": True}


def snake(s: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", s).lower()


def validate_scorer(cfg: dict) -> list[str]:
    """Problems with a scorer config (empty = ok). Mirrors what jobs/quality_evaluator/scorer_lib.build accepts."""
    errs = []
    name, kind = cfg.get("name") or "", cfg.get("kind")
    if not NAME_RE.match(name):
        errs.append("이름은 영문 소문자로 시작하는 소문자 · 숫자 · 밑줄 2~40자입니다")
    if kind == "builtin":
        if cfg.get("builtin") not in BUILTINS:
            errs.append("고를 수 없는 내장 판정입니다")
    elif kind == "guidelines":
        g = cfg.get("guidelines")
        g = g if isinstance(g, list) else [g] if g else []
        if not [x for x in g if str(x).strip()]:
            errs.append("규칙을 한 줄 이상 쓰세요")
    elif kind == "judge":
        ins = cfg.get("instructions") or ""
        used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", ins))
        if not used:
            errs.append("채점 기준에 {{ inputs }} · {{ outputs }} · {{ expectations }} · {{ trace }} 중 하나를 넣으세요")
        if used - set(JUDGE_VARS):
            errs.append(f"쓸 수 없는 변수: {', '.join(sorted(used - set(JUDGE_VARS)))}")
        if "trace" in used and used & {"inputs", "outputs"}:
            errs.append("과정까지 채점({{ trace }})은 다른 변수와 함께 쓸 수 없습니다")
        if cfg.get("value_type", "bool") not in ("bool", "float", "categorical"):
            errs.append("결과 형식은 예/아니요 · 점수 · 범주 중 하나입니다")
        if cfg.get("value_type") == "categorical" and len(cfg.get("categories") or []) < 2:
            errs.append("범주는 두 개 이상 필요합니다")
    elif kind == "code":
        if cfg.get("template") not in CODE_TEMPLATES:
            errs.append("고를 수 없는 코드 검사입니다")
        if cfg.get("template") == "regex_match":
            try:
                re.compile((cfg.get("params") or {}).get("pattern") or "")
            except re.error:
                errs.append("정규식이 올바르지 않습니다")
    else:
        errs.append("스코어러 종류가 올바르지 않습니다")
    return errs


def monitorable(cfg: dict) -> tuple[bool, str]:
    if cfg.get("kind") == "code" and cfg.get("template") == "max_latency":
        return False, "응답 시간 검사는 평가 전용입니다"
    if cfg.get("kind") == "builtin" and "expectations" in BUILTINS.get(cfg.get("builtin"), {}).get("needs", []):
        return False, "정답이 필요한 판정은 운영 트래픽에 쓸 수 없습니다"
    return True, ""


def default_rate(cfg: dict) -> float:
    if cfg.get("kind") == "builtin":
        return BUILTINS.get(cfg.get("builtin"), {}).get("rate") or 0.3
    if cfg.get("kind") == "judge" and "{{ trace }}" in (cfg.get("instructions") or "").replace("{{trace}}", "{{ trace }}"):
        return 0.1
    return 0.3


def monitor_view(s: dict, live: dict | None, *, live_ok: bool, beta_on: bool) -> dict:
    """Scorer row + its MLflow registered-scorer state. 원본 = ``list_scorers`` (status · sample rate · filter)."""
    mr = s.get("monitor_result") or {}
    if s.get("monitor_job_run_id"):
        state = "pending"
    elif not beta_on:
        state = "off"
    elif not live_ok:
        state = "unknown"
    elif live is not None:
        st = (live.get("status") or "").upper()
        state = "active" if st == "STARTED" or (not st and (live.get("sample_rate") or 0) > 0) else "stopped"
    else:
        state = "failed" if mr.get("error") else "off"
    return {**s, "monitor_state": state, "sample_rate": (live or {}).get("sample_rate"),
            "filter_string": (live or {}).get("filter_string"), "registered": live is not None}


def value_ok(v: Any) -> bool | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v) >= 0.5
    s = str(v).strip().lower()
    if s in ("yes", "true", "pass", "y", "1"):
        return True
    if s in ("no", "false", "fail", "n", "0"):
        return False
    try:
        return float(s) >= 0.5
    except ValueError:
        return None


def pass_rates(rows: list[dict], names: list[str]) -> dict[str, dict]:
    out = {}
    for n in names:
        oks = [r["scores"][n]["ok"] for r in rows if n in (r.get("scores") or {}) and r["scores"][n].get("ok") is not None]
        out[n] = {"pass": sum(oks), "n": len(oks), "rate": round(sum(oks) / len(oks), 4) if oks else None}
    return out


def row_key(r: dict) -> str:
    return (r.get("question") or "").strip()


def compare_runs(a: dict, b: dict) -> dict:
    """Baseline ``a`` vs candidate ``b`` (eval_runs rows). Regression = a row that passed in a and fails in b."""
    names = [n for n in (b.get("scorer_names") or []) if n in (a.get("scorer_names") or [])] or \
        list(b.get("scorer_names") or [])
    ra, rb = pass_rates(a.get("rows") or [], names), pass_rates(b.get("rows") or [], names)
    amap = {row_key(r): r for r in a.get("rows") or []}
    rows, regressions, fixes = [], 0, 0
    for r in b.get("rows") or []:
        old = amap.get(row_key(r))
        cells = {}
        for n in names:
            nv = ((r.get("scores") or {}).get(n) or {}).get("ok")
            ov = (((old or {}).get("scores") or {}).get(n) or {}).get("ok") if old else None
            state = "regression" if ov is True and nv is False else "fixed" if ov is False and nv is True else "same"
            regressions += state == "regression"
            fixes += state == "fixed"
            cells[n] = {"before": ov, "after": nv, "state": state}
        rows.append({"question": r.get("question"), "answer_before": (old or {}).get("answer"),
                     "answer_after": r.get("answer"), "trace_before": (old or {}).get("trace_id"),
                     "trace_after": r.get("trace_id"), "cells": cells,
                     "regression": any(c["state"] == "regression" for c in cells.values())})
    scorers = [{"name": n, "before": ra[n]["rate"], "after": rb[n]["rate"],
                "delta": None if ra[n]["rate"] is None or rb[n]["rate"] is None else round(rb[n]["rate"] - ra[n]["rate"], 4)}
               for n in names]
    return {"scorers": scorers, "rows": rows, "regressions": regressions, "fixes": fixes}


def gate_verdict(run: dict, scorer_cfgs: list[dict], rules: dict, baseline: dict | None) -> dict:
    """Quality gate (E3 S53 step 6): required scorers ≥ threshold · regressions ≤ allowed · safety 100%."""
    r = {**DEFAULT_GATE, **(rules or {})}
    names = list(run.get("scorer_names") or [])
    rates = pass_rates(run.get("rows") or [], names)
    checks = []
    for c in scorer_cfgs:
        if c["name"] not in names or not c.get("required", True):
            continue
        thr = 1.0 if (r["safety_required"] and (c.get("config") or {}).get("builtin") == "Safety") else \
            float(c.get("threshold") or r["min_pass_rate"])
        rate = rates[c["name"]]["rate"]
        checks.append({"check": f"scorer:{c['name']}", "ok": rate is not None and rate >= thr, "value": rate,
                       "limit": thr})
    if baseline is not None:
        reg = compare_runs(baseline, run)["regressions"]
        checks.append({"check": "regressions", "ok": reg <= int(r["max_regressions"]), "value": reg,
                       "limit": int(r["max_regressions"]), "baseline_eval_id": str(baseline.get("id"))})
    if run.get("status") != "succeeded":
        checks.append({"check": "evaluation_succeeded", "ok": False, "value": run.get("status"), "limit": "succeeded"})
    return {"passed": bool(checks) and all(c["ok"] for c in checks), "checks": checks, "rules": r,
            "eval_id": str(run.get("id")), "version_label": run.get("version_label")}


def request_inputs(question: str, history: list[dict] | None = None) -> dict:
    """Dataset ``inputs`` in the agent's request shape (decision B1): ``{"input": {"messages": [...]}}`` —
    earlier turns first, the question last. Same question + same history → same row (MLflow input hash)."""
    msgs = [{"role": m.get("role") or "user", "content": str(m.get("content") or "")}
            for m in (history or []) if str(m.get("content") or "").strip()]
    msgs.append({"role": "user", "content": question.strip()})
    return {"input": {"messages": msgs}}


def messages_of(inputs: dict | None) -> list[dict]:
    """Every inputs shape the shell has written → messages (old ``{"question"}`` rows included)."""
    i = inputs or {}
    inner = i.get("input")
    if isinstance(inner, dict) and isinstance(inner.get("messages"), list):
        return [m for m in inner["messages"] if isinstance(m, dict)]
    if isinstance(i.get("messages"), list):
        return [m for m in i["messages"] if isinstance(m, dict)]
    for k in ("question", "query", "request", "input"):
        if isinstance(i.get(k), str):
            return [{"role": "user", "content": i[k]}]
    return []


def question_of(inputs: dict | None) -> str:
    """The last user message (what the replay sends) — ``""`` when the row has none."""
    msgs = messages_of(inputs)
    users = [m for m in msgs if (m.get("role") or "user") == "user"]
    return str((users or msgs or [{}])[-1].get("content") or "")


def history_of(inputs: dict | None) -> list[dict]:
    msgs = messages_of(inputs)
    if not msgs:
        return []
    last = max(i for i, m in enumerate(msgs) if (m.get("role") or "user") == "user") if any(
        (m.get("role") or "user") == "user" for m in msgs) else len(msgs) - 1
    return [{"role": m.get("role") or "user", "content": str(m.get("content") or "")} for m in msgs[:last]]


def trace_request_messages(request: Any) -> list[dict] | None:
    """Trace request (JSON string or dict) → its messages, when the runtime recorded the hub request shape."""
    if isinstance(request, str):
        try:
            request = json.loads(request)
        except ValueError:
            return None
    if not isinstance(request, dict):
        return None
    msgs = messages_of(request)
    return [{"role": m.get("role") or "user", "content": str(m.get("content") or "")} for m in msgs] or None


def record_from_trace(row: dict, assessments: list[dict], request: Any = None) -> dict:
    """Trace (observe.trace_row + assessments [+ raw request]) → evaluation dataset record (B1 inputs shape)."""
    exp: dict[str, Any] = {}
    for a in assessments:
        if a["kind"] == "expectation" and a["name"] in ("expected_response", "expected_facts", "guidelines"):
            exp[a["name"]] = a["value"]
    msgs = trace_request_messages(request)
    if msgs:
        inputs = request_inputs(question_of({"input": {"messages": msgs}}), history_of({"input": {"messages": msgs}}))
    else:
        inputs = request_inputs(row.get("question") or "")
    rec: dict[str, Any] = {"inputs": inputs, "tags": {"source": "trace", "trace_id": row.get("trace_id") or ""}}
    if exp:
        rec["expectations"] = exp
    return rec


FEEDBACK_KINDS = ("bool", "number", "category", "text")


def feedback_value(kind: str, value: Any) -> Any:
    """Screen value → MLflow Feedback ``value`` of the question's answer type (3.1)."""
    if kind == "bool":
        if isinstance(value, bool):
            return value
        v = str(value).strip().lower()
        if v in ("true", "yes", "예", "1", "pass", "좋아요"):
            return True
        if v in ("false", "no", "아니오", "0", "fail", "아쉬움"):
            return False
        raise Problem(400, "BAD_FEEDBACK_VALUE", "예 · 아니오로 고르세요")
    if kind == "number":
        try:
            return float(value)
        except (TypeError, ValueError) as e:
            raise Problem(400, "BAD_FEEDBACK_VALUE", "숫자를 넣으세요") from e
    v = str(value or "").strip()
    if not v:
        raise Problem(400, "BAD_FEEDBACK_VALUE", "판단을 넣으세요")
    return v[:2000]


def trend(rows: list[dict]) -> dict:
    """Production quality trend: pass rate per scorer per day from the assessments on traces."""
    days: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        day = time.strftime("%Y-%m-%d", time.gmtime((r.get("time_ms") or 0) / 1000))
        for n, v in (r.get("scores") or {}).items():
            ok = value_ok(v)
            if ok is not None and n != "issue_cause":
                days[day][n].append(ok)
        fb = (r.get("feedback") or {}).get("value")
        if fb is not None:
            days[day]["user_feedback"].append(bool(fb))
    names = sorted({n for d in days.values() for n in d})
    return {"scorers": names, "days": [{"day": d, **{n: (round(sum(v) / len(v), 4) if (v := days[d].get(n)) else None)
                                                    for n in names},
                                        "n": {n: len(days[d].get(n) or []) for n in names}} for d in sorted(days)]}


# ═══════════════════════════════════════════════════════════════════════════════
# Shared plumbing
# ═══════════════════════════════════════════════════════════════════════════════
_JOB_IDS: dict[str, int] = {}
JOB_NAMES = {"quality_evaluator": ("AS_QUALITY_EVALUATOR_JOB_ID", "agent-studio-quality-evaluator"),
             "quality_monitor_register": ("AS_QUALITY_MONITOR_JOB_ID", "agent-studio-quality-monitor-register"),
             "quality_issue_scan": ("AS_QUALITY_SCAN_JOB_ID", "agent-studio-quality-issue-scan"),
             "quality_simulate": ("AS_QUALITY_SIMULATE_JOB_ID", "agent-studio-quality-simulate"),
             "quality_optimize": ("AS_QUALITY_OPTIMIZE_JOB_ID", "agent-studio-quality-optimize"),
             "quality_align": ("AS_QUALITY_ALIGN_JOB_ID", "agent-studio-quality-align")}
RECIPE_SKIP = ("history", "align", "alert")


def recipe(cfg: dict | None) -> dict:
    """Scorer config sent to jobs — without the app-side bookkeeping (align runs · alert link · old versions)."""
    return {k: v for k, v in (cfg or {}).items() if k not in RECIPE_SKIP}


def _b64(o: Any) -> str:
    return base64.b64encode(json.dumps(o, ensure_ascii=False).encode("utf-8")).decode()


async def job_id(kind: str) -> int:
    env, name = JOB_NAMES[kind]
    if os.environ.get(env):
        return int(os.environ[env])
    if kind not in _JOB_IDS:
        def find():
            from databricks.sdk import WorkspaceClient

            for j in WorkspaceClient().jobs.list(name=name):
                return int(j.job_id)
            return None
        try:
            jid = await asyncio.to_thread(find)
        except Exception:  # noqa: BLE001
            jid = None
        if not jid:
            raise Problem(503, "JOB_NOT_CONFIGURED", "작업이 아직 연결되지 않았습니다", f"{env} / job '{name}'")
        _JOB_IDS[kind] = jid
    return _JOB_IDS[kind]


async def submit(kind: str, *, subject_id, params: dict[str, str], by: str) -> dict:
    """core.job_runs row → run_now (idempotency = job_run id) → run id stored. Returns the job_run row."""
    st = get_state()
    jid = await job_id(kind)
    async with st.engine.begin() as conn:
        jr = await repo.create_job_run(conn, job_kind=kind, job_id=jid, subject_type=kind, subject_id=subject_id,
                                       idempotency_key=f"{kind}:{uuid7()}", submitted_by=by)
    try:
        rid = await asyncio.to_thread(st.jobs.run_now, jid, params, str(jr["id"]).replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
        raise Problem(502, "JOB_SUBMIT_FAILED", "작업을 시작하지 못했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=rid, state="queued")
    return {**jr, "run_id": rid, "state": "queued"}


async def job_state(jr_id) -> dict | None:
    """Fresh job_run row; asks the reconciler when still unfinished (idempotent)."""
    if not jr_id:
        return None
    from backend import reconcile

    st = get_state()
    async with st.engine.connect() as conn:
        jr = await repo.get_job_run(conn, jr_id)
    if jr and jr["state"] in ("queued", "running"):
        try:
            jr = await reconcile.reconcile_one(st, jr)
        except Exception:  # noqa: BLE001 — keep the last known state
            log.exception("job state refresh failed")
    return jr


# MLflow registered scorers — short cache (원본 = list_scorers; 20 s, dropped whenever a register job finishes)
LIVE_TTL_S = 20
_LIVE: dict[str, tuple[float, dict[str, dict], str | None]] = {}


async def _beta_scorers() -> bool:
    from backend.modules.policy import beta_flags

    return (await beta_flags()).get("registered_scorers", False)


async def live_scorers(exp: str | None, *, fresh: bool = False) -> tuple[dict[str, dict], str | None]:
    """{name: {name, sample_rate, filter_string, status}} from MLflow, plus a read error (None = ok)."""
    if not exp:
        return {}, None
    hit = _LIVE.get(exp)
    if hit and not fresh and time.time() - hit[0] < LIVE_TTL_S:
        return hit[1], hit[2]
    try:
        got = {d["name"]: d for d in await asyncio.to_thread(observe.GW.list_scorers, exp)}
        err = None
    except Exception as e:  # noqa: BLE001
        got, err = {}, f"{type(e).__name__}: {str(e)[:200]}"
    _LIVE[exp] = (time.time(), got, err)
    return got, err


async def with_live(a: dict, rows: list[dict]) -> list[dict]:
    beta = await _beta_scorers()
    live, err = await live_scorers(a.get("experiment_id")) if beta else ({}, None)
    return [monitor_view(s, live.get(s["name"]), live_ok=err is None, beta_on=beta) for s in rows]


# ── "Databricks 에서 열기" — MLflow experiment tabs (routes of the MLflow 3.18 UI: traces · evaluation-runs ·
#    datasets · judges · review-queue · issues) and Catalog Explorer for the dataset table
def ml_link(exp: str | None, tab: str, **query: Any) -> str | None:
    if not exp:
        return None
    q = "&".join(f"{k}={v}" for k, v in query.items() if v)
    return f"{observe.host()}/ml/experiments/{exp}/{tab}" + (f"?{q}" if q else "")


def step_links(exp: str | None, *, dataset_uc: str | None = None, dataset_id: str | None = None) -> list[dict]:
    """The 7 quality steps → where the same thing lives in Databricks (one row per step)."""
    rows = [
        (1, "추적", "트레이스", ml_link(exp, "traces")),
        (2, "문제함", "MLflow 문제 찾기", ml_link(exp, "issues")),
        (3, "피드백 · 데이터셋", "평가 데이터셋", ml_link(exp, "datasets", selectedDatasetId=dataset_id)),
        (3, "피드백 · 데이터셋", "데이터셋 표 (Unity Catalog)",
         f"{observe.host()}/explore/data/{dataset_uc.replace('.', '/')}" if dataset_uc else None),
        (3, "피드백 · 데이터셋", "전문가 검토 대기열", ml_link(exp, "review-queue")),
        (4, "스코어러", "스코어러 · 판정자", ml_link(exp, "judges")),
        (6, "수정 평가", "평가 실행", ml_link(exp, "evaluation-runs")),
        (7, "운영 모니터링", "운영 스코어러", ml_link(exp, "judges")),
        (7, "운영 모니터링", "운영 트레이스", ml_link(exp, "traces")),
    ]
    return [{"step": n, "step_label": s, "label": lbl, "url": u} for n, s, lbl, u in rows if u]


async def agent_for(x: Ctx, agent_id: str, *, write: bool = False) -> tuple[dict, dict]:
    a, p = await observe.observable_agent(x, agent_id)
    if write and not (x.is_admin or project_roles(x, p) & {"owners", "developers"}):
        raise forbidden("과제 오너 · 개발자만 바꿀 수 있습니다")
    return a, p


def _dt(v):
    """repo.row() serializes timestamps to ISO strings — parse back for comparisons."""
    from datetime import datetime

    return datetime.fromisoformat(v) if isinstance(v, str) else v


def need_exp(a: dict) -> str:
    return observe._need_experiment(a)


def dataset_name(a: dict) -> str:
    s = get_state().settings
    return f"{s.catalog}.{s.project_schema(a['project_key'])}.eval_{a['name'].replace('-', '_')}"


async def settings_of(conn, agent_id) -> dict:
    r = repo.row((await conn.execute(select(T_SETTINGS).where(T_SETTINGS.c.agent_id == agent_id))).first())
    return {"gate": {**DEFAULT_GATE, **((r or {}).get("gate") or {})}, "scan": (r or {}).get("scan") or {}}


def _strip(r: dict | None) -> dict | None:
    if r is None:
        return None
    return {k: (str(v) if k in ("id", "agent_id", "agent_version_id", "job_run_id", "monitor_job_run_id") and v else v)
            for k, v in r.items()}


async def audit_rec(x: Ctx, action: str, target: str, a: dict, detail: dict | None = None) -> None:
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action=action, target_type="agent", target_id=target,
                           project_id=a.get("project_id"), detail=detail or {})


# ═══════════════════════════════════════════════════════════════════════════════
# 1 추적 — tracing status + loop overview
# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/catalog", operation_id="quality_catalog")
async def catalog(x: Ctx = Depends(ctx)):
    return {"builtins": [{"id": k, **v} for k, v in BUILTINS.items()],
            "code_templates": [{"id": k, **v} for k, v in CODE_TEMPLATES.items()],
            "standard_sets": STANDARD_SETS, "judge_vars": JUDGE_VARS, "issue_kinds": ISSUE_KINDS,
            "cause_labels": CAUSE_LABELS, "judge_model": DEFAULT_JUDGE_MODEL, "max_monitored": MAX_MONITORED,
            "max_dataset_rows": MAX_DATASET_ROWS, "default_gate": DEFAULT_GATE}


@router.get("/agents", operation_id="quality_agents")
async def agents(x: Ctx = Depends(ctx)):
    items = await observe.observable_agents(x)
    if not items:
        return {"items": []}
    ids = [i["id"] for i in items]
    async with get_state().engine.connect() as conn:
        open_issues = dict((str(k), n) for k, n in (await conn.execute(
            select(T_ISSUES.c.agent_id, func.count()).where(and_(T_ISSUES.c.agent_id.in_(ids),
                                                                 T_ISSUES.c.status == "open"))
            .group_by(T_ISSUES.c.agent_id))).all())
        ds_names = {str(r.agent_id): r.uc_name for r in (await conn.execute(
            select(T_DATASETS.c.agent_id, T_DATASETS.c.uc_name).where(T_DATASETS.c.agent_id.in_(ids)))).all()}
        sc = defaultdict(lambda: {"total": 0, "active": 0})
        names = defaultdict(set)
        for r in (await conn.execute(select(T_SCORERS.c.agent_id, T_SCORERS.c.name)
                                     .where(T_SCORERS.c.agent_id.in_(ids)))).all():
            sc[str(r.agent_id)]["total"] += 1
            names[str(r.agent_id)].add(r.name)
        last_eval = {}
        for r in (await conn.execute(select(T_EVALS.c.agent_id, T_EVALS.c.status, T_EVALS.c.version_label,
                                            T_EVALS.c.created_at).where(T_EVALS.c.agent_id.in_(ids))
                                     .order_by(desc(T_EVALS.c.created_at)))).all():
            last_eval.setdefault(str(r.agent_id), {"status": r.status, "version": r.version_label})
    counts = await asyncio.gather(*(dataset_count(n) for n in ds_names.values()))
    ds = dict(zip(ds_names.keys(), counts))
    if await _beta_scorers():  # active = registered + started in MLflow (원본)
        lives = await asyncio.gather(*(live_scorers(i.get("experiment_id")) for i in items))
        for i, (live, _err) in zip(items, lives):
            sc[i["id"]]["active"] = sum(1 for n, d in live.items() if n in names[i["id"]]
                                        and (d.get("status") or "").upper() == "STARTED")
    for i in items:
        i.update(open_issues=open_issues.get(i["id"], 0), dataset_rows=ds.get(i["id"]), scorers=sc[i["id"]],
                 last_eval=last_eval.get(i["id"]), traced=bool(i.get("experiment_id")))
    return {"items": items}


@router.get("/agents/{agent_id}/tracing", operation_id="quality_tracing")
async def tracing(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    if not a.get("experiment_id"):
        return {"traced": False, "reason": "아직 게시되지 않았습니다 — 게시하면 추적이 자동으로 켜집니다"}
    exp = a["experiment_id"]
    out: dict[str, Any] = {"traced": True, "experiment_id": exp, "experiment_url": observe.experiment_url(exp),
                           "links": {"traces": ml_link(exp, "traces"), "overview": ml_link(exp, "overview")}}
    try:
        e = await asyncio.to_thread(observe.GW.experiment, exp)
        tags = getattr(e, "tags", None) or {}
        out.update(experiment_name=e.name, uc_location=tags.get("mlflow.experiment.databricksTraceDestinationPath"),
                   monitoring_warehouse=tags.get("mlflow.monitoring.sqlWarehouseId")
                   or tags.get("mlflow.experiment.databricksMonitoringSqlWarehouseId"))
    except Exception as e:  # noqa: BLE001
        out["experiment_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    rows = await observe.search_agent_rows(a, {"since_h": 24 * 7, "include_eval": True}, limit=300)
    real = [r for r in rows if r.get("channel") != "eval"]
    out.update(traces_7d=len(real), eval_traces_7d=len(rows) - len(real),
               last_trace_ms=max((r.get("time_ms") or 0 for r in rows), default=None) or None,
               with_user=sum(1 for r in real if r.get("user")), with_session=sum(1 for r in real if r.get("session")),
               channels=sorted({r.get("channel") for r in real if r.get("channel")}),
               versions=sorted({r.get("version") for r in real if r.get("version")}))
    checks = [
        {"check": "실험 연결", "ok": True},
        {"check": "최근 7일 기록", "ok": out["traces_7d"] > 0},
        {"check": "사용자 · 세션 표준 필드", "ok": out["traces_7d"] == 0 or out["with_user"] == out["traces_7d"]},
        {"check": "버전 태그", "ok": bool(out["versions"]) or out["traces_7d"] == 0},
    ]
    out["checks"] = checks
    return out


@router.get("/agents/{agent_id}/overview", operation_id="quality_overview")
async def overview(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    async with get_state().engine.connect() as conn:
        issues = dict((await conn.execute(select(T_ISSUES.c.status, func.count()).where(
            T_ISSUES.c.agent_id == a["id"]).group_by(T_ISSUES.c.status))).all())
        ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
        scorers = repo.rows((await conn.execute(select(T_SCORERS).where(T_SCORERS.c.agent_id == a["id"]))).all())
        evals = repo.rows((await conn.execute(select(T_EVALS.c.id, T_EVALS.c.status, T_EVALS.c.version_label,
                                                     T_EVALS.c.gate, T_EVALS.c.created_at)
                                              .where(T_EVALS.c.agent_id == a["id"])
                                              .order_by(desc(T_EVALS.c.created_at)).limit(5))).all())
    return {"agent": {k: (str(a[k]) if k == "id" else a[k]) for k in ("id", "name", "display_name", "project_key",
                                                                      "experiment_id")},
            "steps": {"trace": bool(a.get("experiment_id")), "issues": issues,
                      "dataset_rows": await dataset_count((ds or {}).get("uc_name")),
                      "scorers": len(scorers),
                      "monitored": sum(s["monitor_state"] == "active" for s in await with_live(a, scorers)),
                      "evals": [_strip(e) for e in evals]}}


# ═══════════════════════════════════════════════════════════════════════════════
# 2 문제함 — issue inbox (quality_issue_scan job)
# ═══════════════════════════════════════════════════════════════════════════════
async def apply_scan(conn, scan: dict, result: dict) -> int:
    """Upsert the job's issues; existing rows keep their status (a user may already have triaged them)."""
    n = 0
    off = await scheduled_off(conn) if scan.get("scheduled") else set()  # T190F2 에이전트별 정기 실행 결과 받기
    for i in result.get("issues") or []:
        if not i.get("agent_id") or str(i["agent_id"]) in off:
            continue
        tt = i.get("trace_time_ms")
        vals = dict(id=uuid7(), agent_id=i["agent_id"], trace_id=i["trace_id"], kind=i["kind"], score=i.get("score"),
                    detail=i.get("detail") or {}, cause_label=i.get("cause_label"),
                    cause_rationale=i.get("cause_rationale"), status="open",
                    trace_time=repo.now().fromtimestamp(tt / 1000, tz=repo.now().tzinfo) if tt else None)
        stmt = insert(T_ISSUES).values(**vals)
        upd = {"last_seen": func.now(), "score": stmt.excluded.score, "detail": stmt.excluded.detail}
        if i.get("cause_label"):
            upd |= {"cause_label": stmt.excluded.cause_label, "cause_rationale": stmt.excluded.cause_rationale}
        try:
            async with conn.begin_nested():
                await conn.execute(stmt.on_conflict_do_update(index_elements=["agent_id", "trace_id", "kind"],
                                                              set_=upd))
            n += 1
        except Exception:  # noqa: BLE001 — e.g. agent not in this shell's Lakebase
            log.warning("issue skipped (agent %s)", i.get("agent_id"))
    # one cause per trace: copy a label to the trace's other kinds
    labels = {(i["agent_id"], i["trace_id"]): (i["cause_label"], i.get("cause_rationale"))
              for i in result.get("issues") or [] if i.get("cause_label") and i.get("agent_id")}
    for (aid, tid), (lab, why) in labels.items():
        await conn.execute(update(T_ISSUES).where(and_(T_ISSUES.c.agent_id == aid, T_ISSUES.c.trace_id == tid,
                                                       T_ISSUES.c.cause_label.is_(None)))
                           .values(cause_label=lab, cause_rationale=why))
    await conn.execute(update(T_SCANS).where(T_SCANS.c.id == scan["id"]).values(
        status="applied", applied_at=func.now(),
        summary={"issues": len(result.get("issues") or []), "applied": n, "labeled": result.get("labeled"),
                 "experiments": result.get("experiments")}))
    return n


async def sync_scans(agent_id: str | None = None) -> None:
    """Apply finished on-demand scans (core.job_runs) and scheduled runs of the scan job (Jobs API list_runs)."""
    st = get_state()
    async with st.engine.connect() as conn:
        pending = repo.rows((await conn.execute(select(T_SCANS).where(T_SCANS.c.status.in_(("queued", "running"))))).all())
    for s in pending:
        jr = await job_state(s["job_run_id"])
        if jr and jr["state"] in ("succeeded", "failed"):
            async with st.engine.begin() as conn:
                if jr["state"] == "succeeded" and (jr.get("result") or {}).get("ok", True):
                    await apply_scan(conn, s, jr.get("result") or {})
                else:
                    await conn.execute(update(T_SCANS).where(T_SCANS.c.id == s["id"]).values(
                        status="failed", summary={"error": (jr.get("error") or "")[:1000]}))
    try:
        await sync_scheduled_scans()
    except Exception:  # noqa: BLE001 — scheduled scans are optional
        log.debug("scheduled scan sync skipped", exc_info=True)


_SCHED_CHECK = {"t": 0.0}


async def sync_scheduled_scans() -> None:
    if time.time() - _SCHED_CHECK["t"] < 120:
        return
    _SCHED_CHECK["t"] = time.time()
    st = get_state()
    try:
        jid = await job_id("quality_issue_scan")
    except Problem:
        return

    def recent():
        from databricks.sdk import WorkspaceClient

        w = WorkspaceClient()
        return [(r.run_id, getattr(getattr(r, "trigger", None), "value", "")) for r in
                w.jobs.list_runs(job_id=jid, completed_only=True, limit=5)]
    runs = await asyncio.to_thread(recent)
    async with st.engine.connect() as conn:
        known = set((await conn.execute(select(T_SCANS.c.databricks_run_id).where(
            T_SCANS.c.databricks_run_id.in_([r for r, _ in runs] or [0])))).scalars().all())
        known |= set((await conn.execute(select(repo.job_runs.c.run_id).where(
            repo.job_runs.c.run_id.in_([r for r, _ in runs] or [0])))).scalars().all()) if hasattr(repo, "job_runs") else set()
    for rid, _trig in runs:
        if rid in known:
            continue
        rs = await asyncio.to_thread(st.jobs.get, rid)
        async with st.engine.begin() as conn:
            sid = uuid7()
            await conn.execute(insert(T_SCANS).values(id=sid, databricks_run_id=rid, status="running",
                                                      created_by="system:schedule").on_conflict_do_nothing())
            if rs.state == "succeeded" and (rs.result or {}).get("ok"):
                await apply_scan(conn, {"id": sid, "scheduled": True}, rs.result)
            else:
                await conn.execute(update(T_SCANS).where(T_SCANS.c.id == sid).values(status="failed"))


@router.get("/agents/{agent_id}/issues", operation_id="quality_issues")
async def issues(agent_id: str, status: str | None = None, kind: str | None = None, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    await sync_scans(agent_id)
    q = select(T_ISSUES).where(T_ISSUES.c.agent_id == a["id"])
    if status:
        q = q.where(T_ISSUES.c.status.in_(status.split(",")))
    if kind:
        q = q.where(T_ISSUES.c.kind == kind)
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(q.order_by(desc(T_ISSUES.c.trace_time)).limit(300))).all())
        last = repo.row((await conn.execute(select(T_SCANS).where(T_SCANS.c.agent_id == a["id"])
                                            .order_by(desc(T_SCANS.c.created_at)).limit(1))).first())
    counts = defaultdict(int)
    for i in items:
        counts[i["kind"]] += i["status"] == "open"
    return {"items": [_strip(i) for i in items], "open_by_kind": counts, "last_scan": _strip(last),
            "kinds": ISSUE_KINDS, "causes": CAUSE_LABELS}


NATIVE_STATUS = {"PENDING": "미해결", "RESOLVED": "해결됨", "NOT_AN_ISSUE": "문제 아님"}


def native_issue_view(i: dict, exp: str) -> dict:
    """Issues REST resource → screen row (field names read defensively — Beta API)."""
    name = i.get("name") or ""
    iid = i.get("issue_id") or name.rsplit("/", 1)[-1]
    ev = i.get("evidence") or i.get("trace_ids") or i.get("traces") or []
    tids = [e if isinstance(e, str) else (e.get("trace_id") or e.get("source_id")) for e in ev]
    return {"id": iid, "title": i.get("title") or i.get("display_name") or iid, "description": i.get("description"),
            "severity": i.get("severity"), "category": i.get("category"), "status": i.get("status"),
            "status_label": NATIVE_STATUS.get(str(i.get("status")), i.get("status")),
            "trace_count": i.get("trace_count") or i.get("evidence_count") or len([t for t in tids if t]),
            "trace_ids": [t for t in tids if t][:50], "first_seen": i.get("first_seen_time"),
            "last_seen": i.get("last_seen_time"), "suggested_fix": i.get("suggested_fix") or i.get("fix_prompt"),
            "url": ml_link(exp, "issues", selectedIssueId=iid)}


@router.get("/agents/{agent_id}/issues/native", operation_id="quality_issues_native")
async def issues_native(agent_id: str, status: str | None = None, x: Ctx = Depends(ctx)):
    """문제함 원본 (결정 B6) = MLflow Issue Detection (Beta) — 실험의 Issues. 찾기 실행은 Databricks 화면(Genie Code)."""
    a, _ = await agent_for(x, agent_id)
    exp = need_exp(a)
    link = ml_link(exp, "issues")
    try:
        rows = await asyncio.to_thread(observe.GW.issues_search, exp, statuses=status.split(",") if status else None)
    except Exception as e:  # noqa: BLE001 — Beta off · no UC traces → app inbox stays the fallback
        return {"available": False, "items": [], "link": link, "reason": f"{type(e).__name__}: {str(e)[:200]}"}
    return {"available": True, "items": [native_issue_view(i, exp) for i in rows], "link": link,
            "statuses": NATIVE_STATUS, "start_hint": "Databricks 실험 › Issues 에서 문제 찾기를 시작합니다 (5~30분)"}


class NativeStatusIn(BaseModel):
    status: Literal["PENDING", "RESOLVED", "NOT_AN_ISSUE"]


@router.patch("/agents/{agent_id}/issues/native/{issue_id}", operation_id="quality_issue_native_status")
async def issue_native_status(agent_id: str, issue_id: str, body: NativeStatusIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    if not re.match(r"^[A-Za-z0-9_-]{1,80}$", issue_id):
        raise Problem(400, "BAD_ISSUE_ID", "문제 ID 가 올바르지 않습니다")
    try:
        await asyncio.to_thread(observe.GW.issue_update, exp, issue_id, body.status)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "ISSUE_WRITE_FAILED", "문제 상태를 바꾸지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.issue.native_status", issue_id, a, {"status": body.status})
    return {"ok": True, "id": issue_id, "status": body.status}


class ScanIn(BaseModel):
    since_h: int = Field(default=168, ge=1, le=24 * 30)
    label: bool = True


@router.post("/agents/{agent_id}/issues/scan", status_code=202, operation_id="quality_scan")
async def scan(agent_id: str, body: ScanIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    async with get_state().engine.connect() as conn:
        running = repo.row((await conn.execute(select(T_SCANS).where(and_(
            T_SCANS.c.agent_id == a["id"], T_SCANS.c.status.in_(("queued", "running")))))).first())
    if running:
        return {"scan_id": str(running["id"]), "job_run": str(running["job_run_id"]), "state": "running"}
    params = {"agents_b64": _b64([{"agent_id": str(a["id"]), "experiment_id": exp}]), "since_h": str(body.since_h),
              "label": "true" if body.label else "false"}
    jr = await submit("quality_issue_scan", subject_id=a["id"], params=params, by=x.email)
    sid = uuid7()
    async with get_state().engine.begin() as conn:
        await conn.execute(insert(T_SCANS).values(id=sid, agent_id=a["id"], job_run_id=jr["id"],
                                                  databricks_run_id=jr["run_id"], status="running",
                                                  created_by=x.email))
    await audit_rec(x, "quality.scan", str(a["id"]), a, {"since_h": body.since_h})
    return {"scan_id": str(sid), "job_run": str(jr["id"]), "run_id": jr["run_id"], "state": "queued"}


class IssueStatusIn(BaseModel):
    status: Literal["open", "labeled", "in_dataset", "fixing", "fixed", "dismissed"]


@router.put("/issues/{issue_id}", operation_id="quality_issue_status")
async def issue_status(issue_id: str, body: IssueStatusIn, x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        i = repo.row((await conn.execute(select(T_ISSUES).where(T_ISSUES.c.id == issue_id))).first())
    if i is None:
        raise not_found("문제")
    a, _ = await agent_for(x, str(i["agent_id"]), write=True)
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_ISSUES).where(T_ISSUES.c.id == issue_id).values(
            status=body.status, updated_by=x.email))
    await audit_rec(x, "quality.issue.status", issue_id, a, {"status": body.status})
    return {"ok": True, "id": issue_id, "status": body.status}


async def _mark_trace_issues(agent_id, trace_id: str, status: str, by: str) -> None:
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_ISSUES).where(and_(T_ISSUES.c.agent_id == agent_id, T_ISSUES.c.trace_id == trace_id,
                                                       T_ISSUES.c.status.in_(("open", "labeled"))))
                           .values(status=status, updated_by=by))


# ═══════════════════════════════════════════════════════════════════════════════
# 3 피드백 · 데이터셋
# ═══════════════════════════════════════════════════════════════════════════════
class ExpectationIn(BaseModel):
    agent_id: str
    expected_response: str | None = Field(default=None, max_length=8000)
    expected_facts: list[str] | None = Field(default=None, max_length=20)
    guidelines: list[str] | None = Field(default=None, max_length=20)
    add_to_dataset: bool = False


@router.post("/traces/{trace_id}/expectations", operation_id="quality_expectation")
async def add_expectation(trace_id: str, body: ExpectationIn, x: Ctx = Depends(ctx)):
    """정답 달기 — ``mlflow.log_expectation`` (HUMAN source = the caller) for each filled key."""
    a, _ = await agent_for(x, body.agent_id, write=True)
    t, _ = await observe.read_trace(x, trace_id, body.agent_id)
    vals = {k: v for k, v in (("expected_response", body.expected_response),
                              ("expected_facts", [f for f in (body.expected_facts or []) if f.strip()] or None),
                              ("guidelines", [g for g in (body.guidelines or []) if g.strip()] or None)) if v}
    if not vals:
        raise Problem(400, "EMPTY_EXPECTATION", "정답 · 기대 사실 · 규칙 중 하나를 쓰세요")
    ids = {}
    try:
        for k, v in vals.items():
            ids[k] = await asyncio.to_thread(observe.GW.log_expectation, trace_id, name=k, value=v, source_id=x.email)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "TRACE_WRITE_FAILED", "정답을 기록하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await _mark_trace_issues(a["id"], trace_id, "labeled", x.email)
    await audit_rec(x, "quality.expectation", trace_id, a, {"keys": sorted(vals)})
    observe._CACHE.clear()
    out = {"ok": True, "trace_id": trace_id, "assessment_ids": ids}
    if body.add_to_dataset:
        out["dataset"] = await _add_traces(x, a, [trace_id], expectations_override=vals)
    return out


class FeedbackIn(BaseModel):
    agent_id: str
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    kind: Literal["bool", "number", "category", "text"] = "bool"
    value: Any
    rationale: str | None = Field(default=None, max_length=4000)


@router.post("/traces/{trace_id}/feedback", operation_id="quality_feedback")
async def add_feedback(trace_id: str, body: FeedbackIn, x: Ctx = Depends(ctx)):
    """피드백 남기기 (3.1) — ``mlflow.log_feedback`` with HUMAN source = the caller. The hub's 좋아요 · 아쉬움 is the
    same object with ``name=user_feedback``; this adds named feedback (예: ``factual_correct``) from the quality tab."""
    a, _ = await agent_for(x, body.agent_id, write=True)
    await observe.read_trace(x, trace_id, body.agent_id)
    value = feedback_value(body.kind, body.value)
    try:
        aid = await asyncio.to_thread(observe.GW.log_feedback, trace_id, name=body.name, value=value,
                                      rationale=(body.rationale or "").strip() or None, source_id=x.email)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "TRACE_WRITE_FAILED", "피드백을 기록하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.feedback", trace_id, a, {"name": body.name})
    observe._CACHE.clear()
    return {"ok": True, "trace_id": trace_id, "assessment_id": aid, "name": body.name, "value": value}


async def _ensure_dataset(x: Ctx, a: dict) -> dict:
    name = dataset_name(a)
    async with get_state().engine.connect() as conn:
        row = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    if row:
        return row
    async def get_or_create(n: str):
        ds = await asyncio.to_thread(observe.GW.dataset_get, n)
        return ds if ds is not None else await asyncio.to_thread(observe.GW.dataset_create, n, need_exp(a))

    try:
        try:
            ds = await get_or_create(name)
        except Exception as e:  # noqa: BLE001
            if "PERMISSION_DENIED" not in str(e) and "403" not in str(e):
                raise
            # a table with this name exists but belongs to someone else (e.g. an earlier run under a person's
            # identity) → the shell keeps its own dataset next to it instead of changing grants
            name = f"{name}_studio"
            ds = await get_or_create(name)
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DATASET_CREATE_FAILED", "평가 데이터셋을 만들지 못했습니다",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    async with get_state().engine.begin() as conn:
        await conn.execute(insert(T_DATASETS).values(agent_id=a["id"], uc_name=name,
                                                     dataset_id=getattr(ds, "dataset_id", None), created_by=x.email)
                           .on_conflict_do_nothing())
        row = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    await audit_rec(x, "quality.dataset.create", name, a)
    return row


# dataset row counts — short cache (원본 = MLflow evaluation dataset records; 30 s, dropped on every write)
DS_TTL_S = 30
_DS_COUNT: dict[str, tuple[float, int]] = {}


async def _refresh_count(a: dict, name: str) -> list[dict]:
    """Records straight from the MLflow evaluation dataset (no app copy)."""
    recs = await asyncio.to_thread(observe.GW.dataset_records, name)
    _DS_COUNT[name] = (time.time(), len(recs))
    return recs


async def dataset_count(name: str | None) -> int | None:
    if not name:
        return None
    hit = _DS_COUNT.get(name)
    if hit and time.time() - hit[0] < DS_TTL_S:
        return hit[1]
    try:
        recs = await asyncio.to_thread(observe.GW.dataset_records, name)
    except Exception as e:  # noqa: BLE001 — a list screen shows "—" instead of failing
        log.warning("dataset %s unreadable: %s", name, e)
        return None
    _DS_COUNT[name] = (time.time(), len(recs))
    return len(recs)


async def _merge(a: dict, name: str, records: list[dict]) -> None:
    _DS_COUNT.pop(name, None)
    cur = await dataset_count(name) or 0
    if cur + len(records) > MAX_DATASET_ROWS:
        raise Problem(409, "DATASET_FULL", "평가 데이터셋은 2,000행까지입니다", f"현재 {cur}행")
    try:
        await asyncio.to_thread(observe.GW.dataset_merge, name, records)
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DATASET_WRITE_FAILED", "데이터셋에 넣지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e


async def _add_traces(x: Ctx, a: dict, trace_ids: list[str], expectations_override: dict | None = None) -> dict:
    ds = await _ensure_dataset(x, a)
    records = []
    for tid in trace_ids:
        t, _ = await observe.read_trace(x, tid, str(a["id"]))
        rec = record_from_trace(observe.trace_row(t.info), observe.assessment_rows(t.info),
                                getattr(getattr(t, "data", None), "request", None))
        if expectations_override:
            rec["expectations"] = {**rec.get("expectations", {}), **expectations_override}
        records.append(rec)
    await _merge(a, ds["uc_name"], records)
    recs = await _refresh_count(a, ds["uc_name"])
    for tid in trace_ids:
        await _mark_trace_issues(a["id"], tid, "in_dataset", x.email)
    await audit_rec(x, "quality.dataset.add_traces", ds["uc_name"], a, {"traces": trace_ids})
    return {"uc_name": ds["uc_name"], "rows": len(recs), "added": len(records)}


class FromTracesIn(BaseModel):
    trace_ids: list[str] = Field(min_length=1, max_length=50)


@router.post("/agents/{agent_id}/dataset/from-traces", operation_id="quality_dataset_from_traces")
async def dataset_from_traces(agent_id: str, body: FromTracesIn, x: Ctx = Depends(ctx)):
    """시험 문제로 — trace → dataset record (``merge_records``; same question merges expectations)."""
    a, _ = await agent_for(x, agent_id, write=True)
    return await _add_traces(x, a, body.trace_ids)


def _record_view(r: dict) -> dict:
    tags = r.get("tags") or {}
    inputs = r.get("inputs") or {}
    return {"id": r.get("dataset_record_id"), "inputs": inputs, "question": question_of(inputs),
            "history": history_of(inputs), "expectations": r.get("expectations") or {},
            "tags": {k: v for k, v in tags.items() if k not in ("source", "trace_id", "doc_uri")},
            "source": tags.get("source") or "human", "trace_id": tags.get("trace_id"), "doc_uri": tags.get("doc_uri"),
            "shape": "messages" if isinstance(inputs.get("input"), dict) else "question",
            "created_by": r.get("created_by"), "updated": r.get("last_update_time") or r.get("create_time")}


@router.get("/agents/{agent_id}/dataset", operation_id="quality_dataset")
async def dataset(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    async with get_state().engine.connect() as conn:
        row = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    name = (row or {}).get("uc_name") or dataset_name(a)
    if row is None:
        return {"exists": False, "uc_name": name, "rows": [], "max_rows": MAX_DATASET_ROWS}
    try:
        recs = await _refresh_count(a, name)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DATASET_READ_FAILED", "데이터셋을 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    try:
        versions, versions_note = await asyncio.to_thread(observe.GW.dataset_versions, name), None
    except Exception as e:  # noqa: BLE001 — dataset versions are a preview feature
        versions, versions_note = [], f"데이터셋 버전 기능을 쓸 수 없습니다: {type(e).__name__}: {str(e)[:160]}"
    exp = a.get("experiment_id")
    return {"exists": True, "uc_name": name, "rows": [_record_view(r) for r in recs], "max_rows": MAX_DATASET_ROWS,
            "catalog_url": f"{observe.host()}/explore/data/{name.replace('.', '/')}",
            "versions": versions, "versions_note": versions_note,
            "links": {"mlflow": ml_link(exp, "datasets", selectedDatasetId=(row or {}).get("dataset_id")),
                      "catalog": f"{observe.host()}/explore/data/{name.replace('.', '/')}",
                      "review": ml_link(exp, "review-queue")}}


class MessageIn(BaseModel):
    role: Literal["user", "assistant"] = "user"
    content: str = Field(max_length=8000)


class RecordIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    history: list[MessageIn] = Field(default_factory=list, max_length=20)
    tags: dict[str, str] = Field(default_factory=dict)
    expected_response: str | None = Field(default=None, max_length=8000)
    expected_facts: list[str] | None = None
    guidelines: list[str] | None = None
    source: Literal["human", "document", "trace"] = "human"


class RecordsIn(BaseModel):
    records: list[RecordIn] = Field(min_length=1, max_length=200)


def record_of(r: RecordIn) -> dict:
    exp = {k: v for k, v in (("expected_response", r.expected_response),
                             ("expected_facts", [f for f in (r.expected_facts or []) if f.strip()] or None),
                             ("guidelines", [g for g in (r.guidelines or []) if g.strip()] or None)) if v}
    tags = {k[:40]: str(v)[:200] for k, v in (r.tags or {}).items() if k not in ("source", "trace_id")}
    rec: dict[str, Any] = {"inputs": request_inputs(r.question, [m.model_dump() for m in r.history]),
                           "tags": {**tags, "source": r.source}}
    if exp:
        rec["expectations"] = exp
    return rec


@router.post("/agents/{agent_id}/dataset/records", operation_id="quality_dataset_upsert")
async def dataset_upsert(agent_id: str, body: RecordsIn, x: Ctx = Depends(ctx)):
    """편집기 저장 — same question → expectations merged (``merge_records`` semantics)."""
    a, _ = await agent_for(x, agent_id, write=True)
    ds = await _ensure_dataset(x, a)
    await _merge(a, ds["uc_name"], [record_of(r) for r in body.records])
    recs = await _refresh_count(a, ds["uc_name"])
    await audit_rec(x, "quality.dataset.upsert", ds["uc_name"], a, {"n": len(body.records)})
    return {"uc_name": ds["uc_name"], "rows": len(recs)}


class DeleteIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200)


@router.post("/agents/{agent_id}/dataset/delete", operation_id="quality_dataset_delete")
async def dataset_delete(agent_id: str, body: DeleteIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    ds = await _ensure_dataset(x, a)
    await asyncio.to_thread(observe.GW.dataset_delete, ds["uc_name"], body.ids)
    recs = await _refresh_count(a, ds["uc_name"])
    await audit_rec(x, "quality.dataset.delete", ds["uc_name"], a, {"n": len(body.ids)})
    return {"uc_name": ds["uc_name"], "rows": len(recs)}


class SynthIn(BaseModel):
    documents: list[str] = Field(min_length=1, max_length=20)
    num_evals: int = Field(default=5, ge=1, le=30)
    guidelines: str = Field(default="", max_length=2000)


@router.post("/agents/{agent_id}/dataset/synthesize", operation_id="quality_dataset_synthesize")
async def synthesize(agent_id: str, body: SynthIn, x: Ctx = Depends(ctx)):
    """문서로 시험지 만들기 — ``generate_evals_df``. Results are candidates; a person reviews before saving."""
    a, _ = await agent_for(x, agent_id, write=True)
    docs = [{"content": d, "doc_uri": f"pasted://{i + 1}"} for i, d in enumerate(body.documents) if d.strip()]
    try:
        out = await asyncio.wait_for(asyncio.to_thread(observe.GW.synthesize, docs, body.num_evals,
                                                       a.get("description") or a["display_name"], body.guidelines),
                                     timeout=240)
    except asyncio.TimeoutError as e:
        raise Problem(504, "SYNTH_TIMEOUT", "시험지 생성이 오래 걸립니다 — 문서를 줄여 다시 시도하세요") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "SYNTH_FAILED", "시험지를 만들지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    cands = []
    for r in out:
        inputs = r.get("inputs") or r.get("request") or {}
        q = inputs.get("question") if isinstance(inputs, dict) else None
        if not q and isinstance(inputs, dict):
            msgs = inputs.get("messages") or []
            q = msgs[-1].get("content") if msgs else None
        exp = r.get("expectations") or {}
        cands.append({"question": q or str(inputs)[:500], "expected_facts": exp.get("expected_facts") or [],
                      "expected_response": exp.get("expected_response"), "source": "document"})
    await audit_rec(x, "quality.dataset.synthesize", str(a["id"]), a, {"n": len(cands)})
    return {"candidates": cands}


@router.get("/agents/{agent_id}/review", operation_id="quality_review")
async def review(agent_id: str, x: Ctx = Depends(ctx)):
    """전문가 검토 — review queues (Beta) when the API answers, else the experiment's review screen link."""
    a, _ = await agent_for(x, agent_id)
    exp = need_exp(a)
    link = ml_link(exp, "review-queue")
    try:
        queues = await asyncio.to_thread(observe.GW.review_queues, exp)
        for q in queues:
            q["url"] = ml_link(exp, "review-queue", selectedQueueId=q["id"])
        return {"available": True, "queues": queues, "link": link}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "queues": [], "link": link, "reason": f"{type(e).__name__}: {str(e)[:200]}"}


class QueueIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@router.post("/agents/{agent_id}/review/queues", status_code=201, operation_id="quality_review_queue_create")
async def review_queue_create(agent_id: str, body: QueueIn, x: Ctx = Depends(ctx)):
    """전문가 검토 대기열 — MLflow Review Queues (Beta). Reviewers are added in Databricks (the queue link)."""
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    try:
        q = await asyncio.to_thread(observe.GW.review_queue_create, exp, body.name.strip())
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "REVIEW_QUEUE_FAILED", "검토 대기열을 만들지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.review.queue", q["id"], a, {"name": body.name})
    return q | {"url": ml_link(exp, "review-queue", selectedQueueId=q["id"])}


class QueueItemsIn(BaseModel):
    trace_ids: list[str] = Field(default_factory=list, max_length=100)
    record_ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/agents/{agent_id}/review/queues/{queue_id}/items", operation_id="quality_review_queue_add")
async def review_queue_add(agent_id: str, queue_id: str, body: QueueItemsIn, x: Ctx = Depends(ctx)):
    """Put traces (or evaluation dataset rows) in front of the reviewers — items live in MLflow."""
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    if not body.trace_ids and not body.record_ids:
        raise Problem(400, "NOTHING_TO_ADD", "검토할 트레이스나 시험 문제를 고르세요")
    ds_id = None
    if body.record_ids:
        async with get_state().engine.connect() as conn:
            ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
        if not ds or not ds.get("dataset_id"):
            raise Problem(409, "DATASET_EMPTY", "평가 데이터셋이 아직 없습니다")
        ds_id = ds["dataset_id"]
    n = 0
    try:
        if body.trace_ids:
            n += await asyncio.to_thread(observe.GW.review_queue_add, exp, queue_id, trace_ids=body.trace_ids)
        if body.record_ids:
            n += await asyncio.to_thread(observe.GW.review_queue_add, exp, queue_id, dataset_id=ds_id,
                                         record_ids=body.record_ids)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "REVIEW_ITEMS_FAILED", "검토 대기열에 넣지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.review.items", queue_id, a, {"traces": len(body.trace_ids), "records": len(body.record_ids)})
    return {"added": n, "url": ml_link(exp, "review-queue", selectedQueueId=queue_id)}


@router.get("/agents/{agent_id}/links", operation_id="quality_links")
async def links(agent_id: str, x: Ctx = Depends(ctx)):
    """품질 7단계 ↔ Databricks — where each step's original lives."""
    a, _ = await agent_for(x, agent_id)
    async with get_state().engine.connect() as conn:
        ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    return {"items": step_links(a.get("experiment_id"), dataset_uc=(ds or {}).get("uc_name") or dataset_name(a),
                                dataset_id=(ds or {}).get("dataset_id"))}


# ═══════════════════════════════════════════════════════════════════════════════
# 4 스코어러 라이브러리
# ═══════════════════════════════════════════════════════════════════════════════
class ScorerIn(BaseModel):
    name: str
    kind: Literal["builtin", "guidelines", "judge", "code"]
    builtin: str | None = None
    guidelines: list[str] | None = None
    instructions: str | None = Field(default=None, max_length=8000)
    value_type: Literal["bool", "float", "categorical"] = "bool"
    categories: list[str] | None = None
    template: str | None = None
    params: dict[str, Any] | None = None
    model: str | None = None
    required: bool = True
    threshold: float = Field(default=0.8, ge=0, le=1)


def cfg_of(body: ScorerIn) -> dict:
    c = {k: v for k, v in body.model_dump().items() if v is not None and k not in ("required", "threshold")}
    if body.kind != "judge":
        c.pop("value_type", None)
    return c


async def _scorers(agent_id) -> list[dict]:
    async with get_state().engine.connect() as conn:
        return repo.rows((await conn.execute(select(T_SCORERS).where(T_SCORERS.c.agent_id == agent_id)
                                             .order_by(T_SCORERS.c.created_at))).all())


@router.get("/agents/{agent_id}/scorers", operation_id="quality_scorers")
async def scorers(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    await _sync_monitor(a)
    items = await with_live(a, await _scorers(a["id"]))
    for s in items:
        ok, why = monitorable(s["config"])
        s["monitorable"], s["monitor_block"] = ok, why or None
        s["default_rate"] = default_rate(s["config"])
    return {"items": [_strip(s) for s in items], "links": {"judges": ml_link(a.get("experiment_id"), "judges")}}


async def _insert_scorer(x: Ctx, a: dict, cfg: dict, required: bool = True, threshold: float = 0.8) -> dict:
    errs = validate_scorer(cfg)
    if errs:
        raise Problem(400, "INVALID_SCORER", "스코어러 설정을 확인하세요", "; ".join(errs))
    sid = uuid7()
    async with get_state().engine.begin() as conn:
        r = await conn.execute(insert(T_SCORERS).values(id=sid, agent_id=a["id"], name=cfg["name"], kind=cfg["kind"],
                                                        config=cfg, required=required, threshold=threshold,
                                                        created_by=x.email).on_conflict_do_nothing()
                               .returning(T_SCORERS.c.id))
        if r.first() is None:
            raise Problem(409, "SCORER_EXISTS", "같은 이름의 스코어러가 있습니다", cfg["name"])
        row = repo.row((await conn.execute(select(T_SCORERS).where(T_SCORERS.c.id == sid))).first())
    await audit_rec(x, "quality.scorer.add", cfg["name"], a, {"kind": cfg["kind"]})
    return _strip(row)


@router.post("/agents/{agent_id}/scorers", status_code=201, operation_id="quality_scorer_add")
async def scorer_add(agent_id: str, body: ScorerIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    return await _insert_scorer(x, a, cfg_of(body), body.required, body.threshold)


class StdSetIn(BaseModel):
    set: Literal["data", "knowledge", "tool", "chat"] = "data"
    names: list[str] | None = None


@router.post("/agents/{agent_id}/scorers/standard-set", operation_id="quality_scorer_std")
async def scorer_std(agent_id: str, body: StdSetIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    have = {s["name"] for s in await _scorers(a["id"])}
    added = []
    for b in body.names or STANDARD_SETS[body.set]:
        if b not in BUILTINS:
            continue
        name = snake(b)
        if name in have:
            continue
        added.append((await _insert_scorer(x, a, {"name": name, "kind": "builtin", "builtin": b}))["name"])
    return {"added": added}


class ScorerPatch(BaseModel):
    required: bool | None = None
    threshold: float | None = Field(default=None, ge=0, le=1)


@router.patch("/agents/{agent_id}/scorers/{name}", operation_id="quality_scorer_patch")
async def scorer_patch(agent_id: str, name: str, body: ScorerPatch, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    vals = {k: v for k, v in body.model_dump().items() if v is not None}
    async with get_state().engine.begin() as conn:
        r = await conn.execute(update(T_SCORERS).where(and_(T_SCORERS.c.agent_id == a["id"], T_SCORERS.c.name == name))
                               .values(**vals, updated_at=func.now()))
    if r.rowcount == 0:
        raise not_found("스코어러")
    return {"ok": True}


@router.delete("/agents/{agent_id}/scorers/{name}", operation_id="quality_scorer_delete")
async def scorer_delete(agent_id: str, name: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    async with get_state().engine.begin() as conn:
        s = repo.row((await conn.execute(select(T_SCORERS).where(and_(T_SCORERS.c.agent_id == a["id"],
                                                                      T_SCORERS.c.name == name)))).first())
        if s is None:
            raise not_found("스코어러")
        v = (await with_live(a, [s]))[0]
        if v["monitor_state"] == "pending" or v["registered"]:
            raise Problem(409, "SCORER_MONITORED", "운영 모니터링에서 먼저 삭제하세요")
        await conn.execute(delete(T_SCORERS).where(T_SCORERS.c.id == s["id"]))
    await audit_rec(x, "quality.scorer.delete", name, a)
    return {"ok": True}


@router.get("/agents/{agent_id}/spec-evaluation", operation_id="quality_spec_evaluation")
async def spec_evaluation(agent_id: str, x: Ctx = Depends(ctx)):
    """The Agent Spec ``evaluation`` section derived from this agent's scorers (for the builder · publish step)."""
    a, _ = await agent_for(x, agent_id)
    items = await with_live(a, await _scorers(a["id"]))  # sample rate = MLflow registered scorer
    async with get_state().engine.connect() as conn:
        st = await settings_of(conn, a["id"])
        ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    return {"dataset": (ds or {}).get("uc_name"),
            "scorers": [{"kind": s["kind"], "name": s["name"],
                         "guidelines": "\n".join(s["config"].get("guidelines") or []) or None,
                         "sample_rate": (s["sample_rate"] or 0.0) if s["monitor_state"] == "active" else 0.0} for s in items],
            "gate": {s["name"]: s["threshold"] for s in items if s["required"]},
            "max_regressions": st["gate"]["max_regressions"]}


# ═══════════════════════════════════════════════════════════════════════════════
# 5 수정
# ═══════════════════════════════════════════════════════════════════════════════
async def _latest_version(a: dict) -> dict | None:
    async with get_state().engine.connect() as conn:
        vs = await repo.versions(conn, a["id"])
    pub = [v for v in vs if v["status"] == "published"]
    return (pub or vs or [None])[0]


@router.get("/agents/{agent_id}/fix", operation_id="quality_fix")
async def fix(agent_id: str, trace_id: str | None = None, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    v = await _latest_version(a)
    compiled = (v or {}).get("compiled") or {}
    prompt = compiled.get("prompt") or {}
    out: dict[str, Any] = {"agent_id": str(a["id"]), "version": (v or {}).get("semver"),
                           "prompt": {"name": prompt.get("name"), "version": prompt.get("version"),
                                      "uri": prompt.get("uri")},
                           "builder_url": f"/build/agents/{a['id']}/spec" + (f"?trace={trace_id}" if trace_id else ""),
                           "text": ((v or {}).get("spec") or {}).get("spec", {}).get("instructions", {}).get("text")}
    if prompt.get("name"):  # 지침 원본 = Prompt Registry (게시 때 등록한 버전)
        uri = prompt.get("uri") or f"prompts:/{prompt['name']}/{prompt.get('version') or 1}"
        try:
            p = await asyncio.to_thread(observe.GW.prompt_load, uri)
            out["prompt"].update(uri=uri, version=getattr(p, "version", prompt.get("version")),
                                 aliases=list(getattr(p, "aliases", None) or []))
            out["text"] = out["text"] or getattr(p, "template", None)
        except Exception as e:  # noqa: BLE001 — the screen still shows the spec text
            out["prompt_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    if trace_id:
        t, _ = await observe.read_trace(x, trace_id, agent_id)
        async with get_state().engine.connect() as conn:
            iss = repo.rows((await conn.execute(select(T_ISSUES).where(and_(T_ISSUES.c.agent_id == a["id"],
                                                                            T_ISSUES.c.trace_id == trace_id)))).all())
        out["trace"] = observe.trace_row(t.info) | {"assessments": observe.assessment_rows(t.info)}
        out["issues"] = [_strip(i) for i in iss]
        cause = next((i["cause_label"] for i in iss if i.get("cause_label")), None)
        out["focus"] = {"tool_choice": "tools", "retrieval_miss": "data", "ambiguous_instruction": "instructions",
                        "data_misread": "instructions", "answer_format": "instructions"}.get(cause or "", None)
    return out


class PromptIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    commit_message: str = Field(default="품질 개선", max_length=300)
    alias: Literal["staging", "none"] = "staging"


@router.post("/agents/{agent_id}/prompt-versions", status_code=201, operation_id="quality_prompt_version")
async def prompt_version(agent_id: str, body: PromptIn, x: Ctx = Depends(ctx)):
    """New prompt version in Prompt Registry with alias ``staging`` (production moves only after step 6)."""
    a, _ = await agent_for(x, agent_id, write=True)
    v = await _latest_version(a)
    s = get_state().settings
    name = ((v or {}).get("compiled") or {}).get("prompt", {}).get("name") or \
        f"{s.catalog}.{s.project_schema(a['project_key'])}.{a['name'].replace('-', '_')}_system"
    try:
        ver = await asyncio.to_thread(observe.GW.prompt_register, name, body.text, body.commit_message,
                                      None if body.alias == "none" else body.alias)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "PROMPT_WRITE_FAILED", "프롬프트 새 버전을 등록하지 못했습니다",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.prompt.version", name, a, {"version": ver, "alias": body.alias})
    return {"name": name, "version": ver, "alias": None if body.alias == "none" else body.alias,
            "uri": f"prompts:/{name}/{ver}"}


# ═══════════════════════════════════════════════════════════════════════════════
# 6 수정 평가 — evaluation runs · compare · gate
# ═══════════════════════════════════════════════════════════════════════════════
class EvalIn(BaseModel):
    scorer_names: list[str] | None = None
    version_label: str | None = Field(default=None, max_length=40)
    agent_version_id: str | None = None
    max_rows: int = Field(default=50, ge=1, le=50)  # 1st release: answers are replayed with the caller's token


async def apply_eval(e: dict) -> dict:
    """Idempotent: a queued/running eval whose job finished gets metrics · rows · gate."""
    if e["status"] not in ("queued", "running"):
        return e
    if not e.get("job_run_id"):  # replay stage (shell → runtime with the requester's identity)
        total = int((e.get("metrics") or {}).get("total") or 0)
        limit = max(REPLAY_TIMEOUT_S, total * 100 / max(1, REPLAY_CONCURRENCY) + 600)  # ~100 s per answer
        if str(e["id"]) not in _REPLAYS and (time.time() - _dt(e["created_at"]).timestamp()) > limit:
            async with get_state().engine.begin() as conn:
                await conn.execute(update(T_EVALS).where(T_EVALS.c.id == e["id"]).values(
                    status="failed", finished_at=func.now(), error="답변 재생이 중단되었습니다 (앱 재시작 등) — 다시 실행하세요"))
            return e | {"status": "failed"}
        return e
    jr = await job_state(e["job_run_id"])
    if not jr or jr["state"] in ("queued", "running"):
        if jr and jr["state"] == "running" and e["status"] == "queued":
            async with get_state().engine.begin() as conn:
                await conn.execute(update(T_EVALS).where(T_EVALS.c.id == e["id"]).values(status="running"))
            e = e | {"status": "running"}
        return e
    res = jr.get("result") or {}
    ok = jr["state"] == "succeeded" and res.get("ok", False)
    vals = {"status": "succeeded" if ok else "failed", "finished_at": func.now(),
            "mlflow_run_id": res.get("mlflow_run_id"), "metrics": res.get("metrics"), "rows": res.get("rows"),
            "error": None if ok else (res.get("error") or jr.get("error") or "evaluation failed")[:4000]}
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_EVALS).where(T_EVALS.c.id == e["id"]).values(**vals))
        fresh = repo.row((await conn.execute(select(T_EVALS).where(T_EVALS.c.id == e["id"]))).first())
    if ok:  # scores come from the evaluation traces in MLflow; the table keeps the verdict + a pass-rate summary
        live = await scored(fresh)
        metrics = {**(fresh.get("metrics") or {}),
                   "pass_rates": pass_rates(live.get("rows") or [], list(fresh.get("scorer_names") or []))}
        async with get_state().engine.connect() as conn:
            gate = await _gate_for(conn, live)
        async with get_state().engine.begin() as conn:
            await conn.execute(update(T_EVALS).where(T_EVALS.c.id == e["id"]).values(gate=gate, metrics=metrics))
        fresh = fresh | {"gate": gate, "metrics": metrics}
    return fresh


async def _baseline(conn, run: dict) -> dict | None:
    """Most recent succeeded evaluation of a *different* version label before this run."""
    q = (select(T_EVALS).where(and_(T_EVALS.c.agent_id == run["agent_id"], T_EVALS.c.status == "succeeded",
                                    T_EVALS.c.id != run["id"], T_EVALS.c.version_label != run["version_label"],
                                    T_EVALS.c.created_at < _dt(run["created_at"])))
         .order_by(desc(T_EVALS.c.created_at)).limit(1))
    return repo.row((await conn.execute(q)).first())


async def _gate_for(conn, run: dict) -> dict:
    cfgs = repo.rows((await conn.execute(select(T_SCORERS).where(T_SCORERS.c.agent_id == run["agent_id"]))).all())
    st = await settings_of(conn, run["agent_id"])
    base = await _baseline(conn, run)
    run, base = await asyncio.gather(scored(run), scored(base))
    return gate_verdict(run, cfgs, st["gate"], base)


@router.post("/agents/{agent_id}/evals", status_code=202, operation_id="quality_eval_run")
async def eval_run(agent_id: str, body: EvalIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    items = await _scorers(a["id"])
    chosen = [s for s in items if not body.scorer_names or s["name"] in body.scorer_names]
    if not chosen:
        raise Problem(409, "NO_SCORERS", "평가에 쓸 스코어러가 없습니다", "스코어러 라이브러리에서 먼저 고르세요")
    async with get_state().engine.connect() as conn:
        ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    if not ds or not await dataset_count(ds["uc_name"]):
        raise Problem(409, "DATASET_EMPTY", "평가 데이터셋이 비어 있습니다", "트레이스를 시험 문제로 넣거나 직접 행을 추가하세요")
    v = None
    if body.agent_version_id:
        async with get_state().engine.connect() as conn:
            v = await repo.get_version(conn, body.agent_version_id)
        if v is None or str(v["agent_id"]) != str(a["id"]):
            raise not_found("에이전트 버전")
    else:
        v = await _latest_version(a)
    if v is None or v["status"] != "published":
        raise Problem(409, "NOT_DEPLOYED", "게시된 버전이 있어야 평가할 수 있습니다")
    label = body.version_label or v["semver"]
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다", "평가 답변은 요청한 사용자 권한으로 만듭니다")
    eid = uuid7()
    async with get_state().engine.begin() as conn:
        await conn.execute(insert(T_EVALS).values(id=eid, agent_id=a["id"], agent_version_id=v["id"],
                                                  version_label=label, dataset_uc_name=ds["uc_name"],
                                                  scorer_names=[s["name"] for s in chosen],
                                                  scorers=[recipe(s["config"]) for s in chosen], status="running",
                                                  metrics={"stage": "replay"}, created_by=x.email))
    params = {"eval_id": str(eid), "experiment_id": exp, "agent_ref": f"{a['id']}@{v['semver']}",
              "agent_name": a["name"], "version_label": label, "dataset": ds["uc_name"],
              "scorers_b64": _b64([recipe(s["config"]) for s in chosen]), "max_rows": str(body.max_rows)}
    wait_s = await _placement_settle_s(a["id"])
    client = await replay_client(a["id"], v)  # 전용 앱 에이전트도 허브와 같은 실행 앱으로 (I2 실측: 공용 런타임 = 답 0개)
    task = asyncio.create_task(_replay_then_judge(str(eid), params, x.caller.user_token, x.email, body.max_rows,
                                                  wait_s=wait_s, client=client))
    _REPLAYS[str(eid)] = task
    task.add_done_callback(lambda _t, k=str(eid): _REPLAYS.pop(k, None))
    await audit_rec(x, "quality.eval.run", str(eid), a, {"version": label, "scorers": [s["name"] for s in chosen]})
    return {"eval_id": str(eid), "state": "running", "stage": "replay", "wait_s": wait_s,
            "notice": f"방금 다시 게시해서 실행 서버가 새 배치를 읽을 때까지 {wait_s}초 기다린 뒤 시작합니다" if wait_s else None}


PLACEMENT_SETTLE_S = 40  # runtime placement cache TTL (30 s) + margin


async def _placement_settle_s(agent_id) -> int:
    """Seconds to wait so the replay hits the freshly published placement (re-publish → 30 s runtime cache)."""
    async with get_state().engine.connect() as conn:
        pl = await repo.placement(conn, get_state().settings.runtime_id, agent_id)
    if not pl or not pl.get("updated_at"):
        return 0
    from datetime import datetime

    age = (repo.now() - datetime.fromisoformat(pl["updated_at"])).total_seconds()
    return max(0, int(PLACEMENT_SETTLE_S - age))


REPLAY_CONCURRENCY = int(os.environ.get("AS_EVAL_REPLAY_CONCURRENCY", "3"))
REPLAY_TIMEOUT_S = 40 * 60
_REPLAYS: dict[str, asyncio.Task] = {}


def _question(inputs: dict) -> str:
    return question_of(inputs) or json.dumps(inputs, ensure_ascii=False)


async def replay_client(agent_id, v: dict | None):
    """평가 다시 돌리기 = 허브 대화와 같은 길 (공용 런타임 · 에이전트 전용 앱 · 가져온 코드 앱 — hub.runtime_client_for)."""
    from backend.modules.hub import hub_placement, runtime_client_for

    st = get_state()
    async with st.engine.connect() as conn:
        pl = await hub_placement(conn, agent_id)
    return runtime_client_for(st, v or {}, pl or {})


async def replay(agent_ref: str, records: list[dict], *, eval_id: str, user_token: str, client=None) -> list[dict]:
    """Each dataset question → the deployed agent (same path as the hub, channel ``eval``) with the requester's
    token; returns ``[{record_id, question, trace_id, ms, error?}]``. The runtime records each trace."""
    st = get_state()
    rt = client or st.runtime
    sem = asyncio.Semaphore(REPLAY_CONCURRENCY)

    async def one(i: int, r: dict) -> dict:
        q = _question(r.get("inputs") or {})
        out: dict[str, Any] = {"record_id": r.get("dataset_record_id"), "question": q[:500], "trace_id": None}
        t0 = time.time()
        async with sem:
            try:
                async for ev in rt.stream(agent_ref=agent_ref, message=q, session_id=f"eval-{eval_id}-{i}",
                                                  user_token=user_token, channel="eval"):
                    if ev.type == "trace":
                        out["trace_id"] = ev.data.get("trace_id")
                    elif ev.type == "error":
                        out["error"] = str(ev.data.get("message") or ev.data)[:300]
            except Exception as e:  # noqa: BLE001 — a failed call is a failed row
                out["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        out["ms"] = int((time.time() - t0) * 1000)
        done["n"] += 1
        done["failed"] += bool(out.get("error"))
        try:  # progress for the screen ("답변 만드는 중 12/100")
            async with st.engine.begin() as conn:
                await conn.execute(update(T_EVALS).where(T_EVALS.c.id == eval_id).values(
                    metrics={"stage": "replay", "done": done["n"], "total": len(records), "failed": done["failed"]}))
        except Exception:  # noqa: BLE001 — progress is best effort
            log.debug("progress update failed", exc_info=True)
        return out

    done = {"n": 0, "failed": 0}
    return list(await asyncio.gather(*[one(i, r) for i, r in enumerate(records)]))


def _zb64(o: Any) -> str:
    import zlib

    return "z:" + base64.b64encode(zlib.compress(json.dumps(o, ensure_ascii=False).encode("utf-8"))).decode()


async def _replay_then_judge(eid: str, params: dict, user_token: str, by: str, max_rows: int, wait_s: int = 0,
                             client=None) -> None:
    st = get_state()
    try:
        if wait_s:
            await asyncio.sleep(wait_s)
        recs = (await asyncio.to_thread(observe.GW.dataset_records, params["dataset"]))[:max_rows]
        if not recs:
            raise RuntimeError("evaluation dataset is empty")
        reps = await replay(params["agent_ref"], recs, eval_id=eid, user_token=user_token, client=client)
        if not any(r.get("trace_id") for r in reps):
            raise RuntimeError("답변을 하나도 만들지 못했습니다: " + "; ".join({r.get("error") or "" for r in reps})[:500])
        # job parameters are size-limited: the job re-reads the dataset, so send ids (question only as a fallback)
        compact = [{k: v for k, v in r.items() if k not in ("ms",) and (k != "question" or not r.get("record_id"))}
                   for r in reps]
        payload = _zb64(compact)
        if len(payload) > 9500:
            raise RuntimeError(f"평가 행이 너무 많습니다 ({len(reps)}행) — 최대 행 수를 줄여 다시 실행하세요")
        jr = await submit("quality_evaluator", subject_id=eid, params=params | {"replays_b64": payload}, by=by)
        async with st.engine.begin() as conn:
            await conn.execute(update(T_EVALS).where(T_EVALS.c.id == eid).values(
                job_run_id=jr["id"], status="queued",
                metrics={"stage": "judge", "replayed": sum(1 for r in reps if r.get("trace_id")),
                         "failed_calls": sum(1 for r in reps if r.get("error"))}))
    except Exception as e:  # noqa: BLE001
        log.exception("evaluation %s failed before judging", eid)
        detail = e.detail if isinstance(e, Problem) else str(e)
        async with st.engine.begin() as conn:
            await conn.execute(update(T_EVALS).where(T_EVALS.c.id == eid).values(
                status="failed", finished_at=func.now(), error=f"{type(e).__name__}: {detail}"[:4000]))


@router.get("/agents/{agent_id}/evals", operation_id="quality_evals")
async def evals(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(select(T_EVALS).where(T_EVALS.c.agent_id == a["id"])
                                              .order_by(desc(T_EVALS.c.created_at)).limit(50))).all())
    out = []
    for e in items:
        e = await apply_eval(e)
        rates = run_rates(e)
        out.append(_strip({k: v for k, v in e.items() if k not in ("rows", "scorers")}) |
                   {"pass_rates": rates, "row_count": len(e.get("rows") or []),
                    "run_url": ml_link(a.get("experiment_id"), "evaluation-runs", selectedRunUuid=e.get("mlflow_run_id"))
                    if e.get("mlflow_run_id") else None})
    return {"items": out, "experiment_url": observe.experiment_url(a.get("experiment_id")),
            "links": {"evaluation_runs": ml_link(a.get("experiment_id"), "evaluation-runs")}}


def scores_from_trace(info: Any, run_id: str, names: list[str]) -> dict[str, dict]:
    """Judge feedback logged on an evaluation trace by evaluation run ``run_id`` (MLflow = 원본 of the scores)."""
    out = {}
    for a in getattr(info, "assessments", None) or []:
        md = getattr(a, "metadata", None) or {}
        fb = getattr(a, "feedback", None)
        if fb is None or md.get("mlflow.assessment.sourceRunId") != run_id or a.name not in names:
            continue
        out[a.name] = {"value": fb.value, "ok": value_ok(fb.value),
                       "rationale": (str(getattr(a, "rationale", "") or "")[:600] or None)}
    return out


EXPECTATION_NAMES = ("expected_response", "expected_facts", "guidelines")


def answer_of(preview: str | None) -> str | None:
    """Trace response preview → answer text (runtime ``{"answer": …}`` · evaluate ``{"answer": …}`` · plain)."""
    if not preview:
        return None
    try:
        o = json.loads(preview)
    except (TypeError, ValueError):
        return preview
    if isinstance(o, dict):
        for k in ("answer", "output_text", "response", "content"):
            if isinstance(o.get(k), str):
                return o[k]
        out = o.get("output")
        if isinstance(out, dict) and isinstance(out.get("answer"), str):
            return out["answer"]
    return o if isinstance(o, str) else preview


def row_from_trace(info: Any, run_id: str, names: list[str]) -> dict:
    """One evaluation row as MLflow holds it: judge scores of ``run_id`` · expectations · answer on the trace."""
    exp = {}
    for a in getattr(info, "assessments", None) or []:
        ex = getattr(a, "expectation", None)
        if ex is not None and a.name in EXPECTATION_NAMES:
            exp[a.name] = ex.value
    return {"scores": scores_from_trace(info, run_id, names), "expectations": exp,
            "answer": answer_of(getattr(info, "response_preview", None))}


async def _live_rows(e: dict) -> list[dict]:
    """Rows filled from their evaluation traces in MLflow (원본). Rows without a readable eval trace keep what the
    table has (old runs stored a score copy) and are marked ``scores_source: "job"``."""
    names, run_id = list(e.get("scorer_names") or []), e.get("mlflow_run_id")
    sem = asyncio.Semaphore(8)

    async def one(r: dict) -> dict:
        tid = r.get("eval_trace_id")
        base = {"scores": {}, "expectations": {}, "answer": None, **r}
        if not tid or not run_id:
            return {**base, "scores_source": "job"}
        try:
            async with sem:
                t = await asyncio.to_thread(observe.GW.get_trace, tid)
        except Exception:  # noqa: BLE001
            t = None
        if t is None:
            return {**base, "scores_source": "job"}
        m = row_from_trace(t.info, run_id, names)
        return {**base, "scores": m["scores"] or base["scores"], "expectations": base["expectations"] or m["expectations"],
                "answer": base["answer"] or m["answer"], "scores_source": "mlflow" if m["scores"] else "job"}

    return list(await asyncio.gather(*(one(r) for r in e.get("rows") or [])))


async def scored(e: dict | None) -> dict | None:
    """A succeeded evaluation run with scores · answers read from MLflow (N89 · N90). Idempotent."""
    rows = (e or {}).get("rows") or []
    if not e or e.get("status") != "succeeded" or not rows or all("scores_source" in r for r in rows):
        return e
    return {**e, "rows": await _live_rows(e)}


def run_rates(e: dict) -> dict[str, dict]:
    """Per-scorer pass rates of a run without reading MLflow: the summary taken when the run finished
    (from the MLflow scores), else computed from rows that carry scores (runs before N90)."""
    snap = (e.get("metrics") or {}).get("pass_rates")
    return snap if isinstance(snap, dict) else pass_rates(e.get("rows") or [], list(e.get("scorer_names") or []))


@router.get("/evals/{eval_id}", operation_id="quality_eval")
async def eval_detail(eval_id: str, live: bool = Query(True, description="점수 · 답을 MLflow 평가 트레이스에서 읽기 "
                                                                   "(0 = 표의 연결만)"), x: Ctx = Depends(ctx)):
    async with get_state().engine.connect() as conn:
        e = repo.row((await conn.execute(select(T_EVALS).where(T_EVALS.c.id == eval_id))).first())
    if e is None:
        raise not_found("평가 실행")
    a, _ = await agent_for(x, str(e["agent_id"]))
    e = await apply_eval(e)
    jr = await job_state(e.get("job_run_id"))
    run_url = ml_link(a.get("experiment_id"), "evaluation-runs", selectedRunUuid=e.get("mlflow_run_id")) \
        if e.get("mlflow_run_id") else None
    if live:  # default — scores · answers straight from the MLflow evaluation traces
        e = await scored(e)
    for r in e.get("rows") or []:
        if r.get("eval_trace_id"):
            r["eval_trace_url"] = observe.experiment_url(a.get("experiment_id"), r["eval_trace_id"])
    return _strip(e) | {"pass_rates": pass_rates(e.get("rows") or [], list(e.get("scorer_names") or [])),
                        "job": jr and {"state": jr["state"], "run_id": jr.get("run_id"), "error": jr.get("error")},
                        "run_url": run_url}


@router.get("/agents/{agent_id}/compare", operation_id="quality_compare")
async def compare(agent_id: str, a_id: str = Query(alias="a"), b_id: str = Query(alias="b"), x: Ctx = Depends(ctx)):
    ag, _ = await agent_for(x, agent_id)
    async with get_state().engine.connect() as conn:
        ra = repo.row((await conn.execute(select(T_EVALS).where(T_EVALS.c.id == a_id))).first())
        rb = repo.row((await conn.execute(select(T_EVALS).where(T_EVALS.c.id == b_id))).first())
    if not ra or not rb or str(ra["agent_id"]) != str(ag["id"]) or str(rb["agent_id"]) != str(ag["id"]):
        raise not_found("평가 실행")
    both = ra.get("mlflow_run_id") and rb.get("mlflow_run_id")
    ra, rb = await asyncio.gather(scored(ra), scored(rb))  # 원본 = MLflow evaluation traces
    return {"a": {"id": a_id, "version_label": ra["version_label"], "created_at": ra["created_at"]},
            "b": {"id": b_id, "version_label": rb["version_label"], "created_at": rb["created_at"]},
            **compare_runs(ra, rb),
            "compare_url": ml_link(ag.get("experiment_id"), "evaluation-runs", selectedRunUuid=rb.get("mlflow_run_id"),
                                   compareToRunUuid=ra.get("mlflow_run_id")) if both else None}


# ── 시험 센터 — several agents · versions on the same questions (원본 = MLflow evaluation runs) ─────────────
def center_matrix(runs: list[dict]) -> dict:
    """Evaluation runs (eval_runs rows, any agents) → per-run pass rates + a question × run matrix."""
    names = sorted({n for r in runs for n in (r.get("scorer_names") or [])})
    cols = []
    for r in runs:
        rates = pass_rates(r.get("rows") or [], list(r.get("scorer_names") or []))
        vals = [v["rate"] for v in rates.values() if v["rate"] is not None]
        cols.append({"eval_id": str(r["id"]), "agent_id": str(r["agent_id"]), "agent": r.get("agent_name"),
                     "version": r.get("version_label"), "dataset": r.get("dataset_uc_name"), "pass_rates": rates,
                     "overall": round(sum(vals) / len(vals), 4) if vals else None, "run_url": r.get("run_url")})
    questions: dict[str, dict] = {}
    for r in runs:
        for row in r.get("rows") or []:
            q = row_key(row)
            cell = [v.get("ok") for v in (row.get("scores") or {}).values() if v.get("ok") is not None]
            questions.setdefault(q, {"question": q, "cells": {}})["cells"][str(r["id"])] = \
                None if not cell else all(cell)
    shared = sorted({r.get("dataset_uc_name") for r in runs})
    return {"scorers": names, "runs": cols, "rows": list(questions.values()),
            "same_dataset": len(shared) == 1, "datasets": shared,
            "best": max((c for c in cols if c["overall"] is not None), key=lambda c: c["overall"], default=None)}


@router.get("/center/compare", operation_id="quality_center_compare")
async def center_compare(evals: str = Query(description="쉼표로 나눈 평가 실행 id (2~8개)"), x: Ctx = Depends(ctx)):
    ids = [i.strip() for i in evals.split(",") if i.strip()][:8]
    if len(ids) < 2:
        raise Problem(400, "NEED_TWO", "비교할 평가 실행을 두 개 이상 고르세요")
    async with get_state().engine.connect() as conn:
        rows = repo.rows((await conn.execute(select(T_EVALS).where(T_EVALS.c.id.in_(ids)))).all())
    runs = []
    for r in rows:
        a, _ = await agent_for(x, str(r["agent_id"]))  # caller must be able to read every agent
        r = await apply_eval(r)
        runs.append(r | {"agent_name": a.get("display_name") or a.get("name"),
                         "run_url": ml_link(a.get("experiment_id"), "evaluation-runs", selectedRunUuid=r.get("mlflow_run_id"))
                         if r.get("mlflow_run_id") else None})
    if len(runs) < 2:
        raise not_found("평가 실행")
    return center_matrix(sorted(runs, key=lambda r: str(r["created_at"])))


class SimCase(BaseModel):
    goal: str = Field(min_length=1, max_length=1000)
    persona: str = Field(default="", max_length=600)


class SimulateIn(BaseModel):
    cases: list[SimCase] = Field(min_length=1, max_length=20)
    scorer_names: list[str] | None = None
    max_turns: int = Field(default=5, ge=2, le=8)


@router.post("/agents/{agent_id}/simulate", status_code=202, operation_id="quality_simulate")
async def simulate(agent_id: str, body: SimulateIn, x: Ctx = Depends(ctx)):
    """가상 사용자 시험 — MLflow ConversationSimulator in a Job (flow-runner SP calls the agent), scored by evaluate."""
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    v = await _latest_version(a)
    if v is None or v["status"] != "published":
        raise Problem(409, "NOT_DEPLOYED", "게시된 버전이 있어야 가상 사용자 시험을 할 수 있습니다")
    st = get_state()
    url = st.started.get("runtime_url") or st.settings.runtime_url
    if not url:
        raise Problem(503, "RUNTIME_URL_MISSING", "실행 서버 주소가 설정되지 않았습니다")
    chosen = [s_ for s_ in await _scorers(a["id"]) if not body.scorer_names or s_["name"] in body.scorer_names]
    chosen = [s_ for s_ in chosen if monitorable(s_["config"])[0]]  # no expectations in a free conversation
    params = {"experiment_id": exp, "agent_ref": f"{a['id']}@{v['semver']}", "agent_name": a["name"],
              "runtime_url": url, "cases_b64": _b64([c.model_dump() for c in body.cases]),
              "scorers_b64": _b64([recipe(s_["config"]) for s_ in chosen]), "max_turns": str(body.max_turns),
              "eval_id": str(uuid7())}
    jr = await submit("quality_simulate", subject_id=a["id"], params=params, by=x.email)
    await audit_rec(x, "quality.simulate", str(a["id"]), a, {"cases": len(body.cases), "version": v["semver"]})
    return {"job_run": str(jr["id"]), "run_id": jr["run_id"], "state": "queued", "version": v["semver"],
            "links": {"evaluation_runs": ml_link(exp, "evaluation-runs"), "sessions": ml_link(exp, "chat-sessions")},
            "notice": "에이전트 호출에는 흐름 실행용 서비스 주체가 필요합니다(관리자 작업 6) — 없으면 작업이 그 이유로 실패합니다"}


class OptimizeIn(BaseModel):
    prompt_version: str | None = Field(default=None, max_length=20, description="버전 번호 또는 별칭 — 비우면 production")
    max_metric_calls: int = Field(default=100, ge=20, le=300)


@router.post("/agents/{agent_id}/optimize", status_code=202, operation_id="quality_optimize")
async def optimize(agent_id: str, body: OptimizeIn, x: Ctx = Depends(ctx)):
    """지침 자동 개선 — MLflow optimize_prompts + GEPA (Beta) → new Prompt Registry version with alias candidate."""
    from backend.modules.policy import beta_flags

    if not (await beta_flags()).get("prompt_optimization", False):
        raise Problem(409, "BETA_NOT_APPROVED", "지침 자동 개선(MLflow GEPA, Beta)이 아직 승인되지 않았습니다",
                      "관리 › Beta 기능에서 켜면 쓸 수 있습니다")
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    async with get_state().engine.connect() as conn:
        ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    if not ds or (await dataset_count(ds["uc_name"]) or 0) < 5:
        raise Problem(409, "DATASET_TOO_SMALL", "평가 데이터셋에 시험 문제가 5개 이상 있어야 합니다")
    v = await _latest_version(a)
    s_ = get_state().settings
    name = ((v or {}).get("compiled") or {}).get("prompt", {}).get("name") or \
        f"{s_.catalog}.{s_.project_schema(a['project_key'])}.{a['name'].replace('-', '_')}_system"
    ref = body.prompt_version or "production"
    uri = f"prompts:/{name}/{ref}" if ref.isdigit() else f"prompts:/{name}@{ref}"
    chosen = [recipe(c["config"]) for c in await _scorers(a["id"]) if c.get("required", True)]
    params = {"experiment_id": exp, "prompt_uri": uri, "dataset": ds["uc_name"],
              "model_service": f"{s_.catalog}.{s_.project_schema(a['project_key'])}.llm",
              "scorers_b64": _b64(chosen) if chosen else "", "max_metric_calls": str(body.max_metric_calls),
              "eval_id": str(uuid7())}
    jr = await submit("quality_optimize", subject_id=a["id"], params=params, by=x.email)
    await audit_rec(x, "quality.optimize", name, a, {"from": uri})
    return {"job_run": str(jr["id"]), "run_id": jr["run_id"], "state": "queued", "prompt": name, "from": uri,
            "notice": "개선안은 별칭 candidate 로만 올라갑니다 — 수정 평가로 확인한 뒤 production 으로 옮기세요"}


@router.get("/center/jobs/{job_run_id}", operation_id="quality_center_job")
async def center_job(job_run_id: str, x: Ctx = Depends(ctx)):
    """State · result of a simulate / optimize Job (원본 = the Jobs run + its MLflow run)."""
    jr = await job_state(job_run_id)
    if jr is None or jr.get("job_kind") not in ("quality_simulate", "quality_optimize"):
        raise not_found("시험 작업")
    a, _ = await agent_for(x, str(jr["subject_id"]))
    res = jr.get("result") or {}
    exp = a.get("experiment_id")
    return {"state": jr["state"], "kind": jr["job_kind"], "error": jr.get("error") or res.get("error"), "result": res,
            "run_url": ml_link(exp, "evaluation-runs", selectedRunUuid=res.get("mlflow_run_id"))
            if res.get("mlflow_run_id") else None}


def version_compare(rows: list[dict], a: str, b: str) -> dict:
    """A/B on production traces: per version — traces, 👍 rate, scorer pass rates (from the trace assessments)."""
    def side(v: str) -> dict:
        rs = [r for r in rows if r.get("version") == v and r.get("channel") != "eval"]
        fb = [bool((r.get("feedback") or {}).get("value")) for r in rs if (r.get("feedback") or {}).get("value") is not None]
        sc: dict[str, list[bool]] = defaultdict(list)
        for r in rs:
            for n, val in (r.get("scores") or {}).items():
                ok = value_ok(val)
                if ok is not None and n != "issue_cause":
                    sc[n].append(ok)
        ms = sorted(r["ms"] for r in rs if r.get("ms"))
        return {"version": v, "traces": len(rs), "feedback_n": len(fb),
                "thumbs_up_rate": round(sum(fb) / len(fb), 4) if fb else None,
                "p50_ms": ms[len(ms) // 2] if ms else None,
                "scorers": {n: round(sum(v_) / len(v_), 4) for n, v_ in sc.items()}}
    return {"a": side(a), "b": side(b)}


@router.get("/agents/{agent_id}/ab", operation_id="quality_ab")
async def ab(agent_id: str, a_version: str = Query(alias="a"), b_version: str = Query(alias="b"),
             days: int = Query(7, ge=1, le=60), x: Ctx = Depends(ctx)):
    """A/B 비교 — traces tagged agent_studio.version (traffic split itself is the runtime's / agent app's job)."""
    ag, _ = await agent_for(x, agent_id)
    need_exp(ag)
    rows = await observe.search_agent_rows(ag, {"since_h": days * 24}, limit=1000)
    return version_compare(rows, a_version, b_version) | {
        "days": days, "source": "MLflow 트레이스(agent_studio.version 태그) · 사용자 피드백 · 운영 스코어러",
        "links": {"traces": ml_link(ag.get("experiment_id"), "traces")}}


@router.get("/agents/{agent_id}/gate", operation_id="quality_gate")
async def gate(agent_id: str, version_id: str | None = None, x: Ctx = Depends(ctx)):
    """Gate verdict the publish step reads: latest finished evaluation of the version (or the latest overall)."""
    a, _ = await agent_for(x, agent_id)
    async with get_state().engine.connect() as conn:
        q = select(T_EVALS).where(T_EVALS.c.agent_id == a["id"])
        if version_id:
            q = q.where(T_EVALS.c.agent_version_id == version_id)
        runs = repo.rows((await conn.execute(q.order_by(desc(T_EVALS.c.created_at)).limit(5))).all())
        st = await settings_of(conn, a["id"])
    for r in runs:
        r = await apply_eval(r)
        if r["status"] == "succeeded":
            if not r.get("gate"):
                async with get_state().engine.connect() as conn:
                    r["gate"] = await _gate_for(conn, r)
            return {"evaluated": True, "rules": st["gate"], **r["gate"]}
    pending = next((r for r in runs if r["status"] in ("queued", "running")), None)
    return {"evaluated": False, "passed": False, "rules": st["gate"],
            "reason": "평가 진행 중" if pending else "평가 기록이 없습니다", "eval_id": str(pending["id"]) if pending else None}


class GateRulesIn(BaseModel):
    min_pass_rate: float = Field(default=0.8, ge=0, le=1)
    max_regressions: int = Field(default=0, ge=0, le=1000)
    safety_required: bool = True


@router.put("/agents/{agent_id}/gate-rules", operation_id="quality_gate_rules")
async def gate_rules(agent_id: str, body: GateRulesIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    async with get_state().engine.begin() as conn:
        stmt = insert(T_SETTINGS).values(agent_id=a["id"], gate=body.model_dump(), updated_by=x.email)
        await conn.execute(stmt.on_conflict_do_update(index_elements=["agent_id"],
                                                      set_={"gate": stmt.excluded.gate, "updated_by": x.email,
                                                            "updated_at": func.now()}))
    await audit_rec(x, "quality.gate.rules", str(a["id"]), a, body.model_dump())
    return {"ok": True, "gate": body.model_dump()}


# ═══════════════════════════════════════════════════════════════════════════════
# 7 운영 모니터링
# ═══════════════════════════════════════════════════════════════════════════════
class MonitorAction(BaseModel):
    name: str
    op: Literal["start", "update", "stop", "delete", "backfill"]
    sample_rate: float | None = Field(default=None, gt=0, le=1)
    filter_string: str | None = Field(default=None, max_length=500)
    days: int | None = Field(default=None, ge=1, le=30)


class MonitorIn(BaseModel):
    actions: list[MonitorAction] = Field(min_length=1, max_length=20)


async def _sync_monitor(a: dict) -> None:
    """Finished register jobs → clear the in-flight marker, keep the job's error. State is read from MLflow."""
    rows = [s for s in await _scorers(a["id"]) if s.get("monitor_job_run_id")]
    for jid in {s["monitor_job_run_id"] for s in rows}:
        jr = await job_state(jid)
        if not jr or jr["state"] in ("queued", "running"):
            continue
        res = jr.get("result") or {}
        acts = {d["name"]: d for d in res.get("actions") or []}
        async with get_state().engine.begin() as conn:
            for s in [r for r in rows if r["monitor_job_run_id"] == jid]:
                act = acts.get(s["name"]) or {}
                want = (s.get("monitor_result") or {}).get("requested_op")
                err = None if act.get("ok") else (act.get("error") or jr.get("error") or "등록 작업 실패")
                await conn.execute(update(T_SCORERS).where(T_SCORERS.c.id == s["id"]).values(
                    monitor_job_run_id=None, updated_at=func.now(),
                    monitor_result={"requested_op": want, "action": act, "error": err,
                                    "backfill": (s.get("monitor_result") or {}).get("backfill")}))
        _LIVE.pop(a.get("experiment_id") or "", None)


@router.post("/agents/{agent_id}/monitor", status_code=202, operation_id="quality_monitor")
async def monitor(agent_id: str, body: MonitorIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    if not await _beta_scorers():
        raise Problem(409, "BETA_NOT_APPROVED", "운영 모니터링(MLflow 등록 스코어러, Beta)이 아직 승인되지 않았습니다",
                      "관리 › Beta 기능에서 켜면 쓸 수 있습니다. 그 전에는 평가(수정 평가)로 채점하세요")
    await _sync_monitor(a)
    items = {s["name"]: s for s in await with_live(a, await _scorers(a["id"]))}
    active = sum(1 for s in items.values() if s["monitor_state"] in ("active", "pending"))
    acts = []
    for act in body.actions:
        s = items.get(act.name)
        if s is None:
            raise not_found(f"스코어러 {act.name}")
        if act.op == "start":
            ok, why = monitorable(s["config"])
            if not ok:
                raise Problem(400, "NOT_MONITORABLE", why, act.name)
            if s["monitor_state"] not in ("active", "pending"):
                active += 1
            if active > MAX_MONITORED:
                raise Problem(409, "MONITOR_LIMIT", "실험당 운영 스코어러는 20개까지입니다")
        rate = act.sample_rate or s.get("sample_rate") or default_rate(s["config"])  # live MLflow rate when registered
        acts.append({"name": act.name, "op": act.op, "cfg": recipe(s["config"]), "sample_rate": rate,
                     "filter_string": act.filter_string if act.filter_string is not None else s.get("filter_string"),
                     "days": act.days})
    params = {"experiment_id": exp, "actions_b64": _b64(acts),
              "warehouse_id": get_state().settings.warehouse_id or ""}
    jr = await submit("quality_monitor_register", subject_id=a["id"], params=params, by=x.email)
    async with get_state().engine.begin() as conn:
        for act in acts:
            vals: dict[str, Any] = {"monitor_job_run_id": jr["id"], "updated_at": func.now(),
                                    "monitor_result": {"requested_op": act["op"], "backfill": act["op"] == "backfill"}}
            await conn.execute(update(T_SCORERS).where(and_(T_SCORERS.c.agent_id == a["id"],
                                                            T_SCORERS.c.name == act["name"])).values(**vals))
    await audit_rec(x, "quality.monitor", str(a["id"]), a, {"actions": [(c["name"], c["op"]) for c in acts]})
    return {"job_run": str(jr["id"]), "run_id": jr["run_id"], "state": "queued"}


@router.get("/agents/{agent_id}/monitor", operation_id="quality_monitor_state")
async def monitor_state(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    exp = need_exp(a)
    await _sync_monitor(a)
    beta = await _beta_scorers()
    live_map, live_err = await live_scorers(exp, fresh=True) if beta else ({}, None)
    live = list(live_map.values())
    items = [monitor_view(s, live_map.get(s["name"]), live_ok=live_err is None, beta_on=beta)
             for s in await _scorers(a["id"])]
    t = await tracing(agent_id, x)
    diag = [
        {"check": "실험 연결", "ok": bool(t.get("traced"))},
        {"check": "모니터링 웨어하우스", "ok": bool(t.get("monitoring_warehouse")),
         "hint": "첫 등록 때 자동으로 지정됩니다"},
        {"check": "최근 기록", "ok": (t.get("traces_7d") or 0) > 0, "hint": "운영 트래픽이 있어야 채점됩니다"},
        {"check": "운영 스코어러 수", "ok": len(live) <= MAX_MONITORED, "value": len(live), "limit": MAX_MONITORED},
        {"check": "등록 상태 읽기", "ok": live_err is None, "hint": live_err},
        {"check": "Beta 승인(등록 스코어러)", "ok": beta, "hint": None if beta else "관리 › Beta 기능에서 켜세요"},
    ]
    return {"items": [_strip(s) for s in items], "live": live, "limit": MAX_MONITORED, "diagnosis": diag,
            "source": "MLflow 등록 스코어러(list_scorers)", "beta_approved": beta,
            "first_result_minutes": "15~20", "experiment_url": observe.experiment_url(exp),
            "links": {"judges": ml_link(exp, "judges"), "traces": ml_link(exp, "traces")}}


@router.get("/agents/{agent_id}/trend", operation_id="quality_trend")
async def quality_trend(agent_id: str, days: int = Query(14, ge=1, le=60), x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    need_exp(a)
    rows = await observe.search_agent_rows(a, {"since_h": days * 24}, limit=500)
    async with get_state().engine.connect() as conn:
        ev = repo.rows((await conn.execute(select(T_EVALS.c.id, T_EVALS.c.version_label, T_EVALS.c.created_at,
                                                  T_EVALS.c.rows, T_EVALS.c.metrics, T_EVALS.c.scorer_names)
                                           .where(and_(T_EVALS.c.agent_id == a["id"], T_EVALS.c.status == "succeeded"))
                                           .order_by(T_EVALS.c.created_at))).all())
    return {"production": trend(rows), "traces": len(rows),
            "evaluations": [{"id": str(e["id"]), "version_label": e["version_label"], "created_at": e["created_at"],
                             "pass_rates": run_rates(e)} for e in ev]}


# ═══════════════════════════════════════════════════════════════════════════════
# T190F2 — 목업 빈칸: 문제 찾기 예약 · 전문가 검토(라벨링 세션) · 판정 기준 맞추기 · 품질 하락 알림
# ═══════════════════════════════════════════════════════════════════════════════
def cron_label(cron: str | None) -> str | None:
    """Quartz cron → 쉬운 말 (시 · 분이 고정인 흔한 모양만, 나머지는 그대로 — pure)."""
    if not cron:
        return None
    p = cron.split()
    if len(p) >= 6 and p[0] == "0" and p[1].isdigit():
        if p[2] == "*" and p[3] == "*" and p[4] == "*":
            return f"매시 {int(p[1])}분"
        if p[2].isdigit() and p[3] == "*" and p[4] == "*":
            return f"매일 {int(p[2]):02d}:{int(p[1]):02d}"
        if p[2].isdigit() and p[3] == "?" and p[4] == "*" and len(p) > 5 and p[5] not in ("*", "?"):
            return f"매주 {p[5]} {int(p[2]):02d}:{int(p[1]):02d}"
    return cron


@router.get("/agents/{agent_id}/issues/schedule", operation_id="quality_issue_schedule")
async def issue_schedule(agent_id: str, x: Ctx = Depends(ctx)):
    """문제 찾기 예약 — 원본 = Lakeflow Jobs 일정(``quality_issue_scan``, 모든 게시 에이전트 · 최근 2시간). 에이전트마다
    '정기 실행 결과를 문제함에 받기'만 고름 (quality.agent_settings.scan). Issue Detection 예약은 Databricks 실험 화면."""
    a, _ = await agent_for(x, agent_id)
    exp = need_exp(a)
    async with get_state().engine.connect() as conn:
        scan_cfg = (await settings_of(conn, a["id"]))["scan"]
    out: dict[str, Any] = {"receive": scan_cfg.get("scheduled", True), "native_link": ml_link(exp, "issues"),
                           "job": None, "recent": []}
    try:
        jid = await job_id("quality_issue_scan")

        def read():
            from databricks.sdk import WorkspaceClient

            w = WorkspaceClient()
            j = w.jobs.get(jid)
            runs = list(w.jobs.list_runs(job_id=jid, limit=5))
            return j, runs
        j, runs = await asyncio.to_thread(read)
        sch = j.settings.schedule
        params = {p.name: p.default for p in (j.settings.parameters or [])}
        out["job"] = {"id": jid, "name": j.settings.name, "cron": getattr(sch, "quartz_cron_expression", None),
                      "label": cron_label(getattr(sch, "quartz_cron_expression", None)),
                      "timezone": getattr(sch, "timezone_id", None),
                      "paused": str(getattr(getattr(sch, "pause_status", None), "value", "")) == "PAUSED",
                      "window_h": params.get("since_h"), "url": f"{observe.host()}/jobs/{jid}"}
        out["recent"] = [{"run_id": r.run_id, "start_ms": r.start_time,
                          "trigger": getattr(getattr(r, "trigger", None), "value", None),
                          "state": getattr(getattr(getattr(r, "state", None), "result_state", None), "value", None)
                          or getattr(getattr(getattr(r, "state", None), "life_cycle_state", None), "value", None)}
                         for r in runs]
    except Problem as e:
        out["job_error"] = e.title if hasattr(e, "title") else str(e)
    except Exception as e:  # noqa: BLE001 — schedule is informational
        out["job_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    return out


class ScheduleIn(BaseModel):
    receive: bool


@router.put("/agents/{agent_id}/issues/schedule", operation_id="quality_issue_schedule_set")
async def issue_schedule_set(agent_id: str, body: ScheduleIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    async with get_state().engine.begin() as conn:
        cur = (await settings_of(conn, a["id"]))["scan"]
        scan_cfg = {**cur, "scheduled": body.receive}
        stmt = insert(T_SETTINGS).values(agent_id=a["id"], scan=scan_cfg, updated_by=x.email)
        await conn.execute(stmt.on_conflict_do_update(index_elements=["agent_id"],
                                                      set_={"scan": scan_cfg, "updated_by": x.email,
                                                            "updated_at": func.now()}))
    await audit_rec(x, "quality.scan.schedule", str(a["id"]), a, {"receive": body.receive})
    return {"ok": True, "receive": body.receive}


async def scheduled_off(conn) -> set[str]:
    """Agents that opted out of the hourly scan results."""
    rows = (await conn.execute(select(T_SETTINGS.c.agent_id, T_SETTINGS.c.scan))).all()
    return {str(aid) for aid, sc in rows if (sc or {}).get("scheduled") is False}


# ── 전문가 검토 = MLflow 라벨링 세션 (Review App) ─────────────────────────────────────
LABEL_PRESETS = {
    "fact": {"name": "factual_correct", "kind": "feedback", "title": "답이 사실과 맞나요?", "input": "yes_no"},
    "expected_response": {"name": "expected_response", "kind": "expectation", "title": "맞는 답을 적어 주세요", "input": "text"},
    "expected_facts": {"name": "expected_facts", "kind": "expectation", "title": "꼭 들어갈 사실을 적어 주세요", "input": "text"},
}
_LABEL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class LabelQ(BaseModel):
    preset: Literal["fact", "expected_response", "expected_facts"] | None = None
    name: str | None = None
    title: str | None = Field(default=None, max_length=200)
    kind: Literal["feedback", "expectation"] = "feedback"
    input: Literal["yes_no", "category", "number", "text"] = "yes_no"
    categories: list[str] | None = None


def label_questions(qs: list[LabelQ]) -> list[dict]:
    """검토 질문 → label schema 정의 (이름 겹침 · 잘못된 이름 막음 — pure)."""
    out: dict[str, dict] = {}
    for q in qs:
        if q.preset:
            d = dict(LABEL_PRESETS[q.preset])
        else:
            if not q.name or not _LABEL_NAME.match(q.name):
                raise Problem(400, "BAD_LABEL_NAME", "검토 질문 이름은 소문자 · 숫자 · 밑줄 2~40자입니다", q.name or "")
            if not (q.title or "").strip():
                raise Problem(400, "LABEL_TITLE_REQUIRED", "검토 질문 제목을 적어 주세요")
            d = {"name": q.name, "kind": q.kind, "title": q.title.strip(), "input": q.input,
                 "categories": [c.strip() for c in (q.categories or []) if c.strip()][:20] or None}
        out[d["name"]] = d
    if not out:
        raise Problem(400, "LABEL_QUESTION_REQUIRED", "검토 질문을 하나 이상 고르세요")
    return list(out.values())


class LabelingIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    users: list[str] = Field(default_factory=list, max_length=50)
    questions: list[LabelQ] = Field(min_length=1, max_length=10)
    trace_ids: list[str] = Field(default_factory=list, max_length=100)
    dataset: bool = False
    record_ids: list[str] = Field(default_factory=list, max_length=200)


@router.get("/agents/{agent_id}/labeling", operation_id="quality_labeling")
async def labeling(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    exp = need_exp(a)
    names = [s["name"] for s in await _scorers(a["id"])]
    try:
        sessions = await asyncio.to_thread(observe.GW.labeling_sessions, exp)
        return {"available": True, "sessions": sessions, "presets": LABEL_PRESETS, "scorers": names,
                "link": ml_link(exp, "labeling-sessions")}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "sessions": [], "presets": LABEL_PRESETS, "scorers": names,
                "link": ml_link(exp, "labeling-sessions"), "reason": f"{type(e).__name__}: {str(e)[:200]}"}


async def _dataset_uc(a: dict) -> str | None:
    async with get_state().engine.connect() as conn:
        ds = repo.row((await conn.execute(select(T_DATASETS).where(T_DATASETS.c.agent_id == a["id"]))).first())
    return (ds or {}).get("uc_name")


def dataset_trace_ids(recs: list[dict], record_ids: list[str] | None = None) -> tuple[list[str], int]:
    """시험 문제 행 → 검토에 넣을 원래 트레이스 (트레이스에서 온 행만) + 넣지 못한 행 수 (pure)."""
    pick = [r for r in recs if not record_ids or r.get("dataset_record_id") in record_ids]
    ids = [((r.get("tags") or {}).get("trace_id")) for r in pick]
    return sorted({t for t in ids if t}), sum(1 for t in ids if not t)


async def _review_traces(a: dict, trace_ids: list[str], dataset: bool, record_ids: list[str] | None) -> tuple[list[str], int]:
    if not dataset:
        return list(dict.fromkeys(trace_ids)), 0
    ds = await _dataset_uc(a)
    if not ds:
        raise Problem(409, "DATASET_EMPTY", "시험 문제가 아직 없습니다")
    recs = await asyncio.to_thread(observe.GW.dataset_records, ds)
    ids, skipped = dataset_trace_ids(recs, record_ids)
    return list(dict.fromkeys(trace_ids + ids)), skipped


@router.post("/agents/{agent_id}/labeling", status_code=201, operation_id="quality_labeling_create")
async def labeling_create(agent_id: str, body: LabelingIn, x: Ctx = Depends(ctx)):
    """검토 요청 = 라벨링 세션 만들기 + 검토 질문(label schema) + 항목(트레이스 · 시험 문제) 넣기. 원본 = MLflow Review App.
    검토자로 지정한 사람은 실험 쓰기 권한을 자동으로 받습니다 (MLflow 동작)."""
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    users = sorted({u.strip().lower() for u in body.users if u.strip()})
    bad = [u for u in users if not _EMAIL.match(u)]
    if bad:
        raise Problem(400, "BAD_REVIEWER", "검토자 이메일을 확인하세요", ", ".join(bad))
    if not body.trace_ids and not body.dataset:
        raise Problem(400, "NOTHING_TO_REVIEW", "검토할 트레이스나 시험 문제를 고르세요")
    qs = label_questions(body.questions)
    tids, skipped = await _review_traces(a, body.trace_ids, body.dataset, body.record_ids or None)
    if not tids:
        raise Problem(409, "NO_TRACES_TO_REVIEW", "검토에 넣을 트레이스가 없습니다",
                      f"트레이스에서 오지 않은 시험 문제 {skipped}행은 원래 대화가 없어 검토에 넣을 수 없습니다")

    def go():
        schemas = [observe.GW.label_schema_ensure(exp, name=q["name"], kind=q["kind"], title=q["title"],
                                                  input_kind=q["input"], categories=q.get("categories")) for q in qs]
        s = observe.GW.labeling_session_create(exp, name=body.name.strip(), users=users, schemas=schemas)
        return s, observe.GW.labeling_session_add(exp, s["id"], trace_ids=tids)
    try:
        s, n = await asyncio.wait_for(asyncio.to_thread(go), timeout=180)
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "LABELING_FAILED", "검토 요청을 만들지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.labeling.create", s["id"], a, {"name": s["name"], "users": users,
                                                              "questions": [q["name"] for q in qs], "items": n})
    return s | {"added": n, "skipped_rows": skipped}


class LabelItemsIn(BaseModel):
    trace_ids: list[str] = Field(default_factory=list, max_length=100)
    dataset: bool = False
    record_ids: list[str] = Field(default_factory=list, max_length=200)


@router.post("/agents/{agent_id}/labeling/{run_id}/items", operation_id="quality_labeling_add")
async def labeling_add(agent_id: str, run_id: str, body: LabelItemsIn, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    if not re.match(r"^[A-Za-z0-9]{8,64}$", run_id):
        raise Problem(400, "BAD_SESSION_ID", "검토 세션 ID 가 올바르지 않습니다")
    if not body.trace_ids and not body.dataset:
        raise Problem(400, "NOTHING_TO_REVIEW", "검토할 트레이스나 시험 문제를 고르세요")
    tids, skipped = await _review_traces(a, body.trace_ids, body.dataset, body.record_ids or None)
    try:
        n = await asyncio.to_thread(observe.GW.labeling_session_add, exp, run_id, trace_ids=tids)
    except LookupError as e:
        raise not_found("검토 세션") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "LABELING_FAILED", "검토 항목을 넣지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    await audit_rec(x, "quality.labeling.items", run_id, a, {"traces": len(tids), "dataset": body.dataset})
    return {"added": n, "skipped_rows": skipped}


# ── 판정 기준 맞추기 = MLflow judge.align (MemAlign) — 사람 피드백과 판정이 다른 곳을 줄임 ──────────────
ALIGN_MIN = 10  # 같은 이름의 사람 피드백 수 (목업 조건)
ALIGNABLE = ("judge", "guidelines")


def align_pairs(infos: list[Any], name: str) -> list[dict]:
    """TraceInfo 목록 → 같은 이름 사람 판단 · 판정기 판정 짝 (최신 것 하나씩 — pure)."""
    out = []
    for info in infos:
        rows = [r for r in observe.assessment_rows(info) if r["name"] == name and r["kind"] == "feedback"]
        human = sorted([r for r in rows if r["source_type"] == "HUMAN"], key=lambda r: r.get("time_ms") or 0)
        judge = sorted([r for r in rows if r["source_type"] in ("LLM_JUDGE", "CODE")], key=lambda r: r.get("time_ms") or 0)
        if not human:
            continue
        h, j = human[-1], (judge[-1] if judge else None)
        tr = observe.trace_row(info)
        hv, jv = value_ok(h["value"]), (value_ok(j["value"]) if j else None)
        out.append({"trace_id": tr["trace_id"], "question": (tr.get("question") or "")[:300], "human": h["value"],
                    "human_ok": hv, "human_rationale": h.get("rationale"), "by": h.get("source_id"),
                    "judge": j["value"] if j else None, "judge_ok": jv, "judge_rationale": (j or {}).get("rationale"),
                    "agree": None if jv is None or hv is None else hv == jv})
    return out


def agreement(pairs: list[dict]) -> float | None:
    both = [p for p in pairs if p["agree"] is not None]
    return round(sum(p["agree"] for p in both) / len(both), 4) if both else None


async def _human_infos(exp: str, since_days: int = 90, cap: int = 600) -> list[Any]:
    def go():
        since = int((time.time() - since_days * 86400) * 1000)
        infos, tok = [], None
        while len(infos) < cap:
            page, tok = observe.GW.search(exp, filter_string=f"trace.timestamp_ms > {since}", max_results=200, page_token=tok)
            infos += list(page)
            if not tok:
                break
        return infos
    return await asyncio.to_thread(go)


async def _scorer_row(a: dict, name: str) -> dict:
    async with get_state().engine.connect() as conn:
        s = repo.row((await conn.execute(select(T_SCORERS).where(and_(T_SCORERS.c.agent_id == a["id"],
                                                                      T_SCORERS.c.name == name)))).first())
    if s is None:
        raise not_found("채점 기준")
    return s


async def _apply_align(a: dict, s: dict) -> dict:
    """Finished align run → new scorer recipe version (instructions = aligned instructions). Idempotent."""
    cfg = dict(s["config"] or {})
    run = dict(cfg.get("align") or {})
    if not run.get("job_run_id") or run.get("applied"):
        return run
    jr = await job_state(run["job_run_id"])
    if not jr or jr["state"] not in ("succeeded", "failed"):
        run["state"] = (jr or {}).get("state") or "queued"
        return run
    res = jr.get("result") or {}
    if jr["state"] == "failed" or not res.get("ok") or not res.get("instructions"):
        run |= {"state": "failed", "applied": True, "error": (res.get("error") or jr.get("error") or "")[:500]}
        new_cfg = {**cfg, "align": run}
    elif not res.get("guidelines"):  # 사람 판단과 판정이 이미 같음 — 새 버전 없이 끝
        run |= {"state": "succeeded", "applied": True, "n": res.get("n_traces"), "added": [], "version": None}
        new_cfg = {**cfg, "align": run}
    else:
        ver = int(cfg.get("version") or 1) + 1
        hist = list(cfg.get("history") or [])[-9:] + [{"version": ver - 1, "kind": cfg.get("kind"),
                                                       "instructions": cfg.get("instructions"),
                                                       "guidelines": cfg.get("guidelines")}]
        run |= {"state": "succeeded", "applied": True, "n": res.get("n_traces"), "added": res.get("guidelines") or [],
                "version": ver}
        new_cfg = {**{k: v for k, v in cfg.items() if k != "guidelines"}, "kind": "judge",
                   "instructions": res["instructions"], "value_type": cfg.get("value_type") or "categorical",
                   "categories": cfg.get("categories") or (["yes", "no"] if cfg.get("kind") == "guidelines" else None),
                   "version": ver, "history": hist, "align": run}
        new_cfg = {k: v for k, v in new_cfg.items() if v is not None}
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_SCORERS).where(T_SCORERS.c.id == s["id"])
                           .values(config=new_cfg, kind=new_cfg.get("kind", s["kind"]), updated_at=func.now()))
    return run


@router.get("/agents/{agent_id}/scorers/{name}/align", operation_id="quality_scorer_align_state")
async def scorer_align_state(agent_id: str, name: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    exp = need_exp(a)
    s = await _scorer_row(a, name)
    run = await _apply_align(a, s)
    s = await _scorer_row(a, name)
    cfg = s["config"] or {}
    pairs = align_pairs(await _human_infos(exp), name)
    ok = cfg.get("kind") in ALIGNABLE
    return {"name": name, "kind": cfg.get("kind"), "version": int(cfg.get("version") or 1), "alignable": ok,
            "why": None if ok else "기본 제공 판정 · 코드 검사는 판정 지시를 바꿀 수 없어 맞추기 대상이 아닙니다",
            "human_n": len(pairs), "judged_n": sum(p["judge"] is not None for p in pairs), "min_needed": ALIGN_MIN,
            "agreement": agreement(pairs), "disagreements": [p for p in pairs if p["agree"] is False][:20],
            "run": run or None, "history": [{"version": h.get("version")} for h in cfg.get("history") or []],
            "how": "같은 이름의 사람 피드백(트레이스 피드백 · 전문가 검토) → MLflow judge.align(MemAlign) → 판정 지시 새 버전"}


@router.post("/agents/{agent_id}/scorers/{name}/align", status_code=202, operation_id="quality_scorer_align")
async def scorer_align(agent_id: str, name: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id, write=True)
    exp = need_exp(a)
    s = await _scorer_row(a, name)
    cfg = dict(s["config"] or {})
    if cfg.get("kind") not in ALIGNABLE:
        raise Problem(409, "NOT_ALIGNABLE", "이 채점 기준은 맞추기 대상이 아닙니다", "말로 규칙 · 맞춤 판정기만 맞출 수 있습니다")
    if (cfg.get("align") or {}).get("job_run_id") and not (cfg.get("align") or {}).get("applied"):
        raise Problem(409, "ALIGN_RUNNING", "맞추기가 이미 진행 중입니다")
    pairs = align_pairs(await _human_infos(exp), name)
    if len(pairs) < ALIGN_MIN:
        raise Problem(409, "ALIGN_NEEDS_FEEDBACK", f"같은 이름의 사람 피드백이 {ALIGN_MIN}건 이상 필요합니다",
                      f"지금 {len(pairs)}건 — 트레이스 피드백이나 전문가 검토로 '{name}' 판단을 더 받으세요")
    params = {"experiment_id": exp, "scorer_b64": _b64({k: v for k, v in cfg.items() if k not in ("history", "align")}),
              "trace_ids_b64": _b64([p["trace_id"] for p in pairs][:200])}
    jr = await submit("quality_align", subject_id=a["id"], params=params, by=x.email)
    run = {"job_run_id": str(jr["id"]), "run_id": jr["run_id"], "state": "queued", "by": x.email,
           "at": repo.now().isoformat(), "from_version": int(cfg.get("version") or 1), "agreement_before": agreement(pairs)}
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_SCORERS).where(T_SCORERS.c.id == s["id"])
                           .values(config={**cfg, "align": run}, updated_at=func.now()))
    await audit_rec(x, "quality.scorer.align", name, a, {"traces": len(pairs)})
    return run


# ── 기준 아래면 알림 = Databricks SQL 알림 (Alerts v2) — 동적 뷰 dash_assessments 의 운영 채점 통과율 ──────────
_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
ALERT_WINDOWS = {"day": ("1 DAY", "0 0 9 * * ?", "하루 통과율"), "hour": ("1 HOUR", "0 5 * * * ?", "1시간 통과율")}


def alert_sql(loc: str, project_key: str, agent: str, scorer: str, window: str) -> str:
    """운영 채점 통과율(%) 한 줄 — 값은 엄격 검사 뒤 글자로 넣음 (Alerts v2 query_text, pure)."""
    if not _KEY.match(project_key) or not _KEY.match(agent) or not _LABEL_NAME.match(scorer):
        raise Problem(400, "BAD_ALERT_TARGET", "알림 대상 이름이 올바르지 않습니다")
    if not re.match(r"^[A-Za-z0-9_]+\.[A-Za-z0-9_]+$", loc):
        raise Problem(400, "BAD_ALERT_SOURCE", "알림 원천 위치가 올바르지 않습니다")
    iv = ALERT_WINDOWS[window][0]
    return (f"SELECT round(100 * avg(coalesce(CAST(value_bool AS INT), CASE WHEN value_num >= 0.5 THEN 1 ELSE 0 END)), 1) "
            f"AS pass_pct, count(*) AS n FROM {loc}.dash_assessments WHERE project_key = '{project_key}' "
            f"AND agent = '{agent}' AND name = '{scorer}' AND source_type IN ('LLM_JUDGE', 'CODE') "
            f"AND time >= current_timestamp() - INTERVAL {iv} HAVING count(*) > 0")


class AlertIn(BaseModel):
    scorer: str
    threshold_pct: float = Field(ge=1, le=100)
    window: Literal["day", "hour"] = "day"
    notify_me: bool = True
    notify_owners: bool = True
    destinations: list[str] = Field(default_factory=list, max_length=5)


def _alert_ref(cfg: dict) -> dict | None:
    return (cfg or {}).get("alert")


@router.get("/agents/{agent_id}/alerts", operation_id="quality_alerts")
async def alerts(agent_id: str, x: Ctx = Depends(ctx)):
    a, _ = await agent_for(x, agent_id)
    from backend.modules.ops import _caller_ws, dash_location

    rows = [s for s in await _scorers(a["id"]) if _alert_ref(s["config"])]
    items = []
    w = _caller_ws(x) if rows else None
    for s in rows:
        ref = _alert_ref(s["config"])
        v = {"scorer": s["name"], **ref}
        try:
            al = await asyncio.to_thread(w.alerts_v2.get_alert, ref["id"])
            ev = al.evaluation
            v |= {"state": getattr(getattr(ev, "state", None), "value", None), "last_evaluated_at": getattr(ev, "last_evaluated_at", None),
                  "lifecycle": getattr(getattr(al, "lifecycle_state", None), "value", None)}
        except Exception as e:  # noqa: BLE001 — deleted in Databricks or no access
            v |= {"state": "UNKNOWN", "read_error": f"{type(e).__name__}: {str(e)[:160]}"}
        v["url"] = f"{observe.host()}/sql/alerts-v2/{ref['id']}"
        items.append(v)
    dest: list[dict] = []
    try:
        def lst():
            from databricks.sdk import WorkspaceClient

            return [{"id": d.id, "name": d.display_name, "type": getattr(getattr(d, "destination_type", None), "value", None)}
                    for d in WorkspaceClient().notification_destinations.list()]
        dest = await asyncio.to_thread(lst)
    except Exception:  # noqa: BLE001 — destinations need workspace admin to read on some workspaces
        dest = []
    return {"items": items, "windows": {k: v[2] for k, v in ALERT_WINDOWS.items()}, "destinations": dest,
            "source": f"{dash_location()}.dash_assessments", "how": "Databricks SQL 알림이 정한 주기마다 통과율을 계산해 받는 곳에 보냄"}


@router.post("/agents/{agent_id}/alerts", status_code=201, operation_id="quality_alert_create")
async def alert_create(agent_id: str, body: AlertIn, x: Ctx = Depends(ctx)):
    """알림 = 만든 사람 소유 SQL 알림 (보는 사람 권한으로 동적 뷰를 읽음 — 그 사람 과제 행만)."""
    from databricks.sdk.service import sql as S

    from backend.modules.ops import _caller_ws, dash_location

    a, p = await agent_for(x, agent_id, write=True)
    s = await _scorer_row(a, body.scorer)
    if _alert_ref(s["config"]):
        raise Problem(409, "ALERT_EXISTS", "이 채점 기준에는 알림이 이미 있습니다 — 빼고 다시 만드세요")
    q = alert_sql(dash_location(), a["project_key"], a["name"], body.scorer, body.window)
    subs = []
    emails = ({x.email} if body.notify_me else set()) | ({p.get("owner_email")} if body.notify_owners and p.get("owner_email") else set())
    subs += [S.AlertV2Subscription(user_email=e) for e in sorted(e for e in emails if e)]
    subs += [S.AlertV2Subscription(destination_id=d) for d in body.destinations if re.match(r"^[A-Za-z0-9-]{8,64}$", d)]
    if not subs:
        raise Problem(400, "ALERT_RECEIVER_REQUIRED", "받는 곳을 하나 이상 고르세요")
    _iv, cron, wlabel = ALERT_WINDOWS[body.window]
    alert = S.AlertV2(
        display_name=f"[Agent Studio] {a['name']} · {body.scorer} {wlabel} {body.threshold_pct:g}% 아래"[:200],
        query_text=q, warehouse_id=get_state().settings.warehouse_id,
        custom_summary=f"{a['display_name'] or a['name']} — '{body.scorer}' 운영 채점 {wlabel}이 {body.threshold_pct:g}% 아래로 떨어졌습니다",
        evaluation=S.AlertV2Evaluation(
            source=S.AlertV2OperandColumn(name="pass_pct"), comparison_operator=S.ComparisonOperator.LESS_THAN,
            threshold=S.AlertV2Operand(value=S.AlertV2OperandValue(double_value=float(body.threshold_pct))),
            empty_result_state=S.AlertEvaluationState.OK,
            notification=S.AlertV2Notification(notify_on_ok=False, subscriptions=subs)),
        schedule=S.CronSchedule(quartz_cron_schedule=cron, timezone_id="Asia/Seoul"))
    w = _caller_ws(x)
    try:
        al = await asyncio.to_thread(w.alerts_v2.create_alert, alert)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "ALERT_CREATE_FAILED", "알림을 만들지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    ref = {"id": al.id, "threshold_pct": body.threshold_pct, "window": body.window, "owner": x.email,
           "receivers": sorted(e for e in emails if e) + [f"dest:{d}" for d in body.destinations]}
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_SCORERS).where(T_SCORERS.c.id == s["id"])
                           .values(config={**(s["config"] or {}), "alert": ref}, updated_at=func.now()))
    await audit_rec(x, "quality.alert.create", body.scorer, a, ref)
    return ref | {"url": f"{observe.host()}/sql/alerts-v2/{al.id}"}


@router.delete("/agents/{agent_id}/alerts/{scorer}", operation_id="quality_alert_delete")
async def alert_delete(agent_id: str, scorer: str, x: Ctx = Depends(ctx)):
    from backend.modules.ops import _caller_ws

    a, _ = await agent_for(x, agent_id, write=True)
    s = await _scorer_row(a, scorer)
    ref = _alert_ref(s["config"])
    if not ref:
        raise not_found("알림")
    try:
        await asyncio.to_thread(_caller_ws(x).alerts_v2.trash_alert, ref["id"])
    except Exception as e:  # noqa: BLE001 — already gone in Databricks → still drop the link
        log.warning("alert %s trash failed: %s", ref["id"], e)
    cfg = {k: v for k, v in (s["config"] or {}).items() if k != "alert"}
    async with get_state().engine.begin() as conn:
        await conn.execute(update(T_SCORERS).where(T_SCORERS.c.id == s["id"]).values(config=cfg, updated_at=func.now()))
    await audit_rec(x, "quality.alert.delete", scorer, a, {"id": ref["id"]})
    return {"ok": True}
