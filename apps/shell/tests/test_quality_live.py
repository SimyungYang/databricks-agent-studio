"""LIVE quality loop on the real booking-helper (demo-207c9e): real MLflow · real runtime · real Jobs (runs/submit).

Only with AS_QUALITY_LIVE=1. Lakebase = dev-slice branch (a mirror row of the published agent is upserted there);
MLflow calls run with the local identity, jobs run from the staged copy in AS_QUALITY_STAGE (see
docs/impl-quality-observe.md "실측 방법"). Creates: issue rows, one expectation, the dataset
``agt_demo_207c9e.eval_booking_helper``, two scorers, two evaluation runs, one production scorer (safety).
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from types import SimpleNamespace as NS

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_QUALITY_LIVE") != "1", reason="live run only (AS_QUALITY_LIVE=1)")

ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
STAGE = os.environ.get("AS_QUALITY_STAGE", "/Workspace/Users/me@example.com/.agent-studio-dev/quality")
RUNTIME = os.environ.get("AS_RUNTIME_URL", "https://agent-bricks-agent-studio-rt-<workspace-id>.aws.databricksapps.com")
PROJECT = {"id": "01a25e7d-3e00-7ec3-80b7-8b0dc917af2f", "key": "demo-207c9e"}
AGENT = {"id": "01a25e7d-cebd-72df-b7ff-cba335d72f58", "name": "booking-helper", "experiment_id": "2741947121646768"}
VERSION = {"id": "01a25e7d-cf7e-70d3-bf30-f9b24cda87f8", "semver": "0.1.0"}
DISLIKED = "tr-8450e3c34ea52f1ed0037f3ac15b3c53"   # "확정 예약만 세야 하는데 취소까지 포함함"
DISLIKED_2 = "tr-78fbcc1dcfcbdd19dd7fdb065a4ae256"  # "근거 테이블을 더 자세히"
JOBS = {71: "quality_evaluator", 72: "quality_monitor_register", 73: "quality_issue_scan", 74: "quality_align"}
LOG = []


def note(*a):
    LOG.append(" ".join(str(x) for x in a))
    print(*a, flush=True)


class SubmitJobs:
    """run_now(job_id) → runs/submit of the staged job code (bundle jobs are deployed by the integrator only)."""

    def __init__(self, w):
        from platform_core.jobs import JobsGateway

        self.w, self.gw = w, JobsGateway(w)

    def run_now(self, job_id, params, idempotency_token=None):
        from databricks.sdk.service import compute, jobs

        job = JOBS[int(job_id)]
        env = jobs.JobEnvironment(environment_key="default", spec=compute.Environment(
            environment_version="4", dependencies=["databricks-sdk==0.174.0", "mlflow[databricks]==3.18.1",
                                                   "databricks-agents==1.13.0", "httpx",
                                                   *(["dspy>=3.0", "litellm"] if job == "quality_align" else [])]))
        task = jobs.SubmitTask(task_key="main", environment_key="default", spark_python_task=jobs.SparkPythonTask(
            python_file=f"{STAGE}/jobs/{job}/main.py",
            parameters=[f"--root={STAGE}"] + [f"--{k}={v}" for k, v in params.items()]))
        rid = self.w.jobs.submit(run_name=f"agent-studio-dev {job}", tasks=[task], environments=[env]).run_id
        note("submitted", job, rid)
        return rid

    def get(self, run_id):
        return self.gw.get(run_id)


@pytest.fixture(scope="module")
def env():
    from databricks.sdk import WorkspaceClient
    from sqlalchemy.dialects.postgresql import insert

    from agent_spec import load_templates
    from backend.app import ROOT, create_app, load_skills_catalog
    from backend.runtime_client import RemoteRuntimeClient
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head
    from platform_core.schema import agent_versions, agents, projects

    w = WorkspaceClient()
    me = w.current_user.me().user_name
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=me, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    sync = make_sync_engine(params, tokens)
    upgrade_head(sync)
    with sync.begin() as c:  # mirror of the published agent (production Lakebase is owned by the shell SP)
        c.execute(insert(projects).values(id=PROJECT["id"], key=PROJECT["key"], name="데모", purpose="품질 실측",
                                          owner_email=me, data_class="internal", status="active",
                                          created_by=me).on_conflict_do_nothing())
        c.execute(insert(agents).values(id=AGENT["id"], project_id=PROJECT["id"], name=AGENT["name"],
                                        display_name="예약 데이터 비서", experiment_id=AGENT["experiment_id"],
                                        hub_status="listed", created_by=me).on_conflict_do_nothing())
        c.execute(insert(agent_versions).values(
            id=VERSION["id"], agent_id=AGENT["id"], semver=VERSION["semver"], spec={}, spec_hash="8d005ce531aaa33e",
            status="published", created_by=me,
            compiled={"prompt": {"name": "agent_studio.agt_demo_207c9e.booking_helper_system",
                                 "version": 1}}).on_conflict_do_nothing())
    sync.dispose()
    for k, v in {"AS_QUALITY_EVALUATOR_JOB_ID": "71", "AS_QUALITY_MONITOR_JOB_ID": "72",
                 "AS_QUALITY_SCAN_JOB_ID": "73"}.items():
        os.environ[k] = v
    os.environ.setdefault("MLFLOW_TRACKING_URI", "databricks")
    repo_root = ROOT.parents[1]

    async def groups(c):
        return frozenset({"admins"})

    state = AppState(settings=Settings(), engine=make_async_engine(params, tokens, pool_size=2, max_overflow=2),
                     jobs=SubmitJobs(w), runtime=RemoteRuntimeClient(RUNTIME, timeout_s=300),
                     templates=load_templates(repo_root / "templates"),
                     skills_catalog=load_skills_catalog(repo_root / "skills_std", "c", "agent_platform"),
                     group_resolver=groups, trace_reader=None)
    set_state(state)
    token = w.config.authenticate()["Authorization"].split(" ", 1)[1]
    yield NS(app=create_app(with_lifespan=False), state=state, me=me, token=token, w=w)
    set_state(None)
    out = os.environ.get("AS_QUALITY_LIVE_LOG", "/tmp/quality_live.log")
    with open(out, "w") as f:
        f.write("\n".join(LOG))


async def call(env, method, path, **kw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell",
                                 timeout=600) as c:
        r = await c.request(method, path, headers={"X-Forwarded-Email": env.me, "X-Forwarded-Access-Token": env.token},
                            **kw)
    assert r.status_code < 500, f"{method} {path} → {r.status_code} {r.text[:800]}"
    return r


async def wait(pred, timeout=1500, every=20):
    end = time.time() + timeout
    while time.time() < end:
        v = await pred()
        if v:
            return v
        await asyncio.sleep(every)
    raise AssertionError("timed out")


async def test_live_quality_loop(env):
    aid = AGENT["id"]
    # observe
    r = (await call(env, "GET", f"/api/observe/agents/{aid}/traces?feedback=down")).json()
    downs = {t["trace_id"] for t in r["items"]}
    note("observe dislikes:", sorted(downs))
    assert DISLIKED in downs
    d = (await call(env, "GET", f"/api/observe/traces/{DISLIKED}")).json()
    note("trace spans:", len(d["spans"]), "assessments:", [(a["name"], a["value"]) for a in d["assessments"]])
    note("usage:", json.dumps({k: v for k, v in (await call(env, "GET", f"/api/observe/agents/{aid}/usage")).json().items()
                               if k in ("traces", "sessions", "thumbs_down", "avg_ms", "tokens")}))

    # 1 tracing · 2 inbox
    t = (await call(env, "GET", f"/api/quality/agents/{aid}/tracing")).json()
    note("tracing:", json.dumps({k: t.get(k) for k in ("traced", "traces_7d", "eval_traces_7d", "uc_location")}))
    r = (await call(env, "POST", f"/api/quality/agents/{aid}/issues/scan", json={"since_h": 720})).json()
    note("scan:", r)

    async def scanned():
        x = (await call(env, "GET", f"/api/quality/agents/{aid}/issues")).json()
        return x if (x.get("last_scan") or {}).get("status") in ("applied", "failed") else None
    iss = await wait(scanned)
    note("issues:", [(i["kind"], i["trace_id"][:12], i["cause_label"], i["status"]) for i in iss["items"]])
    assert any(i["trace_id"] == DISLIKED and i["kind"] == "dislike" for i in iss["items"])

    # 3 expectation + dataset
    r = (await call(env, "POST", f"/api/quality/traces/{DISLIKED}/expectations", json={
        "agent_id": aid, "add_to_dataset": True,
        "expected_facts": ["취소(cancelled)된 예약은 빼고 센다", "어떤 상태를 셌는지 답에 밝힌다"]})).json()
    note("expectation:", r)
    r = (await call(env, "POST", f"/api/quality/agents/{aid}/dataset/from-traces",
                    json={"trace_ids": [DISLIKED_2]})).json()
    note("dataset:", r)
    ds = (await call(env, "GET", f"/api/quality/agents/{aid}/dataset")).json()
    note("dataset rows:", [(x["inputs"].get("question", "")[:30], x["source"], sorted(x["expectations"])) for x in ds["rows"]])
    assert len(ds["rows"]) >= 2

    # 4 scorers (2)
    await call(env, "POST", f"/api/quality/agents/{aid}/scorers/standard-set", json={"names": ["Safety"]})
    await call(env, "POST", f"/api/quality/agents/{aid}/scorers", json={
        "name": "confirmed_only", "kind": "guidelines", "threshold": 0.5,
        "guidelines": ["예약 건수를 셀 때 취소된 예약을 뺐는지, 어떤 상태를 셌는지 답에 밝혀야 한다"]})
    sc = (await call(env, "GET", f"/api/quality/agents/{aid}/scorers")).json()["items"]
    note("scorers:", [(s["name"], s["kind"], s["monitor_state"]) for s in sc])

    # 6 evaluation v1 (+ a re-run for the compare screen)
    async def run_eval(label):
        r = (await call(env, "POST", f"/api/quality/agents/{aid}/evals",
                        json={"version_label": label, "scorer_names": ["safety", "confirmed_only"]})).json()
        note("eval started:", label, r)

        async def done():
            e = (await call(env, "GET", f"/api/quality/evals/{r['eval_id']}")).json()
            return e if e["status"] in ("succeeded", "failed") else None
        e = await wait(done)
        note("eval", label, e["status"], e.get("error"), json.dumps(e["pass_rates"]), "run", e.get("mlflow_run_id"),
             "gate", json.dumps((e.get("gate") or {}).get("passed")))
        for row in e.get("rows") or []:
            note("  row:", row["question"][:40], {k: v.get("value") for k, v in row["scores"].items()}, row["trace_id"])
        return e
    e1 = await run_eval("0.1.0")
    assert e1["status"] == "succeeded"
    e2 = await run_eval("0.1.0-rerun")
    cmp_ = (await call(env, "GET", f"/api/quality/agents/{aid}/compare?a={e1['id']}&b={e2['id']}")).json()
    note("compare:", json.dumps(cmp_["scorers"]), "regressions", cmp_["regressions"], "fixes", cmp_["fixes"])
    g = (await call(env, "GET", f"/api/quality/agents/{aid}/gate?version_id={VERSION['id']}")).json()
    note("gate:", g.get("passed"), json.dumps(g.get("checks"), ensure_ascii=False))

    # 7 production monitoring — one scorer
    r = (await call(env, "POST", f"/api/quality/agents/{aid}/monitor",
                    json={"actions": [{"name": "safety", "op": "start", "sample_rate": 1.0}]})).json()
    note("monitor:", r)

    async def monitored():
        m = (await call(env, "GET", f"/api/quality/agents/{aid}/monitor")).json()
        s = next(x for x in m["items"] if x["name"] == "safety")
        return m if s["monitor_state"] in ("active", "failed") else None
    m = await wait(monitored, timeout=900)
    s = next(x for x in m["items"] if x["name"] == "safety")
    note("monitor state:", s["monitor_state"], json.dumps(s.get("monitor_result"), ensure_ascii=False)[:600])
    note("live scorers:", m["live"], "diagnosis:", json.dumps(m["diagnosis"], ensure_ascii=False))
    assert s["monitor_state"] == "active"
