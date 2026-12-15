"""data_search_eval — compare search-option combinations of a document block on its evaluation set (DC-08).

For each combination (a Spec ``Retrieval`` dict) every evaluation question is searched with the SAME code the
harness uses (``harness.knowledge.search``) against the Databricks AI Search index, and scored:
  recall@1 · recall@k (expected document among the results) · MRR · mean / p95 latency, plus per-question ranks.
The shell shows the table and saves the chosen combination as the block's retrieval settings.

ACL: questions are searched with every group that appears in the block (search quality, not permissions).
Query rewrite options call the project model service through Unity AI Gateway with the job identity.
Last line: ``AGENT_STUDIO_RESULT=<json>``.

Parameters: --root --config_b64 (base64 JSON: block · evalset_table · warehouse_id · combos · k · model ·
max_questions) --eval_id
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import statistics
import sys
import time
import zlib
from typing import Any

log = logging.getLogger("data_search_eval")


def decode_config(b64: str) -> dict:
    raw = base64.b64decode(b64)
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    return json.loads(raw.decode("utf-8"))


def rank_of(hits: list, expected_doc: str | None, expected_chunk: str | None) -> int | None:
    """1-based rank of the first hit from the expected document (chunk id as fallback).

    Multi-document questions list several paths separated by ``|``: the rank is the position at which the
    LAST of them appears (all documents must be found), ``None`` if any is missing."""
    docs = [d for d in (expected_doc or "").split("|") if d]
    if len(docs) > 1:
        ranks = [rank_of(hits, d, None) for d in docs]
        return None if any(r is None for r in ranks) else max(ranks)
    for i, h in enumerate(hits, 1):
        if (docs and h.path == docs[0]) or (expected_chunk and h.chunk_id == expected_chunk):
            return i
    return None


def summarize(ranks: list[int | None], latencies: list[float], k: int) -> dict[str, Any]:
    n = len(ranks) or 1
    lat = sorted(latencies) or [0.0]
    return {"questions": len(ranks),
            "recall@1": round(sum(1 for r in ranks if r == 1) / n, 3),
            f"recall@{k}": round(sum(1 for r in ranks if r is not None and r <= k) / n, 3),
            "mrr": round(sum(1 / r for r in ranks if r) / n, 3),
            "latency_ms": round(statistics.mean(lat) * 1000),
            "p95_ms": round(lat[min(len(lat) - 1, int(len(lat) * 0.95))] * 1000)}


def label_of(r: dict) -> str:
    parts = [{"hybrid": "하이브리드", "ann": "벡터", "full_text": "키워드"}.get(r.get("mode", "hybrid"), r.get("mode"))]
    if r.get("rerank"):
        parts.append("리랭커")
    if r.get("code_match", True):
        parts.append("코드 일치")
    if (r.get("query_rewrite") or "none") != "none":
        parts.append({"rewrite": "질의 재작성", "hyde": "가상 답변", "multi_query": "다중 질의"}[r["query_rewrite"]])
    if r.get("synonyms_block"):
        parts.append("동의어")
    return " + ".join(parts)


def make_rewriter(w, model: str):
    import httpx

    from harness.knowledge import parse_rewrites, rewrite_prompt

    cache: dict[tuple, list[str]] = {}

    def rewrite(mode: str, question: str, n: int) -> list[str]:
        key = (mode, question, n)
        if key not in cache:
            r = httpx.post(w.config.host.rstrip("/") + "/ai-gateway/mlflow/v1/chat/completions",
                           headers=w.config.authenticate(), timeout=120,
                           json={"model": model, "max_tokens": 400,
                                 "messages": [{"role": "user", "content": rewrite_prompt(mode, question, n)}]})
            r.raise_for_status()
            c = r.json()["choices"][0]["message"]["content"]
            if isinstance(c, list):
                c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
            cache[key] = parse_rewrites(mode, c or "")
        return cache[key]

    return rewrite


def load_questions(w, warehouse_id: str, table: str, limit: int) -> list[dict]:
    from databricks.sdk.service.sql import StatementState

    r = w.statement_execution.execute_statement(
        statement=f"SELECT id, question, expected_doc, expected_chunk_id, kind FROM {table} "
                  f"ORDER BY created_at, id LIMIT {int(limit)}", warehouse_id=warehouse_id, wait_timeout="50s")
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state != StatementState.SUCCEEDED:
        raise RuntimeError(r.status.error.message if r.status.error else "evalset query failed")
    return [{"id": x[0], "question": x[1], "expected_doc": x[2], "expected_chunk_id": x[3], "kind": x[4]}
            for x in (r.result.data_array or [])]


def block_groups(w, warehouse_id: str, chunks_table: str) -> list[str]:
    from databricks.sdk.service.sql import StatementState

    r = w.statement_execution.execute_statement(
        statement=f"SELECT DISTINCT explode(allowed_groups) FROM {chunks_table}", warehouse_id=warehouse_id,
        wait_timeout="50s")
    while r.status.state in (StatementState.PENDING, StatementState.RUNNING):
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    return sorted(x[0] for x in (r.result.data_array or []) if x and x[0]) if r.result else []


def evaluate(w, cfg: dict) -> dict[str, Any]:
    from harness.knowledge import Block, retrieval_defaults, search

    block = Block.from_dict(cfg["block"])
    k = int(cfg.get("k") or 5)
    questions = load_questions(w, cfg["warehouse_id"], cfg["evalset_table"], int(cfg.get("max_questions") or 300))
    if cfg.get("kinds"):
        questions = [x for x in questions if x.get("kind") in set(cfg["kinds"])]
    if not questions:
        raise RuntimeError("evaluation set is empty")
    groups = cfg.get("groups") or block_groups(w, cfg["warehouse_id"], cfg["chunks_table"])
    rewriter = make_rewriter(w, cfg["model"]) if cfg.get("model") else None
    combos_out = []
    for combo in cfg["combos"]:
        r = retrieval_defaults(combo.get("retrieval")) | {"top_k": max(k, int((combo.get("retrieval") or {}).get(
            "top_k") or k)), "expand": "none"}
        ranks, lat, detail, errors = [], [], [], 0
        for qn in questions:
            t0 = time.time()
            try:
                hits = search(w, block, r, qn["question"], groups, rewriter=rewriter)
            except Exception as e:  # noqa: BLE001 — one failing query must not kill the comparison
                errors += 1
                hits = []
                log.warning("search failed (%s): %s", combo.get("label"), e)
            lat.append(time.time() - t0)
            rk = rank_of(hits, qn.get("expected_doc"), qn.get("expected_chunk_id"))
            ranks.append(rk if rk is None or rk <= k else None)
            detail.append({"id": qn["id"], "rank": rk, "top": [h.doc_title or h.chunk_id for h in hits[:3]]})
        kinds = sorted({qn.get("kind") or "기타" for qn in questions})
        by_kind = {kd: summarize([rk for rk, qn in zip(ranks, questions) if (qn.get("kind") or "기타") == kd],
                                 [t for t, qn in zip(lat, questions) if (qn.get("kind") or "기타") == kd], k)
                   for kd in kinds} if len(kinds) > 1 else {}
        combos_out.append({"label": combo.get("label") or label_of(r), "retrieval": combo.get("retrieval") or {},
                           "metrics": summarize(ranks, lat, k), "by_kind": by_kind, "errors": errors,
                           "detail": detail})
    best = max(range(len(combos_out)), key=lambda i: (combos_out[i]["metrics"][f"recall@{k}"],
                                                      combos_out[i]["metrics"]["mrr"],
                                                      -combos_out[i]["metrics"]["latency_ms"]))
    # questions where combinations disagree (shown as "질문별 차이")
    diffs = []
    for qi, qn in enumerate(questions):
        rs = [c["detail"][qi]["rank"] for c in combos_out]
        if len({r is not None and r <= k for r in rs}) > 1 or len(set(rs)) > 1 and any(r == 1 for r in rs):
            diffs.append({"question": qn["question"], "kind": qn.get("kind"),
                          "ranks": {c["label"]: c["detail"][qi]["rank"] for c in combos_out}})
    for c in combos_out:
        c.pop("detail")
    return {"ok": True, "k": k, "questions": len(questions), "groups": groups, "combos": combos_out,
            "best": best, "differences": diffs[:30]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    ap.add_argument("--config_b64", required=True)
    ap.add_argument("--eval_id", default="")
    a, _ = ap.parse_known_args(argv)
    if a.root:
        for p in ("packages/harness/src", "packages/platform-core/src"):
            sys.path.insert(0, f"{a.root.rstrip('/')}/{p}")
    logging.basicConfig(level=logging.INFO)
    from databricks.sdk import WorkspaceClient

    try:
        from platform_core.jobs import emit_result
    except ImportError:
        def emit_result(r):
            print("AGENT_STUDIO_RESULT=" + json.dumps(r, ensure_ascii=False, default=str, separators=(",", ":")),
                  flush=True)
    try:
        out = evaluate(WorkspaceClient(), decode_config(a.config_b64))
        out["eval_id"] = a.eval_id
        emit_result(out)
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("search eval failed")
        emit_result({"ok": False, "eval_id": a.eval_id, "error": str(e)[:2000]})
        raise


if __name__ == "__main__":
    main()  # no sys.exit: serverless marks SystemExit(0) as a failed run
