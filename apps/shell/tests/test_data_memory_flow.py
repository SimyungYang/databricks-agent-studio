"""Data connections · memory API flow on a REAL Lakebase (dev-slice branch) with fake Databricks / Jobs gateways.

Covers HTTP status + response structure: Genie draft → create (job) → result applied → test question ·
documents wizard → ingest job → indexing → index ready · search test (caller groups) · search comparison job →
choose combination · terms · metric view · combined preset fits Spec v1 · passthrough spec · permissions ·
memory: stores · rule · agent settings · my memory · delete job (actor = caller) · retention (admin only).
Skipped unless a Databricks profile is configured (AS_TEST_PG=0 disables).
"""

from __future__ import annotations

import base64
import json
import os
import uuid
import zlib
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABRICKS_CONFIG_PROFILE") or os.environ.get("AS_TEST_PG") == "0",
                                reason="needs a Databricks profile for the dev-slice Lakebase branch")

ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
ADMIN, OWNER, OTHER = "admin@x.com", "owner@x.com", "other@x.com"


class FakeJobs:
    def __init__(self):
        self.submitted, self.states = [], {}

    def run_now(self, job_id, params, idempotency_token=None):
        rid = 7000 + len(self.submitted)
        self.submitted.append({"job_id": job_id, "params": params, "run_id": rid})
        self.states[rid] = SimpleNamespace(state="running", result=None, error=None)
        return rid

    def get(self, run_id):
        return self.states[run_id]


class FakeDBX:
    def __init__(self, jobs):
        self.jobs, self.sql_log, self.index_ready = jobs, [], False

    def sql(self, token, statement, params=None, timeout_s=120):
        assert token == "user-token"  # every data read / change runs as the request user
        self.sql_log.append(statement)
        if "information_schema.columns" in statement:
            return [["booking_id", "BIGINT", None], ["total_amount", "FLOAT", "결제 금액"]]
        if "information_schema.tables" in statement and "table_name = :n" in statement:
            return [["예약"]]
        if "information_schema.tables" in statement:
            return [["bookings", "MANAGED", "예약"], ["kpi", "METRIC_VIEW", None]]
        if statement.startswith("SELECT `"):
            return [["confirmed", 10]]
        if "_evalset" in statement and statement.startswith("SELECT"):
            return [["q1", "연차는?", "dbfs:/Volumes/c/s/knowledge/regs/all/HR-LV-001.pdf", "fact", "false"]]
        return []

    def chat(self, token, model, messages, max_tokens=4000):
        return json.dumps({"instructions": "한국어로 답한다", "examples": [{"question": "예약 수", "sql": "SELECT 1"}],
                           "sample_questions": ["예약 수는?"], "benchmarks": [{"question": "예약 수", "sql": "SELECT 1"}],
                           "column_descriptions": {"samples.wanderbricks.bookings": {"total_amount": "금액"}}})

    def index_status(self, token, index):
        return {"ready": self.index_ready, "indexed_rows": 24, "state": "ONLINE", "message": ""}

    def search(self, token, block, retrieval, question, groups, model=None):
        self.last_search = {"block": block, "retrieval": retrieval, "groups": groups}
        return [] if not groups else [{"chunk_id": "c1", "doc_title": "연차휴가 규정", "doc_code": "HR-LV-001",
                                       "path": "/p", "score": 0.9, "via": "search", "block": block["name"], "text": "15일"}]

    def genie_ask(self, token, space_id, question, conversation_id=None):
        return {"status": "COMPLETED", "conversation_id": "conv1", "text": "10건", "sql": "SELECT 1", "rows": [["10"]]}

    def run_now(self, job_id, params, idem):
        return self.jobs.run_now(job_id, params, idem)

    def find_job(self, name):
        return 99

    def ensure_refresh_job(self, name, base_job_id, params, cron):
        self.refresh_job = {"name": name, "cron": cron}
        return 4242 if cron else None

    def client(self, token, sp_fallback=False):
        raise PermissionError("not in tests")


