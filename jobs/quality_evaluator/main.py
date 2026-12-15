"""quality_evaluator — evaluate one agent version on its evaluation dataset (E3 S53 step 6).

1 rows: evaluation dataset (``mlflow.genai.datasets.get_dataset(<UC table>)``) or inline --records_b64
2 replay: each row's question goes to the deployed agent on the shared runtime (same request shape as the hub,
  channel "eval"). Default: the shell already replayed with the *requesting user's* identity (agent tools run
  on-behalf-of the user) and passes ``--replays_b64`` [{inputs, expectations, answer, trace_id}]; without it this
  run's identity calls the runtime (serverless job tokens are rejected by the Apps proxy → needs an OAuth SP)
3 judge: ``mlflow.genai.evaluate(data=[{inputs, expectations, trace}], scorers=…, model_id=<agent>-<version>)``
  on those real traces → an Evaluation run in the agent's experiment, assessments on the same traces
→ ``AGENT_STUDIO_RESULT=<json>``: {"ok", "mlflow_run_id", "model_id", "metrics", "rows": [...], "scorers": [...]}
  ``rows`` = row ↔ evaluation trace links only; scores · answers are read from MLflow by the shell (N89 · N90)

Parameters: --root --eval_id --experiment_id --agent_ref --agent_name --version_label --dataset --records_b64
--scorers_b64 --runtime_url --max_workers --max_rows --judge_model
"""

import argparse
import base64
import json
import logging
import os
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("quality_evaluator")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()


def _paths(root: str) -> None:
    sys.path.insert(0, f"{root.rstrip('/')}/packages/platform-core/src")
    sys.path.insert(0, f"{root.rstrip('/')}/jobs/quality_evaluator")
    sys.path.insert(0, HERE)


def _b64json(s: str, default):
    """base64 JSON, or ``z:`` + base64 zlib JSON (compact replay lists)."""
    if not s:
        return default
    if s.startswith("z:"):
        import zlib

        return json.loads(zlib.decompress(base64.b64decode(s[2:])).decode("utf-8"))
    return json.loads(base64.b64decode(s).decode("utf-8"))


def question_of(inputs: dict) -> str:
    for k in ("question", "query", "request", "input"):
        if isinstance(inputs.get(k), str):
            return inputs[k]
    msgs = inputs.get("messages")
    inner = inputs.get("input")
    if isinstance(inner, dict) and isinstance(inner.get("messages"), list):  # B1 shape {"input": {"messages": [...]}}
        msgs = inner["messages"]
    if isinstance(msgs, list) and msgs:
        return str(msgs[-1].get("content", ""))
    return json.dumps(inputs, ensure_ascii=False)


def load_rows(dataset: str, records_b64: str, max_rows: int) -> list[dict]:
    rows = _b64json(records_b64, [])
    if not rows and dataset:
        import mlflow.genai.datasets as D

        df = D.get_dataset(name=dataset).to_df()
        for _, r in df.iterrows():
            rows.append({"inputs": dict(r.get("inputs") or {}), "expectations": dict(r.get("expectations") or {}),
                         "record_id": r.get("dataset_record_id")})
    return rows[:max_rows]


def auth_headers() -> dict[str, str]:
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().config.authenticate()


def ask(runtime_url: str, agent_ref: str, question: str, session_id: str, headers: dict, timeout: float = 300):
    """One non-streaming call to the shared runtime → (answer, trace_id, ms)."""
    import httpx

    t0 = time.time()
    body = {"id": str(uuid.uuid4()), "session_id": session_id, "stream": False,
            "input": {"agent_ref": agent_ref, "channel": "eval", "messages": [{"role": "user", "content": question}]}}
    r = httpx.post(f"{runtime_url.rstrip('/')}/api/invocations", json=body, headers=headers, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"runtime HTTP {r.status_code}: {r.text[:300]}")
    out = r.json().get("output") or {}
    return out.get("answer") or "", out.get("trace_id"), int((time.time() - t0) * 1000)


def wait_trace(trace_id: str, timeout_s: float = 240):
    import mlflow

    end = time.time() + timeout_s
    while time.time() < end:
        t = mlflow.get_trace(trace_id, silent=True)
        if t is not None and t.data.spans:
            return t
        time.sleep(3)
    return None


