"""quality_monitor_register — production monitoring of an agent's experiment (E3 S53 step 7).

Runs as the platform identity (the monitoring job runs with the first registrant's rights — E3 S92).
1 monitoring SQL warehouse on the experiment (``set_databricks_monitoring_sql_warehouse_id``)
2 actions, in order, each a native call on the registered scorer:
  start   — ``build(cfg).register(name).start(sampling_config=ScorerSamplingConfig(rate, filter))``
  update  — ``get_scorer(name).update(sampling_config=…)``
  stop    — ``get_scorer(name).stop()``
  delete  — ``delete_scorer(name)``
  backfill— ``databricks.agents.scorers.backfill_scorers(experiment_id, scorers=[BackfillScorerConfig], start, end)``
3 snapshot: ``list_scorers(experiment_id)`` → name · sample rate · filter · status
→ ``AGENT_STUDIO_RESULT=<json>``: {"ok", "experiment_id", "actions": [{name, op, ok, error?, backfill_job_id?}], "scorers": [...]}

Parameters: --root --experiment_id --actions_b64 --warehouse_id --judge_model
"""

import argparse
import base64
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

log = logging.getLogger("quality_monitor_register")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()


def _paths(root: str) -> None:
    r = root.rstrip("/")
    for p in (f"{r}/packages/platform-core/src", f"{r}/jobs/quality_evaluator", f"{r}/jobs/quality_monitor_register",
              os.path.join(os.path.dirname(HERE), "quality_evaluator")):
        sys.path.insert(0, p)


def snapshot(experiment_id: str) -> list[dict]:
    from mlflow.genai.scorers import list_scorers

    out = []
    for s in list_scorers(experiment_id=experiment_id):
        st = getattr(s, "status", None)
        out.append({"name": s.name, "sample_rate": getattr(s, "sample_rate", None),
                    "filter_string": getattr(s, "filter_string", None),
                    "status": getattr(st, "value", str(st)) if st is not None else None})
    return out


def apply(experiment_id: str, act: dict, judge_model: str) -> dict:
    from mlflow.genai.scorers import ScorerSamplingConfig, delete_scorer, get_scorer

    from scorer_lib import build, monitorable

    op, cfg = act["op"], act.get("cfg") or {}
    name = act.get("name") or cfg.get("name")
    res = {"name": name, "op": op, "ok": True}
    sc = ScorerSamplingConfig(sample_rate=float(act.get("sample_rate") or 0.3),
                              filter_string=act.get("filter_string") or None)

    def existing():
        try:
            return get_scorer(name=name, experiment_id=experiment_id)
        except Exception:  # noqa: BLE001
            return None

    if op == "start":
        ok, why = monitorable(cfg)
        if not ok:
            raise ValueError(why)
        reg = existing() or build(cfg, default_model=judge_model).register(name=name, experiment_id=experiment_id)
        reg.start(name=name, experiment_id=experiment_id, sampling_config=sc)
    elif op == "update":
        reg = existing()
        if reg is None:
            raise ValueError(f"scorer {name} is not registered")
        reg.update(name=name, experiment_id=experiment_id, sampling_config=sc)
    elif op == "stop":
        reg = existing()
        if reg is not None:
            reg.stop(name=name, experiment_id=experiment_id)
    elif op == "delete":
        if existing() is not None:
            delete_scorer(name=name, experiment_id=experiment_id)
    elif op == "backfill":
        from databricks.agents.scorers import BackfillScorerConfig, backfill_scorers

        reg = existing()
        if reg is None:
            raise ValueError(f"scorer {name} is not registered")
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=float(act.get("days") or 7))
        job = backfill_scorers(experiment_id=experiment_id,
                               scorers=[BackfillScorerConfig(scorer=reg, sample_rate=act.get("sample_rate"))],
                               start_time=start, end_time=end)
        res["backfill_job_id"] = str(job)
        res["window"] = [start.isoformat(), end.isoformat()]
    else:
        raise ValueError(f"unknown op {op}")
    return res


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k, d in (("root", ""), ("experiment_id", None), ("actions_b64", None), ("warehouse_id", ""),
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
        actions = json.loads(base64.b64decode(a.actions_b64).decode("utf-8"))
        warehouse = None
        if a.warehouse_id:
            try:
                from mlflow.tracing import set_databricks_monitoring_sql_warehouse_id

                set_databricks_monitoring_sql_warehouse_id(a.warehouse_id, a.experiment_id)
                warehouse = a.warehouse_id
            except Exception as e:  # noqa: BLE001 — experiment-store traces do not need it
                warehouse = f"skipped: {type(e).__name__}: {str(e)[:200]}"
        done = []
        for act in actions:
            try:
                done.append(apply(a.experiment_id, act, a.judge_model))
            except Exception as e:  # noqa: BLE001 — report per action
                done.append({"name": act.get("name") or (act.get("cfg") or {}).get("name"), "op": act.get("op"),
                             "ok": False, "error": f"{type(e).__name__}: {str(e)[:600]}"})
        result = {"ok": all(d["ok"] for d in done), "experiment_id": a.experiment_id, "warehouse": warehouse,
                  "actions": done, "scorers": snapshot(a.experiment_id)}
        if not result["ok"]:
            result["error"] = "; ".join(f"{d['name']}: {d.get('error')}" for d in done if not d["ok"])[:1500]
    except Exception as e:
        emit_result({"ok": False, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
