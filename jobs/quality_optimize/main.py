"""quality_optimize — 지침 자동 개선: MLflow ``optimize_prompts`` with ``GepaPromptOptimizer`` (Beta) on the agent's
evaluation dataset → the better template is registered as a NEW Prompt Registry version with alias ``candidate``
(the live alias is never moved — a person promotes it after an evaluation). 원본 = Prompt Registry + MLflow run.

The predict function renders the candidate instructions and calls the agent's model service through Unity Gateway
(the instructions are what is being optimized; tools are not exercised here).

Parameters: --root --experiment_id --prompt_uri (prompts:/<uc name>@<alias|version>) --dataset (UC table)
--model_service --scorers_b64 --reflection_model --max_metric_calls --eval_id
→ ``AGENT_STUDIO_RESULT=<json>``: {"ok", "prompt_name", "candidate_version", "initial_score", "final_score", "mlflow_run_id"}
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys

log = logging.getLogger("quality_optimize")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
MAX_CALLS = 300


def _paths(root: str) -> None:
    for p in ("packages/platform-core/src", "jobs/quality_evaluator"):
        sys.path.insert(0, os.path.join(root, p))


def prompt_name(uri: str) -> str:
    """prompts:/cat.sch.name@alias | prompts:/cat.sch.name/3 → cat.sch.name (pure, unit-tested)."""
    body = uri.removeprefix("prompts:/")
    return body.split("@", 1)[0].split("/", 1)[0]


def train_rows(df_records: list[dict], limit: int = 100) -> list[dict]:
    """Evaluation dataset records → optimize_prompts train data ({inputs: {question}, expectations})."""
    out = []
    for r in df_records:
        q = ((r.get("inputs") or {}).get("question") or "").strip()
        if q:
            out.append({"inputs": {"question": q}, "expectations": r.get("expectations") or {}})
    return out[:limit]


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k, d in (("root", ""), ("eval_id", ""), ("experiment_id", None), ("prompt_uri", None), ("dataset", None),
                 ("model_service", None), ("scorers_b64", ""), ("max_metric_calls", "100"),
                 ("reflection_model", "databricks:/databricks-claude-sonnet-5-5")):
        ap.add_argument(f"--{k}", default=d, required=d is None)
    a = ap.parse_args(argv)
    _paths(a.root or os.path.dirname(os.path.dirname(HERE)))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    from platform_core.jobs import emit_result

    mlflow.set_tracking_uri("databricks")
    mlflow.set_registry_uri("databricks-uc")
    try:
        import mlflow.genai.datasets as D
        import httpx
        from mlflow.genai.optimize import GepaPromptOptimizer

        from databricks.sdk import WorkspaceClient
        from scorer_lib import build

        rows = train_rows(D.get_dataset(name=a.dataset).to_df().to_dict(orient="records"))
        if len(rows) < 5:
            raise ValueError("평가 데이터셋에 질문이 5개 이상 있어야 지침을 개선할 수 있습니다")
        cfgs = json.loads(base64.b64decode(a.scorers_b64).decode()) if a.scorers_b64 else \
            [{"name": "correctness", "kind": "builtin", "builtin": "Correctness"}]
        scorers = [build(c, default_model=a.reflection_model) for c in cfgs]
        w = WorkspaceClient()
        url = f"{w.config.host.rstrip('/')}/ai-gateway/mlflow/v1/chat/completions"

        def predict(question: str) -> str:
            p = mlflow.genai.load_prompt(a.prompt_uri)  # optimize_prompts swaps in each candidate here
            r = httpx.post(url, headers=w.config.authenticate(), timeout=120, json={
                "model": a.model_service, "max_tokens": 1200, "messages": [
                    {"role": "system", "content": p.template}, {"role": "user", "content": question}]})
            r.raise_for_status()
            c = r.json()["choices"][0]["message"]["content"]
            return c if isinstance(c, str) else "".join(x.get("text", "") for x in c or [] if isinstance(x, dict))

        mlflow.set_experiment(experiment_id=a.experiment_id)
        with mlflow.start_run(run_name=f"지침 개선 · {(a.eval_id or '')[:8]}") as run:
            mlflow.set_tags({"agent_studio.eval_id": a.eval_id, "agent_studio.kind": "prompt_optimization"})
            res = mlflow.genai.optimize_prompts(
                predict_fn=predict, train_data=rows, prompt_uris=[a.prompt_uri], scorers=scorers,
                optimizer=GepaPromptOptimizer(reflection_model=a.reflection_model,
                                              max_metric_calls=min(int(a.max_metric_calls), MAX_CALLS)))
        best = res.optimized_prompts[0]
        name = prompt_name(a.prompt_uri)
        mlflow.genai.set_prompt_alias(name=name, alias="candidate", version=best.version)
        result = {"ok": True, "eval_id": a.eval_id, "prompt_name": name, "candidate_version": int(best.version),
                  "initial_score": getattr(res, "initial_eval_score", None),
                  "final_score": getattr(res, "final_eval_score", None), "mlflow_run_id": run.info.run_id}
    except Exception as e:
        emit_result({"ok": False, "eval_id": a.eval_id, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