class FakeMemory:
    def __init__(self, jobs):
        self.jobs = jobs

    def stores(self, token):
        return {"memory_stores": [{"name": "memory-stores/m1", "id": "m1"}],
                "session_stores": [{"name": "session-stores/agent-studio-rt-sessions", "id": "agent-studio-rt-sessions"}]}

    def create_store(self, kind, store_id, description):
        return {"name": f"{kind}-stores/{store_id}"}

    def mine(self, token, actor, session_stores, memory_stores):
        self.mine_args = (actor, session_stores, memory_stores)
        return {"sessions": [{"store": session_stores[0], "session_id": "a:1", "name": "s/1"}], "memories": [],
                "errors": []}

    def run_now(self, job_id, params, idem):
        return self.jobs.run_now(job_id, params, idem)

    def find_job(self, name):
        return 77


def dec(s: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(s)).decode())


@pytest.fixture(scope="module")
def env():
    import asyncio

    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import ROOT, create_app, load_skills_catalog
    from backend.modules import data_connect as dc
    from backend.modules import memory as mm
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w = WorkspaceClient()
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=w.current_user.me().user_name, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    upgrade_head(make_sync_engine(params, tokens))
    repo_root = ROOT.parents[1]

    async def groups(c):
        return frozenset({"admins"} if c.email == ADMIN else ({"agt-g-users"} if c.email == OWNER else set()))

    jobs = FakeJobs()
    state = AppState(settings=Settings(), engine=None, jobs=jobs, runtime=None,
                     templates=load_templates(repo_root / "templates"),
                     skills_catalog=load_skills_catalog(repo_root / "skills_std", "c", "agent_platform"),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    old = dc.DBX, mm.MEM
    dc.DBX, mm.MEM = FakeDBX(jobs), FakeMemory(jobs)
    dc._JOB_IDS.clear()
    mm._JOB.clear()
    app = create_app(with_lifespan=False)
    yield SimpleNamespace(app=app, state=state, jobs=jobs, dbx=dc.DBX, mem=mm.MEM)
    dc.DBX, mm.MEM = old
    asyncio.new_event_loop().run_until_complete(state.engine.dispose())
    set_state(None)


async def call(env, method, path, email=OWNER, **kw):
    h = {"X-Forwarded-Email": email, "X-Forwarded-Access-Token": "user-token"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=60) as c:
        return await c.request(method, path, headers=h, **kw)


async def _project(env) -> dict:
    from backend import repo

    key = f"d-{uuid.uuid4().hex[:8]}"
    async with env.state.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="데이터 시험", purpose="t", owner_email=OWNER,
                                      data_class="internal", created_by=OWNER, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active", uc_schema=f"c.agt_{key.replace('-', '_')}")
    return p | {"status": "active"}


def _finish(env, sub, result):
    env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result=result)


