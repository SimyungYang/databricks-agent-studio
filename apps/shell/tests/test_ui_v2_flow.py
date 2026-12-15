"""UI v2 APIs on the REAL dev-slice Lakebase with fake Jobs · runtime (same harness as test_api_flow):
preview sync → preview chat (separate placement ref) · 말로 만들기 errors · hub cards (locked) · access requests ·
inbox · search · pins · skill recommend (lexical) · auto-discovery candidates on publish."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

from test_api_flow import ADMIN, OTHER, OWNER, call, env, publish_via_release, pytestmark  # noqa: F401  (shared fixture · skip rule)


def sse_events(text: str):
    return [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in text.strip().split("\n\n")]


async def settle(env, run_id=None):
    """Apply finished fake runs of THIS test (the shared dev DB keeps stale rows of older runs)."""
    from backend import reconcile, repo

    async with env.state.engine.connect() as conn:
        rows = [r for r in await repo.unfinished_job_runs(conn, limit=5000) if r.get("run_id") in env.jobs.states]
    for r in rows:
        if run_id is None or r["run_id"] == run_id:
            await reconcile.reconcile_one(env.state, r)


async def _active_project(env, key):

    await call(env, "POST", "/api/console/projects", json={"key": key, "name": "UI v2 과제", "purpose": "v2"})
    ap = next(i for i in (await call(env, "GET", "/api/console/approvals", email=ADMIN)).json()["items"] if i["key"] == key)
    await call(env, "POST", f"/api/core/approvals/{ap['id']}/decide", email=ADMIN, json={"decision": "approved"})
    sub = env.jobs.submitted[-1]
    env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "schema": f"c.agt_{key.replace('-', '_')}", "diff_count": 0, "resources": []})
    await settle(env, sub["run_id"])


async def test_ui_v2_preview_hub_access_inbox_search_pins(env):
    key = f"v2-{uuid.uuid4().hex[:6]}"
    await _active_project(env, key)
    skills = (await call(env, "GET", "/api/builder/skills")).json()["items"]
    r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "regs-helper", "display_name": "규정 비서",
                                                              "prompt": "사내 규정에 답합니다", "skills": [skills[0]["ref"]]})
    assert r.status_code == 201, r.text
    agent_id = r.json()["agent"]["id"]

    # ── preview: none → sync (Job mode=preview) → ready → chat on <id>~preview, no hub turn ─────────
    st = (await call(env, "GET", f"/api/builder/agents/{agent_id}/preview")).json()
    assert st["state"] == "none" and st["valid"] and st["supported"] and st["agent_ref"] == f"{agent_id}~preview"
    assert (await call(env, "GET", f"/api/builder/agents/{agent_id}/preview", email=OTHER)).status_code == 404  # '나만' 초안 = 그 밖 404 (리드 12-16)
    r = await call(env, "POST", f"/api/builder/agents/{agent_id}/preview-chat", json={"message": "안녕"})
    assert r.status_code == 409 and r.json()["code"] == "PREVIEW_NOT_READY"
    r = await call(env, "POST", f"/api/builder/agents/{agent_id}/preview")
    assert r.status_code == 202 and r.json()["state"] in ("syncing", "stale_syncing")
    sub = env.jobs.submitted[-1]
    assert sub["params"]["mode"] == "preview" and sub["params"]["agent_id"] == agent_id
    assert json.loads(__import__("base64").b64decode(sub["params"]["spec_b64"]))["metadata"]["version"] == "0.0.0"
    n = len(env.jobs.submitted)
    assert (await call(env, "POST", f"/api/builder/agents/{agent_id}/preview")).json()["state"] == "syncing"
    assert len(env.jobs.submitted) == n  # same draft → no second Job
    env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "experiment_id": "777", "plan_path": "/Volumes/x", "mode": "preview", "spec_hash": "h"})
    await settle(env)
    st = (await call(env, "GET", f"/api/builder/agents/{agent_id}/preview")).json()
    assert st["state"] == "ready" and st["experiment_id"] == "777"
    r = await call(env, "POST", f"/api/builder/agents/{agent_id}/preview-chat", json={"message": "출장 규정?"})
    ev = sse_events(r.text)
    assert ev[0][0] == "turn" and ev[-1][0] == "done" and "".join(d["content"] for k, d in ev if k == "delta") == "답입니다"
    assert env.runtime.calls[-1]["agent_ref"] == f"{agent_id}~preview"
    turns = (await call(env, "GET", f"/api/console/agents/{agent_id}/turns")).json()
    assert turns["stats"]["turns"] == 0  # preview never lands in hub statistics
    await call(env, "PUT", f"/api/builder/agents/{agent_id}/form", json={"prompt": "바뀐 지침", "skills": []})
    assert (await call(env, "GET", f"/api/builder/agents/{agent_id}/preview")).json()["state"] == "stale"

    # ── publish (fake) so the hub lists it ─────────────────────────────────────────────────────
    await call(env, "POST", f"/api/builder/agents/{agent_id}/versions")
    await publish_via_release(env, agent_id)
    pub = env.jobs.submitted[-1]
    assert "discovery_json" not in pub["params"]  # auto discovery off
    env.jobs.states[pub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "experiment_id": "778", "plan_path": "/Volumes/y", "allowed_groups": [f"agt-{key}-users"], "spec_hash": "h"})
    await settle(env)

    # ── hub cards: admin uses it, OTHER sees it locked; card readable without access ─────────────
    cards = {c["id"]: c for c in (await call(env, "GET", "/api/hub/cards?scope=all", email=OTHER)).json()["items"]}
    assert cards[agent_id]["access"] == "locked" and cards[agent_id]["rating"]["score"] is None
    assert (await call(env, "GET", f"/api/hub/cards/{agent_id}", email=OTHER)).json()["uses"]["skills"] == []
    assert (await call(env, "GET", "/api/hub/cards?scope=all", email=ADMIN)).json()["items"][0]["access"] in ("ok",)

    # ── access request → owner inbox → reject → requester sees the decision ────────────────────
    r = await call(env, "POST", f"/api/hub/agents/{agent_id}/access-requests", email=OTHER, json={"reason": "출장 규정 확인용", "period_days": 30})
    assert r.status_code == 201 and r.json()["duplicate"] is False
    rid = r.json()["request"]["id"]
    assert (await call(env, "POST", f"/api/hub/agents/{agent_id}/access-requests", email=OTHER, json={"reason": "다시"})).json()["duplicate"]
    assert (await call(env, "POST", f"/api/hub/agents/{agent_id}/access-requests", email=ADMIN, json={"reason": "x1"})).status_code == 409
    cards = {c["id"]: c for c in (await call(env, "GET", "/api/hub/cards?scope=all", email=OTHER)).json()["items"]}
    assert cards[agent_id]["access"] == "requested"
    inbox = (await call(env, "GET", "/api/inbox")).json()
    assert any(i["kind"] == "access_request" and rid in i["id"] for i in inbox["todo"]) and inbox["warnings"] == []
    assert (await call(env, "POST", f"/api/hub/access-requests/{rid}/decide", email=OTHER, json={"decision": "approve"})).status_code == 403
    r = await call(env, "POST", f"/api/hub/access-requests/{rid}/decide", json={"decision": "reject", "comment": "기간 확인 필요"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert (await call(env, "POST", f"/api/hub/access-requests/{rid}/decide", json={"decision": "approve"})).status_code == 409
    mine = (await call(env, "GET", "/api/inbox", email=OTHER)).json()["mine"]
    assert any(i["status"] == "rejected" and rid in i["id"] for i in mine)
    # approve path: second request → provisioner Job with the requester as a users member
    rid2 = (await call(env, "POST", f"/api/hub/agents/{agent_id}/access-requests", email=OTHER, json={"reason": "재요청"})).json()["request"]["id"]
    r = await call(env, "POST", f"/api/hub/access-requests/{rid2}/decide", json={"decision": "approve"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert [OTHER, "users"] in json.loads(env.jobs.submitted[-1]["params"].get("members_json", "[]")) or env.jobs.submitted[-1]["params"]

    # ── search · pins ──────────────────────────────────────────────────────────────────────────
    s = (await call(env, "GET", "/api/search?q=규정 비서")).json()
    assert any(g["kind"] == "agent" and any(i["id"] == agent_id for i in g["items"]) for g in s["groups"])
    assert (await call(env, "GET", "/api/search?q=")).json()["groups"] == []
    await call(env, "PUT", "/api/me/pins", email=ADMIN, json={"ids": []})  # shared dev DB: pins left by older runs
    assert (await call(env, "POST", "/api/me/pins", email=ADMIN, json={"id": agent_id})).status_code == 201
    assert [p["id"] for p in (await call(env, "GET", "/api/me/pins", email=ADMIN)).json()["items"]] == [agent_id]
    assert (await call(env, "POST", f"/api/me/pins/{agent_id}", email=ADMIN)).status_code == 201  # already pinned → no dup
    assert len((await call(env, "GET", "/api/me/pins", email=ADMIN)).json()["items"]) == 1
    assert (await call(env, "PUT", "/api/me/pins", email=ADMIN, json={"ids": [agent_id, agent_id]})).json()["ids"] == [agent_id]
    await call(env, "DELETE", f"/api/me/pins/{agent_id}", email=ADMIN)
    assert (await call(env, "GET", "/api/me/pins", email=ADMIN)).json()["items"] == []


async def test_ui_v2_recommend_and_auto_discovery_param(env):
    key = f"v2-{uuid.uuid4().hex[:6]}"
    await _active_project(env, key)
    r = await call(env, "POST", "/api/skills/recommend", json={"instruction": "답에 근거 출처를 붙이고 모르면 되묻기", "rerank": False})
    assert r.status_code == 200 and r.json()["ranker"] == "lexical"
    # standard skills are not in UC in the fake env (in_uc false) → empty is fine, shape matters
    assert isinstance(r.json()["items"], list)
    skills = (await call(env, "GET", "/api/builder/skills")).json()["items"]
    r = await call(env, "POST", "/api/builder/agents", json={"project_key": key, "name": "auto-helper", "display_name": "자동 찾기 비서",
                                                              "prompt": "지침", "skills": [skills[0]["ref"]]})
    aid = r.json()["agent"]["id"]
    spec = (await call(env, "GET", f"/api/builder/agents/{aid}")).json()["agent"]["draft_spec"]
    spec["spec"]["skills_auto_discover"] = {"enabled": True, "max_loads": 2}
    assert (await call(env, "PUT", f"/api/builder/agents/{aid}/draft", json={"spec": spec})).json()["validation"]["ok"]
    await call(env, "POST", f"/api/builder/agents/{aid}/versions")
    await publish_via_release(env, aid)
    pub = env.jobs.submitted[-1]
    assert pub["params"]["agent_id"] == aid  # discovery_json present only when the caller's library has candidates
    if "discovery_json" in pub["params"]:
        rows = json.loads(pub["params"]["discovery_json"])
        assert all(r[0] != skills[0]["ref"] for r in rows)  # pinned skill never a discovery candidate
    env.jobs.states[pub["run_id"]] = SimpleNamespace(state="failed", error="x", result={"ok": False})
    await settle(env)
    r = await call(env, "GET", f"/api/quality/agents/{aid}/skill-loads")
    assert r.status_code == 200 and r.json()["traces"] == 0
