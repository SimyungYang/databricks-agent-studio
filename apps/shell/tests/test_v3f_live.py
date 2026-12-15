"""T190F LIVE — regs-helper (hr-regs) 품질 흐름 · 현황 대시보드를 실제 MLflow · UC · SQL · Job 으로.

Only with AS_V3F_LIVE_URL=http://127.0.0.1:8016 (the local shell from tests/dev_local_f.py — identity headers are
added there). Writes into the regs-helper experiment: one named feedback, one expectation, dataset rows, two scorers,
one evaluation run (max 3 rows, replayed with the local identity). Log: /tmp/t190f/live.log
"""

from __future__ import annotations

import json
import os
import time

import httpx
import pytest

URL = os.environ.get("AS_V3F_LIVE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="live run only (AS_V3F_LIVE_URL)")
AID = "01a26035-735b-7c51-8715-b424d8465434"
LOG: list[str] = []


def note(*a):
    LOG.append(" ".join(str(x) for x in a))
    print(*a, flush=True)


def call(method, path, **kw):
    r = httpx.request(method, URL + path, timeout=600, **kw)
    assert r.status_code < 500, f"{method} {path} → {r.status_code} {r.text[:600]}"
    return r


def test_live_regs_helper_quality_and_dashboard():
    try:
        _flow()
    finally:
        os.makedirs("/tmp/t190f", exist_ok=True)
        with open("/tmp/t190f/live.log", "w") as f:
            f.write("\n".join(LOG))


def _flow():
    q = f"/api/quality/agents/{AID}"
    # 1 traces (user permission check inside observe)
    tr = call("GET", f"/api/observe/agents/{AID}/traces?since_h=720&limit=100").json()
    live = [t for t in tr["items"] if t.get("channel") != "eval"]
    note("traces 30d:", len(tr["items"]), "live:", len(live), "channels:", sorted({t.get("channel") or "-" for t in live}))
    assert live
    t0 = live[0]["trace_id"]

    # 3.1 named feedback (HUMAN) → same trace assessments
    fb = call("POST", f"/api/quality/traces/{t0}/feedback", json={"agent_id": AID, "name": "factual_correct", "kind": "bool",
                                                                 "value": True, "rationale": "T190F 실측 — 근거 조항과 맞음"}).json()
    note("feedback:", fb)
    assert fb["ok"]
    d = call("GET", f"/api/observe/traces/{t0}?agent_id={AID}").json()
    names = [(a["name"], a["source_type"], a["value"]) for a in d["assessments"]]
    note("assessments:", names)
    assert ("factual_correct", "HUMAN", True) in names

    # 3.2 expectation + dataset (B1 inputs shape)
    ex = call("POST", f"/api/quality/traces/{t0}/expectations", json={
        "agent_id": AID, "expected_facts": ["근거 규정 이름과 번호를 밝힌다"], "add_to_dataset": True})
    note("expectation:", ex.status_code, ex.text[:300])
    assert ex.status_code == 200
    rec = call("POST", f"{q}/dataset/records", json={"records": [{
        "question": "그럼 반차를 쓰면 연차가 얼마나 줄어요?", "history": [{"role": "user", "content": "연차는 며칠인가요?"},
                                                         {"role": "assistant", "content": "연 15일입니다."}],
        "expected_facts": ["0.5일 차감"], "tags": {"topic": "휴가", "by": "t190f"}}]})
    note("record upsert:", rec.status_code, rec.text[:200])
    ds = call("GET", f"{q}/dataset").json()
    shapes = {}
    for r in ds["rows"]:
        shapes[r["shape"]] = shapes.get(r["shape"], 0) + 1
    note("dataset:", ds["uc_name"], "rows:", len(ds["rows"]), "shapes:", shapes, "versions:", len(ds.get("versions") or []),
         ds.get("versions_note"))
    assert any(r["shape"] == "messages" and r["history"] for r in ds["rows"])

    # 4 scorers
    call("POST", f"{q}/scorers/standard-set", json={"names": ["Safety", "RelevanceToQuery"]})
    call("POST", f"{q}/scorers", json={"name": "cites_source", "kind": "guidelines", "threshold": 0.5,
                                         "guidelines": ["규정 답에는 근거 문서 이름이나 번호를 밝힌다"]})
    sc = call("GET", f"{q}/scorers").json()["items"]
    note("scorers:", [(s["name"], s["kind"], s["monitor_state"]) for s in sc])
    assert {"safety", "cites_source"} <= {s["name"] for s in sc}

    # 2 native issues (Issue Detection Beta) — read
    nat = call("GET", f"{q}/issues/native").json()
    note("native issues:", nat["available"], len(nat["items"]))

    # 5 fix — prompt from Prompt Registry
    fx = call("GET", f"{q}/fix?trace_id={t0}").json()
    note("fix prompt:", fx["prompt"], "text chars:", len(fx.get("text") or ""))
    assert fx.get("text")

    # 6 evaluation (replay with the caller's identity → quality_evaluator job)
    ev = call("POST", f"{q}/evals", json={"scorer_names": ["safety", "relevance_to_query", "cites_source"], "max_rows": 3}).json()
    note("eval started:", ev)
    eid = ev["eval_id"]
    end = time.time() + 1800
    e = None
    while time.time() < end:
        e = call("GET", f"/api/quality/evals/{eid}").json()
        if e["status"] in ("succeeded", "failed"):
            break
        time.sleep(20)
    note("eval:", e["status"], e.get("error"), json.dumps(e.get("pass_rates")), "run", e.get("mlflow_run_id"),
         "gate", (e.get("gate") or {}).get("passed"))
    for row in e.get("rows") or []:
        note("  row:", (row.get("question") or "")[:40], {k: v.get("value") for k, v in (row.get("scores") or {}).items()},
             row.get("trace_id"))
    assert e["status"] == "succeeded"

    # dashboard (dynamic views, OBO SQL)
    for tab in ("usage", "cost", "quality"):
        r = call("GET", f"/api/ops/dash/{tab}?days=30")
        note("dash", tab, r.status_code, json.dumps(r.json().get("tiles") or r.json().get("month"), ensure_ascii=False)[:300])
        assert r.status_code == 200
    r = call("GET", "/api/ops/dash/usage?days=30&project=hr-regs").json()
    note("dash usage hr-regs:", r["tiles"], r["scope"])
    assert set(r["scope"]["projects"]) <= {"hr-regs"}
