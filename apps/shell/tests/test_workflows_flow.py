"""/api/workflows on the REAL dev-slice Lakebase with fake runtime · fake Jobs client (same harness as test_api_flow):
save → read (Spec draft is the only copy) → R27 on the draft → pattern → preview (engine, SSE, caller token) →
batch Job create / reset by name → run now → run list · detail (node states) → repair · cancel → 사람 작업 decide guard."""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace

from test_api_flow import OTHER, call, env, pytestmark  # noqa: F401  (shared fixture · skip rule)
from test_ui_v2_flow import _active_project, sse_events


def _st(res=None, life="TERMINATED"):
    return SimpleNamespace(result_state=SimpleNamespace(value=res) if res else None,
                           life_cycle_state=SimpleNamespace(value=life), state_message=None)


class FakeJobsClient:
    def __init__(self):
        self.jobs_by_name: dict[str, SimpleNamespace] = {}
        self.calls: list[tuple] = []
        self.config = SimpleNamespace(host="https://ws.example")
        outer = self

        class J:
            def list(self, name=None, limit=25):
                j = outer.jobs_by_name.get(name)
                return [j] if j else []

            def create(self, **kw):
                jid = 5000 + len(outer.jobs_by_name)
                outer.jobs_by_name[kw["name"]] = SimpleNamespace(job_id=jid, settings=SimpleNamespace(
                    name=kw["name"], tasks=kw.get("tasks"), schedule=kw.get("schedule"), trigger=kw.get("trigger")))
                outer.calls.append(("create", kw))
                return SimpleNamespace(job_id=jid)

            def reset(self, job_id, new_settings):
                outer.calls.append(("reset", job_id, new_settings))

            def get(self, job_id):  # GET /job reads the full settings (list() leaves tasks out)
                return next(j for j in outer.jobs_by_name.values() if j.job_id == job_id)

            def run_now(self, job_id, job_parameters):
                outer.calls.append(("run_now", job_id, job_parameters))
                return SimpleNamespace(run_id=77)

            def list_runs(self, job_id, limit=20, active_only=False):
                return [outer.run(job_id)]

            def get_run(self, run_id):
                return outer.run(next(iter(outer.jobs_by_name.values())).job_id)

            def get_run_output(self, run_id):
                return SimpleNamespace(logs='AGENT_STUDIO_RESULT={"output":"단계 결과","trace_id":"tr-1"}', error=None)

            def repair_run(self, run_id, **kw):
                outer.calls.append(("repair", run_id, kw))
                return SimpleNamespace(repair_id=9)

            def cancel_run(self, run_id):
                outer.calls.append(("cancel", run_id))

        self.jobs = J()

    def run(self, job_id):
        t = lambda k, res: SimpleNamespace(task_key=k, state=_st(res), status=None, start_time=1, end_time=2,  # noqa: E731
                                           execution_duration=5, attempt_number=0, run_id=hash(k) % 1000, run_page_url="u")
        return SimpleNamespace(run_id=77, job_id=job_id, state=_st("FAILED"), start_time=1, end_time=3, run_duration=9,
                               trigger=None, run_page_url="https://ws.example/run/77",
                               tasks=[t("step_1", "SUCCESS"), t("step_2", "FAILED"), t("step_3", "EXCLUDED")])


SELF = [{"source": "hub", "ref": "self", "name": "이 에이전트"}] * 3


