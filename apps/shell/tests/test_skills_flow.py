"""Skills · tools API flow on a REAL Lakebase (dev-slice branch) with fake Databricks / Jobs gateways.

Covers HTTP status + response structure: library · validate · AI draft · create · draft save · freeze version ·
test job → result applied · self-certify (read) · owner review (write) · publish job → published · catalog ·
usage · tools catalog · external MCP · function tool · allowlist (Spec draft) incl. Skills MCP rules.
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
ADMIN, OWNER, OWNER2, DEV, OTHER = "admin@x.com", "owner@x.com", "owner2@x.com", "dev@x.com", "other@x.com"
GROUPS: dict[str, set[str]] = {ADMIN: {"admins"}}


class FakeJobs:
    def __init__(self):
        self.submitted, self.states = [], {}

    def run_now(self, job_id, params, idempotency_token=None):
        rid = 5000 + len(self.submitted)
        self.submitted.append({"job_id": job_id, "params": params, "run_id": rid})
        self.states[rid] = SimpleNamespace(state="running", result=None, error=None)
        return rid

    def get(self, run_id):
        return self.states[run_id]


class FakeDBX:
    """Records every Databricks call; answers like the real APIs measured on a test workspace."""

    def __init__(self, jobs):
        self.jobs, self.calls, self.uc_skills = jobs, [], {}

    def do(self, token, method, path, *, query=None, body=None, sp_fallback=False):
        self.calls.append((method, path, query, body))
        if path == "/api/2.1/unity-catalog/skills":
            sch = query["parent"].removeprefix("schemas/")
            return {"skills": [s for k, s in self.uc_skills.items() if k.startswith(sch + ".")]}
        if path == "/api/2.1/unity-catalog/mcp-services" and method == "GET":
            if query["parent"] == "schemas/system.ai":
                return {"mcp_services": [
                    {"name": "mcp-services/system.ai.genie_one_mcp", "comment": "Genie", "config": {"internal": {}}},
                    {"name": "mcp-services/system.ai.slack", "comment": "Slack [Documentation](x)", "config": {
                        "source_connection": {"name": "connections/system.ai.slack",
                                              "securable_kind": "CONNECTION_HTTP_OAUTH_U2M_MAPPING"}}}]}
            return {}
        if path.startswith("/api/2.1/unity-catalog/entity-tag-assignments"):  # UC tags (tool risk 원본)
            tags = self.__dict__.setdefault("tags", {})
            if method == "POST":
                tags[(body["entity_type"], body["entity_name"], body["tag_key"])] = body["tag_value"]
                return body
            et, name = path.split("/")[5], path.split("/")[6]
            return {"tag_assignments": [{"tag_key": k[2], "tag_value": v} for k, v in tags.items()
                                        if k[0] == et and k[1] == name]}
        if path == "/api/2.1/unity-catalog/functions":
            return {"functions": [{"full_name": f"{query['catalog_name']}.{query['schema_name']}.leave_days",
                                   "name": "leave_days", "comment": "남은 연차", "data_type": "INT",
                                   "input_params": {"parameters": [{"name": "emp_id", "type_text": "string"}]}}]}
        return {}

    def chat(self, token, model, messages, max_tokens=2048):
        self.calls.append(("chat", model))
        extra = {"remaining_instructions": "당신은 사내 비서입니다."} if "remaining_instructions" in messages[0]["content"] else {}
        return json.dumps(extra | {"name": "Leave Guide", "description": "연차를 물을 때 사용한다. 트리거 - 연차",
                           "body": "# 연차 안내\n\n## 순서\n1. 규정을 찾는다\n", "risk": "read", "requires_tools": [],
                           "test_cases": [{"question": "연차 이월?", "should_trigger": True},
                                          {"question": "점심 메뉴", "should_trigger": False}]}, ensure_ascii=False)

    def mcp_tools(self, token, url_path):
        self.calls.append(("mcp", url_path))
        if url_path.startswith("/ai-gateway/skills/"):
            sch = url_path.split("schema=")[1]
            names = [f"skill_{k}" for k in self.uc_skills if k.startswith(sch + ".")]
            return [{"name": n, "description": "", "input_schema": {}} for n in
                    names + ["load_skill", "get_skill_files", "list_skills", "create_skill", "update_skill", "delete_skill"]]
        if url_path.endswith("system.ai.slack"):
            from backend.modules.skills import McpError

            raise McpError(None, "The MCP service request was rejected (HTTP 401).")
        return [{"name": "genie_ask", "description": "ask", "input_schema": {}},
                {"name": "genie_poll_response", "description": "poll", "input_schema": {}}]

    def run_now(self, job_id, params, idem):
        return self.jobs.run_now(job_id, params, idem)

    def find_job(self, name):
        return {"agent-studio-skills-publish": 31, "agent-studio-skills-test": 32}.get(name)


@pytest.fixture(scope="module")
def env():
    import asyncio

    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import ROOT, create_app, load_skills_catalog
    from backend.modules import skills as sk
    from backend.modules import tools as tl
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
        return frozenset(GROUPS.get(c.email, set()))

    jobs = FakeJobs()
    state = AppState(settings=Settings(), engine=None, jobs=jobs, runtime=None,
                     templates=load_templates(repo_root / "templates"),
                     skills_catalog=load_skills_catalog(repo_root / "skills_std", "c", "agent_platform"),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)
    old_dbx, old_sql = sk.DBX, tl.SQL
    sk.DBX = FakeDBX(jobs)
    tl.SQL = SimpleNamespace(run=lambda token, wh, stmt: {"state": "SUCCEEDED", "error": None, "statement_id": "s1"})
    sk._JOB_IDS.clear()
    app = create_app(with_lifespan=False)
    yield SimpleNamespace(app=app, state=state, jobs=jobs, dbx=sk.DBX)
    sk.DBX, tl.SQL = old_dbx, old_sql
    asyncio.new_event_loop().run_until_complete(state.engine.dispose())
    set_state(None)


async def call(env, method, path, email=OWNER, **kw):
    h = {"X-Forwarded-Email": email, "X-Forwarded-Access-Token": "user-token"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=60) as c:
        return await c.request(method, path, headers=h, **kw)


async def _project(env) -> dict:
    from backend import repo

    key = f"s-{uuid.uuid4().hex[:8]}"
    async with env.state.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="스킬 시험", purpose="t", owner_email=OWNER,
                                      data_class="internal", created_by=OWNER, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active", uc_schema=f"c.agt_{key.replace('-', '_')}")
    GROUPS[OWNER2] = {f"agt-{key}-owners"}
    GROUPS[DEV] = {f"agt-{key}-developers"}
    return p


def _finish(env, run_id, result, state="succeeded"):
    env.jobs.states[run_id] = SimpleNamespace(state=state, error=None if state == "succeeded" else "boom", result=result)


BODY = "# 연차 안내\n\n## 언제 쓰나\n- 연차 질문\n\n## 순서\n1. 규정을 찾는다\n"
DESC = "직원이 연차를 물을 때 사용한다. 트리거 - 연차, 휴가"


async def test_skill_lifecycle_create_test_certify_publish_usage(env):
    p = await _project(env)
    key = p["key"]
    # validator (no DB) — errors are structured
    r = await call(env, "POST", "/api/skills/validate", json={"name": "Bad", "description": DESC, "body": BODY})
    assert r.status_code == 200 and not r.json()["ok"] and r.json()["errors"][0]["code"] == "NAME_FORMAT"
    r = await call(env, "POST", "/api/skills/validate", json={"name": "leave-guide", "description": DESC, "body": BODY,
                                                              "project_key": key})
    assert r.json()["ok"] and r.json()["skill_md"].startswith("---\nname: leave-guide")
    # AI draft through the project model service, with the caller's identity
    r = await call(env, "POST", "/api/skills/ai-draft", json={"project_key": key, "messages": [{"role": "user", "content": "연차 스킬"}]})
    assert r.status_code == 200 and r.json()["draft"]["name"] == "leave-guide" and r.json()["model"].endswith(".llm")
    assert r.json()["validation"]["ok"]
    assert (await call(env, "POST", "/api/skills/ai-draft", email=OTHER,
                       json={"project_key": key, "messages": [{"role": "user", "content": "x"}]})).status_code == 403
    # create (project developers and up) · duplicates 409 · outsiders 403
    body = {"project_key": key, "name": "leave-guide", "description": DESC, "body": BODY, "risk": "read",
            "test_cases": [{"question": "연차 이월?", "should_trigger": True}]}
    r = await call(env, "POST", "/api/skills", json=body)
    assert r.status_code == 201, r.text
    sid = r.json()["skill"]["id"]
    assert r.json()["skill"]["uc_name"] == f"{env.state.settings.catalog}.agt_{key.replace('-', '_')}.leave-guide"
    assert (await call(env, "POST", "/api/skills", json=body)).status_code == 409
    assert (await call(env, "POST", "/api/skills", email=OTHER, json=body | {"name": "x-guide"})).status_code == 403
    assert (await call(env, "POST", "/api/skills", json=body | {"project_key": None, "name": "std-x"})).status_code == 403
    # library shows the draft for members, not for outsiders
    lib = (await call(env, "GET", f"/api/skills?project={key}")).json()["items"]
    assert any(i["id"] == sid and i["status"] == "draft" and i["scope"] == "project" for i in lib)
    assert any(i["name"] == "cite-and-clarify" and i["certified"] for i in lib)
    assert not any(i["id"] == sid for i in (await call(env, "GET", "/api/skills", email=OTHER)).json()["items"])
    assert (await call(env, "GET", f"/api/skills/{sid}", email=OTHER)).status_code == 403
    # save draft · freeze version (same content → reused)
    r = await call(env, "PUT", f"/api/skills/{sid}/draft", json={"description": DESC, "body": BODY + "2. 답한다\n",
                                                                 "risk": "read", "files": {"references/table.md": "표"}})
    assert r.status_code == 200 and r.json()["validation"]["ok"]
    r = await call(env, "POST", f"/api/skills/{sid}/versions")
    assert r.status_code == 201 and r.json()["version"]["semver"] == "0.1.0"
    vid = r.json()["version"]["id"]
    assert (await call(env, "POST", f"/api/skills/{sid}/versions")).json()["reused"] is True
    v = (await call(env, "GET", f"/api/skills/{sid}/versions/{vid}")).json()
    assert set(v["content"]["files"]) == {"SKILL.md", "references/table.md"}
    assert 'agentstudio.version: "0.1.0"' in v["content"]["files"]["SKILL.md"]
    # certification needs a finished test
    assert (await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/review", json={})).status_code == 409
    # test job: payload decodes to the frozen SKILL.md; result applied on detail read
    r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/tests",
                   json={"cases": [{"question": "연차 이월?", "should_trigger": True}, {"question": "점심", "should_trigger": False}]})
    assert r.status_code == 202, r.text
    sub = env.jobs.submitted[-1]
    from backend.modules.skills import decode_payload

    pl = decode_payload(sub["params"])
    assert sub["job_id"] == 32 and pl["skill"]["body"] == v["content"]["files"]["SKILL.md"] and len(pl["cases"]) == 2
    assert sub["params"]["model"].endswith(f"agt_{key.replace('-', '_')}.llm")
    summary = {"runs": 2, "trigger_accuracy": 1.0, "passed": True, "with_skill_wins": 1, "without_skill_wins": 0, "ties": 0}
    _finish(env, sub["run_id"], {"ok": True, "summary": summary, "rows": []})
    d = (await call(env, "GET", f"/api/skills/{sid}")).json()
    assert d["tests"][0]["status"] == "succeeded" and d["versions"][0]["test_summary"]["trigger_accuracy"] == 1.0
    # read risk → the builder certifies it directly
    r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/review", json={})
    assert r.json()["status"] == "certified"
    # publish job: params carry UC name parts, hash, readers; outcome applied lazily
    r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/publish")
    assert r.status_code == 202, r.text
    sub = env.jobs.submitted[-1]
    assert sub["job_id"] == 31 and sub["params"]["name"] == "leave-guide" and sub["params"]["readers"] == f"agt-{key}-users"
    assert decode_payload(sub["params"])["files"] == v["content"]["files"]
    assert (await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/publish")).json()["state"] == "publishing"
    uc = d["skill"]["uc_name"]
    _finish(env, sub["run_id"], {"ok": True, "uc_name": uc, "mcp_visible": True, "created": True})
    env.dbx.uc_skills[uc] = {"name": f"skills/{uc}", "bundle_name": "leave-guide", "description": DESC,
                             "finalize_time": "2026-12-10T00:00:00Z"}
    d = (await call(env, "GET", f"/api/skills/{sid}")).json()
    assert d["versions"][0]["status"] == "published" and d["skill"]["published_version"] == "0.1.0"
    assert d["links"]["builder_new"] == f"/skills/new?project={key}"
    # attachable in the builder picker; visible through Skills MCP for the caller
    cat = (await call(env, "GET", f"/api/skills/catalog?project={key}")).json()["items"]
    assert any(i["ref"] == uc for i in cat)
    chk = (await call(env, "GET", f"/api/skills/{sid}/mcp-check")).json()
    assert chk["visible"] and chk["read_tools"] == ["load_skill", "get_skill_files"]
    # usage: an agent spec that attaches the skill
    tpl = next(iter(env.state.templates.values()))
    r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "leave-bot", "display_name": "연차 봇",
                                                             "prompt": "지시", "skills": [uc]})
    assert r.status_code == 201, r.text
    assert tpl
    u = (await call(env, "GET", f"/api/skills/{sid}/usage")).json()["items"]
    assert u and u[0]["name"] == "leave-bot" and u[0]["in_draft"]
    # SK-10: extract a skill from that agent's instructions (skills/new?from_agent=<id>)
    aid = r.json()["agent"]["id"]
    src = (await call(env, "GET", f"/api/skills/extract-source?agent_id={aid}")).json()
    assert src["instructions"] == "지시" and src["project_key"] == key and src["skills"] == [uc]
    assert (await call(env, "GET", f"/api/skills/extract-source?agent_id={aid}", email=OTHER)).status_code == 403
    long_ins = "당신은 사내 비서입니다.\n\n## 연차 질문\n1. 세 줄로 답한다\n2. 인사팀 포털 안내\n"
    r = await call(env, "POST", "/api/skills/extract", json={"agent_id": aid, "instructions": long_ins})
    assert r.status_code == 200, r.text
    ex = r.json()
    assert ex["draft"]["name"] == "leave-guide" and ex["remaining_instructions"] == "당신은 사내 비서입니다."
    assert ex["origin"]["agent_id"] == aid and ex["shrink"]["after_chars"] < ex["shrink"]["before_chars"]
    r = await call(env, "POST", "/api/skills", json={"project_key": key, "name": "leave-extracted", "description": DESC,
                                                     "body": BODY, "origin": ex["origin"] | {"remaining_instructions": ex["remaining_instructions"]}})
    assert r.status_code == 201 and r.json()["skill"]["draft"]["origin"]["agent_id"] == aid
    sid2 = r.json()["skill"]["id"]
    await call(env, "PUT", f"/api/skills/{sid2}/draft", json={"description": DESC, "body": BODY})
    assert (await call(env, "GET", f"/api/skills/{sid2}")).json()["draft"]["origin"]["agent_id"] == aid  # kept


async def test_write_skill_needs_another_owner(env):
    p = await _project(env)
    key = p["key"]
    r = await call(env, "POST", "/api/skills", email=DEV, json={"project_key": key, "name": "leave-apply", "description": DESC,
                                                                "body": BODY, "risk": "write"})
    assert r.status_code == 201, r.text
    sid = r.json()["skill"]["id"]
    vid = (await call(env, "POST", f"/api/skills/{sid}/versions", email=DEV)).json()["version"]["id"]
    sub_before = len(env.jobs.submitted)
    await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/tests", email=DEV, json={"cases": [{"question": "q", "should_trigger": True}]})
    sub = env.jobs.submitted[sub_before]
    _finish(env, sub["run_id"], {"ok": True, "summary": {"trigger_accuracy": 1.0, "passed": True}})
    await call(env, "GET", f"/api/skills/{sid}", email=DEV)
    r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/review", email=DEV, json={"comment": "확인 부탁"})
    assert r.json()["status"] == "in_review" and r.json()["approver_group"] == f"agt-{key}-owners"
    assert (await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/publish", email=DEV)).status_code == 409
    # inbox: owners group members see it; developers do not
    inbox = (await call(env, "GET", "/api/skills/reviews/inbox", email=OWNER2)).json()["items"]
    ap = next(i for i in inbox if i["skill_id"] == sid)
    assert not any(i["skill_id"] == sid for i in (await call(env, "GET", "/api/skills/reviews/inbox", email=DEV)).json()["items"])
    assert (await call(env, "POST", f"/api/skills/reviews/{ap['id']}/decide", email=DEV, json={"decision": "approved"})).status_code == 403
    r = await call(env, "POST", f"/api/skills/reviews/{ap['id']}/decide", email=OWNER2, json={"decision": "approved", "comment": "ok"})
    assert r.json()["status"] == "certified"
    assert (await call(env, "POST", f"/api/skills/reviews/{ap['id']}/decide", email=OWNER2, json={"decision": "approved"})).status_code == 409
    d = (await call(env, "GET", f"/api/skills/{sid}", email=DEV)).json()
    assert d["versions"][0]["status"] == "certified" and d["versions"][0]["certified_by"] == OWNER2
    # failed publish is recorded and can be retried
    r = await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/publish", email=DEV)
    _finish(env, env.jobs.submitted[-1]["run_id"], {"ok": False, "error": "PERMISSION_DENIED"}, state="failed")
    d = (await call(env, "GET", f"/api/skills/{sid}", email=DEV)).json()
    assert d["versions"][0]["status"] == "failed" and "PERMISSION_DENIED" in json.dumps(d["versions"][0]["publish_result"])
    assert (await call(env, "POST", f"/api/skills/{sid}/versions/{vid}/publish", email=DEV)).status_code == 202


async def test_tools_catalog_register_function_allowlist(env):
    p = await _project(env)
    key = p["key"]
    cat = (await call(env, "GET", f"/api/tools/catalog?project={key}")).json()
    names = {i["full_name"]: i for i in cat["items"]}
    assert "system.ai.genie_one_mcp" in names and names["system.ai.slack"]["user_login"] and names["system.ai.slack"]["login_url"]
    assert any(i["kind"] == "uc_function" for i in cat["items"]) and cat["schema"].endswith(f"agt_{key.replace('-', '_')}")
    assert (await call(env, "GET", f"/api/tools/catalog?project={key}", email=OTHER)).status_code == 403
    # tools/list: login needed → structured answer, not an error page
    r = (await call(env, "GET", "/api/tools/mcp/system.ai.slack/tools")).json()
    assert r["needs_login"] and r["login_url"]
    r = (await call(env, "GET", "/api/tools/mcp/system.ai.genie_one_mcp/tools")).json()
    assert [t["name"] for t in r["tools"] if t["default"]] == ["genie_ask", "genie_poll_response"] and "tool_filter" in r["snippet"]
    sch = cat["schema"].split(".")
    r = (await call(env, "GET", f"/api/tools/skills/{sch[0]}/{sch[1]}/tools")).json()
    assert [t["name"] for t in r["tools"] if t["default"]] == ["load_skill", "get_skill_files"]
    assert not next(t for t in r["tools"] if t["name"] == "delete_skill")["selectable"]
    # external MCP: owners only; secrets go to the connection call, never stored or echoed
    ext = {"project_key": key, "name": "weather", "url": "https://mcp.example.com/mcp", "bearer_token": "s3cr3t-token",
           "description": "날씨"}
    assert (await call(env, "POST", "/api/tools/external-mcp", email=DEV, json=ext)).status_code == 403
    r = await call(env, "POST", "/api/tools/external-mcp", json=ext)
    assert r.status_code == 201 and r.json()["full_name"].endswith(".weather") and "s3cr3t" not in r.text
    conn_call = next(c for c in env.dbx.calls if c[0] == "POST" and c[1] == "/api/2.1/unity-catalog/connections")
    assert conn_call[3]["options"]["bearer_token"] == "s3cr3t-token" and conn_call[3]["options"]["is_mcp_connection"] == "true"
    svc_call = next(c for c in env.dbx.calls if c[0] == "POST" and c[1] == "/api/2.1/unity-catalog/mcp-services")
    assert svc_call[2]["mcp_service_id"] == "weather"
    assert (await call(env, "POST", "/api/tools/external-mcp", json=ext | {"url": "http://x.com"})).status_code == 400
    # function tool (SQL via the caller's token)
    fn = {"project_key": key, "name": "leave_days", "description": "남은 연차", "params": [{"name": "emp_id"}],
          "returns": "INT", "body": "SELECT 15"}
    r = await call(env, "POST", "/api/tools/functions", json=fn)
    assert r.status_code == 201 and r.json()["sql"].startswith("CREATE OR REPLACE FUNCTION")
    assert (await call(env, "POST", "/api/tools/functions", json=fn | {"body": "DROP TABLE x"})).status_code == 400
    # N47: the risk label is a UC tag on the tool itself (not an app copy)
    full_fn = r.json()["full_name"]
    assert env.dbx.tags[("functions", full_fn, "agent_studio_risk")] == "read"
    item = next(i for i in (await call(env, "GET", f"/api/tools/catalog?project={key}")).json()["items"]
                if i["full_name"] == full_fn)
    assert item["risk"] == "read" and item["risk_source"] == "uc_tag"
    # allowlist on an agent draft
    r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "tool-bot", "display_name": "도구 봇",
                                                             "prompt": "지시"})
    aid = r.json()["agent"]["id"]
    r = await call(env, "PUT", f"/api/tools/agents/{aid}/allowlist", json={
        "tool_id": "genie", "service": "system.ai.genie_one_mcp", "include_tools": ["genie_ask", "genie_poll_response"]})
    assert r.status_code == 200 and r.json()["validation"]["ok"], r.text
    assert any(t["id"] == "genie" for t in (await call(env, "GET", f"/api/tools/agents/{aid}/allowlist")).json()["tools"])
    r = await call(env, "PUT", f"/api/tools/agents/{aid}/allowlist", json={
        "tool_id": "skills", "service": "c.s.x", "include_tools": ["skill_c.s.leave-guide"]})
    assert r.status_code == 400 and r.json()["code"] == "TOOL_NOT_ALLOWED"
    r = await call(env, "PUT", f"/api/tools/agents/{aid}/allowlist", json={
        "tool_id": "days", "kind": "uc_function", "function": f"{cat['schema']}.leave_days"})
    # R03 (2026-12-10, native-first): a user-auth UC function is served through the managed UC functions MCP
    # endpoint with the caller's token, so the shared runtime accepts it
    assert r.status_code == 200 and any(t["id"] == "days" for t in r.json()["tools"]), r.text
    assert (await call(env, "PUT", f"/api/tools/agents/{aid}/allowlist", email=OTHER,
                       json={"tool_id": "genie", "remove": True})).status_code == 403
    u = (await call(env, "GET", "/api/tools/usage?name=system.ai.genie_one_mcp")).json()["items"]
    assert any(i["agent_id"] == aid and i["include_tools"] == ["genie_ask", "genie_poll_response"] for i in u)
    r = await call(env, "PUT", f"/api/tools/agents/{aid}/allowlist", json={"tool_id": "genie", "remove": True})
    assert r.status_code == 200 and not any(t["id"] == "genie" for t in r.json()["tools"])
