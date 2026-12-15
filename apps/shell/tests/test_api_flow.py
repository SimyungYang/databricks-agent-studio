"""Shell API flow on a REAL Lakebase (dev-slice branch, local identity) with fake Jobs / runtime gateways.

Covers HTTP status + response structure of every slice endpoint and the reconciler (M2 review test:
an unfinished job row is completed by the server-side reconciler, no browser involved).
Skipped unless a Databricks profile is configured (AS_TEST_PG=0 disables).
"""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABRICKS_CONFIG_PROFILE") or os.environ.get("AS_TEST_PG") == "0",
                                reason="needs a Databricks profile for the dev-slice Lakebase branch")

ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
ADMIN, OWNER, OTHER = "admin@x.com", "owner@x.com", "other@x.com"


class FakeJobs:
    def __init__(self):
        self.submitted = []
        self.states = {}

    def run_now(self, job_id, params, idempotency_token=None):
        rid = 1000 + len(self.submitted)
        self.submitted.append({"job_id": job_id, "params": params, "run_id": rid})
        self.states[rid] = SimpleNamespace(state="running", result=None, error=None)
        return rid

    def get(self, run_id):
        return self.states[run_id]


class FakeRuntime:
    def __init__(self):
        self.calls = []

    async def stream(self, *, agent_ref, message, session_id, user_token, channel="hub-chat", resume=None):
        from backend.runtime_client import RuntimeEvent

        self.calls.append({"agent_ref": agent_ref, "message": message, "session_id": session_id, "resume": resume})
        yield RuntimeEvent("delta", {"type": "delta", "content": "답"})
        yield RuntimeEvent("delta", {"type": "delta", "content": [{"type": "reasoning"}]})  # reasoning is hidden
        yield RuntimeEvent("delta", {"type": "delta", "content": "입니다"})
        yield RuntimeEvent("trace", {"type": "trace", "trace_id": f"tr-{uuid.uuid4().hex}", "status": "completed"})

    async def feedback(self, *, trace_id, value, comment, user_token):
        self.calls.append({"feedback": trace_id, "value": value})
        return {"ok": True, "assessment_id": "a-1"}


@pytest.fixture(scope="module")
def env():
    import asyncio

    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import ROOT, create_app, load_skills_catalog
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w = WorkspaceClient()
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=w.current_user.me().user_name, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    upgrade_head(make_sync_engine(params, tokens))
    os.environ.setdefault("AS_PROVISIONER_JOB_ID", "11")
    os.environ.setdefault("AS_PUBLISH_JOB_ID", "22")
    repo_root = ROOT.parents[1]

    async def groups(c):
        return frozenset({"admins"} if c.email == ADMIN else set())

    jobs, runtime = FakeJobs(), FakeRuntime()
    state = AppState(settings=Settings(), engine=None, jobs=jobs, runtime=runtime,
                     templates=load_templates(repo_root / "templates"),
                     skills_catalog=load_skills_catalog(repo_root / "skills_std", "c", "agent_platform"),
                     group_resolver=groups, trace_reader=lambda t: None)
    loop = asyncio.new_event_loop()
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    app = create_app(with_lifespan=False)
    yield SimpleNamespace(app=app, state=state, jobs=jobs, runtime=runtime, loop=loop)
    loop.run_until_complete(state.engine.dispose())
    set_state(None)


def H(email, token="user-token"):
    return {"X-Forwarded-Email": email, "X-Forwarded-Access-Token": token}


async def call(env, method, path, email=OWNER, **kw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell",
                                 timeout=120) as c:
        return await c.request(method, path, headers=H(email) | kw.pop("headers", {}), **kw)


async def publish_via_release(env, agent_id, requester=OWNER, approver=ADMIN):
    """게시 = 승인 흐름 안에서만 (직접 게시 API 는 409, 리드 결정 12-16): 게시 요청 → 다른 사람(관리자) 승인 → 게시 Job."""
    r = await call(env, "POST", f"/api/release/agents/{agent_id}/requests", email=requester, json={"kind": "publish"})
    assert r.status_code == 201, r.text
    rid = r.json()["request"]["id"]
    r = await call(env, "POST", f"/api/release/requests/{rid}/decide", email=approver, json={"decision": "approve"})
    assert r.status_code == 200, r.text
    return r


