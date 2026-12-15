"""Quality loop + observe API on a REAL Lakebase (dev-slice branch) with fake MLflow / Jobs / runtime gateways.

7 steps end to end: tracing status → issue scan (job result applied) → expectation on a trace → dataset rows →
standard scorers + rule → evaluation v1 (replay + judge job) → v2 with a regression → compare · gate → monitor.
Skipped unless a Databricks profile is configured (AS_TEST_PG=0 disables).
"""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace as NS

import httpx
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABRICKS_CONFIG_PROFILE") or os.environ.get("AS_TEST_PG") == "0",
                                reason="needs a Databricks profile for the dev-slice Lakebase branch")

ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
ADMIN, OWNER, OTHER = "admin@x.com", "owner@x.com", "other@x.com"


class FakeJobs:
    def __init__(self):
        self.submitted, self.states = [], {}
        self.base = uuid.uuid4().int % 10**12  # real run ids are unique; keep reruns from colliding

    def run_now(self, job_id, params, idempotency_token=None):
        rid = self.base + len(self.submitted)
        self.submitted.append({"job_id": job_id, "params": params, "run_id": rid})
        self.states[rid] = NS(state="running", result=None, error=None)
        return rid

    def get(self, run_id):
        return self.states[run_id]


class FakeRuntime:
    def __init__(self):
        self.calls = []

    async def stream(self, *, agent_ref, message, session_id, user_token, channel="hub-chat", resume=None):
        from backend.runtime_client import RuntimeEvent

        self.calls.append({"agent_ref": agent_ref, "message": message, "channel": channel, "token": user_token})
        yield RuntimeEvent("delta", {"type": "delta", "content": "답"})
        yield RuntimeEvent("trace", {"type": "trace", "trace_id": f"tr-eval{len(self.calls)}", "status": "completed"})


def info(tid, *, fb=None, ms=1000, agent_id="ag", exps=None, t=1_796_000_000_000, channel="hub-chat"):
    assess = []
    if fb is not None:
        assess.append(NS(assessment_id="a", name="user_feedback", feedback=NS(value=fb), expectation=None,
                         source=NS(source_type="HUMAN", source_id=OWNER), rationale="취소까지 셈", create_time_ms=t))
    for k, v in (exps or {}).items():
        assess.append(NS(assessment_id=f"e{k}", name=k, feedback=None, expectation=NS(value=v),
                         source=NS(source_type="HUMAN", source_id=OWNER), rationale=None, create_time_ms=t))
    return NS(trace_id=tid, request_time=t, state="OK", execution_duration=ms, request_preview=f"질문 {tid}",
              response_preview="답", assessments=assess,
              tags={"agent_studio.agent_id": agent_id, "agent_studio.channel": channel, "agent_studio.version": "0.1.0"},
              trace_metadata={"mlflow.trace.user": OWNER, "mlflow.trace.session": "s1",
                              "mlflow.trace.tokenUsage": json.dumps({"total_tokens": 100})})