async def test_data_flow(env):
    p = await _project(env)
    key = p["key"]
    # sources (user identity SQL)
    r = await call(env, "GET", "/api/data/sources/tables?catalog=samples&schema=wanderbricks")
    assert r.status_code == 200 and r.json()["items"][1]["is_metric_view"] is True
    assert (await call(env, "GET", "/api/data/sources/tables?catalog=a;b&schema=x")).status_code == 400

    # ── structured: draft → create → job result → ready → ask
    T = ["samples.wanderbricks.bookings"]
    r = await call(env, "POST", "/api/data/genie/draft", json={"project": key, "tables": T})
    assert r.status_code == 200 and r.json()["draft"]["examples"][0]["sql"] == "SELECT 1"
    assert (await call(env, "POST", "/api/data/genie/draft", email=OTHER, json={"project": key, "tables": T})).status_code == 403
    assert (await call(env, "POST", "/api/data/genie", json={"project": key, "name": "big", "display_name": "x",
                                                             "tables": [f"a.b.t{i}" for i in range(51)]})).status_code == 400
    body = {"project": key, "name": "bookings", "display_name": "예약 데이터", "tables": T,
            **r.json()["draft"], "test_questions": ["예약 수는?"]}
    r = await call(env, "POST", "/api/data/genie", json=body)
    assert r.status_code == 202
    gid = r.json()["connection"]["id"]
    sub = env.jobs.submitted[-1]
    cfg = dec(sub["params"]["config_b64"])
    assert cfg["users_groups"] == [f"agt-{key}-users"] and cfg["developer_groups"] == [f"agt-{key}-developers"]
    assert sub["params"]["connection_id"] == gid
    assert (await call(env, "POST", "/api/data/genie", json=body)).status_code == 409  # same name
    assert (await call(env, "POST", f"/api/data/genie/{gid}/ask", json={"question": "q"})).status_code == 409
    _finish(env, sub, {"ok": True, "space_id": "sp1", "url": "https://x/genie/rooms/sp1", "tests": [{"status": "COMPLETED"}],
                       "dropped": [], "steps": [{"step": "space", "status": "succeeded", "seconds": 1}]})
    d = (await call(env, "GET", f"/api/data/connections/{gid}")).json()
    assert d["connection"]["status"] == "ready" and d["connection"]["resource_ref"] == "sp1"
    assert d["runs"][0]["status"] == "succeeded" and d["runs"][0]["steps"][0]["step"] == "space" and d["can_edit"]
    assert (await call(env, "GET", f"/api/data/connections/{gid}", email=OTHER)).status_code == 403
    r = await call(env, "POST", f"/api/data/genie/{gid}/ask", json={"question": "예약 수는?"})
    assert r.status_code == 200 and r.json()["text"] == "10건"
    r = await call(env, "POST", f"/api/data/genie/{gid}/rebuild", json={"instructions": "새 지시"})
    assert r.status_code == 202 and dec(env.jobs.submitted[-1]["params"]["config_b64"])["space_id"] == "sp1"
    _finish(env, env.jobs.submitted[-1], {"ok": True, "space_id": "sp1", "url": "u", "tests": [], "steps": []})

    # ── documents: wizard → ingest job → indexing → ready
    doc = {"project": key, "name": "regs", "display_name": "사내 규정", "source": f"/Volumes/c/agt_x/knowledge/regs",
           "meta_fields": [{"name": "department", "description": "부서"}], "folder_groups": {"hr": ["agt-hr"]}}
    assert (await call(env, "POST", "/api/data/documents", json=doc | {"name": "r2", "source": "/tmp/x"})).status_code == 400
    r = await call(env, "POST", "/api/data/documents", json=doc)
    assert r.status_code == 202 and r.json()["schedule"] == {"cron": "0 0 3 * * ?", "job_id": 4242}
    did = r.json()["connection"]["id"]
    sub = env.jobs.submitted[-1]
    icfg = dec(sub["params"]["config_b64"])
    assert icfg["default_groups"] == [f"agt-{key}-users"] and icfg["folder_groups"] == {"hr": ["agt-hr"]}
    assert icfg["endpoint"] == "agent-studio-vs" and icfg["model"].endswith(".llm")
    idx = f"{env.state.settings.catalog}.{env.state.settings.project_schema(key)}.kb_regs_idx"
    _finish(env, sub, {"ok": True, "chunks": 24, "documents": 24, "connection": {"index": idx, "chunks_table": "c.s.kb_regs_chunks"},
                       "index": {"ready": False}, "evalset": {"table": "c.s.kb_regs_evalset", "questions": 24}, "steps": []})
    d = (await call(env, "GET", f"/api/data/connections/{did}")).json()
    assert d["connection"]["status"] == "indexing" and d["connection"]["retrieval"]["rerank"] is False
    env.dbx.index_ready = True
    d = (await call(env, "GET", f"/api/data/connections/{did}")).json()
    assert d["connection"]["status"] == "ready" and d["connection"]["config"]["chunks"] == 24
    # search test uses the CALLER's verified groups; no groups → empty
    r = await call(env, "POST", f"/api/data/documents/{did}/search", json={"question": "연차"})
    assert r.status_code == 200 and r.json()["hits"][0]["doc_code"] == "HR-LV-001"
    assert env.dbx.last_search["groups"] == ["agt-g-users"] and "meta_department" in env.dbx.last_search["block"]["columns"]
    r = await call(env, "POST", f"/api/data/documents/{did}/search", email=ADMIN, json={"question": "연차"})
    assert r.json()["groups_used"] == ["admins"]
    # options
    assert (await call(env, "PUT", f"/api/data/documents/{did}/retrieval", json={"retrieval": {"mode": "x"}})).status_code == 422
    r = await call(env, "PUT", f"/api/data/documents/{did}/retrieval", json={"retrieval": {"rerank": True, "top_k": 5}})
    assert r.status_code == 200 and r.json()["retrieval"]["rerank"] is True
    # comparison job → choose
    r = await call(env, "POST", f"/api/data/documents/{did}/evals", json={"k": 5})
    assert r.status_code == 202 and len(r.json()["combos"]) == 5
    eid = r.json()["eval_id"]
    sub = env.jobs.submitted[-1]
    ecfg = dec(sub["params"]["config_b64"])
    assert ecfg["block"]["index"] == idx and ecfg["evalset_table"] == "c.s.kb_regs_evalset" and sub["params"]["eval_id"] == eid
    _finish(env, sub, {"ok": True, "k": 5, "combos": [{"label": c["label"], "retrieval": c["retrieval"], "metrics": {"recall@5": 1}}
                                                      for c in r.json()["combos"]], "best": 2})
    d = (await call(env, "GET", f"/api/data/connections/{did}")).json()
    assert d["evals"][0]["status"] == "succeeded" and d["evals"][0]["results"]["best"] == 2
    r = await call(env, "POST", f"/api/data/documents/{did}/evals/{eid}/choose", json={"combo": 2})
    assert r.status_code == 200 and r.json()["label"] == "하이브리드 + 코드 일치"
    d = (await call(env, "GET", f"/api/data/connections/{did}")).json()
    assert d["connection"]["retrieval"]["mode"] == "hybrid" and [c["chosen"] for c in d["search_configs"]].count(True) == 1
    # evalset · refresh (chunking change → rebuild)
    r = await call(env, "GET", f"/api/data/documents/{did}/evalset")
    assert r.status_code == 200 and r.json()["items"][0]["question"] == "연차는?"
    r = await call(env, "POST", f"/api/data/documents/{did}/refresh", json={"chunking": "fixed_512", "schedule": ""})
    assert r.status_code == 202 and dec(env.jobs.submitted[-1]["params"]["config_b64"])["rebuild"] is True
    assert env.dbx.refresh_job["cron"] is None

    # ── terms · metric view (native SQL as the user)
    r = await call(env, "POST", "/api/data/terms", json={"project": key, "items": [
        {"term": "객단가", "description": "평균 금액", "table": "samples.wanderbricks.bookings", "column": "total_amount"}]})
    assert r.status_code == 200 and all(a["ok"] for a in r.json()["applied"]) and len(r.json()["applied"]) == 2
    assert any("SET TAGS" in s for s in env.dbx.sql_log)
    r = await call(env, "POST", "/api/data/metric-views", json={"project": key, "name": "booking_kpi", "display_name": "예약 지표",
                                                                 "source": "samples.wanderbricks.bookings",
                                                                 "dimensions": [{"name": "상태", "expr": "status"}],
                                                                 "measures": [{"name": "예약 수", "expr": "COUNT(1)"}]})
    assert r.status_code == 200 and r.json()["connection"]["kind"] == "metric_view" and r.json()["preview"]
    assert any("WITH METRICS LANGUAGE YAML" in s for s in env.dbx.sql_log)
    assert (await call(env, "POST", "/api/data/metric-views", json={"project": key, "name": "bad_kpi", "display_name": "x",
                                                                    "source": "a.b.c", "dimensions": [{"name": "a", "expr": "x; drop"}],
                                                                    "measures": [{"name": "m", "expr": "1"}]})).status_code == 400

    # ── presets: combined fragment fits Spec v1; passthrough spec for the Genie block alone
    r = await call(env, "POST", "/api/data/presets/combined", json={"connections": [gid, did]})
    frag = r.json()
    assert r.status_code == 200 and frag["tools"][0]["space_id"] == "sp1" and frag["knowledge"][0]["block"] == idx
    r = await call(env, "POST", f"/api/data/presets/genie-agent/{gid}")
    assert r.status_code == 200 and r.json()["spec"]["spec"]["harness"]["mode"] == "passthrough"
    lst = (await call(env, "GET", f"/api/data/connections?project={key}")).json()["items"]
    assert {c["kind"] for c in lst} == {"genie", "search", "terms", "metric_view"}
    assert (await call(env, "GET", f"/api/data/connections?project={key}", email=OTHER)).json()["items"] == []
    # archive
    assert (await call(env, "DELETE", f"/api/data/connections/{gid}", email=OTHER)).status_code == 403
    assert (await call(env, "DELETE", f"/api/data/connections/{gid}")).status_code == 200
    assert all(c["id"] != gid for c in (await call(env, "GET", f"/api/data/connections?project={key}")).json()["items"])


