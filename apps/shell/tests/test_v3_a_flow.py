"""T190A on the REAL dev-slice Lakebase (fake Jobs · runtime — same harness as test_api_flow):
/api/me roles · 작업함 과제 등록 → 작업함에서 승인 · 반려 사유 필수 · 자기 요청은 처리할 것에서 빠짐 · 내 요청 상태."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from test_api_flow import ADMIN, OTHER, OWNER, call, env, pytestmark  # noqa: F401  (shared fixture · skip rule)


async def test_me_and_inbox_project_register_flow(env):
    from backend import reconcile, repo

    key = f"a3-{uuid.uuid4().hex[:6]}"
    r = await call(env, "POST", "/api/console/projects", json={"key": key, "name": "트랙 A 과제", "purpose": "작업함 시험"})
    assert r.status_code == 201, r.text

    # /api/me: 신청한 과제의 owner_email = 나 → 과제 오너(아직 사용 중 아님 → owns_projects 는 False)
    me = (await call(env, "GET", "/api/me")).json()
    assert me["email"] == OWNER and me["is_admin"] is False and me["display_name"]
    p = next(x for x in me["projects"] if x["key"] == key)
    assert p["role"] == "owner" and p["role_label"] == "과제 오너" and p["status"] == "pending_approval"
    adm = (await call(env, "GET", "/api/me", email=ADMIN)).json()
    assert adm["is_admin"] and adm["is_workspace_admin"] and "admin" in adm["roles"]
    assert next(x for x in adm["projects"] if x["key"] == key)["role"] is None  # 관리자 ≠ 과제 역할
    other = (await call(env, "GET", "/api/me", email=OTHER)).json()
    assert all(x["key"] != key for x in other["projects"])

    # 작업함: 관리자 처리할 것 = 과제 등록 (작업함에서 바로 처리 가능), 신청자 내 요청 = 대기
    box = (await call(env, "GET", "/api/inbox", email=ADMIN)).json()
    it = next(i for i in box["todo"] if i["kind"] == "project_register" and i["project"]["key"] == key)
    assert it["kind_label"] == "과제 등록" and [a["id"] for a in it["actions"]] == ["approved", "rejected"]
    assert box["counts"]["project_register"] >= 1 and any(k["kind"] == "project_register" for k in box["kinds"])
    mine = (await call(env, "GET", "/api/inbox")).json()["mine"]
    assert any(i["kind"] == "project_register" and i["project"]["key"] == key and i["status"] == "pending" for i in mine)
    assert not any(i["kind"] == "project_register" for i in (await call(env, "GET", "/api/inbox")).json()["todo"])

    # 반려는 사유 필수 · 관리자가 아니면 못 함 · 승인 → provisioner Job
    r = await call(env, "POST", "/api/inbox/decide", email=ADMIN, json={"id": it["id"], "action": "rejected"})
    assert r.status_code == 400 and r.json()["code"] == "INBOX_REASON_REQUIRED"
    r = await call(env, "POST", "/api/inbox/decide", email=OTHER, json={"id": it["id"], "action": "approved"})
    assert r.status_code == 403
    n = len(env.jobs.submitted)
    r = await call(env, "POST", "/api/inbox/decide", email=ADMIN, json={"id": it["id"], "action": "approved"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["status"] == "provisioning" and len(env.jobs.submitted) == n + 1
    sub = env.jobs.submitted[-1]
    env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
        "ok": True, "schema": f"c.agt_{key.replace('-', '_')}", "diff_count": 0, "resources": []})
    async with env.state.engine.connect() as conn:
        rows = [x for x in await repo.unfinished_job_runs(conn, limit=5000) if x.get("run_id") == sub["run_id"]]
    for x in rows:
        await reconcile.reconcile_one(env.state, x)

    me = (await call(env, "GET", "/api/me")).json()
    assert key in me["owner_of"] and me["owns_projects"] is True and "owner" in me["roles"]
    done = (await call(env, "GET", "/api/inbox", email=ADMIN)).json()
    assert not any(i["id"] == it["id"] for i in done["todo"])
    # 처리한 것: 같은 과제의 과제 등록 · approved (ref 모양은 그 종류를 등록한 모듈이 정함 — B 는 '<키>:<단계>')
    assert any(i["kind"] == "project_register" and (i.get("project") or {}).get("key") == key and i["status"] == "approved"
               for i in done["done"])

    # 자기 요청: 관리자가 직접 신청한 과제는 그 관리자의 처리할 것에 없음 (내 요청에만)
    key2 = f"a3-{uuid.uuid4().hex[:6]}"
    assert (await call(env, "POST", "/api/console/projects", email=ADMIN,
                       json={"key": key2, "name": "관리자 신청", "purpose": "자기 요청"})).status_code == 201
    b2 = (await call(env, "GET", "/api/inbox", email=ADMIN)).json()
    assert not any(i["kind"] == "project_register" and i["project"]["key"] == key2 for i in b2["todo"])
    assert any(i["kind"] == "project_register" and i["project"]["key"] == key2 for i in b2["mine"])
    r = await call(env, "POST", "/api/inbox/decide", email=ADMIN, json={"id": "tool_run:x", "action": "approved"})
    assert r.status_code == 409 and r.json()["code"] == "INBOX_SCREEN_ONLY"
