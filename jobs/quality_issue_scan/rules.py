"""Issue-inbox rules (stdlib only — unit-tested in apps/shell/tests/test_quality_rules.py).

A trace row is the normalized form of an MLflow TraceInfo::

    {"trace_id", "time_ms", "state", "ms", "tokens", "user", "session", "agent_id", "channel",
     "assessments": [{"name", "value", "source_type", "rationale", "kind"}]}

Rules (E3 S53 step 2): ERROR state · latency top · token spike · user dislike · production scorer failure ·
guardrail (a Unity Gateway service policy denied the call — tag ``agent_studio.guardrail`` set by the harness).
"""

from __future__ import annotations

import json
import statistics
from typing import Any

DEFAULTS = {"slow_floor_ms": 60000, "slow_pct": 0.9, "token_factor": 2.0, "token_floor": 50000, "min_window": 5}
FEEDBACK_NAME = "user_feedback"
CAUSE_NAME = "issue_cause"
CAUSES = ("tool_choice", "retrieval_miss", "ambiguous_instruction", "data_misread", "answer_format", "other")


def _get(o: Any, k: str, default=None):
    return o.get(k, default) if isinstance(o, dict) else getattr(o, k, default)


def total_tokens(meta: dict) -> int | None:
    raw = (meta or {}).get("mlflow.trace.tokenUsage")
    if not raw:
        return None
    try:
        u = json.loads(raw) if isinstance(raw, str) else raw
        return int(u.get("total_tokens") or 0) or None
    except (ValueError, TypeError, AttributeError):
        return None


def info_to_row(info: Any) -> dict:
    """MLflow TraceInfo (or dict with the same attribute names) → normalized row."""
    meta = _get(info, "trace_metadata") or {}
    tags = _get(info, "tags") or {}
    state = str(_get(info, "state", "") or "")
    state = state.split(".")[-1].upper()
    out = []
    for a in _get(info, "assessments") or []:
        src = _get(a, "source")
        fb, ex = _get(a, "feedback"), _get(a, "expectation")
        out.append({"name": _get(a, "name"), "value": _get(fb or ex or a, "value"),
                    "source_type": str(_get(src, "source_type", "") or "").split(".")[-1],
                    "source_id": _get(src, "source_id"), "rationale": _get(a, "rationale"),
                    "kind": "expectation" if ex is not None else "feedback",
                    "id": _get(a, "assessment_id")})
    return {"trace_id": _get(info, "trace_id"), "time_ms": _get(info, "request_time"), "state": state,
            "ms": _get(info, "execution_duration"), "tokens": total_tokens(meta),
            "user": meta.get("mlflow.trace.user"), "session": meta.get("mlflow.trace.session"),
            "agent_id": tags.get("agent_studio.agent_id"), "channel": tags.get("agent_studio.channel"),
            "version": tags.get("agent_studio.version"), "guardrail": tags.get("agent_studio.guardrail"),
            "assessments": out}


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


def classify(rows: list[dict], cfg: dict | None = None) -> list[dict]:
    """Rows → issues ``{"trace_id","agent_id","kind","score","detail","trace_time_ms"}`` (one per trace × kind)."""
    c = {**DEFAULTS, **(cfg or {})}
    ms = sorted(r["ms"] for r in rows if r.get("ms"))
    toks = [r["tokens"] for r in rows if r.get("tokens")]
    if len(ms) >= c["min_window"]:
        idx = min(len(ms) - 1, int(len(ms) * c["slow_pct"]))
        slow_cut = max(c["slow_floor_ms"], ms[idx])
    else:
        slow_cut = c["slow_floor_ms"]
    tok_cut = max(c["token_floor"], c["token_factor"] * statistics.median(toks)) if len(toks) >= c["min_window"] \
        else c["token_floor"] * c["token_factor"]
    issues = []

    def add(r, kind, score, detail):
        issues.append({"trace_id": r["trace_id"], "agent_id": r.get("agent_id"), "kind": kind, "score": score,
                       "detail": detail, "trace_time_ms": r.get("time_ms")})

    for r in rows:
        if r.get("channel") == "eval":
            continue  # evaluation replays are judged in step 6, not the inbox
        if r.get("guardrail"):  # Gateway policy decision — not an agent bug, so not also counted as "error"
            add(r, "guardrail", None, {"policy": str(r["guardrail"])[:300]})
        elif r.get("state") == "ERROR":
            add(r, "error", None, {"state": "ERROR"})
        if r.get("ms") and r["ms"] >= slow_cut:
            add(r, "slow", float(r["ms"]), {"ms": r["ms"], "cut_ms": slow_cut})
        if r.get("tokens") and r["tokens"] >= tok_cut:
            add(r, "tokens", float(r["tokens"]), {"tokens": r["tokens"], "cut": tok_cut})
        for a in r.get("assessments") or []:
            if a.get("kind") != "feedback" or a.get("name") == CAUSE_NAME:
                continue
            ok = value_ok(a.get("value"))
            if a.get("name") == FEEDBACK_NAME and a.get("source_type") == "HUMAN" and ok is False:
                add(r, "dislike", 0.0, {"comment": a.get("rationale"), "by": a.get("source_id")})
            elif a.get("name") != FEEDBACK_NAME and a.get("source_type") in ("LLM_JUDGE", "CODE") and ok is False:
                add(r, "scorer_fail", 0.0, {"scorer": a.get("name"), "rationale": (a.get("rationale") or "")[:500]})
    seen, out = set(), []
    for i in issues:  # one row per (trace, kind) — keep the first scorer failure
        k = (i["trace_id"], i["kind"])
        if k not in seen:
            seen.add(k)
            out.append(i)
    return out


def cause_of(row: dict) -> tuple[str | None, str | None]:
    for a in row.get("assessments") or []:
        if a.get("name") == CAUSE_NAME:
            return (str(a.get("value")) if a.get("value") is not None else None), a.get("rationale")
    return None, None


CAUSE_INSTRUCTIONS = """사용자가 불만을 표시했거나 실패한 에이전트 실행 기록입니다: {{ trace }}

실패 원인을 다음 중 하나로 분류하세요.
- tool_choice: 도구를 잘못 고르거나 필요한 도구를 부르지 않음
- retrieval_miss: 필요한 근거 문서 · 데이터를 찾지 못함
- ambiguous_instruction: 지시문이 모호해 엉뚱한 기준으로 답함
- data_misread: 데이터를 읽었지만 조건 · 집계를 잘못 적용함
- answer_format: 내용은 맞지만 형식 · 길이 · 출처 표기가 요구와 다름
- other: 위에 해당하지 않음
근거를 한두 문장으로 쓰세요."""