async def test_workflow_save_preview_batch_runs(env, monkeypatch):
    import backend.modules.workflows as wfm

    key = f"zz-wf-{uuid.uuid4().hex[:5]}"
    await _active_project(env, key)
    skills = (await call(env, "GET", "/api/builder/skills")).json()["items"]
    r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "flow-bot", "display_name": "흐름 비서",
                                                              "prompt": "여러 에이전트를 엮습니다", "skills": [skills[0]["ref"]]})
    assert r.status_code == 201, r.text
    aid = r.json()["agent"]["id"]

    # empty → pattern skeleton (not saved) → save → read back from the Spec draft
    g = (await call(env, "GET", f"/api/workflows/agents/{aid}")).json()
    assert g["workflow"] is None and g["job_name"] == f"zz-flow-{key}-flow-bot"
    # 남의 '나만' 초안 — 있다는 것도 알리지 않음 (리드 결정 12-16: 만든 사람 · 과제 오너 · 관리자 밖은 404)
    assert (await call(env, "GET", f"/api/workflows/agents/{aid}", email=OTHER)).status_code == 404
    cat = (await call(env, "GET", "/api/workflows/catalog")).json()
    assert len(cat["patterns"]) == 5 and len(cat["node_kinds"]) >= 10
    sk = (await call(env, "POST", "/api/workflows/pattern", json={"pattern": "sequential", "targets": SELF})).json()
    assert sk["ok"] and [n["id"] for n in sk["workflow"]["nodes"]][:2] == ["start", "step_1"]
    assert (await call(env, "POST", "/api/workflows/pattern", json={"pattern": "nope"})).status_code == 400
    wf = sk["workflow"]
    s = await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": wf})
    assert s.status_code == 200 and s.json()["ok"] and s.json()["validation"]["ok"], s.text
    b = (await call(env, "GET", f"/api/builder/agents/{aid}")).json()
    assert b["agent"]["draft_spec"]["spec"]["workflow"]["pattern"] == "sequential"

    # a broken flow is saved (draft) but R27 reports it; preview refuses
    broken = json.loads(json.dumps(wf))  # T190J: 대화형 고리는 반복 한도 안에서 도는 경고 — 오류 = 닿지 않는 노드 (W03)
    broken["nodes"].append({"id": "lonely", "kind": "transform", "template": "x"})
    s = (await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": broken})).json()
    assert not s["ok"] and s["validation"]["errors"][0]["rule"] == "R27"
    p = await call(env, "POST", f"/api/workflows/agents/{aid}/preview", json={"input": "안녕"})
    assert p.status_code == 409 and p.json()["code"] == "WORKFLOW_HAS_ERRORS"
    assert (await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": {"nodes": [{"id": "Bad"}]}})).status_code == 400
    await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": wf})

    # preview: engine over SSE, every agent call goes to the runtime with the caller's token
    n0 = len(env.runtime.calls)
    p = await call(env, "POST", f"/api/workflows/agents/{aid}/preview", json={"input": "질문"})
    ev = sse_events(p.text)
    kinds = [k for k, _ in ev]
    assert kinds[0] == "start" and kinds[-1] == "done" and ev[-1][1]["ok"], ev[-1]
    assert kinds.count("node_done") >= 4 and ev[-1][1]["answer"] == "답입니다"
    assert len(env.runtime.calls) - n0 == 3 and env.runtime.calls[-1]["agent_ref"] == f"{aid}~preview"

    # supervisor: members folded into Spec tools, switching back removes them
    sup = (await call(env, "POST", "/api/workflows/pattern", json={"pattern": "supervisor", "targets": [
        {"source": "genie", "ref": "genie://space1", "name": "매출 데이터"}]})).json()["workflow"]
    s = (await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": sup})).json()
    tools = (await call(env, "GET", f"/api/builder/agents/{aid}")).json()["agent"]["draft_spec"]["spec"]["tools"]
    assert any(t["id"] == "member_1" and t["kind"] == "genie_agent" for t in tools), tools
    await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": wf})
    tools = (await call(env, "GET", f"/api/builder/agents/{aid}")).json()["agent"]["draft_spec"]["spec"]["tools"]
    assert not any(t["id"].startswith("member_") for t in tools)

    # batch: interactive flows cannot become a Job; batch → create, again → reset (same name, no duplicates)
    fake = FakeJobsClient()
    monkeypatch.setattr(wfm, "_jobs_client", lambda: fake)
    monkeypatch.setenv("AS_BUNDLE_FILES_ROOT", "/Workspace/bundle/files")
    assert (await call(env, "POST", f"/api/workflows/agents/{aid}/job", json={})).json()["code"] == "NOT_BATCH"
    wf_b = json.loads(json.dumps(wf)) | {"run": {"mode": "batch", "schedule": {"cron": "0 0 7 * * ?"}}}
    await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": wf_b})
    # 리드 결정 12-16 — 예약 · 배치는 게시 에이전트(대표 포함)를 못 부름 → W09 로 Job 을 만들지 않음, Genie 로 바꾸면 됨
    blocked = (await call(env, "POST", f"/api/workflows/agents/{aid}/job", json={})).json()
    assert blocked["code"] == "WORKFLOW_HAS_ERRORS" and {i["rule"] for i in blocked["issues"]} == {"W09"}
    for n in wf_b["nodes"]:
        if n["kind"] == "agent":
            n["target"] = {"source": "genie", "ref": f"genie://sp_{n['id']}", "name": n.get("name") or n["id"]}
    await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": wf_b})
    d = (await call(env, "POST", f"/api/workflows/agents/{aid}/job", json={"dry_run": True})).json()
    assert d["settings"]["name"] == f"zz-flow-{key}-flow-bot" and d["settings"]["schedule"]["timezone_id"] == "Asia/Seoul"
    assert (await call(env, "GET", f"/api/workflows/agents/{aid}/job")).json()["exists"] is False
    c1 = (await call(env, "POST", f"/api/workflows/agents/{aid}/job", json={})).json()
    c2 = (await call(env, "POST", f"/api/workflows/agents/{aid}/job", json={})).json()
    assert c1["created"] and not c2["created"] and c1["job_id"] == c2["job_id"]
    assert [c[0] for c in fake.calls] == ["create", "reset"]
    j = (await call(env, "GET", f"/api/workflows/agents/{aid}/job")).json()
    assert j["exists"] and j["url"].endswith(f"/jobs/{c1['job_id']}")

    # run now · history · node states from Jobs · repair · cancel
    rn = await call(env, "POST", f"/api/workflows/agents/{aid}/runs", json={"input": "11월", "params": {"month": "2026-11"}})
    assert rn.status_code == 202 and rn.json()["run_id"] == 77
    jp = fake.calls[-1][2]
    assert jp["input"] == "11월" and jp["month"] == "2026-11" and jp["params_b64"]
    lst = (await call(env, "GET", f"/api/workflows/agents/{aid}/runs")).json()
    assert lst["items"][0]["state"] == "failed" and lst["job"]["job_id"] == c1["job_id"]
    det = (await call(env, "GET", f"/api/workflows/agents/{aid}/runs/77")).json()
    assert det["nodes"]["step_1"]["state"] == "succeeded" and det["nodes"]["step_1"]["output"] == "단계 결과"
    assert det["nodes"]["step_2"]["state"] == "failed" and det["nodes"]["step_3"]["state"] == "skipped"
    rp = (await call(env, "POST", f"/api/workflows/agents/{aid}/runs/77/repair", json={})).json()
    assert rp["repair_id"] == 9 and fake.calls[-1] == ("repair", 77, {"rerun_all_failed_tasks": True})
    assert (await call(env, "POST", f"/api/workflows/agents/{aid}/runs/77/cancel")).json()["state"] == "canceling"
    assert (await call(env, "GET", f"/api/workflows/agents/{aid}/runs", email=OTHER)).status_code == 404  # '나만' 초안

    # 사람 작업: no request file → 404 (the fake token cannot read the volume); no flow tasks → empty list
    assert (await call(env, "GET", f"/api/workflows/agents/{aid}/human-tasks")).json()["items"] == []
    dz = await call(env, "POST", f"/api/workflows/agents/{aid}/runs/77/tasks/step_1__approve/decide", json={"decision": "maybe"})
    assert dz.status_code == 422

    # remove the flow → Spec has no workflow again
    s = (await call(env, "PUT", f"/api/workflows/agents/{aid}", json={"workflow": None})).json()
    assert s["workflow"] is None
    assert "workflow" not in (await call(env, "GET", f"/api/builder/agents/{aid}")).json()["agent"]["draft_spec"]["spec"]
    os.environ.pop("AS_BUNDLE_FILES_ROOT", None)