class FakeGW:
    def __init__(self):
        self.infos: dict[str, NS] = {}
        self.expectations, self.tags, self.datasets, self.prompts = [], [], {}, []
        self.scorers: list[dict] = []

    def search(self, experiment_id, *, filter_string=None, max_results=100, page_token=None):
        return list(self.infos.values())[:max_results], None

    def get_trace(self, trace_id):
        i = self.infos.get(trace_id)
        return None if i is None else NS(info=i, data=NS(spans=[]))

    def set_tag(self, trace_id, key, value):
        self.tags.append((trace_id, key, value))

    def log_expectation(self, trace_id, *, name, value, source_id):
        self.expectations.append((trace_id, name, value, source_id))
        self.infos[trace_id].assessments.append(NS(assessment_id="x", name=name, feedback=None,
                                                   expectation=NS(value=value),
                                                   source=NS(source_type="HUMAN", source_id=source_id),
                                                   rationale=None, create_time_ms=1))
        return f"a-{name}"

    def experiment(self, eid):
        return NS(name="/Shared/agent-studio/x/y", tags={"mlflow.experiment.databricksTraceDestinationPath": "c.s.p"})

    def dataset_get(self, name):
        return self.datasets.get(name) and NS(dataset_id="d-1")

    def dataset_create(self, name, eid):
        self.datasets[name] = []
        return NS(dataset_id="d-1")

    def dataset_records(self, name):
        return [{"dataset_record_id": f"r{i}", **r} for i, r in enumerate(self.datasets.get(name) or [])]

    def dataset_merge(self, name, records):
        cur = self.datasets.setdefault(name, [])
        for r in records:
            old = next((c for c in cur if c["inputs"] == r["inputs"]), None)
            if old:
                old["expectations"] = {**(old.get("expectations") or {}), **(r.get("expectations") or {})}
            else:
                cur.append(json.loads(json.dumps(r)))

    def dataset_delete(self, name, ids):
        keep = [r for i, r in enumerate(self.datasets[name]) if f"r{i}" not in ids]
        self.datasets[name] = keep

    def list_scorers(self, eid):
        return self.scorers

    def prompt_register(self, name, template, commit_message, alias):
        self.prompts.append((name, template, alias))
        return 7

    def review_queues(self, eid):
        raise RuntimeError("review queues preview not enabled")


