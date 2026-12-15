"""Long-term memory, live: Spec memory (per_user) → harness ``remember`` · ``recall`` on Agent Memory →
user A's memory is invisible to user B → the memory menu lists A's real entry → "내 기억 삭제" job → recall 0.

Real: Agent Memory store ``agent-studio-zz-test-memory``, model calls, the memory_purge job (runs/submit), dev-slice
Lakebase. Users A · B are two verified identities as the harness would receive them (one workspace login here,
so the model / app calls use the CLI identity while the actor comes from each caller's email).

  AS_IT_DATA=1 DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest \\
      apps/shell/tests/test_memory_e2e_live.py -s -p no:cacheprovider
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_DATA") != "1", reason="live workspace test (memory · model · job)")

from test_data_e2e_live import ENDPOINT, PROJECT, REPO, SubmitJobs  # noqa: E402

STORE = "memory-stores/agent-studio-zz-test-memory"
RUN = uuid.uuid4().hex[:6]
A, B = f"a-{RUN}@example.com", f"b-{RUN}@example.com"
PLAN_MEMORY = {"long_term": "per_user", "store": STORE, "team_key": PROJECT, "auto_recall": True}


@pytest.fixture(scope="module")
def env():
    import subprocess

    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import create_app, load_skills_catalog
    from backend.modules import memory as mm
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

    async def groups(c):  # A · B are project users; the CLI login is the platform admin
        return frozenset({f"agt-{PROJECT}-users"} | ({"admins"} if c.email == me else set()))

    jobs = SubmitJobs(w, f"/Workspace/Users/{me}/agent-studio-dev/data-memory")
    jobs.upload()
    state = AppState(settings=settings, engine=None, jobs=jobs, runtime=None,
                     templates=load_templates(REPO / "templates"),
                     skills_catalog=load_skills_catalog(REPO / "skills_std", settings.catalog, settings.platform_schema),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    mm._JOB.clear()
    os.environ["AS_MEMORY_PURGE_JOB_ID"] = "44"
    app = create_app(with_lifespan=False)
    yield type("E", (), {"app": app, "state": state, "w": w, "me": me, "token": token})
    set_state(None)


async def call(env, method, path, email, **kw):
    h = {"X-Forwarded-Email": email, "X-Forwarded-Access-Token": env.token}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=300) as c:
        return await c.request(method, path, headers=h, **kw)


async def test_long_term_memory_isolation_menu_and_delete(env):
    try:
        await _flow(env)
    finally:
        await env.state.engine.dispose()


async def _flow(env):
    from harness.memory_tools import make_client

    t0 = time.time()
    log = lambda m: print(f"[{time.time() - t0:5.0f}s] {m}", flush=True)  # noqa: E731
    from test_data_e2e_live import ensure_project

    await ensure_project(env)
    # rule: project zz-test → its own memory store (admin)
    r = await call(env, "PUT", "/api/memory/rules", env.me, json={
        "scope_type": "project", "scope_key": PROJECT, "memory_store": STORE,
        "session_store": "session-stores/agent-studio-rt-sessions", "retention_days": 90})
    assert r.status_code == 200, r.text
    # 1 A asks the agent to remember (turn 1) → `remember` tool
    ans, called = await _turn(env, A, f"s1-{RUN}", "앞으로 출장 숙소는 기차역에서 걸어서 5분 안쪽으로 잡는 걸 선호해. 꼭 기억해 줘.")
    log(f"A turn1 tools={called}: {ans[:120]}")
    assert "remember" in called
    await asyncio.sleep(3)
    # 2 A, new conversation → recalled
    ans, called = await _turn(env, A, f"s2-{RUN}", "내 출장 숙소 선호가 뭐였지?")
    log(f"A turn2 tools={called}: {ans[:160]}")
    assert "역" in ans
    # 3 B asks the same → nothing of A's
    ans_b, called_b = await _turn(env, B, f"s3-{RUN}", "내 출장 숙소 선호가 뭐였지?")
    log(f"B turn tools={called_b}: {ans_b[:160]}")
    cb = make_client(PLAN_MEMORY, env.w, B, PROJECT)
    assert cb.recall("출장 숙소") == [] and "5분" not in ans_b
    # 4 memory menu lists A's real entry (A only)
    mine_a = (await call(env, "GET", "/api/memory/mine", A)).json()
    mine_b = (await call(env, "GET", "/api/memory/mine", B)).json()
    log(f"menu A memories={[(m['path'], m['content'][:40]) for m in mine_a['memories']]} · B={len(mine_b['memories'])}")
    assert any("역" in m["content"] for m in mine_a["memories"]) and STORE in mine_a["memory_stores"]
    assert mine_b["memories"] == []
    # 5 A: "내 기억 삭제" → memory_purge job (actor = A from the verified header) → recall 0
    r = await call(env, "POST", "/api/memory/mine/delete", A, json={"confirm": True})
    assert r.status_code == 202, r.text
    did = r.json()["deletion"]["id"]
    for _ in range(60):
        d = (await call(env, "GET", f"/api/memory/deletions/{did}", A)).json()
        if d["status"] in ("succeeded", "failed"):
            break
        await asyncio.sleep(10)
    log(f"delete job: {d['status']} {d.get('result')}")
    assert d["status"] == "succeeded" and d["result"]["memories"] >= 1
    ca = make_client(PLAN_MEMORY, env.w, A, PROJECT)
    assert ca.recall("출장 숙소") == [] and ca.list_all() == []
    after = (await call(env, "GET", "/api/memory/mine", A)).json()
    log(f"after delete: memories={len(after['memories'])} sessions={len(after['sessions'])}")
    assert after["memories"] == [] and after["sessions"] == []


async def _turn(env, email: str, session: str, question: str):
    """Shared-runtime harness code with the memory tools attached and auto-recall prepended to the prompt."""
    import mlflow
    from agent_spec import AgentSpec
    from langchain.agents import create_agent

    from harness.memory_tools import langchain_tools, make_client, recall_context
    from harness.plan import PlanPrompt, compile_shared
    from harness.runner import UserInfo, build_middleware, build_model, run_turn, system_prompt, TurnResult

    mlflow.set_tracking_uri("databricks")
    exp = mlflow.set_experiment(f"/Users/{env.me}/agent-studio-dev/memory-e2e")
    spec = AgentSpec.model_validate({
        "metadata": {"name": "memory-e2e", "display_name": "기억 비서", "project": PROJECT, "owner_group": "o"},
        "spec": {"model": {"service": f"{env.state.settings.catalog}.agt_zz_test.llm"},
                 "instructions": {"text": "당신은 출장 준비를 돕는 사내 비서입니다. 한국어로 짧게 답합니다. "
                                          "사용자가 기억해 달라고 한 선호는 remember 로 저장하고, 사용자 선호를 물으면 recall 로 찾습니다."},
                 "memory": {"session": True, "long_term": "per_user"}}})
    plan = compile_shared(spec, runtime_id="local", agent_id="memory-e2e", agent_version_id="local",
                          experiment_id=exp.experiment_id, allowed_groups=[],
                          prompt=PlanPrompt(text_snapshot=spec.spec.instructions.text or ""))
    w = env.w
    user = UserInfo(email=email, groups=frozenset({f"agt-{PROJECT}-users"}))
    tools = langchain_tools(PLAN_MEMORY, w, user.email, PROJECT)
    client = make_client(PLAN_MEMORY, w, user.email, PROJECT)
    prompt = system_prompt(plan, plan.prompt.text_snapshot) + recall_context(client, question)
    graph = create_agent(model=build_model(plan, w), tools=tools, system_prompt=prompt,
                         middleware=build_middleware(plan, [t.name for t in tools]))
    res, called = TurnResult(), []
    async for mode, payload in run_turn(plan, graph=graph, session_id=session, user=user, result=res,
                                        messages=[{"role": "user", "content": question}]):
        if mode == "updates":
            for node in (payload or {}).values():
                for msg in (node or {}).get("messages", []) if isinstance(node, dict) else []:
                    called += [tc["name"] for tc in getattr(msg, "tool_calls", None) or []]
    return res.answer, called
