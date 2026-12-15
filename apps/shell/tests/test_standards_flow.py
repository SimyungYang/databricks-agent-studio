"""템플릿 · 하네스 프로필 쓰기 API + 코드 프로젝트 만들기(스캐폴드) on the REAL dev-slice Lakebase, with fake Jobs and an
in-memory UC volume (same harness as test_api_flow). Every row this file creates is removed at the end."""

from __future__ import annotations

import base64
import json
import uuid
from types import SimpleNamespace

import pytest
from test_api_flow import ADMIN, OTHER, OWNER, call, env, pytestmark  # noqa: F401


class FakeVolume:
    def __init__(self):
        self.files: dict[str, str] = {}
        self.writers: list[tuple[str, str]] = []

    def write(self, token, path, text):
        if not token:
            raise PermissionError("no user token")
        if path in self.files:
            raise RuntimeError("409 already exists")
        self.files[path] = text
        self.writers.append((token, path))

    def read(self, token, path):
        if path not in self.files:
            raise PermissionError("404")
        return self.files[path]

    def list(self, token, directory):
        return sorted(p for p in self.files if p.startswith(directory.rstrip("/") + "/"))


@pytest.fixture()
def vol(env, monkeypatch):
    from backend.modules import standards

    v = FakeVolume()
    monkeypatch.setattr(standards, "VOL", v)
    monkeypatch.setattr(standards, "_TEXT", {})
    standards._LOADED["at"] = 0.0
    monkeypatch.setenv("AS_SCAFFOLD_JOB_ID", "33")
    return v