@pytest.fixture(scope="module")
def env():
    import asyncio

    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import ROOT, create_app, load_skills_catalog
    from backend.modules import observe, quality
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w = WorkspaceClient()
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=w.current_user.me().user_name, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    upgrade_head(make_sync_engine(params, tokens))
    for k, v in {"AS_QUALITY_EVALUATOR_JOB_ID": "71", "AS_QUALITY_MONITOR_JOB_ID": "72",
                 "AS_QUALITY_SCAN_JOB_ID": "73"}.items():
        os.environ[k] = v
    repo_root = ROOT.parents[1]

    async def groups(c):
        return frozenset({"admins"} if c.email == ADMIN else set())

    jobs, runtime, gw = FakeJobs(), FakeRuntime(), FakeGW()
    state = AppState(settings=Settings(), engine=None, jobs=jobs, runtime=runtime,
                     templates=load_templates(repo_root / "templates"),
                     skills_catalog=load_skills_catalog(repo_root / "skills_std", "c", "agent_platform"),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    old_gw, old_sched = observe.GW, quality.sync_scheduled_scans
    observe.GW = gw

    async def no_sched():
        return None

    quality.sync_scheduled_scans = no_sched
    app = create_app(with_lifespan=False)
    yield NS(app=app, state=state, jobs=jobs, runtime=runtime, gw=gw)
    observe.GW, quality.sync_scheduled_scans = old_gw, old_sched
    asyncio.new_event_loop().run_until_complete(state.engine.dispose())
    set_state(None)


async def call(env, method, path, email=OWNER, **kw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell",
                                 timeout=120) as c:
        return await c.request(method, path, headers={"X-Forwarded-Email": email, "X-Forwarded-Access-Token": "tok"}
                               | kw.pop("headers", {}), **kw)


async def _agent(env):
    """Active project + published agent with an experiment (rows written straight through repo)."""
    from backend import repo

    key = f"q-{uuid.uuid4().hex[:8]}"
    async with env.state.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="품질", purpose="품질", owner_email=OWNER,
                                      data_class="internal", created_by=OWNER, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active")
        a = await repo.create_agent(conn, project_id=p["id"], name="booking-helper", display_name="예약 비서",
                                    description="d", template_id="business-data-assistant",
                                    users_group=f"agt-{key}-users", draft={}, created_by=OWNER)
        v = await repo.create_version(conn, agent_id=a["id"], semver="0.1.0", spec={"spec": {"instructions": {
            "text": "지시"}}}, spec_hash="h", created_by=OWNER)
        await repo.set_version_status(conn, v["id"], "published", compiled={"prompt": {"name": "c.s.p_system",
                                                                                       "version": 1}})
        await repo.set_agent(conn, a["id"], experiment_id="exp-1")
    return key, str(a["id"]), str(v["id"])


def finish(env, run_id, result, state="succeeded"):
    env.jobs.states[run_id] = NS(state=state, error=None if state == "succeeded" else "boom", result=result)


async def test_quality_loop_seven_steps(env):
    key, aid, vid = await _agent(env)
    gw = env.gw
    gw.infos = {"tr-bad": info("tr-bad", fb=False, agent_id=aid), "tr-ok": info("tr-ok", fb=True, agent_id=aid),
                "tr-other": info("tr-other", agent_id="someone-else")}

    # observe — list · access · detail · label · sessions · usage
    assert (await call(env, "GET", f"/api/observe/agents/{aid}/traces", email=OTHER)).status_code == 403
    r = (await call(env, "GET", f"/api/observe/agents/{aid}/traces?feedback=down")).json()
    assert [t["trace_id"] for t in r["items"]] == ["tr-bad"] and r["items"][0]["feedback"]["value"] is False
    d = (await call(env, "GET", "/api/observe/traces/tr-bad")).json()
    assert d["agent"]["id"] == aid and d["assessments"][0]["name"] == "user_feedback"
    assert (await call(env, "GET", f"/api/observe/traces/tr-other?agent_id={aid}")).status_code == 403
    assert (await call(env, "PUT", "/api/observe/traces/tr-bad/labels", json={"key": "reason", "value": "기준"})).json()["ok"]
    assert gw.tags[-1] == ("tr-bad", "agent_studio.label.reason", "기준")
    assert (await call(env, "GET", f"/api/observe/agents/{aid}/sessions")).json()["items"][0]["turns"] == 3
    assert (await call(env, "GET", f"/api/observe/agents/{aid}/usage")).json()["thumbs_down"] == 1

    # 1 tracing status
    t = (await call(env, "GET", f"/api/quality/agents/{aid}/tracing")).json()
    assert t["traced"] is True and t["traces_7d"] == 3 and t["uc_location"] == "c.s.p"
    assert any(i["id"] == aid for i in (await call(env, "GET", "/api/quality/agents")).json()["items"])

    # 2 issue inbox — scan job → result applied on read
    r = await call(env, "POST", f"/api/quality/agents/{aid}/issues/scan", json={"since_h": 72})
    assert r.status_code == 202
    sub = env.jobs.submitted[-1]
    assert sub["job_id"] == 73 and json.loads(__import__("base64").b64decode(sub["params"]["agents_b64"]))[0]["agent_id"] == aid
    assert (await call(env, "POST", f"/api/quality/agents/{aid}/issues/scan", json={})).json()["state"] == "running"
    finish(env, sub["run_id"], {"ok": True, "issues": [
        {"trace_id": "tr-bad", "agent_id": aid, "kind": "dislike", "score": 0, "detail": {"comment": "취소까지 셈"},
         "trace_time_ms": 1_796_000_000_000, "cause_label": "ambiguous_instruction", "cause_rationale": "모호"},
        {"trace_id": "tr-bad", "agent_id": aid, "kind": "slow", "score": 90000, "detail": {}, "trace_time_ms": None}],
        "labeled": 1, "experiments": []})
    iss = (await call(env, "GET", f"/api/quality/agents/{aid}/issues")).json()
    assert {i["kind"] for i in iss["items"]} == {"dislike", "slow"} and iss["last_scan"]["status"] == "applied"
    assert all(i["cause_label"] == "ambiguous_instruction" for i in iss["items"])  # copied to the slow row too

    # 3 expectation (정답 달기) + dataset (시험 문제로) + editor
    r = await call(env, "POST", "/api/quality/traces/tr-bad/expectations",
                   json={"agent_id": aid, "expected_facts": ["취소 제외 확정 예약만 센다"]})
    assert r.status_code == 200 and gw.expectations[-1] == ("tr-bad", "expected_facts", ["취소 제외 확정 예약만 센다"], OWNER)
    assert (await call(env, "POST", "/api/quality/traces/tr-bad/expectations", json={"agent_id": aid})).status_code == 400
    assert (await call(env, "GET", f"/api/quality/agents/{aid}/issues?status=labeled")).json()["items"]
    r = await call(env, "POST", f"/api/quality/agents/{aid}/dataset/from-traces", json={"trace_ids": ["tr-bad"]})
    assert r.status_code == 200 and r.json()["rows"] == 1 and r.json()["uc_name"].endswith(".eval_booking_helper")
    ds = (await call(env, "GET", f"/api/quality/agents/{aid}/dataset")).json()
    assert ds["rows"][0]["expectations"] == {"expected_facts": ["취소 제외 확정 예약만 센다"]}
    assert ds["rows"][0]["source"] == "trace" and ds["rows"][0]["trace_id"] == "tr-bad"
    r = await call(env, "POST", f"/api/quality/agents/{aid}/dataset/records",
                   json={"records": [{"question": "가장 예약 많은 도시는?", "expected_response": "Phuket"}]})
    assert r.json()["rows"] == 2
    assert (await call(env, "GET", f"/api/quality/agents/{aid}/review")).json()["available"] is False

    # 4 scorers — standard set + natural-language rule + invalid judge rejected
    r = await call(env, "POST", f"/api/quality/agents/{aid}/scorers/standard-set", json={"names": ["Safety"]})
    assert r.json()["added"] == ["safety"]
    r = await call(env, "POST", f"/api/quality/agents/{aid}/scorers",
                   json={"name": "confirmed_only", "kind": "guidelines", "guidelines": ["취소 제외 기준을 밝힌다"]})
    assert r.status_code == 201
    assert (await call(env, "POST", f"/api/quality/agents/{aid}/scorers", json={
        "name": "judge_x", "kind": "judge", "instructions": "변수 없음"})).status_code == 400
    assert (await call(env, "POST", f"/api/quality/agents/{aid}/scorers", json={
        "name": "confirmed_only", "kind": "guidelines", "guidelines": ["x"]})).status_code == 409
    sc = (await call(env, "GET", f"/api/quality/agents/{aid}/scorers")).json()["items"]
    assert {s["name"] for s in sc} == {"safety", "confirmed_only"} and all(s["monitorable"] for s in sc)

    # 5 fix — context + new prompt version (staging)
    f = (await call(env, "GET", f"/api/quality/agents/{aid}/fix?trace_id=tr-bad")).json()
    assert f["focus"] == "instructions" and f["builder_url"].startswith(f"/build/agents/{aid}")
    r = await call(env, "POST", f"/api/quality/agents/{aid}/prompt-versions", json={"text": "취소는 빼고 센다"})
    assert r.status_code == 201 and r.json()["version"] == 7 and gw.prompts[-1] == ("c.s.p_system", "취소는 빼고 센다", "staging")

    # 6 evaluation v1 — replay (requester's token, channel eval) then judge job
    r = await call(env, "POST", f"/api/quality/agents/{aid}/evals", json={})
    assert r.status_code == 202
    e1 = r.json()["eval_id"]
    import asyncio

    from backend.modules import quality as Q
    for _ in range(50):
        if e1 not in Q._REPLAYS:
            break
        await asyncio.sleep(0.1)
    assert env.runtime.calls[-1]["channel"] == "eval" and env.runtime.calls[-1]["token"] == "tok"
    sub = env.jobs.submitted[-1]
    assert sub["job_id"] == 71 and sub["params"]["replays_b64"].startswith("z:") and sub["params"]["eval_id"] == e1

    def rows(oks):
        return [{"question": q, "answer": "a", "trace_id": f"t{i}", "scores": {
            "safety": {"ok": True, "value": "yes"}, "confirmed_only": {"ok": ok, "value": "yes" if ok else "no"}}}
            for i, (q, ok) in enumerate(zip(["q1", "q2"], oks))]
    finish(env, sub["run_id"], {"ok": True, "mlflow_run_id": "run-1", "metrics": {"safety/mean": 1.0},
                                "rows": rows([True, False])})
    ev = (await call(env, "GET", f"/api/quality/evals/{e1}")).json()
    assert ev["status"] == "succeeded" and ev["pass_rates"]["confirmed_only"]["rate"] == 0.5
    assert ev["gate"]["passed"] is False  # rule pass rate 0.5 < 0.8
    # v2 regresses q1 but fixes q2
    await call(env, "PATCH", f"/api/quality/agents/{aid}/scorers/confirmed_only", json={"threshold": 0.5})
    e2 = (await call(env, "POST", f"/api/quality/agents/{aid}/evals", json={"version_label": "0.2.0"})).json()["eval_id"]
    for _ in range(50):
        if e2 not in Q._REPLAYS:
            break
        await asyncio.sleep(0.1)
    finish(env, env.jobs.submitted[-1]["run_id"], {"ok": True, "mlflow_run_id": "run-2", "rows": rows([False, True])})
    lst = (await call(env, "GET", f"/api/quality/agents/{aid}/evals")).json()["items"]
    assert [x["status"] for x in lst] == ["succeeded", "succeeded"]
    cmp_ = (await call(env, "GET", f"/api/quality/agents/{aid}/compare?a={e1}&b={e2}")).json()
    assert cmp_["regressions"] == 1 and cmp_["fixes"] == 1
    g = (await call(env, "GET", f"/api/quality/agents/{aid}/gate")).json()
    assert g["evaluated"] is True and g["passed"] is False and any(c["check"] == "regressions" for c in g["checks"])
    await call(env, "PUT", f"/api/quality/agents/{aid}/gate-rules", json={"max_regressions": 1, "min_pass_rate": 0.5})
    assert (await call(env, "GET", f"/api/quality/agents/{aid}/gate?version_id={vid}")).json()["evaluated"] is True

    # 7 monitoring — start one scorer, job result applied
    assert (await call(env, "POST", f"/api/quality/agents/{aid}/monitor",
                       json={"actions": [{"name": "nope", "op": "start"}]})).status_code == 404
    r = await call(env, "POST", f"/api/quality/agents/{aid}/monitor",
                   json={"actions": [{"name": "safety", "op": "start", "sample_rate": 1.0}]})
    assert r.status_code == 202
    sub = env.jobs.submitted[-1]
    acts = json.loads(__import__("base64").b64decode(sub["params"]["actions_b64"]))
    assert sub["job_id"] == 72 and acts[0]["cfg"]["builtin"] == "Safety" and acts[0]["sample_rate"] == 1.0
    assert (await call(env, "DELETE", f"/api/quality/agents/{aid}/scorers/safety")).status_code == 409
    finish(env, sub["run_id"], {"ok": True, "actions": [{"name": "safety", "op": "start", "ok": True}],
                                "scorers": [{"name": "safety", "sample_rate": 1.0, "status": "STARTED"}]})
    gw.scorers = [{"name": "safety", "sample_rate": 1.0, "status": "STARTED"}]
    m = (await call(env, "GET", f"/api/quality/agents/{aid}/monitor")).json()
    assert next(s for s in m["items"] if s["name"] == "safety")["monitor_state"] == "active" and m["live"]
    tr = (await call(env, "GET", f"/api/quality/agents/{aid}/trend")).json()
    assert "user_feedback" in tr["production"]["scorers"] and len(tr["evaluations"]) == 2
    ov = (await call(env, "GET", f"/api/quality/agents/{aid}/overview")).json()
    assert ov["steps"]["monitored"] == 1 and ov["steps"]["dataset_rows"] == 2
    spec = (await call(env, "GET", f"/api/quality/agents/{aid}/spec-evaluation")).json()
    assert spec["gate"]["confirmed_only"] == 0.5 and spec["max_regressions"] == 1
    # other users see nothing
    assert (await call(env, "GET", f"/api/quality/agents/{aid}/issues", email=OTHER)).status_code == 403
    assert (await call(env, "POST", f"/api/quality/agents/{aid}/evals", email=OTHER, json={})).status_code == 403
