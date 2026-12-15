"""quality_simulate — 가상 사용자 시험: multi-turn conversations by MLflow ``ConversationSimulator`` → scored by
``mlflow.genai.evaluate`` in the agent's experiment (원본 = MLflow evaluation run + session traces).

The agent is called through its app (``/api/invocations``) with the flow-runner service principal (admin action 6,
secret scope ``agent-studio-flows``) — the same identity the workflow tasks use.

Parameters: --root --experiment_id --agent_ref --agent_name --runtime_url --cases_b64 (``[{goal, persona?}]``)
--scorers_b64 --max_turns --user_model --judge_model --eval_id
→ ``AGENT_STUDIO_RESULT=<json>``: {"ok", "mlflow_run_id", "metrics", "sessions"}
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
import time
import uuid

log = logging.getLogger("quality_simulate")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
SECRET_SCOPE = os.environ.get("AS_FLOW_SECRET_SCOPE", "agent-studio-flows")
MAX_CASES, MAX_TURNS = 20, 8


def _paths(root: str) -> None:
    for p in ("packages/platform-core/src", "jobs/quality_evaluator"):
        sys.path.insert(0, os.path.join(root, p))


def _b64json(s: str, default):
    return json.loads(base64.b64decode(s).decode("utf-8")) if s else default


def normalize_cases(cases: list[dict]) -> list[dict]:
    """[{goal, persona?, context?}] — goal required, capped (pure, unit-tested)."""
    out = []
    for c in cases or []:
        goal = str((c or {}).get("goal") or "").strip()
        if not goal:
            continue
        item = {"goal": goal[:1000]}
        if (c.get("persona") or "").strip():
            item["persona"] = str(c["persona"]).strip()[:600]
        out.append(item)
    return out[:MAX_CASES]


def last_user_text(messages: list[dict]) -> str:
    for m in reversed(messages or []):
        if m.get("role") == "user":
            c = m.get("content")
            return c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
    return ""


def m2m_token(host: str) -> str:
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    try:
        cid = w.dbutils.secrets.get(SECRET_SCOPE, "client-id")
        sec = w.dbutils.secrets.get(SECRET_SCOPE, "client-secret")
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"에이전트 호출용 서비스 주체가 아직 없습니다 — 시크릿 범위 {SECRET_SCOPE} (관리자 작업 6)") from e
    import httpx

    r = httpx.post(f"{host.rstrip('/')}/oidc/v1/token", auth=(cid, sec),
                   data={"grant_type": "client_credentials", "scope": "all-apis"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def make_predict(runtime_url: str, agent_ref: str, token_fn):
    """predict_fn for ConversationSimulator: Chat-Completions style ``messages`` + ``mlflow_session_id``."""
    import httpx

    def predict(messages: list[dict], mlflow_session_id: str | None = None, **_):
        body = {"id": str(uuid.uuid4()), "session_id": mlflow_session_id or f"sim-{uuid.uuid4()}", "stream": False,
                "input": {"agent_ref": agent_ref, "channel": "eval",
                          "messages": [{"role": "user", "content": last_user_text(messages)}]}}
        r = httpx.post(f"{runtime_url.rstrip('/')}/api/invocations", json=body, timeout=300,
                       headers={"Authorization": f"Bearer {token_fn()}"})
        if r.status_code >= 400:
            raise RuntimeError(f"agent HTTP {r.status_code}: {r.text[:300]}")
        out = r.json().get("output") or {}
        return {"role": "assistant", "content": out.get("answer") or ""}

    return predict


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k, d in (("root", ""), ("eval_id", ""), ("experiment_id", None), ("agent_ref", None), ("agent_name", "agent"),
                 ("runtime_url", None), ("cases_b64", None), ("scorers_b64", ""), ("max_turns", "5"),
                 ("user_model", "databricks:/databricks-claude-sonnet-5-5"),
                 ("judge_model", "databricks:/databricks-claude-sonnet-5-5")):
        ap.add_argument(f"--{k}", default=d, required=d is None)
    a = ap.parse_args(argv)
    _paths(a.root or os.path.dirname(os.path.dirname(HERE)))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    from platform_core.jobs import emit_result

    mlflow.set_tracking_uri("databricks")
    try:
        cases = normalize_cases(_b64json(a.cases_b64, []))
        if not cases:
            raise ValueError("가상 사용자 목표가 없습니다")
        from databricks.sdk import WorkspaceClient
        from mlflow.genai.simulators import ConversationSimulator

        host = WorkspaceClient().config.host
        cache: dict = {}

        def token():
            if not cache or time.time() - cache["t"] > 1800:
                cache.update(v=m2m_token(host), t=time.time())
            return cache["v"]

        sim = ConversationSimulator(test_cases=cases, max_turns=min(int(a.max_turns), MAX_TURNS), user_model=a.user_model)
        scorers = []
        cfgs = _b64json(a.scorers_b64, [])
        if cfgs:
            from scorer_lib import build

            scorers = [build(c, default_model=a.judge_model) for c in cfgs]
        mlflow.set_experiment(experiment_id=a.experiment_id)
        with mlflow.start_run(run_name=f"{a.agent_name} 가상 사용자 · {(a.eval_id or '')[:8]}") as run:
            mlflow.set_tags({"agent_studio.eval_id": a.eval_id, "agent_studio.agent_ref": a.agent_ref,
                             "agent_studio.kind": "simulation"})
            res = mlflow.genai.evaluate(data=sim, predict_fn=make_predict(a.runtime_url, a.agent_ref, token),
                                        scorers=scorers)
        metrics = {k: (float(v) if isinstance(v, (int, float)) else v) for k, v in (res.metrics or {}).items()}
        result = {"ok": True, "eval_id": a.eval_id, "mlflow_run_id": run.info.run_id, "metrics": metrics,
                  "cases": len(cases)}
    except Exception as e:
        emit_result({"ok": False, "eval_id": a.eval_id, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
