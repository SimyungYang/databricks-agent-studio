"""``POST /feedback`` — 👍/👎 recorded on the *same* trace with ``mlflow.log_feedback`` (plan 7.10 step 3).

Only the person who had the conversation may rate it: the trace's ``mlflow.trace.user`` metadata must
match the trusted ``X-Forwarded-Email``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class FeedbackError(Exception):
    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code, self.status = code, status


def _trace_user(trace) -> str | None:
    info = getattr(trace, "info", None)
    meta = (getattr(info, "trace_metadata", None) or getattr(info, "request_metadata", None) or {})
    return meta.get("mlflow.trace.user") or (getattr(info, "tags", None) or {}).get("mlflow.trace.user")


def _get_trace_with_retry(get_trace: Callable[[str], Any], trace_id: str, attempts: int, wait_s: float):
    """Traces are exported asynchronously — a 👍 right after the answer can precede ingestion."""
    import time

    for i in range(attempts):
        try:
            t = get_trace(trace_id)
        except Exception:  # noqa: BLE001 — not yet queryable
            t = None
        if t is not None:
            return t
        if i + 1 < attempts:
            time.sleep(wait_s)
    return None


def log_user_feedback(body: dict[str, Any], email: str | None, *, get_trace: Callable[[str], Any],
                      log_feedback: Callable[..., Any], attempts: int = 10, wait_s: float = 3.0) -> dict[str, Any]:
    if not email:
        raise FeedbackError("UNAUTHENTICATED", "missing caller identity", 401)
    trace_id, value = body.get("trace_id"), body.get("value")
    if not isinstance(trace_id, str) or not trace_id:
        raise FeedbackError("INVALID_INPUT", "trace_id is required", 400)
    if not isinstance(value, bool):
        raise FeedbackError("INVALID_INPUT", "value must be true (👍) or false (👎)", 400)
    trace = _get_trace_with_retry(get_trace, trace_id, attempts, wait_s)
    if trace is None:
        raise FeedbackError("TRACE_NOT_FOUND", "trace not found", 404)
    owner = _trace_user(trace)
    if owner and owner.lower() != email.lower():
        raise FeedbackError("FORBIDDEN", "only the conversation owner can rate this answer", 403)
    from mlflow.entities import AssessmentSource, AssessmentSourceType

    comment = body.get("comment")
    a = log_feedback(trace_id=trace_id, name="user_feedback", value=value,
                     rationale=comment if isinstance(comment, str) and comment else None,
                     source=AssessmentSource(source_type=AssessmentSourceType.HUMAN, source_id=email),
                     metadata={"channel": str(body.get("channel", "hub-chat"))})
    return {"ok": True, "trace_id": trace_id, "assessment_id": getattr(a, "assessment_id", None),
            "owner_verified": bool(owner)}