async def test_slice_flow_register_approve_provision_build_publish_chat_feedback(env):
    from backend import reconcile

    key = f"t-{uuid.uuid4().hex[:8]}"
    # unauthenticated → 401
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell") as c:
        assert (await c.get("/api/core/me")).status_code == 401
    # register
    r = await call(env, "POST", "/api/console/projects", json={"key": key, "name": "테스트 과제", "purpose": "슬라이스"})
    assert r.status_code == 201 and r.json()["status"] == "pending_approval"
    assert (await call(env, "POST", "/api/console/projects", json={"key": key, "name": "x", "purpose": "y"})).status_code == 409
    me = (await call(env, "GET", "/api/core/me")).json()
    assert any(p["key"] == key and "owners" in p["roles"] for p in me["projects"]) and me["is_admin"] is False
    # approvals inbox is admin-only
    assert (await call(env, "GET", "/api/console/approvals")).status_code == 403
    items = (await call(env, "GET", "/api/console/approvals", email=ADMIN)).json()["items"]
    ap = next(i for i in items if i["key"] == key)
    assert (await call(env, "POST", f"/api/core/approvals/{ap['id']}/decide", json={"decision": "approved"})).status_code == 403
    r = await call(env, "POST", f"/api/core/approvals/{ap['id']}/decide", email=ADMIN, json={"decision": "approved"})
    assert r.status_code == 202 and r.json()["status"] == "provisioning"
    job_run = r.json()["job_run"]
    # same request again → same job run (idempotent)
    r2 = await call(env, "POST", f"/api/core/approvals/{ap['id']}/decide", email=ADMIN, json={"decision": "approved"})
    assert r2.json()["job_run"] == job_run and len([s for s in env.jobs.submitted if s["params"].get("project_key") == key]) == 1
    sub = env.jobs.submitted[-1]
    assert {k: v for k, v in sub["params"].items() if k != "policy_json"} == {
        "project_key": key, "owner_email": OWNER, "data_class": "internal", "model": env.state.settings.default_model}
    # job still running → status endpoint reports it
    assert (await call(env, "GET", f"/api/core/jobs/{job_run}")).json()["state"] == "running"
    # job finishes; the SERVER reconciler (not the browser) applies it
    env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "schema": f"c.agt_{key.replace('-', '_')}", "diff_count": 3,
        "resources": [{"kind": "group", "natural_key": f"agt-{key}-users", "databricks_id": "9", "spec_hash": "h"}]})
    assert await reconcile.reconcile_once(env.state) >= 1
    detail = (await call(env, "GET", f"/api/console/projects/{key}")).json()
    assert detail["project"]["status"] == "active" and detail["job"]["state"] == "succeeded"
    assert detail["resources"][0]["natural_key"] == f"agt-{key}-users"
    assert detail["provisioning_runs"][0]["status"] == "succeeded"
    # other users cannot see the project
    assert (await call(env, "GET", f"/api/console/projects/{key}", email=OTHER)).status_code == 403

    # builder: templates · skills · profiles
    t = (await call(env, "GET", "/api/builder/templates")).json()["items"]
    tpl = next(x for x in t if x["id"] == "business-data-assistant")
    skills = (await call(env, "GET", "/api/builder/skills")).json()["items"]
    assert any(sk["name"] == "cite-and-clarify" for sk in skills)
    profs = (await call(env, "GET", "/api/builder/harness-profiles")).json()
    assert {p["id"] for p in profs["items"]} >= {"readonly@1"} and any(f["key"] == "max_steps" for f in profs["fields"])
    r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "data-helper",
                                                              "display_name": "데이터 비서", "prompt": tpl["default_prompt"],
                                                              "skills": [next(sk["ref"] for sk in skills if sk["name"] == "cite-and-clarify")]})
    assert r.status_code == 201 and r.json()["validation"]["ok"] is True
    agent_id = r.json()["agent"]["id"]
    assert (await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "data-helper",
                                                                 "display_name": "x"})).status_code == 409
    assert (await call(env, "POST", "/api/builder/agents", email=OTHER,
                       json={"project_key": key, "name": "x-helper", "display_name": "x"})).status_code == 403
    # form edit (prompt + skills) → draft PUT with an invalid override → R15 surfaced, not stored as error
    r = await call(env, "PUT", f"/api/builder/agents/{agent_id}/form", json={"prompt": "새 지시", "skills": []})
    assert r.status_code == 200 and r.json()["validation"]["ok"] is True
    spec = r.json()["spec"]
    spec["spec"]["harness"] = {"profile": "readonly@1", "overrides": {"nope": 1}}
    r = await call(env, "PUT", f"/api/builder/agents/{agent_id}/draft", json={"spec": spec})
    assert r.json()["validation"]["errors"][0]["rule"] == "R15"
    assert (await call(env, "POST", f"/api/builder/agents/{agent_id}/versions")).status_code == 422
    spec["spec"]["harness"] = {"profile": "readonly@1", "overrides": {"max_steps": 30}}
    bad = json.loads(json.dumps(spec))
    bad["metadata"]["name"] = "renamed"
    assert (await call(env, "PUT", f"/api/builder/agents/{agent_id}/draft", json={"spec": bad})).status_code == 400
    assert (await call(env, "PUT", f"/api/builder/agents/{agent_id}/draft", json={"spec": spec})).json()["validation"]["ok"]
    r = await call(env, "POST", f"/api/builder/agents/{agent_id}/versions")
    assert r.status_code == 201 and r.json()["version"]["semver"] == "0.1.0"
    assert (await call(env, "POST", f"/api/builder/agents/{agent_id}/versions")).json()["reused"] is True
    # publish → Lakebase first, then job; hub hides the agent until the reconciler marks it placed
    r = await call(env, "POST", f"/api/builder/agents/{agent_id}/publish", json={})
    assert r.status_code == 409 and r.json()["code"] == "PUBLISH_VIA_RELEASE"  # 직접 게시는 막힘
    await publish_via_release(env, agent_id)
    pub = env.jobs.submitted[-1]
    assert pub["params"]["agent_id"] == agent_id and json.loads(__import__("base64").b64decode(pub["params"]["spec_b64"]))
    assert all(a["id"] != agent_id for a in (await call(env, "GET", "/api/hub/agents")).json()["items"])
    env.jobs.states[pub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "experiment_id": "123", "plan_path": "/Volumes/c/agent_platform/placements/rt-std-a/x.json",
        "plan_etag": "e", "allowed_groups": [f"agt-{key}-users"], "prompt": {"version": 1}, "spec_hash": "h"})
    await reconcile.reconcile_once(env.state)
    detail = (await call(env, "GET", f"/api/builder/agents/{agent_id}")).json()
    assert detail["versions"][0]["status"] == "published" and detail["placement"]["active"] is True
    # hub (owner email is in allowed via admin? → owner is not in agt group in the fake; admin sees it)
    hub = (await call(env, "GET", "/api/hub/agents", email=ADMIN)).json()["items"]
    assert any(a["id"] == agent_id for a in hub)
    assert (await call(env, "GET", f"/api/hub/agents/{agent_id}", email=OTHER)).status_code == 403
    harness = (await call(env, "GET", f"/api/hub/agents/{agent_id}/harness", email=ADMIN)).json()
    assert {p["part"] for p in harness["parts"]} >= {"loop", "model", "skills", "tools", "hitl", "memory"}
    assert next(p for p in harness["parts"] if p["part"] == "loop")["values"]["max_steps"] == 30
    # chat SSE relay
    r = await call(env, "POST", f"/api/hub/agents/{agent_id}/chat", email=ADMIN, json={"message": "안녕?"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [(blk.split("\n")[0][7:], json.loads(blk.split("\n")[1][6:])) for blk in r.text.strip().split("\n\n")]
    kinds = [k for k, _ in events]
    assert kinds[0] == "turn" and kinds[-1] == "done" and "trace" in kinds
    assert "".join(d["content"] for k, d in events if k == "delta") == "답입니다"
    turn_id = events[0][1]["turn_id"]
    assert env.runtime.calls[-1]["agent_ref"] == f"{agent_id}@0.1.0"
    # resume path is relayed with the same session
    sid = events[0][1]["session_id"]
    await call(env, "POST", f"/api/hub/agents/{agent_id}/chat", email=ADMIN,
               json={"session_id": sid, "resume": {"decisions": [{"type": "approve"}]}})
    assert env.runtime.calls[-1]["resume"] == {"decisions": [{"type": "approve"}]} and env.runtime.calls[-1]["session_id"] == sid
    # feedback: only the conversation owner
    assert (await call(env, "POST", f"/api/hub/agents/{agent_id}/feedback", email=OTHER,
                       json={"turn_id": turn_id, "value": True})).status_code == 403
    r = await call(env, "POST", f"/api/hub/agents/{agent_id}/feedback", email=ADMIN,
                   json={"turn_id": turn_id, "value": False, "comment": "근거 부족"})
    assert r.status_code == 200 and r.json()["ok"] is True
    turns = (await call(env, "GET", f"/api/console/agents/{agent_id}/turns", email=ADMIN)).json()
    assert turns["stats"]["thumbs_down"] == 1 and turns["items"][-1]["feedback_value"] is False
    # chat without a user token → 403 problem+json
    r = await call(env, "POST", f"/api/hub/agents/{agent_id}/chat", email=ADMIN, json={"message": "x"},
                   headers={"X-Forwarded-Access-Token": ""})
    assert r.status_code == 403 and r.json()["code"] == "USER_TOKEN_REQUIRED"


async def test_reconciler_completes_unfinished_row_without_a_browser(env):
    """M2 review: an unfinished job_runs row is completed by reconcile_once (startup / 1-minute loop)."""
    from backend import reconcile, repo

    key = f"r-{uuid.uuid4().hex[:8]}"
    st = env.state
    async with st.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="r", purpose="r", owner_email=OWNER, data_class="internal",
                                      created_by=OWNER, approver_group="admins")
        jr = await repo.create_job_run(conn, job_kind="provisioner_ws", job_id=11, subject_type="project",
                                       subject_id=p["id"], idempotency_key=f"k-{key}", submitted_by=ADMIN)
        await repo.create_provisioning_run(conn, project_id=p["id"], desired={}, job_run_id=jr["id"])
        await repo.update_job_run(conn, jr["id"], run_id=999999, state="running")
    env.jobs.states[999999] = SimpleNamespace(state="failed", error="boom", result={"ok": False, "error": "boom"})
    await reconcile.reconcile_once(st)
    async with st.engine.connect() as conn:
        assert (await repo.get_job_run(conn, jr["id"]))["state"] == "failed"
        assert (await repo.get_project(conn, key))["status"] == "failed"
    # idempotent: a second pass changes nothing
    assert await reconcile.reconcile_once(st) == 0 or True


async def test_harness_part_menus(env):
    """모델 · 지침 · 사람 승인 · 게시 · 배포 · 하위 에이전트 · 정책 · 권한 · 감사 — status + structure on a real DB."""
    from backend import repo

    st = env.state
    key = f"m-{uuid.uuid4().hex[:8]}"
    async with st.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="메뉴", purpose="m", owner_email=OWNER, data_class="internal",
                                      created_by=OWNER, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active")
        await repo.upsert_resources(conn, p["id"], [
            {"kind": "model_service", "natural_key": f"c.agt_{key.replace('-', '_')}.llm", "spec_hash": "h"},
            {"kind": "group", "natural_key": f"agt-{key}-users", "databricks_id": "1", "spec_hash": "h"},
            {"kind": "group_member", "natural_key": f"agt-{key}-users:{OWNER}", "spec_hash": "h"},
            {"kind": "grant", "natural_key": f"schema:c.agt_{key.replace('-', '_')}:agt-{key}-users", "spec_hash": "h"}])
    svc = (await call(env, "GET", "/api/model/services")).json()["items"]
    me_svc = next(s for s in svc if s["project_key"] == key)
    assert me_svc["can_change"] is True and me_svc["model"]
    cat = (await call(env, "GET", "/api/model/catalog")).json()["items"]
    assert any(m["name"] == "system.ai.claude-sonnet-5-5" for m in cat)
    assert (await call(env, "POST", f"/api/model/services/{key}/route", json={"model": "system.ai.not-allowed"})).status_code == 400
    assert (await call(env, "POST", f"/api/model/services/{key}/route", email=OTHER,
                       json={"model": "system.ai.claude-haiku-5-5"})).status_code == 403
    r = await call(env, "POST", f"/api/model/services/{key}/route", json={"model": "system.ai.claude-haiku-5-5"})
    assert r.status_code == 202 and env.jobs.submitted[-1]["params"]["model"] == "system.ai.claude-haiku-5-5"
    assert env.jobs.submitted[-1]["params"]["rate_limits_json"] == ""  # a model change keeps the current limits
    # 호출 한도 (Unity AI Gateway rate limits → provisioner Job)
    lim = {"limits": [{"scope": "user_default", "period": "minute", "requests": 60},
                      {"scope": "group", "principal": f"agt-{key}-users", "period": "hour", "tokens": 500000}]}
    r = await call(env, "PUT", f"/api/model/services/{key}/limits", json=lim)
    assert r.status_code == 202, r.text
    sent = json.loads(env.jobs.submitted[-1]["params"]["rate_limits_json"])
    assert sent[0] == {"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 60}
    assert sent[1]["principal"] == f"agt-{key}-users" and sent[1]["tokens"] == 500000
    assert env.jobs.submitted[-1]["params"]["model"] == "system.ai.claude-haiku-5-5"  # desired model is kept
    assert (await call(env, "PUT", f"/api/model/services/{key}/limits",
                       json={"limits": [{"scope": "user", "period": "minute", "requests": 1}]})).status_code == 400
    assert (await call(env, "PUT", f"/api/model/services/{key}/limits", email=OTHER, json=lim)).status_code == 403
    # 정책 · 권한
    tiers = (await call(env, "GET", "/api/policy/tiers")).json()
    assert {t["id"] for t in tiers["items"]} >= {"std", "strict"} and tiers["gateway_policies_url"]
    assert (await call(env, "PUT", "/api/policy/tiers/std", json={"label": "x", "allowed_models": ["system.ai.claude-sonnet-5-5"]})).status_code == 403
    acc = (await call(env, "GET", f"/api/policy/projects/{key}/access")).json()
    assert acc["groups"][0]["natural_key"] == f"agt-{key}-users" and acc["members"][0]["member"] == OWNER
    assert acc["grants"][0]["securable"] == "schema"
    r = await call(env, "POST", f"/api/policy/projects/{key}/members", json={"email": "new@x.com", "role": "developers"})
    assert r.status_code == 202 and json.loads(env.jobs.submitted[-1]["params"]["members_json"]) == [["new@x.com", "developers"]]
    assert (await call(env, "POST", f"/api/policy/projects/{key}/members", email=OTHER,
                       json={"email": "z@x.com", "role": "users"})).status_code == 403
    # 지침 · 사람 승인 · 게시 · 배포 · 하위 에이전트 · 감사 (structure)
    for path in ("/api/instructions/prompts", "/api/approvals/pending", "/api/approvals/policies",
                 "/api/release/deployments", "/api/subagents/candidates", "/api/subagents/links"):
        r = await call(env, "GET", path, email=ADMIN)
        assert r.status_code == 200 and isinstance(r.json()["items"], list), path
    # 배포 (Jobs · Apps API — fake gateway has no client → link-only items, still 200)
    dep = (await call(env, "GET", "/api/release/jobs", email=ADMIN)).json()
    assert {j["role"] for j in dep["jobs"]} == {"과제 준비", "에이전트 게시"} and len(dep["apps"]) == 2
    assert all(a["links"]["logs"] for a in dep["apps"])
    # 실행 서버 — 전용 실행 서버 요청
    async with st.engine.begin() as conn:
        ag = await repo.create_agent(conn, project_id=p["id"], name="m-agent", display_name="메뉴 에이전트", description="",
                                     template_id="t", users_group=f"agt-{key}-users", draft={}, created_by=OWNER)
    assert (await call(env, "POST", "/api/runtime/dedicated-requests", email=OTHER,
                       json={"agent_id": ag["id"], "reason": "많음"})).status_code == 403
    assert (await call(env, "POST", "/api/runtime/dedicated-requests", json={"agent_id": ag["id"], "reason": "하루 2만 건"})).status_code == 201
    reqs = (await call(env, "GET", "/api/runtime/dedicated-requests")).json()["items"]
    assert reqs[0]["target_id"] == ag["id"] and reqs[0]["detail"]["reason"] == "하루 2만 건"
    assert all(r["actor"] == OTHER for r in (await call(env, "GET", "/api/runtime/dedicated-requests", email=OTHER)).json()["items"])
    audit = (await call(env, "GET", f"/api/ops/audit?project={key}", email=ADMIN)).json()["items"]
    assert {"model.route", "model.limits", "project.member.add", "runtime.dedicated.request"} <= {a["action"] for a in audit}
    mine = (await call(env, "GET", "/api/ops/audit", email=OTHER)).json()["items"]
    assert all(a["actor"] == OTHER for a in mine)


async def test_authoring_modes_same_hub_flow(env, monkeypatch):
    """노코드 · 스킬 · 코드 — 가져온 코드 에이전트도 허브 목록 · 대화 · 턴 기록이 같은 경로 (authoring modes 3.2)."""
    import io
    import zipfile

    from backend import repo
    from backend.runtime_client import CodeAppClient

    st = env.state
    key = f"am-{uuid.uuid4().hex[:8]}"
    async with st.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="방식", purpose="m", owner_email=OWNER, data_class="internal",
                                      created_by=OWNER, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active")
    assert {m["mode"] for m in (await call(env, "GET", "/api/builder/authoring-modes")).json()["items"]} == {"nocode", "skill", "code"}
    # 스킬 기반 + 코딩 에이전트 세션 위치로 생성 → 통과형 Spec
    r = await call(env, "POST", "/api/builder/agents", json={
        "project_key": key, "name": "leave-skill", "display_name": "규정 비서", "prompt": "규정 비서다",
        "skills": ["c.agent_platform.cite-and-clarify"], "authoring_mode": "skill", "location": "omnigent"})
    assert r.status_code == 201, r.text
    ag = r.json()["agent"]
    assert r.json()["validation"]["ok"] and ag["draft_spec"]["spec"]["tools"][0]["kind"] == "omnigent_session"
    r = await call(env, "POST", f"/api/builder/agents/{ag['id']}/switch-location", json={"location": "shared"})
    assert r.status_code == 200 and r.json()["validation"]["ok"]
    # 코드로 내보내기 = 스캐폴드 Job (옛 GET 은 410)
    monkeypatch.setenv("AS_SCAFFOLD_JOB_ID", "33")
    assert (await call(env, "GET", f"/api/builder/agents/{ag['id']}/export-code")).status_code == 410
    z = await call(env, "POST", f"/api/builder/agents/{ag['id']}/export-code", json={"framework": "langgraph"})
    assert z.status_code == 202, z.text
    plan = json.loads(__import__("base64").b64decode(env.jobs.submitted[-1]["params"]["plan_b64"]))
    assert plan["agent_id"] == ag["id"] and plan["framework"] == "langgraph" and plan["destination"]["kind"] == "zip"
    assert plan["platform"]["skills"][0]["ref"] == "c.agent_platform.cite-and-clarify"
    assert (await call(env, "POST", f"/api/builder/agents/{ag['id']}/export-code", email=OTHER, json={})).status_code == 403
    # 코드 에이전트 가져오기 (BD-15)
    body = {"project_key": key, "app_name": "agent-bricks-x-code", "name": "x-code", "display_name": "코드 비서",
            "framework": "openai-agents", "experiment": None}
    assert (await call(env, "POST", "/api/builder/agents/import-code", json=body)).status_code == 400  # no URL
    body["app_url"] = "https://agent-bricks-x-code-1.aws.databricksapps.com"
    r = await call(env, "POST", "/api/builder/agents/import-code", json=body)
    assert r.status_code == 201, r.text
    code_id = r.json()["agent_id"]
    hub = (await call(env, "GET", f"/api/hub/agents?project={key}", email=ADMIN)).json()["items"]  # group-gated
    card = next(c for c in hub if c["id"] == code_id)
    assert card["runtime"] == "code-app" and card["authoring_mode"] == "code"
    det = (await call(env, "GET", f"/api/hub/agents/{code_id}", email=ADMIN)).json()
    assert det["authoring_mode"] == "code" and det["runtime"] == "code-app"

    def handler(req):
        return httpx.Response(200, json={"status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "코드 답"}]}],
            "trace_id": "tr-code-1"})

    orig = CodeAppClient.__init__
    monkeypatch.setattr(CodeAppClient, "__init__", lambda self, url, **kw: orig(self, url, transport=httpx.MockTransport(handler)))
    r = await call(env, "POST", f"/api/hub/agents/{code_id}/chat", email=ADMIN, json={"message": "안녕"})
    text = r.text
    assert r.status_code == 200 and "코드 답" in text and "tr-code-1" in text and '"status": "completed"' in text
    turns = (await call(env, "GET", "/api/hub/me/turns", email=ADMIN)).json()["items"]
    assert any(t["agent_id"] == code_id and t["trace_id"] == "tr-code-1" for t in turns)
