"""1st working slice, end to end, against the DEPLOYED shell (plan 9.2) — real APIs, real jobs, real runtime.

project register → admin 1-click approve → provisioner job (groups · schema · volumes · grants · model service)
→ builder: template "업무 데이터 비서" + prompt + cite-and-clarify → version → publish job (experiment + UC traces ·
Prompt Registry @production · placement) → hub chat (SSE streaming) → 👎 feedback on the same trace → console turns
and trace detail show the feedback.

  AS_IT_SLICE=1 DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest tests/integration/test_slice.py -s
  (AS_SLICE_KEY reuses an existing project key; default creates a new one)
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_SLICE") != "1", reason="end-to-end slice against deployed apps")

SHELL = os.environ.get("AS_SHELL_URL", "https://agent-studio-shell-<workspace-id>.aws.databricksapps.com")
PROFILE = os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")


def token() -> str:
    out = subprocess.run(["databricks", "auth", "token", "-p", PROFILE], capture_output=True,
                         text=True, check=True).stdout
    return json.loads(out)["access_token"]


class Shell:
    def __init__(self):
        self.c = httpx.Client(base_url=SHELL, headers={"Authorization": f"Bearer {token()}"}, timeout=120)

    def req(self, method, path, expect=(200,), **kw):
        r = self.c.request(method, path, **kw)
        assert r.status_code in expect, f"{method} {path} → {r.status_code} {r.text[:600]}"
        return r.json() if r.headers.get("content-type", "").startswith("application/") else r.text

    def wait_job(self, job_run, timeout_s=900):
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            j = self.req("GET", f"/api/core/jobs/{job_run}")
            if j["state"] in ("succeeded", "failed"):
                return j
            time.sleep(8)
        raise AssertionError(f"job {job_run} did not finish in {timeout_s}s")


def test_end_to_end_slice():
    s = Shell()
    t0 = time.time()
    timings = {}
    me = s.req("GET", "/api/core/me")
    assert me["is_admin"] and me["has_user_token"], me
    key = os.environ.get("AS_SLICE_KEY") or f"demo-{uuid.uuid4().hex[:6]}"

    # 1 register (idempotent re-run with AS_SLICE_KEY)
    p = s.req("GET", f"/api/console/projects/{key}", expect=(200, 404))
    if p.get("code") == "NOT_FOUND":
        s.req("POST", "/api/console/projects", expect=(201,), json={
            "key": key, "name": f"슬라이스 시연 {key}", "purpose": "업무 데이터 비서 시연 (samples.wanderbricks)",
            "data_class": "internal"})
        p = s.req("GET", f"/api/console/projects/{key}")
    # 2 approve → provisioner
    if p["project"]["status"] == "pending_approval":
        r = s.req("POST", f"/api/core/approvals/{p['approval']['id']}/decide", expect=(202,),
                  json={"decision": "approved"}, headers={"Idempotency-Key": f"approve-{p['approval']['id']}"})
        j = s.wait_job(r["job_run"])
        assert j["state"] == "succeeded", j
        print("provisioner diff_count:", (j.get("result") or {}).get("diff_count"))
    p = s.req("GET", f"/api/console/projects/{key}")
    assert p["project"]["status"] == "active", p["project"]
    kinds = {r["kind"] for r in p["resources"]}
    assert {"group", "schema", "volume", "grant", "model_service"} <= kinds, kinds
    timings["provisioned_s"] = int(time.time() - t0)

    # 3 builder: template + prompt + standard skill
    tpl = next(t for t in s.req("GET", "/api/builder/templates")["items"] if t["id"] == "business-data-assistant")
    skill = next(x for x in s.req("GET", "/api/builder/skills")["items"] if x["name"] == "cite-and-clarify")
    agents = s.req("GET", f"/api/builder/agents?project={key}")["items"]
    a = next((x for x in agents if x["name"] == "booking-helper"), None)
    if a is None:
        r = s.req("POST", "/api/builder/agents", expect=(201,), json={
            "project_key": key, "template_id": tpl["id"], "name": "booking-helper", "display_name": "예약 데이터 비서",
            "prompt": tpl["default_prompt"] + "\n- samples.wanderbricks 데이터를 우선 살펴봅니다.", "skills": [skill["ref"]]})
        assert r["validation"]["ok"], r["validation"]
        a = r["agent"]
    aid = a["id"]
    v = s.req("POST", f"/api/builder/agents/{aid}/versions", expect=(201,))
    # 4 publish
    r = s.req("POST", f"/api/builder/agents/{aid}/publish", expect=(202,), json={"version_id": v["version"]["id"]})
    j = s.wait_job(r["job_run"]) if r["state"] in ("queued", "running") else {"state": r["state"]}
    assert j["state"] == "succeeded", j
    detail = s.req("GET", f"/api/builder/agents/{aid}")
    assert detail["placement"]["active"] and detail["versions"][0]["status"] == "published", detail["placement"]
    timings["published_s"] = int(time.time() - t0)

    # 5 hub: listed + harness view + streaming chat
    assert any(x["id"] == aid for x in s.req("GET", "/api/hub/agents")["items"])
    harness = s.req("GET", f"/api/hub/agents/{aid}/harness")
    assert {"loop", "tools", "skills", "hitl"} <= {pp["part"] for pp in harness["parts"]}
    events = []
    with s.c.stream("POST", f"/api/hub/agents/{aid}/chat", timeout=400,
                    json={"message": "samples.wanderbricks 의 bookings 에서 예약 건수가 가장 많은 도시 3곳은?"}) as resp:
        assert resp.status_code == 200
        buf = ""
        for chunk in resp.iter_text():
            buf += chunk
            while "\n\n" in buf:
                blk, buf = buf.split("\n\n", 1)
                lines = blk.split("\n")
                events.append((lines[0][7:], json.loads(lines[1][6:])))
    kinds = [k for k, _ in events]
    print("events:", {k: kinds.count(k) for k in set(kinds)})
    assert kinds[0] == "turn" and kinds[-1] == "done" and "trace" in kinds and kinds.count("delta") > 1, kinds
    answer = "".join(d["content"] for k, d in events if k == "delta")
    print("answer:", answer[:400])
    turn_id = events[0][1]["turn_id"]
    trace_id = next(d["trace_id"] for k, d in events if k == "trace")
    assert events[-1][1]["status"] == "completed" and answer
    timings["answered_s"] = int(time.time() - t0)

    # 6 feedback on the same trace → console
    fb = s.req("POST", f"/api/hub/agents/{aid}/feedback", json={"turn_id": turn_id, "value": False,
                                                                 "comment": "근거 테이블을 더 자세히"})
    assert fb["ok"] and fb["trace_id"] == trace_id
    turns = s.req("GET", f"/api/console/agents/{aid}/turns")
    row = next(t for t in turns["items"] if t["id"] == turn_id)
    assert row["feedback_value"] is False and row["trace_id"] == trace_id
    tr = None
    for _ in range(20):
        r = s.c.get(f"/api/console/traces/{trace_id}")
        if r.status_code == 200 and any(x["name"] == "user_feedback" for x in r.json()["assessments"]):
            tr = r.json()
            break
        time.sleep(6)
    assert tr is not None, f"trace detail/feedback not visible: {r.status_code} {r.text[:300]}"
    print("trace spans:", len(tr["spans"]), "assessments:", [(x["name"], x["value"]) for x in tr["assessments"]])
    assert tr["tags"].get("agent_studio.agent_id") == aid
    timings["total_s"] = int(time.time() - t0)
    print("timings:", timings, "project:", key, "agent:", aid)
