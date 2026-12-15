"""quality_issue_scan — fill the issue inbox (E3 S53 step 2) from MLflow traces · assessments.

1 experiments: given (--agents_b64) or every agent experiment under --experiment_root
2 traces since --since_h hours (experiment trace store search — the runtime writes there, POC-22)
3 rules (rules.classify): ERROR · latency top · token spike · user dislike · production scorer failure
4 cause label (optional): ``make_judge("{{ trace }} …")`` on dislike · error · scorer failures without a label,
  logged back to the same trace as feedback ``issue_cause`` (LLM_JUDGE source) — visible in MLflow too
→ last line ``AGENT_STUDIO_RESULT=<json>``: {"ok", "since_ms", "experiments": [...], "issues": [...], "labeled"}

Parameters: --root --agents_b64 --since_h --label --label_limit --judge_model --experiment_root
"""

import argparse
import base64
import json
import logging
import os
import sys
import time

log = logging.getLogger("quality_issue_scan")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()


def _paths(root: str) -> None:
    sys.path.insert(0, f"{root.rstrip('/')}/packages/platform-core/src")
    sys.path.insert(0, f"{root.rstrip('/')}/jobs/quality_issue_scan")
    sys.path.insert(0, HERE)


def search_traces(experiment_id: str, filter_string: str | None, max_results: int = 500) -> list:
    """Trace infos of one experiment from its MLflow trace store.

    ``mlflow.search_traces(locations=[id])`` resolves a UC-linked experiment to its (empty) UC tables, while the
    shared runtime writes traces to the experiment location → use the store's experiment search (REST v3)."""
    from mlflow.tracking._tracking_service.utils import _get_store

    store = _get_store()
    out, token = [], None
    while len(out) < max_results:
        infos, token = store._search_traces(locations=[experiment_id], filter_string=filter_string,
                                            max_results=min(100, max_results - len(out)),
                                            order_by=["timestamp_ms DESC"], page_token=token)
        out.extend(infos)
        if not token or not infos:
            break
    return out


def discover(root_path: str) -> list[dict]:
    from mlflow import MlflowClient

    exps = MlflowClient().search_experiments(filter_string=f"name LIKE '{root_path.rstrip('/')}/%/%'",
                                             max_results=500)
    return [{"experiment_id": e.experiment_id, "name": e.name} for e in exps if "/runtime/" not in e.name]


def label_cause(trace_id: str, model: str) -> tuple[str | None, str | None]:
    import mlflow
    from mlflow.entities import AssessmentSource
    from mlflow.genai.judges import make_judge

    from rules import CAUSE_INSTRUCTIONS, CAUSE_NAME, CAUSES

    from typing import Literal

    trace = mlflow.get_trace(trace_id)
    if trace is None:
        return None, None
    judge = make_judge(name=CAUSE_NAME, instructions=CAUSE_INSTRUCTIONS, model=model,
                       feedback_value_type=Literal[CAUSES])  # type: ignore[valid-type]
    fb = judge(trace=trace)
    value = str(getattr(fb, "value", None) or "other")
    rationale = getattr(fb, "rationale", None)
    mlflow.log_feedback(trace_id=trace_id, name=CAUSE_NAME, value=value, rationale=rationale,
                        source=AssessmentSource(source_type="LLM_JUDGE", source_id=model))
    return value, rationale


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    ap.add_argument("--agents_b64", default="")
    ap.add_argument("--since_h", default="168")
    ap.add_argument("--label", default="true")
    ap.add_argument("--label_limit", default="10")
    ap.add_argument("--judge_model", default="databricks:/databricks-claude-sonnet-5-5")
    ap.add_argument("--experiment_root", default="/Shared/agent-studio")
    a = ap.parse_args(argv)
    _paths(a.root or os.path.dirname(os.path.dirname(HERE)))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

    import mlflow

    from platform_core.jobs import emit_result
    from rules import cause_of, classify, info_to_row

    mlflow.set_tracking_uri("databricks")
    try:
        targets = json.loads(base64.b64decode(a.agents_b64).decode()) if a.agents_b64 else discover(a.experiment_root)
        since_ms = int((time.time() - float(a.since_h) * 3600) * 1000)
        issues, per_exp, labeled = [], [], 0
        budget = int(a.label_limit)
        for t in targets:
            infos = search_traces(t["experiment_id"], f"attributes.timestamp_ms > {since_ms}")
            rows = [info_to_row(i) for i in infos]
            by_id = {r["trace_id"]: r for r in rows}
            found = classify(rows)
            for i in found:
                i["agent_id"] = i.get("agent_id") or t.get("agent_id")
                i["experiment_id"] = t["experiment_id"]
                lab, why = cause_of(by_id[i["trace_id"]])
                if lab is None and a.label == "true" and budget > 0 and i["kind"] in ("dislike", "error", "scorer_fail"):
                    try:
                        lab, why = label_cause(i["trace_id"], a.judge_model)
                        labeled += 1
                        for r in (by_id[i["trace_id"]],):  # the same trace may carry several kinds
                            r["assessments"].append({"name": "issue_cause", "value": lab, "rationale": why,
                                                     "kind": "feedback", "source_type": "LLM_JUDGE"})
                    except Exception as e:  # noqa: BLE001 — labeling is best effort
                        log.warning("cause label failed for %s: %s", i["trace_id"], e)
                    budget -= 1
                i["cause_label"], i["cause_rationale"] = lab, (why or "")[:1000] or None
            issues.extend(found)
            per_exp.append({"experiment_id": t["experiment_id"], "agent_id": t.get("agent_id"),
                            "traces": len(rows), "issues": len(found)})
        result = {"ok": True, "since_ms": since_ms, "experiments": per_exp, "issues": issues, "labeled": labeled}
    except Exception as e:
        emit_result({"ok": False, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