def compact_rows(result_df, rows: list[dict], answers: list[dict]) -> list[dict]:
    """evaluate() result_df (same order as ``data``; ``answers[i]["data_ix"]``) → link-only rows (N89 · N90)
    ``[{"i","question","record_id","trace_id","eval_trace_id","judged_on","ms","error"}]``.

    Scores · answers · expectations stay in MLflow: the judge assessments live on ``eval_trace_id`` (tagged with the
    evaluation run id) and the shell reads them from there. ``question`` is the row key for version comparison."""
    res = [r for _, r in result_df.iterrows()] if result_df is not None else []
    out = []
    for i, (row, ans) in enumerate(zip(rows, answers)):
        ix = ans.get("data_ix")
        r = res[ix] if ix is not None and ix < len(res) else None
        # the trace that carries this row's judge assessments; judged on the runtime trace → that same trace
        eval_tid = (r.get("trace_id") if r is not None else None) or \
            (ans.get("trace_id") if ans.get("judged_on") == "trace" else None)
        out.append({"i": i, "question": question_of(row["inputs"])[:500], "record_id": row.get("record_id"),
                    "trace_id": ans.get("trace_id"), "eval_trace_id": eval_tid, "judged_on": ans.get("judged_on"),
                    "ms": ans.get("ms"), "error": ans.get("error")})
    return out


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k, d in (("root", ""), ("eval_id", ""), ("experiment_id", None), ("agent_ref", None), ("agent_name", "agent"),
                 ("version_label", "v"), ("dataset", ""), ("records_b64", ""), ("scorers_b64", None),
                 ("runtime_url", ""), ("replays_b64", ""), ("max_workers", "4"), ("max_rows", "50"),
                 ("judge_model", "databricks:/databricks-claude-sonnet-5-5")):
        ap.add_argument(f"--{k}", default=d, required=d is None)
    a = ap.parse_args(argv)
    _paths(a.root or os.path.dirname(os.path.dirname(HERE)))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    os.environ.setdefault("MLFLOW_GENAI_EVAL_MAX_WORKERS", a.max_workers)

    import mlflow

    from platform_core.jobs import emit_result
    from scorer_lib import build

    mlflow.set_tracking_uri("databricks")
    try:
        cfgs = _b64json(a.scorers_b64, [])
        if not cfgs:
            raise ValueError("no scorers")
        scorers = [build(c, default_model=a.judge_model) for c in cfgs]
        names = [c["name"] for c in cfgs]
        replays = _b64json(a.replays_b64, [])
        rows = load_rows(a.dataset, a.records_b64, int(a.max_rows) if not replays else 10_000)
        if replays:  # keep the dataset rows the shell replayed, in its order (record id, else question)
            by_id = {r.get("record_id"): r for r in rows if r.get("record_id")}
            by_q = {question_of(r["inputs"]): r for r in rows}
            rows = [by_id.get(p.get("record_id")) or by_q.get(p.get("question")) or
                    {"inputs": {"question": p.get("question") or ""}, "expectations": {}} for p in replays]
        if not rows:
            raise ValueError("evaluation dataset is empty")
        sid = f"eval-{a.eval_id or uuid.uuid4().hex[:8]}"

        def one(ix_row):
            i, row = ix_row
            try:
                ans, tid, ms = ask(a.runtime_url, a.agent_ref, question_of(row["inputs"]), f"{sid}-{i}", headers)
                return {"answer": ans, "trace_id": tid, "ms": ms}
            except Exception as e:  # noqa: BLE001 — a failed call is a failed row, not a failed run
                return {"answer": "", "trace_id": None, "ms": None, "error": f"{type(e).__name__}: {str(e)[:300]}"}

        if replays:  # answers already produced by the shell with the requesting user's identity
            answers = [{"answer": r.get("answer") or "", "trace_id": r.get("trace_id"), "ms": r.get("ms"),
                        **({"error": r["error"]} if r.get("error") else {})} for r in replays]
        else:  # this run's identity calls the runtime (needs an OAuth identity the Apps proxy accepts)
            headers = auth_headers()
            with ThreadPoolExecutor(max_workers=int(a.max_workers)) as ex:
                answers = list(ex.map(one, enumerate(rows)))
        with ThreadPoolExecutor(max_workers=8) as ex:
            traces = list(ex.map(lambda x: wait_trace(x["trace_id"]) if x.get("trace_id") else None, answers))
        data = []
        for row, ans, tr in zip(rows, answers, traces):
            if tr is not None and not ans.get("answer"):
                ans["answer"] = getattr(tr.info, "response_preview", None) or ""
            if tr is None and not ans.get("answer"):
                ans.setdefault("error", "no answer")
                continue
            # the runtime's own trace when recorded (process judges see tool spans); else the answer sheet
            item = {"inputs": row["inputs"], "trace": tr} if tr is not None else \
                {"inputs": row["inputs"], "outputs": {"answer": ans["answer"]}}
            ans["judged_on"] = "trace" if tr is not None else "answer"
            ans["data_ix"] = len(data)
            if row.get("expectations"):
                item["expectations"] = row["expectations"]
            data.append(item)
        if not data:
            raise RuntimeError("no answer could be replayed: " + "; ".join({x.get("error", "") for x in answers})[:800])
        # set the experiment only now: with a UC-linked experiment active, get_trace("tr-…") resolves to the UC store
        mlflow.set_experiment(experiment_id=a.experiment_id)
        model = mlflow.set_active_model(name=re.sub(r"[/.%:]", "_", f"{a.agent_name}-{a.version_label}"))
        model_id = getattr(model, "model_id", None)
        with mlflow.start_run(run_name=f"{a.agent_name} {a.version_label} · {a.eval_id[:8]}") as run:
            mlflow.set_tags({"agent_studio.eval_id": a.eval_id, "agent_studio.version": a.version_label,
                             "agent_studio.agent_ref": a.agent_ref})
            res = mlflow.genai.evaluate(data=data, scorers=scorers, model_id=model_id)
        metrics = {k: (float(v) if isinstance(v, (int, float)) else v) for k, v in (res.metrics or {}).items()}
        out_rows = compact_rows(getattr(res, "result_df", None), rows, answers)
        result = {"ok": True, "eval_id": a.eval_id, "mlflow_run_id": run.info.run_id, "model_id": model_id,
                  "metrics": metrics, "rows": out_rows, "scorers": names, "replayed": len(data),
                  "failed_calls": sum(1 for x in answers if x.get("error"))}
    except Exception as e:
        emit_result({"ok": False, "eval_id": a.eval_id, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
