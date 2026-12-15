"""1st goal, live: make a skill → validate → test → certify → publish → attach to an agent → it is used in a turn.

Everything is real except the deployed shell: the shell app runs in-process (dev-slice Lakebase), every Databricks
call uses the CLI identity as the "user token", the two jobs run as one-time serverless runs (runs/submit of the
same job code from a scratch workspace folder), and the turn runs on the shared-runtime harness code locally.

  AS_IT_SKILLS=1 DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest \\
      apps/shell/tests/test_skills_e2e_live.py -s -p no:cacheprovider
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

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_SKILLS") != "1", reason="live workspace test (jobs · model calls)")

REPO = Path(__file__).resolve().parents[3]
ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
PROJECT, SKILL = "zz-test", "zz-leave-e2e"
MARK = "※ 최종 확인: 인사팀 휴가 규정 포털"
JOB_FILES = {31: "skills_publish", 32: "skills_test"}


class SubmitJobs:
    """JobsGateway look-alike: run_now → runs/submit of the job code (same parameters the bundle job passes)."""

    def __init__(self, w, root: str):
        from platform_core.jobs import JobsGateway

        self.w, self.root, self.gw = w, root, JobsGateway(w)

    def upload(self):
        from databricks.sdk.service.workspace import ImportFormat

        for sub in ("packages/provisioner/src", "packages/platform-core/src", "jobs/skills_publish", "jobs/skills_test"):
            for p in (REPO / sub).rglob("*.py"):
                if "__pycache__" in p.parts:
                    continue
                dst = f"{self.root}/{p.relative_to(REPO)}"
                self.w.workspace.mkdirs(str(Path(dst).parent))
                self.w.workspace.upload(dst, io.BytesIO(p.read_bytes()), format=ImportFormat.AUTO, overwrite=True)

    def run_now(self, job_id, params, idempotency_token=None):
        from databricks.sdk.service import compute, jobs

        job = JOB_FILES[int(job_id)]
        args = [f"--root={self.root}"] + [f"--{k}={v}" for k, v in params.items()]
        if job == "skills_publish":
            args += ["--runtime_app=agent-bricks-agent-studio-rt", "--platform_schema=agent_platform"]
        deps = ["databricks-sdk==0.174.0", "pyyaml", "requests"]
        env = jobs.JobEnvironment(environment_key="default",
                                  spec=compute.Environment(environment_version="4", dependencies=deps))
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
    from backend.modules import skills as sk
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w = WorkspaceClient()
    me = w.current_user.me().user_name
    os.environ.setdefault("DATABRICKS_HOST", w.config.host)
    token = json.loads(subprocess.check_output(["databricks", "auth", "token", "-p",
                                                os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")]))["access_token"]
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=me, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    upgrade_head(make_sync_engine(params, tokens))
    settings = Settings()

    async def groups(c):
        return frozenset({settings.admin_group})

    jobs = SubmitJobs(w, f"/Workspace/Users/{me}/agent-studio-dev/skills-tools")
    jobs.upload()
    state = AppState(settings=settings, engine=None, jobs=jobs, runtime=None,
                     templates=load_templates(REPO / "templates"),
                     skills_catalog=load_skills_catalog(REPO / "skills_std", settings.catalog, settings.platform_schema),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    sk._JOB_IDS.clear()
    os.environ["AS_SKILLS_PUBLISH_JOB_ID"], os.environ["AS_SKILLS_TEST_JOB_ID"] = "31", "32"

    app = create_app(with_lifespan=False)
    yield type("E", (), {"app": app, "state": state, "w": w, "me": me, "token": token})
    set_state(None)


async def ensure_project(env):  # dev-slice mirror of the real project zz-test (schema agt_zz_test exists in UC)
    from backend import repo

    async with env.state.engine.begin() as conn:
        p = await repo.get_project(conn, PROJECT)
        if p is None:
            p = await repo.create_project(conn, key=PROJECT, name="zz 시험", purpose="e2e", owner_email=env.me,
                                          data_class="internal", created_by=env.me, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active",
                                      uc_schema=f"{env.state.settings.catalog}.agt_zz_test")


async def call(env, method, path, **kw):
    h = {"X-Forwarded-Email": env.me, "X-Forwarded-Access-Token": env.token}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=300) as c:
        r = await c.request(method, path, headers=h, **kw)
    return r


async def wait_detail(env, sid, done, timeout=1200):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = (await call(env, "GET", f"/api/skills/{sid}")).json()
        if done(d):
            return d
        await asyncio.sleep(10)
    raise TimeoutError("job did not finish")


async def test_make_validate_test_certify_publish_and_use_in_a_turn(env):
    try:
        await _flow(env)
    finally:
        await env.state.engine.dispose()


async def _flow(env):
    t0 = time.time()
    await ensure_project(env)
    # 1 AI draft on the project model service (real Unity Gateway call, user identity)
    r = await call(env, "POST", "/api/skills/ai-draft", json={"project_key": PROJECT, "messages": [{"role": "user", "content": (
        "직원이 연차 · 반차 · 병가를 물으면 세 줄(규칙 → 예외 → 신청 방법)로 답하고, 숫자는 근거 없으면 '규정 확인 필요'라고 하고, "
        f"마지막 줄에 반드시 `{MARK}` 을 붙이는 스킬. 급여 질문에는 쓰지 않는다.")}]})
    assert r.status_code == 200, r.text
    draft = r.json()["draft"]
    print(f"[{time.time() - t0:.0f}s] AI draft: name={draft['name']} risk={draft['risk']} cases={len(draft['test_cases'])}")
    body = draft["body"] if MARK in draft["body"] else draft["body"] + f"\n\n## 마지막 줄\n- 답 마지막 줄에 `{MARK}` 을 붙인다\n"
    fields = {"name": SKILL, "description": draft["description"], "body": body, "risk": "read",
              "requires_tools": [], "test_cases": draft["test_cases"]}
    # 2 validator
    v = (await call(env, "POST", "/api/skills/validate", json=fields | {"project_key": PROJECT})).json()
    assert v["ok"], v["errors"]
    # 3 create (or reuse on re-run) → freeze a version
    r = await call(env, "POST", "/api/skills", json=fields | {"project_key": PROJECT})
    if r.status_code == 409:
        lib = (await call(env, "GET", f"/api/skills?project={PROJECT}")).json()["items"]
        sid = next(i["id"] for i in lib if i["name"] == SKILL and i["id"])
        assert (await call(env, "PUT", f"/api/skills/{sid}/draft", json={k: fields[k] for k in
                                                                        ("description", "body", "risk", "test_cases")})).status_code == 200
    else:
        assert r.status_code == 201, r.text
        sid = r.json()["skill"]["id"]
    ver = (await call(env, "POST", f"/api/skills/{sid}/versions")).json()["version"]
    vid = ver["id"]
    print(f"[{time.time() - t0:.0f}s] version v{ver['semver']} ({ver['status']})")
    # 4 test job (real model calls) → summary applied
    d = (await call(env, "GET", f"/api/skills/{sid}")).json()
    current = next(x for x in d["versions"] if x["id"] == vid)
    if current["status"] in ("draft", "rejected") and not current.get("test_summary"):
        r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/tests", json={"cases": draft["test_cases"]})
        assert r.status_code == 202, r.text
        d = await wait_detail(env, sid, lambda d: d["tests"] and d["tests"][0]["status"] in ("succeeded", "failed"))
        t = d["tests"][0]
        assert t["status"] == "succeeded", t["result"]
        print(f"[{time.time() - t0:.0f}s] test: {json.dumps(t['result']['summary'], ensure_ascii=False)}")
        assert t["result"]["summary"]["trigger_accuracy"] >= 0.8
    # 5 certify (read → by the builder) → 6 publish job → Skills MCP check
    r = (await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/review", json={})).json()
    assert r["status"] in ("certified", "published", "publishing"), r
    r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/publish")
    assert r.status_code == 202, r.text
    d = await wait_detail(env, sid, lambda d: next(x for x in d["versions"] if x["id"] == vid)["status"] in ("published", "failed"))
    pv = next(x for x in d["versions"] if x["id"] == vid)
    assert pv["status"] == "published", pv["publish_result"]
    uc = d["skill"]["uc_name"]
    print(f"[{time.time() - t0:.0f}s] published {uc}: mcp_visible={pv['publish_result'].get('mcp_visible')}")
    chk = (await call(env, "GET", f"/api/skills/{sid}/mcp-check")).json()
    assert chk["visible"], chk
    cat = (await call(env, "GET", f"/api/skills/catalog?project={PROJECT}")).json()["items"]
    assert any(i["ref"] == uc for i in cat)
    # 7 builder: an agent with the skill attached (same API the builder screen uses)
    name = f"leave-e2e-{int(time.time()) % 100000}"
    r = await call(env, "POST", "/api/builder/agents", json={
        "project_key": PROJECT, "name": name, "display_name": "연차 e2e",
        "prompt": "당신은 사내 업무 비서입니다. 한국어로 간결하게 답합니다.", "skills": [uc]})
    assert r.status_code == 201 and r.json()["validation"]["ok"], r.text
    agent = r.json()["agent"]
    usage = (await call(env, "GET", f"/api/skills/{sid}/usage")).json()["items"]
    assert any(u["agent_id"] == agent["id"] for u in usage)
    # 8 turn on the shared-runtime harness code (user identity) — the skill must be loaded and followed
    answer, tools_called = await _turn(env, agent, uc, d["skill"]["description"], "올해 못 쓴 연차는 내년으로 이월되나요?")
    print(f"[{time.time() - t0:.0f}s] tools: {tools_called}\nanswer:\n{answer}")
    assert "load_skill" in tools_called and MARK in answer


async def _turn(env, agent, uc, desc, question):
    import mlflow
    from agent_spec import AgentSpec

    from harness.plan import PlanPrompt, compile_shared
    from harness.runner import SkillSource, TurnResult, build_graph, run_turn, user_info

    mlflow.set_tracking_uri("databricks")
    exp = mlflow.set_experiment(f"/Users/{env.me}/agent-studio-dev/skills-e2e")
    spec = AgentSpec.model_validate(agent["draft_spec"])
    plan = compile_shared(spec, runtime_id="local", agent_id=agent["id"], agent_version_id="local",
                          experiment_id=exp.experiment_id, allowed_groups=[],
                          prompt=PlanPrompt(text_snapshot=spec.spec.instructions.text or ""),
                          skill_descriptions={uc: desc})
    w = env.w
    graph = await build_graph(plan, plan.prompt.text_snapshot, w, SkillSource(lambda: w))
    res, called = TurnResult(), []
    async for mode, payload in run_turn(plan, graph=graph, session_id=f"e2e-{agent['id']}", user=user_info(w),
                                        result=res, messages=[{"role": "user", "content": question}]):
        if mode == "updates":
            for node in (payload or {}).values():
                for m in (node or {}).get("messages", []) if isinstance(node, dict) else []:
                    called += [tc["name"] for tc in getattr(m, "tool_calls", None) or []]
    print("trace:", res.trace_id)
    return res.answer, called
