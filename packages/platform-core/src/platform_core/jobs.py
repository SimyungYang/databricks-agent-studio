"""Lakeflow Jobs gateway — submit a run, poll its state, read the JSON result the task printed.

Job tasks print one line ``AGENT_STUDIO_RESULT=<json>`` at the end; the app reads it from the task's
run output (``logs``). Jobs never write the app's Lakebase schemas directly (the app SP owns them).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

RESULT_MARKER = "AGENT_STUDIO_RESULT="


def parse_result(logs: str | None) -> dict[str, Any] | None:
    if not logs:
        return None
    for line in reversed(logs.splitlines()):
        line = line.strip()
        if line.startswith(RESULT_MARKER):
            try:
                return json.loads(line[len(RESULT_MARKER):])
            except json.JSONDecodeError:
                return None
    return None


def emit_result(result: dict[str, Any]) -> str:
    line = RESULT_MARKER + json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":"))
    print(line, flush=True)
    return line


@dataclass
class RunState:
    run_id: int
    state: str  # queued | running | succeeded | failed
    result: dict[str, Any] | None = None
    error: str | None = None
    url: str | None = None


def _map_state(run) -> str:
    st = run.state or run.status
    life = getattr(getattr(st, "life_cycle_state", None), "value", None)
    res = getattr(getattr(st, "result_state", None), "value", None)
    status_state = getattr(getattr(getattr(run, "status", None), "state", None), "value", None)
    if res == "SUCCESS":
        return "succeeded"
    if res in ("FAILED", "TIMEDOUT", "CANCELED", "MAXIMUM_CONCURRENT_RUNS_REACHED", "UPSTREAM_FAILED",
               "INTERNAL_ERROR"):
        return "failed"
    if life in ("INTERNAL_ERROR", "SKIPPED"):
        return "failed"
    if life in ("PENDING", "QUEUED", "BLOCKED", "WAITING_FOR_RETRY") or status_state in ("QUEUED", "PENDING"):
        return "queued"
    if life == "TERMINATED" and res is None:
        return "failed"
    return "running"


class JobsGateway:
    def __init__(self, workspace_client) -> None:
        self.w = workspace_client

    def run_now(self, job_id: int, params: dict[str, str], idempotency_token: str | None = None) -> int:
        r = self.w.jobs.run_now(job_id=int(job_id), job_parameters=params, idempotency_token=idempotency_token)
        return int(r.run_id)

    def get(self, run_id: int) -> RunState:
        run = self.w.jobs.get_run(run_id=int(run_id))
        state = _map_state(run)
        out = RunState(run_id=int(run_id), state=state, url=run.run_page_url)
        if state in ("succeeded", "failed") and run.tasks:
            task = run.tasks[-1]
            try:
                o = self.w.jobs.get_run_output(run_id=task.run_id)
                out.result = parse_result(o.logs)
                if state == "failed":
                    out.error = (o.error or "") + ("\n" + o.error_trace[-2000:] if o.error_trace else "")
            except Exception as e:  # output may be unavailable for a few seconds after termination
                out.error = out.error or f"output unavailable: {e}"
            if state == "failed" and not out.error:
                msg = getattr(getattr(run, "state", None), "state_message", None)
                out.error = msg or "job failed"
        return out