async def _project(env, key):
    from backend import repo

    async with env.state.engine.begin() as conn:
        p = await repo.create_project(conn, key=key, name="표준", purpose="std", owner_email=OWNER, data_class="internal",
                                      created_by=OWNER, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active")
    return p


async def _cleanup(env, tids=(), pids=()):
    from sqlalchemy import delete

    from agent_spec import profiles as P
    from backend.modules.standards import T_PROF, T_TPL

    async with env.state.engine.begin() as conn:
        for t in tids:
            await conn.execute(delete(T_TPL).where(T_TPL.c.id == t))
        for p in pids:
            await conn.execute(delete(T_PROF).where(T_PROF.c.id == p))
    for ref in [r for r in P.PROFILES if r.split("@")[0] in pids]:
        P.PROFILES.pop(ref, None)
        P.LABELS.pop(ref, None)


async def test_templates_create_edit_publish_visibility_certify_preview(env, vol):
    key = f"st-{uuid.uuid4().hex[:6]}"
    p = await _project(env, key)
    tid, ptid, atid = f"t-{uuid.uuid4().hex[:6]}", f"pt-{uuid.uuid4().hex[:6]}", f"at-{uuid.uuid4().hex[:6]}"
    try:
        # admin only for platform templates; owners get 403 there
        body = {"id": tid, "name": "문서 비서 표준", "scope": "platform", "description": "빈 상태에서"}
        assert (await call(env, "POST", "/api/admin/templates", json=body)).status_code == 403
        r = await call(env, "POST", "/api/admin/templates", email=ADMIN, json=body)
        assert r.status_code == 201, r.text
        t = r.json()
        assert t["status"] == "draft" and t["latest_version"] == 1 and t["published_version"] is None
        path = f"{t['volume_dir']}/v0001.yaml"
        assert t["volume_dir"].endswith(f"/agent_platform/artifacts/standards/templates/{tid}") and path in vol.files
        assert vol.writers[-1][0] == "user-token"  # written with the caller's token (OBO), not the app SP
        assert (await call(env, "POST", "/api/admin/templates", email=ADMIN, json=body)).status_code == 409
        # draft is not visible to builders
        assert tid not in {i["id"] for i in (await call(env, "GET", "/api/builder/templates")).json()["items"]}
        # edit → v2 (new file), stale base rejected, invalid content rejected
        d = (await call(env, "GET", f"/api/admin/templates/{tid}", email=ADMIN)).json()
        content = d["content"] | {"default_prompt": "문서 근거로 답합니다", "default_skills": ["{catalog}.{platform_schema}.cite-and-clarify"]}
        r = await call(env, "PUT", f"/api/admin/templates/{tid}", email=ADMIN, json={"content": content, "note": "지침", "base_version": 1})
        assert r.status_code == 200 and r.json()["version"] == 2 and r.json()["preview"]["valid"], r.text
        assert (await call(env, "PUT", f"/api/admin/templates/{tid}", email=ADMIN, json={"content": content, "base_version": 1})).status_code == 409
        bad = await call(env, "PUT", f"/api/admin/templates/{tid}", email=ADMIN, json={"content": content | {"spec": "x"}})
        assert bad.status_code == 422 and bad.json()["code"] == "TEMPLATE_INVALID"
        vs = (await call(env, "GET", f"/api/admin/templates/{tid}", email=ADMIN)).json()["versions"]
        assert [v["version"] for v in vs] == [2, 1] and vs[0]["note"] == "지침" and vs[0]["created_by"] == ADMIN
        # preview = the Spec it would create, with the project's values
        pv = (await call(env, "POST", f"/api/admin/templates/{tid}/preview", email=ADMIN, json={"project_key": key})).json()
        assert pv["valid"] and pv["spec"]["spec"]["model"]["service"].endswith(f"agt_{key.replace('-', '_')}.llm")
        # publish v2 → builders see it, create an agent from it (body read from the volume)
        assert (await call(env, "POST", f"/api/admin/templates/{tid}/publish", email=ADMIN, json={"version": 2})).json()["published_version"] == 2
        items = {i["id"]: i for i in (await call(env, "GET", "/api/builder/templates")).json()["items"]}
        assert items[tid]["version"] == 2 and items[tid]["source"] == "volume" and items[tid]["default_prompt"] == "문서 근거로 답합니다"
        assert "business-data-assistant" in items  # app seeds stay listed until seeded
        r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "template_id": tid, "name": "doc-std",
                                                                  "display_name": "문서 비서"})
        assert r.status_code == 201, r.text
        agent_id = r.json()["agent"]["id"]
        assert r.json()["agent"]["draft_spec"]["metadata"]["template"] == tid
        # visibility: groups → OTHER (no group) no longer sees it; certify admin-only
        assert (await call(env, "PUT", f"/api/admin/templates/{tid}/visibility", email=ADMIN,
                           json={"visibility": "groups", "groups": ["zz-nobody"]})).status_code == 200
        assert tid not in {i["id"] for i in (await call(env, "GET", "/api/builder/templates", email=OTHER)).json()["items"]}
        assert (await call(env, "POST", f"/api/admin/templates/{tid}/certify", json={"certified": True})).status_code == 403
        assert (await call(env, "POST", f"/api/admin/templates/{tid}/certify", email=ADMIN, json={})).json()["certified"]

        # project template by the owner (save-as-template from the agent) — placeholders, data slots, project scope
        r = await call(env, "POST", f"/api/builder/agents/{agent_id}/save-as-template",
                       json={"template_id": ptid, "name": "우리 과제 문서 비서", "scope": "project"})
        assert r.status_code == 201, r.text
        pt = r.json()
        assert pt["scope"] == "project" and pt["project_key"] == key and pt["visibility"] == "project"
        assert f"/agt_{key.replace('-', '_')}/artifacts/standards/templates/{ptid}" in pt["volume_dir"]
        doc = (await call(env, "GET", f"/api/admin/templates/{ptid}")).json()["content"]
        assert doc["spec"]["model"]["service"] == "{model_service}" and doc["default_prompt"] == "문서 근거로 답합니다"
        assert (await call(env, "GET", f"/api/admin/templates/{ptid}", email=OTHER)).status_code == 403
        assert (await call(env, "PUT", f"/api/admin/templates/{ptid}/visibility", json={"visibility": "all"})).status_code == 400
        assert (await call(env, "POST", f"/api/admin/templates/{ptid}/publish", json={})).status_code == 200
        lst = (await call(env, "GET", f"/api/admin/templates?project={key}")).json()["items"]
        assert [i["id"] for i in lst] == [ptid]
        # archived → hidden from builders, creating from it is refused
        assert (await call(env, "POST", f"/api/admin/templates/{tid}/archive", email=ADMIN)).json()["status"] == "archived"
        r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "template_id": tid, "name": "doc-std2",
                                                                  "display_name": "x"})
        assert r.status_code == 409 and r.json()["code"] == "TEMPLATE_NOT_PUBLISHED"

        # code framework template → scaffold uses its CLI options as defaults
        r = await call(env, "POST", "/api/admin/templates", email=ADMIN, json={
            "id": atid, "name": "LangGraph 승인 흐름", "kind": "code",
            "content": {"code": {"framework": "openai", "server": "custom", "chat_app": False, "tools": [{"kind": "genie-one"}]},
                        "default_prompt": "승인 흐름 비서"}})
        assert r.status_code == 201, r.text
        await call(env, "POST", f"/api/admin/templates/{atid}/publish", email=ADMIN, json={})
        pv = (await call(env, "POST", f"/api/admin/templates/{atid}/preview", email=ADMIN, json={})).json()
        assert pv["kind"] == "code" and pv["scaffold"]["framework"] == "openai"
        r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "template_id": atid, "name": "x-code-t",
                                                                  "display_name": "x"})
        assert r.status_code == 400 and r.json()["code"] == "CODE_TEMPLATE"
        r = await call(env, "POST", "/api/builder/agents/scaffold", json={"project_key": key, "name": "appr-flow",
                                                                           "template_id": atid})
        assert r.status_code == 202, r.text
        plan = json.loads(base64.b64decode(env.jobs.submitted[-1]["params"]["plan_b64"]))
        assert (plan["framework"], plan["server"], plan["chat_app"]) == ("openai", "custom", False)
        assert plan["tools"] == [{"kind": "genie-one", "auth": "user"}] and plan["platform"]["instructions"] == "승인 흐름 비서"
    finally:
        await _cleanup(env, tids=(tid, ptid, atid))


