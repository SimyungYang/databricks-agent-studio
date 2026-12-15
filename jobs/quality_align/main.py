"""quality_align — 판정 기준 맞추기: MLflow ``judge.align`` (기본 MemAlign) 로 판정기를 사람 판단에 맞춤.

Input = the scorer recipe (말로 규칙 · 맞춤 판정기 — make_judge 로 만들어짐) + traces that carry a HUMAN feedback with the
scorer's name (트레이스 피드백 · 전문가 검토). Output = the aligned judge's instructions (base instructions + distilled
guidelines). The shell stores them as the scorer recipe's next version; evaluation · monitoring jobs then build the
judge from those instructions (episodic examples are not carried over — semantic guidelines are).

Parameters: --root --experiment_id --scorer_b64 --trace_ids_b64 --reflection_model --embedding_model --judge_model
→ ``AGENT_STUDIO_RESULT=<json>``: {"ok", "instructions", "guidelines", "n_traces", "missing"}
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys

log = logging.getLogger("quality_align")
HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()


def _paths(root: str) -> None:
    for p in ("packages/platform-core/src", "jobs/quality_evaluator"):
        sys.path.insert(0, os.path.join(root, p))


def decode(b64: str):
    return json.loads(base64.b64decode(b64).decode("utf-8")) if b64 else None


def distilled(judge) -> list[str]:
    """MemoryAugmentedJudge → distilled guideline texts (empty for other optimizers — pure on the object)."""
    mem = getattr(judge, "_semantic_memory", None) or []
    return [str(getattr(g, "guideline_text", g)) for g in mem][:50]


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k, d in (("root", ""), ("experiment_id", None), ("scorer_b64", None), ("trace_ids_b64", None),
                 ("reflection_model", "databricks:/databricks-claude-sonnet-5-5"),
                 ("embedding_model", "databricks:/databricks-qwen3-embedding-0-6b"),
                 ("judge_model", "databricks:/databricks-claude-sonnet-5-5")):
        ap.add_argument(f"--{k}", default=d, required=d is None)
    a, _ = ap.parse_known_args(argv)
    _paths(a.root or os.path.dirname(os.path.dirname(HERE)))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow

    try:
        from platform_core.jobs import emit_result
    except ImportError:  # pragma: no cover
        def emit_result(r):
            print("AGENT_STUDIO_RESULT=" + json.dumps(r, ensure_ascii=False, default=str), flush=True)
    import scorer_lib

    mlflow.set_tracking_uri("databricks")
    try:
        cfg = decode(a.scorer_b64)
        ids = decode(a.trace_ids_b64) or []
        judge = scorer_lib.build(cfg, default_model=a.judge_model)
        traces, missing = [], []
        for t in ids:
            tr = mlflow.get_trace(t, silent=True)
            (traces if tr is not None else missing).append(tr if tr is not None else t)
        if not traces:
            raise RuntimeError("사람 피드백이 달린 트레이스를 읽지 못했습니다")
        from mlflow.genai.judges.optimizers import MemAlignOptimizer

        opt = MemAlignOptimizer(reflection_lm=a.reflection_model, embedding_model=a.embedding_model)
        aligned = judge.align(traces, optimizer=opt)
        out = {"ok": True, "instructions": aligned.instructions, "guidelines": distilled(aligned),
               "n_traces": len(traces), "missing": missing[:20]}
    except Exception as e:  # noqa: BLE001
        log.exception("align failed")
        out = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:1500]}"}
    emit_result(out)
    if not out["ok"]:
        raise SystemExit(1)
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