async def test_memory_flow(env):
    p = await _project(env)
    r = await call(env, "GET", "/api/memory/stores")
    assert r.status_code == 200 and r.json()["limit"] == 50 and r.json()["used"] == 2
    # rules are admin-only
    rule = {"scope_type": "project", "scope_key": p["key"], "retention_days": 30, "create_stores": True}
    assert (await call(env, "PUT", "/api/memory/rules", json=rule)).status_code == 403
    r = await call(env, "PUT", "/api/memory/rules", email=ADMIN, json=rule)
    assert r.status_code == 200 and len(r.json()["created"]) == 2
    mine_rule = next(x for x in r.json()["rules"] if x["scope_key"] == p["key"])
    assert mine_rule["session_store"] == f"session-stores/agent-studio-{p['key']}-sessions"
    assert (await call(env, "PUT", "/api/memory/rules", email=ADMIN,
                       json={"scope_type": "data_class", "scope_key": "secret"})).status_code == 400
    # agent memory settings come from the Spec
    from backend import repo

    async with env.state.engine.begin() as conn:
        await repo.create_agent(conn, project_id=p["id"], name="mem-agent", display_name="기억 비서", description="",
                                template_id="business-data-assistant", users_group=f"agt-{p['key']}-users",
                                draft={"spec": {"memory": {"session": True, "long_term": "per_user"}}}, created_by=OWNER)
    items = (await call(env, "GET", f"/api/memory/agents?project={p['key']}")).json()["items"]
    assert items[0]["memory"]["long_term"] == "per_user" and items[0]["rule_source"] == "project"
    # my memory: actor = caller email (never a request field)
    r = await call(env, "GET", "/api/memory/mine")
    assert r.status_code == 200 and env.mem.mine_args[0] == OWNER
    assert f"session-stores/agent-studio-{p['key']}-sessions" in env.mem.mine_args[1]
    assert (await call(env, "POST", "/api/memory/mine/delete", json={})).status_code == 400
    r = await call(env, "POST", "/api/memory/mine/delete", json={"confirm": True, "actor": "victim@x.com"})
    assert r.status_code == 202
    sub = env.jobs.submitted[-1]
    pcfg = dec(sub["params"]["config_b64"])
    assert pcfg["mode"] == "user" and pcfg["actor"] == OWNER and sub["params"]["deletion_id"] == r.json()["deletion"]["id"]
    _finish(env, sub, {"ok": True, "sessions": 1, "memories": 0})
    dels = (await call(env, "GET", "/api/memory/deletions")).json()["items"]
    assert dels[0]["status"] == "succeeded" and dels[0]["result"]["sessions"] == 1
    assert (await call(env, "GET", f"/api/memory/deletions/{dels[0]['id']}", email=OTHER)).status_code == 403
    # retention (admin)
    assert (await call(env, "POST", "/api/memory/retention/run", json={"dry_run": True})).status_code == 403
    r = await call(env, "POST", "/api/memory/retention/run", email=ADMIN, json={"dry_run": True})
    assert r.status_code == 202
    rcfg = dec(env.jobs.submitted[-1]["params"]["config_b64"])
    assert rcfg["mode"] == "retention" and rcfg["dry_run"] is True and any(x["days"] == 30 for x in rcfg["retention"])
    await call(env, "DELETE", f"/api/memory/rules/project/{p['key']}", email=ADMIN)