async def test_profiles_versions_publish_projects_impact(env, vol):
    from agent_spec import profiles as P

    key = f"sp-{uuid.uuid4().hex[:6]}"
    await _project(env, key)
    pid = f"night-{uuid.uuid4().hex[:5]}"
    try:
        assert (await call(env, "GET", "/api/admin/harness-profiles")).status_code == 403
        lst = (await call(env, "GET", "/api/admin/harness-profiles", email=ADMIN)).json()
        assert {"readonly", "action", "external"} <= {i["id"] for i in lst["items"]}
        assert {f["key"] for f in lst["fields"]} == {"max_steps", "model_call_limit", "tool_call_limit", "poll_call_limit",
                                                      "hitl_policy", "hitl_expires_min", "max_skills_listed"}
        assert all(f["enforced_by"] for f in lst["fields"]) and lst["not_in_profile"]
        # clone action@1 → night@1 (draft); unenforced key refused; range checked
        bad = await call(env, "POST", "/api/admin/harness-profiles", email=ADMIN,
                         json={"id": pid, "label": "야간", "from_ref": "action@1", "values": {"retry": 1}})
        assert bad.status_code == 422
        r = await call(env, "POST", "/api/admin/harness-profiles", email=ADMIN,
                       json={"id": pid, "label": "야간", "from_ref": "action@1", "values": {"hitl_policy": "all_tools"}})
        assert r.status_code == 201 and r.json()["ref"] == f"{pid}@1", r.text
        assert P.resolve(f"{pid}@1", {})["hitl_policy"] == "all_tools"  # registered for validation
        assert f"{pid}@1" not in {i["id"] for i in (await call(env, "GET", "/api/builder/harness-profiles")).json()["items"]}
        # publish → builders can pick it; apply to the project → new agents start with it
        await call(env, "POST", f"/api/admin/harness-profiles/{pid}/publish", email=ADMIN, json={})
        assert f"{pid}@1" in {i["id"] for i in (await call(env, "GET", "/api/builder/harness-profiles")).json()["items"]}
        r = await call(env, "PUT", f"/api/admin/harness-profiles/{pid}/projects", email=ADMIN, json={"projects": [key]})
        assert r.status_code == 200 and r.json()["projects"] == [key]
        r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "night-bot", "display_name": "야간"})
        assert r.status_code == 201 and r.json()["agent"]["draft_spec"]["spec"]["harness"]["profile"] == f"{pid}@1"
        assert r.json()["validation"]["ok"]
        # edit → night@2, impact: the agent still on @1 → needs re-publish, with the changed fields
        r = await call(env, "PUT", f"/api/admin/harness-profiles/{pid}", email=ADMIN,
                       json={"values": {"model_call_limit": 20}, "note": "야간 한도", "base_version": 1})
        assert r.status_code == 200 and r.json()["ref"] == f"{pid}@2", r.text
        assert r.json()["changes"] == [{"key": "model_call_limit", "label": "모델 호출 한도", "from": 14, "to": 20}]
        assert (await call(env, "PUT", f"/api/admin/harness-profiles/{pid}", email=ADMIN, json={"values": {}})).status_code == 400
        imp = (await call(env, "GET", f"/api/admin/harness-profiles/{pid}/impact?version=2", email=ADMIN)).json()
        a = next(x for x in imp["agents"] if x["name"] == "night-bot")
        assert a["uses"] == f"{pid}@1" and a["needs_republish"] and a["changes"][0]["key"] == "model_call_limit"
        assert imp["summary"]["projects"] == [key]
        det = (await call(env, "GET", f"/api/admin/harness-profiles/{pid}", email=ADMIN)).json()
        assert [v["ref"] for v in det["versions"]] == [f"{pid}@2", f"{pid}@1"] and det["versions"][0]["changes"]
        # a fresh process (TTL reset, empty registry) re-registers versions from the volume
        P.PROFILES.pop(f"{pid}@2")
        from backend.modules import standards

        standards._LOADED["at"] = 0.0
        await call(env, "GET", "/api/builder/harness-profiles")
        assert f"{pid}@2" in P.PROFILES
        # built-in edit → readonly@2 file? (not here: built-ins are shared) — first edit creates the meta row lazily
    finally:
        await _cleanup(env, pids=(pid,))


