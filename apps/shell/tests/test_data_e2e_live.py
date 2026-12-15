"""1st goal, live: 3 tables + a document folder → structured + document Q&A blocks → attached to an agent's Spec →
a conversation turn uses both (and the Genie block alone as a passthrough agent).

Everything is real except the deployed shell: the shell runs in-process (dev-slice Lakebase), Databricks calls use
the CLI identity as the "user token", the jobs run as one-time serverless runs (runs/submit of the same job code),
and the turns run on the shared-runtime harness code locally (+ the document search tool from harness.knowledge).

  AS_IT_DATA=1 DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest \\
      apps/shell/tests/test_data_e2e_live.py -s -p no:cacheprovider
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_DATA") != "1", reason="live workspace test (jobs · model calls)")

REPO = Path(__file__).resolve().parents[3]
ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
PROJECT = "zz-test"
TABLES = ["samples.wanderbricks.bookings", "samples.wanderbricks.properties", "samples.wanderbricks.destinations"]
SOURCE = "/Volumes/agent_studio/agt_zz_test/knowledge/regs"
JOB_FILES = {41: ("data_genie_builder", "connection_id"), 42: ("data_rag_ingest", "connection_id"),
             43: ("data_search_eval", "eval_id"), 44: ("memory_purge", "deletion_id")}


class SubmitJobs:
    """JobsGateway look-alike: run_now → runs/submit of the job code (same parameters the bundle job passes)."""

    def __init__(self, w, root: str):
        from platform_core.jobs import JobsGateway

        self.w, self.root, self.gw = w, root, JobsGateway(w)

    def upload(self):
        from databricks.sdk.service.workspace import ImportFormat

        for sub in ("packages/platform-core/src/platform_core", "packages/harness/src/harness", "jobs/data_genie_builder",
                    "jobs/data_rag_ingest", "jobs/data_search_eval", "jobs/memory_purge"):
            for p in (REPO / sub).glob("*.py"):
                dst = f"{self.root}/{p.relative_to(REPO)}"
                self.w.workspace.mkdirs(str(Path(dst).parent))
                self.w.workspace.upload(dst, io.BytesIO(p.read_bytes()), format=ImportFormat.AUTO, overwrite=True)

    def run_now(self, job_id, params, idempotency_token=None):
        from databricks.sdk.service import compute, jobs

        job, _ = JOB_FILES[int(job_id)]
        args = [f"--root={self.root}"] + [f"--{k}={v}" for k, v in params.items()]
        env = jobs.JobEnvironment(environment_key="default", spec=compute.Environment(
            environment_version="4", dependencies=["databricks-sdk==0.174.0", "httpx"]))
        task = jobs.SubmitTask(task_key="t", environment_key="default", spark_python_task=jobs.SparkPythonTask(
            python_file=f"{self.root}/jobs/{job}/main.py", parameters=args))
        return int(self.w.jobs.submit(run_name=f"e2e-{job}", tasks=[task], environments=[env]).run_id)

    def get(self, run_id):
        return self.gw.get(run_id)


@pytest.fixture(scope="module")
def env():
    import subprocess

    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import create_app, load_skills_catalog
    from backend.modules import data_connect as dc
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w = WorkspaceClient()
    me = w.current_user.me()
    os.environ.setdefault("DATABRICKS_HOST", w.config.host)
    token = json.loads(subprocess.check_output(["databricks", "auth", "token", "-p",
                                                os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")]))["access_token"]
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=me.user_name, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    upgrade_head(make_sync_engine(params, tokens))
    settings = Settings()
    my_groups = frozenset(g.display for g in me.groups or [] if g.display)

    async def groups(c):
        return my_groups

    jobs = SubmitJobs(w, f"/Workspace/Users/{me.user_name}/agent-studio-dev/data-memory")
    jobs.upload()
    state = AppState(settings=settings, engine=None, jobs=jobs, runtime=None,
                     templates=load_templates(REPO / "templates"),
                     skills_catalog=load_skills_catalog(REPO / "skills_std", settings.catalog, settings.platform_schema),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    dc._JOB_IDS.clear()
    for env_name, jid in (("AS_DATA_GENIE_JOB_ID", 41), ("AS_DATA_INGEST_JOB_ID", 42), ("AS_DATA_SEARCH_EVAL_JOB_ID", 43),
                          ("AS_MEMORY_PURGE_JOB_ID", 44)):
        os.environ[env_name] = str(jid)
    app = create_app(with_lifespan=False)
    yield type("E", (), {"app": app, "state": state, "w": w, "me": me.user_name, "token": token, "groups": my_groups})
    set_state(None)


async def call(env, method, path, **kw):
    h = {"X-Forwarded-Email": env.me, "X-Forwarded-Access-Token": env.token}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=300) as c:
        return await c.request(method, path, headers=h, **kw)


async def ensure_project(env):
    from backend import repo

    async with env.state.engine.begin() as conn:
        p = await repo.get_project(conn, PROJECT)
        if p is None:
            p = await repo.create_project(conn, key=PROJECT, name="zz 시험", purpose="e2e", owner_email=env.me,
                                          data_class="internal", created_by=env.me, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active", uc_schema=f"{env.state.settings.catalog}.agt_zz_test")


async def existing(env, name):
    items = (await call(env, "GET", f"/api/data/connections?project={PROJECT}")).json()["items"]
    return next((c for c in items if c["name"] == name), None)


async def wait_ready(env, cid, timeout=2400):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = (await call(env, "GET", f"/api/data/connections/{cid}")).json()
        if d["connection"]["status"] in ("ready", "failed") and not any(r["status"] in ("queued", "running") for r in d["runs"]):
            return d
        await asyncio.sleep(15)
    raise TimeoutError("connection not ready")


async def test_tables_and_documents_to_a_conversation(env):
    try:
        await _flow(env)
    finally:
        await env.state.engine.dispose()


async def _flow(env):
    t0 = time.time()
    log = lambda m: print(f"[{time.time() - t0:5.0f}s] {m}", flush=True)  # noqa: E731
    await ensure_project(env)
    # ── 1 structured: 3 tables → AI draft (project model) → Genie Agent job → ready
    g = await existing(env, "e2e_bookings")
    if g is None:
        r = await call(env, "POST", "/api/data/genie/draft", json={"project": PROJECT, "tables": TABLES})
        assert r.status_code == 200, r.text
        draft = r.json()["draft"]
        log(f"genie draft: examples={len(draft['examples'])} samples={len(draft['sample_questions'])}")
        r = await call(env, "POST", "/api/data/genie", json={"project": PROJECT, "name": "e2e_bookings",
                                                              "display_name": "숙박 예약 데이터", "tables": TABLES, **draft,
                                                              "test_questions": ["예약 건수가 가장 많은 여행지 3곳은?"]})
        assert r.status_code == 202, r.text
        g = r.json()["connection"]
    # ── 2 documents: regulation PDFs folder → ingest job (incremental re-run is safe) → ready
    doc = await existing(env, "regs")
    if doc is None:
        r = await call(env, "POST", "/api/data/documents", json={
            "project": PROJECT, "name": "regs", "display_name": "사내 규정", "source": SOURCE, "parse_figures": False,
            "meta_fields": [{"name": "department", "description": "주관 부서"},
                            {"name": "effective_date", "description": "시행일 (YYYY-MM-DD)"}],
            "folder_groups": {"hr": ["agt-zz-test-developers"], "fin": ["agt-zz-test-developers"],
                              "exec": ["agt-zz-test-owners"]}, "schedule": None, "evalset_n": 24})
        assert r.status_code == 202, r.text
        doc = r.json()["connection"]
    gd, dd = await asyncio.gather(wait_ready(env, g["id"]), wait_ready(env, doc["id"]))
    assert gd["connection"]["status"] == "ready", gd["runs"][0]
    assert dd["connection"]["status"] == "ready", dd["runs"][0]
    log(f"genie ready: space={gd['connection']['resource_ref']} tests={[(t['status'], t['seconds']) for t in gd['connection']['config'].get('tests') or []]}")
    log(f"documents ready: index={dd['connection']['resource_ref']} chunks={dd['connection']['config'].get('chunks')}")
    # ── 3 test question (Genie, my identity) · test search (my groups)
    a = (await call(env, "POST", f"/api/data/genie/{g['id']}/ask", json={"question": "숙소 유형별 숙소 수는?"})).json()
    log(f"genie ask: {a['status']} {a.get('seconds')}s rows={a.get('rows', [])[:2]}")
    assert a["status"] == "COMPLETED"
    s = (await call(env, "POST", f"/api/data/documents/{doc['id']}/search", json={"question": "HR-WK-010 재택 몇 번?"})).json()
    log(f"search: {s['label']} {s['ms']}ms top={[(h['doc_code'], h['via']) for h in s['hits'][:3]]}")
    assert s["hits"][0]["doc_code"] == "HR-WK-010" and s["hits"][0]["via"] == "code_match"
    # ── 4 search comparison job (2 combos, 10 questions) → choose the best
    r = await call(env, "POST", f"/api/data/documents/{doc['id']}/evals", json={"k": 5, "max_questions": 10, "combos": [
        {"label": "벡터", "retrieval": {"mode": "ann", "code_match": False, "query_rewrite": "none"}},
        {"label": "하이브리드 + 코드 일치", "retrieval": {"mode": "hybrid", "query_rewrite": "none"}}]})
    assert r.status_code == 202, r.text
    eid = r.json()["eval_id"]
    for _ in range(80):
        d = (await call(env, "GET", f"/api/data/connections/{doc['id']}")).json()
        ev = next(e for e in d["evals"] if e["id"] == eid)
        if ev["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(10)
    assert ev["status"] == "succeeded", ev["results"]
    log("compare: " + " | ".join(f"{c['label']} r@5={c['metrics']['recall@5']} {c['metrics']['latency_ms']}ms"
                                 for c in ev["results"]["combos"]))
    assert (await call(env, "POST", f"/api/data/documents/{doc['id']}/evals/{eid}/choose",
                       json={"combo": 1})).status_code == 200
    # ── 5 combined preset → agent draft (same APIs the screens use)
    frag = (await call(env, "POST", "/api/data/presets/combined", json={"connections": [g["id"], doc["id"]]})).json()
    name = f"combo-e2e-{int(time.time()) % 100000}"
    r = await call(env, "POST", "/api/builder/agents", json={
        "project_key": PROJECT, "name": name, "display_name": "예약 · 규정 비서",
        "prompt": "당신은 사내 업무 비서입니다. 한국어로 간결하게 답합니다.", "skills": []})
    assert r.status_code == 201, r.text
    agent = r.json()["agent"]
    spec = agent["draft_spec"]
    spec["spec"]["tools"] = [t for t in spec["spec"].get("tools", []) if t["kind"] != "mcp_service"] + frag["tools"]
    spec["spec"]["knowledge"] = frag["knowledge"]
    spec["spec"]["instructions"]["text"] += "\n\n## 데이터 사용 규칙\n" + frag["instructions_hint"]
    v = (await call(env, "PUT", f"/api/builder/agents/{agent['id']}/draft", json={"spec": spec})).json()["validation"]
    assert v["ok"], v["errors"]
    # ── 6 a turn on the harness: both tools used
    q = "재택근무는 주 몇 회까지 되는지 규정 근거와 함께 알려주고, 예약 건수가 가장 많은 여행지 3곳도 알려줘"
    answer, called, trace = await _turn(env, agent["id"], spec, q)
    log(f"turn tools={called} trace={trace}\n{answer[:800]}")
    assert "search_documents" in called and any(c.startswith("genie_") for c in called)
    assert "2" in answer and ("재택" in answer)
    # ── 7 Genie block alone as a passthrough agent (no model in the loop)
    pt = (await call(env, "POST", f"/api/data/presets/genie-agent/{g['id']}")).json()["spec"]
    ans, secs = await _passthrough(env, g["id"], pt, "숙소가 가장 많은 여행지는?")
    log(f"passthrough {secs:.1f}s: {ans[:200]}")
    assert ans.strip()
    # ── 8 memory: my sessions in the runtime session store (read only)
    m = (await call(env, "GET", "/api/memory/mine")).json()
    log(f"memory mine: sessions={len(m['sessions'])} memories={len(m['memories'])} errors={m['errors']}")


async def _turn(env, agent_id, raw_spec, question):
    import mlflow
    from agent_spec import AgentSpec

    from harness.knowledge import langchain_tools, model_rewriter
    from harness.plan import PlanPrompt, compile_shared
    from harness.runner import (SkillSource, TurnResult, build_model, build_middleware, build_tools, run_turn,
                                system_prompt, user_info)
    from langchain.agents import create_agent

    mlflow.set_tracking_uri("databricks")
    exp = mlflow.set_experiment(f"/Users/{env.me}/agent-studio-dev/data-e2e")
    spec = AgentSpec.model_validate(raw_spec)
    plan = compile_shared(spec, runtime_id="local", agent_id=agent_id, agent_version_id="local",
                          experiment_id=exp.experiment_id, allowed_groups=[],
                          prompt=PlanPrompt(text_snapshot=spec.spec.instructions.text or ""))
    w = env.w
    user = user_info(w)
    tools = await build_tools(plan, w, SkillSource(lambda: w))
    tools += langchain_tools([k.model_dump(mode="json") for k in spec.spec.knowledge], w, user.groups,
                             rewriter=model_rewriter(w, spec.spec.model.service))
    graph = create_agent(model=build_model(plan, w), tools=tools, system_prompt=system_prompt(plan, plan.prompt.text_snapshot),
                         middleware=build_middleware(plan, [t.name for t in tools]))
    res, called = TurnResult(), []
    async for mode, payload in run_turn(plan, graph=graph, session_id=f"e2e-{agent_id}", user=user, result=res,
                                        messages=[{"role": "user", "content": question}]):
        if mode == "updates":
            for node in (payload or {}).values():
                for msg in (node or {}).get("messages", []) if isinstance(node, dict) else []:
                    called += [tc["name"] for tc in getattr(msg, "tool_calls", None) or []]
    return res.answer, called, res.trace_id


async def _passthrough(env, cid, raw_spec, question):
    import mlflow
    from agent_spec import AgentSpec

    from harness.plan import PlanPrompt, compile_shared
    from harness.runner import TurnResult, run_passthrough, user_info

    exp = mlflow.set_experiment(f"/Users/{env.me}/agent-studio-dev/data-e2e")
    spec = AgentSpec.model_validate(raw_spec)
    plan = compile_shared(spec, runtime_id="local", agent_id=f"pt-{cid}", agent_version_id="local",
                          experiment_id=exp.experiment_id, allowed_groups=[], prompt=PlanPrompt(text_snapshot="-"))
    t0, res = time.time(), TurnResult()
    async for _ in run_passthrough(plan, messages=[{"role": "user", "content": question}], session_id="e2e",
                                   user=user_info(env.w), user_client=env.w, result=res):
        pass
    return res.answer, time.time() - t0