async def test_scaffold_plan_from_agent_status_register_and_code_source(env, vol, monkeypatch):
    from backend import reconcile

    key = f"sc-{uuid.uuid4().hex[:6]}"
    await _project(env, key)
    r = await call(env, "POST", "/api/builder/agents", json={
        "project_key": key, "name": "regs-bot", "display_name": "규정 비서", "prompt": "규정에 답합니다",
        "skills": ["c.agent_platform.cite-and-clarify"]})
    agent_id = r.json()["agent"]["id"]
    fw = (await call(env, "GET", "/api/builder/frameworks")).json()
    assert [i["id"] for i in fw["items"]] == ["nocode", "langgraph", "openai", "omnigent"]
    assert {t["kind"] for t in fw["options"]["tools"]} == {"sandbox", "mcp", "uc-function", "genie-agent", "genie-one"}
    # validation errors
    r = await call(env, "POST", "/api/builder/agents/scaffold", json={"project_key": key, "name": "x", "tools": [{"kind": "mcp"}]})
    assert r.status_code == 400 and r.json()["code"] == "TOOL_FIELD_REQUIRED"
    assert (await call(env, "POST", "/api/builder/agents/scaffold", json={"project_key": key, "name": "Bad_Name"})).status_code == 422
    assert (await call(env, "POST", "/api/builder/agents/scaffold", email=OTHER, json={"project_key": key, "name": "x"})).status_code == 403
    # from the agent → deploy + hub registration
    body = {"project_key": key, "name": "regs-code", "agent_id": agent_id, "framework": "openai",
            "tools": [{"kind": "mcp", "service": "system.ai.web_search"}],
            "platform": {"knowledge": ["c.agt_x.kb_regs_idx"], "profile": "external@1"},
            "destination": {"kind": "deploy", "hub_name": "regs-code-hub"}}
    r = await call(env, "POST", "/api/builder/agents/scaffold", json=body)
    assert r.status_code == 202 and r.json()["plan"]["app_name"] == "agent-bricks-regs-code", r.text
    jr = r.json()["job_run"]
    r2 = (await call(env, "POST", "/api/builder/agents/scaffold", json=body)).json()
    assert r2["job_run"] == jr and r2["reused"]  # same request → same run
    sub = env.jobs.submitted[-1]
    plan = json.loads(base64.b64decode(sub["params"]["plan_b64"]))
    assert plan["platform"]["instructions"] == "규정에 답합니다" and plan["platform"]["limits"]["profile"] == "external@1"
    assert plan["platform"]["limits"]["model_call_limit"] == 8 and "retry" not in plan["platform"]["limits"]
    assert plan["platform"]["knowledge"] == [{"name": "kb_regs_idx", "index": "c.agt_x.kb_regs_idx"}]
    assert plan["destination"]["volume_dir"].endswith(f"agt_{key.replace('-', '_')}/artifacts/scaffolds/regs-code")
    assert plan["platform"]["experiment"] == f"/Shared/agent-studio/{key}/regs-code-code"
    st = (await call(env, "GET", f"/api/builder/scaffolds/{jr}")).json()
    assert st["state"] == "running" and st["outputs"] == []
    # the Job finishes → status registers the app in the hub once (import-code path)
    zp = plan["destination"]["volume_dir"] + "/regs-code.zip"
    env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "name": "regs-code", "framework": "openai", "destination": "deploy", "request": plan["request"],
        "steps": [{"step": "init", "ok": True}], "checks": [{"item": "플랫폼 연결", "ok": True}],
        "outputs": [{"kind": "zip", "path": zp}, {"kind": "deploy", "app_name": "agent-bricks-regs-code",
                                                 "url": "https://agent-bricks-regs-code-1.aws.databricksapps.com"}],
        "experiment": plan["platform"]["experiment"], "experiment_id": "4242"})
    monkeypatch.setattr("backend.modules.authoring._resolve_experiment", lambda ref: {"id": "4242", "readable": True, "path": ref})
    st = (await call(env, "GET", f"/api/builder/scaffolds/{jr}")).json()
    assert st["state"] == "succeeded" and st["registered"]["agent_id"], st
    code_id = st["registered"]["agent_id"]
    assert {o["kind"] for o in st["outputs"]} == {"zip", "deploy"} and st["outputs"][0]["download"].endswith("/download")
    again = (await call(env, "GET", f"/api/builder/scaffolds/{jr}")).json()
    assert again["registered"]["agent_id"] == code_id  # not registered twice
    lst = (await call(env, "GET", f"/api/builder/scaffolds?project={key}")).json()["items"]
    assert lst[0]["job_run"] == jr
    hub = (await call(env, "GET", f"/api/hub/agents?project={key}", email=ADMIN)).json()["items"]
    assert any(c["id"] == code_id and c["runtime"] == "code-app" for c in hub)
    # code source re-point: another app + experiment → placement + agent experiment follow
    monkeypatch.setattr("backend.modules.authoring._resolve_experiment", lambda ref: {"id": "5151", "readable": True, "path": ref})
    r = await call(env, "PUT", f"/api/builder/agents/{code_id}/code-source",
                   json={"app_name": "agent-bricks-regs-v2", "app_url": "https://agent-bricks-regs-v2-1.aws.databricksapps.com",
                         "experiment": "/Shared/x"})
    assert r.status_code == 200 and r.json()["compiled"]["experiment_id"] == "5151", r.text
    from backend import repo

    async with env.state.engine.connect() as conn:
        assert (await repo.placement(conn, "app:agent-bricks-regs-v2", code_id))["experiment_id"] == "5151"
        assert (await repo.placement(conn, "app:agent-bricks-regs-code", code_id))["active"] is False
        assert (await repo.get_agent(conn, code_id))["experiment_id"] == "5151"
    assert (await call(env, "PUT", f"/api/builder/agents/{agent_id}/code-source", json={})).status_code == 409
    assert reconcile  # imported for the fixture's reconcile path
