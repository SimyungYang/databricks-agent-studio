"""T190D 게시 요청 → 과제 오너 승인 → 게시 Job → 허브 공식(점검 → 오너 → 관리자) → 허브 목록 · 내리기, 내 대화 목록.

REAL dev-slice Lakebase, fake Jobs · runtime (same fixture as test_api_flow). Roles: OWNER owns the project (owner_email),
DEV is a builder (agt-<key>-developers), OWNER2 a second owner (agt-<key>-owners), ADMIN a platform admin.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from test_api_flow import ADMIN, OTHER, OWNER, call, env, pytestmark  # noqa: F401
from test_ui_v2_flow import _active_project, settle

DEV, OWNER2 = "dev-t190d@x.com", "owner2-t190d@x.com"


async def test_publish_request_official_flow(env, monkeypatch):
    monkeypatch.setenv("AS_OFFICIAL_ACL", "0")  # no Apps API in the fake env
    key = f"pb-{uuid.uuid4().hex[:6]}"
    prev = env.state.group_resolver

    async def groups(c):
        extra = {DEV: {f"agt-{key}-developers"}, OWNER2: {f"agt-{key}-owners"}}.get(c.email, set())
        return frozenset(extra | (await prev(c)))

    env.state.group_resolver = groups
    for e in (DEV, OWNER2):
        env.state.groups.invalidate(e)
    try:
        await _active_project(env, key)
        r = await call(env, "POST", "/api/builder/agents", email=DEV, json={
            "project_key": key, "name": "pub-helper", "display_name": "게시 시험 비서", "prompt": "규정에 답합니다", "skills": []})
        assert r.status_code == 201, r.text
        aid = r.json()["agent"]["id"]

        st = (await call(env, "GET", f"/api/release/agents/{aid}/publish-state", email=DEV)).json()
        assert st["scope"] == "private" and st["published"] is None and st["open_publish"] is None
        assert st["can"]["request_publish"] is None and st["can"]["request_official"]  # builder ≠ owner
        assert (await call(env, "GET", f"/api/release/agents/{aid}/publish-state", email=OTHER)).status_code == 403
        r = await call(env, "POST", f"/api/release/agents/{aid}/requests", email=DEV, json={"kind": "publish"})
        assert r.status_code == 409 and r.json()["code"] == "NO_VERSION"
        await call(env, "POST", f"/api/builder/agents/{aid}/versions", email=DEV)

        # ── 게시 요청 (DEV) → 자기 요청 막힘 · 다른 사람 막힘 → OWNER 승인 → 게시 Job ─────────────────
        r = await call(env, "POST", f"/api/release/agents/{aid}/requests", email=DEV, json={"kind": "publish", "memo": "첫 게시"})
        assert r.status_code == 201, r.text
        req = r.json()["request"]
        assert req["status"] == "pending_owner" and req["semver"] and r.json()["approver"] == f"과제 오너 {OWNER} 님 또는 관리자"
        rid = req["id"]
        assert (await call(env, "POST", f"/api/release/agents/{aid}/requests", email=DEV, json={"kind": "publish"})).json()["code"] == "REQUEST_OPEN"
        assert (await call(env, "POST", f"/api/release/requests/{rid}/decide", email=DEV, json={"decision": "approve"})).status_code == 403
        assert (await call(env, "POST", f"/api/release/requests/{rid}/decide", email=OTHER, json={"decision": "approve"})).status_code == 403
        todo = (await call(env, "GET", "/api/release/requests?scope=todo")).json()["items"]
        assert any(i["id"] == rid and i["kind_label"] == "게시 승인" and i["to"].endswith("/publish/approve") for i in todo)
        assert not any(i["id"] == rid for i in (await call(env, "GET", "/api/release/requests?scope=todo", email=DEV)).json()["items"])
        assert any(i["id"] == rid for i in (await call(env, "GET", "/api/release/requests?scope=mine", email=DEV)).json()["items"])
        n = len(env.jobs.submitted)
        r = await call(env, "POST", f"/api/release/requests/{rid}/decide", json={"decision": "approve"})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "approved" and r.json()["owner_by"] == OWNER and r.json()["job"]["state"] == "queued"
        assert len(env.jobs.submitted) == n + 1 and env.jobs.submitted[-1]["params"]["agent_id"] == aid
        assert (await call(env, "POST", f"/api/release/requests/{rid}/decide", json={"decision": "approve"})).json()["code"] == "ALREADY_DECIDED"
        sub = env.jobs.submitted[-1]
        env.jobs.states[sub["run_id"]] = SimpleNamespace(state="succeeded", error=None, result={
            "ok": True, "experiment_id": "901", "plan_path": "/Volumes/p", "allowed_groups": [f"agt-{key}-users"],
            "spec_hash": "h", "runtime_kind": "agent_app", "app_name": "agent-bricks-pub-helper-zz00",
            "app_url": "https://agent-bricks-pub-helper-zz00.example"})
        await settle(env)
        st = (await call(env, "GET", f"/api/release/agents/{aid}/publish-state", email=DEV)).json()
        assert st["scope"] == "team" and st["published"]["compiled"]["runtime_kind"] == "agent_app"
        assert st["requests"][0]["job"]["state"] == "succeeded"

        # 과제 · 팀 공개는 허브 목록(공식)에 없음, 상세(scope=all)는 열림
        assert aid not in {c["id"] for c in (await call(env, "GET", "/api/hub/cards", email=ADMIN)).json()["items"]}
        assert (await call(env, "GET", f"/api/hub/cards/{aid}", email=ADMIN)).json()["scope"] == "team"

        # ── 공식 요청: 만드는 사람은 못 함, 오너 요청은 기준 미달이면 409 (평가 전 · 소개 · 예시) ─────────
        assert (await call(env, "POST", f"/api/release/agents/{aid}/requests", email=DEV, json={"kind": "official"})).status_code == 403
        r = await call(env, "POST", f"/api/release/agents/{aid}/requests", json={"kind": "official", "team": "인사팀", "contact": OWNER})
        assert r.status_code == 409 and r.json()["code"] == "OFFICIAL_CRITERIA"
        bad = {c["id"] for c in r.json()["checks"] if not c["ok"]}
        assert {"quality", "intro", "examples"} <= bad and "owner" not in bad and "published" not in bad

        # criteria met (quality module replaced — evaluation itself is covered by the quality tests)
        from backend.modules import release as R

        async def good_inputs(a, pub, x):
            return {"score": 92, "gate": {"evaluated": True, "passed": True, "checks": [{"check": "scorer:safety", "ok": True, "value": 1.0}]},
                    "description": "휴가 · 출장 · 복리후생 질문에 근거 조항과 함께 답하고 범위 밖 질문은 담당 부서를 안내합니다",
                    "examples": ["출장 일비?", "경조 휴가?", "재택 신청?"]}

        monkeypatch.setattr(R, "_official_inputs", good_inputs)
        st = (await call(env, "GET", f"/api/release/agents/{aid}/publish-state")).json()
        assert [c["ok"] for c in st["checks"]] == [True] * 6 + [False]  # 담당자 not given yet
        r = await call(env, "POST", f"/api/release/agents/{aid}/requests", json={"kind": "official", "team": "인사팀", "contact": OWNER, "months": 12})
        assert r.status_code == 201, r.text
        orid = r.json()["request"]["id"]
        assert r.json()["approver"] == "다른 과제 오너 또는 관리자"  # OWNER asked → another owner / admin
        assert (await call(env, "POST", f"/api/release/requests/{orid}/decide", json={"decision": "approve"})).status_code == 403
        r = await call(env, "POST", f"/api/release/requests/{orid}/decide", email=OWNER2, json={"decision": "approve"})
        assert r.status_code == 200 and r.json()["status"] == "pending_admin", r.text
        assert (await call(env, "POST", f"/api/release/requests/{orid}/decide", email=OWNER2, json={"decision": "approve"})).status_code == 403
        r = await call(env, "POST", f"/api/release/requests/{orid}/decide", email=ADMIN, json={"decision": "approve"})
        assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["admin_by"] == ADMIN
        assert r.json()["acl"] == {"applied": False, "reason": "AS_OFFICIAL_ACL=0", "groups": [f"agt-{key}-{k}" for k in ("owners", "developers", "users")], "all_users": True}

        # 허브 공식: 목록에 보이고 누구나 씀(OTHER = 과제 밖), 담당 · 기간
        cards = {c["id"]: c for c in (await call(env, "GET", "/api/hub/cards", email=OTHER)).json()["items"]}
        assert cards[aid]["scope"] == "official" and cards[aid]["access"] == "ok" and cards[aid]["official"]["team"] == "인사팀"
        st = (await call(env, "GET", f"/api/release/agents/{aid}/publish-state", email=DEV)).json()
        assert st["scope"] == "official" and st["official"]["contact"] == OWNER and st["can"]["retire_official"]
        assert any(o["agent_id"] == aid for o in (await call(env, "GET", "/api/release/official")).json()["items"])

        # ── 반려 · 취소 경로 (새 버전 게시 요청) ─────────────────────────────────────────────────
        await call(env, "PUT", f"/api/builder/agents/{aid}/form", email=DEV, json={"prompt": "바뀐 지침", "skills": []})
        await call(env, "POST", f"/api/builder/agents/{aid}/versions", email=DEV)
        r2 = (await call(env, "POST", f"/api/release/agents/{aid}/requests", email=DEV, json={"kind": "publish"})).json()["request"]
        assert (await call(env, "POST", f"/api/release/requests/{r2['id']}/decide", json={"decision": "reject"})).json()["code"] == "REASON_REQUIRED"
        r = await call(env, "POST", f"/api/release/requests/{r2['id']}/decide", json={"decision": "reject", "comment": "예시 질문을 더해 주세요"})
        assert r.json()["status"] == "rejected" and r.json()["comment"] == "예시 질문을 더해 주세요"
        r3 = (await call(env, "POST", f"/api/release/agents/{aid}/requests", email=DEV, json={"kind": "publish"})).json()["request"]
        assert (await call(env, "POST", f"/api/release/requests/{r3['id']}/cancel", email=OTHER)).status_code == 403
        assert (await call(env, "POST", f"/api/release/requests/{r3['id']}/cancel", email=DEV)).json()["status"] == "cancelled"

        # ── 공식 내리기 (관리자) → 허브에서 빠지고 과제 · 팀 ─────────────────────────────────────────
        assert (await call(env, "POST", f"/api/release/agents/{aid}/official/retire", email=DEV, json={"reason": "기준 이탈"})).status_code == 403
        r = await call(env, "POST", f"/api/release/agents/{aid}/official/retire", email=ADMIN, json={"reason": "기준 이탈"})
        assert r.status_code == 200 and r.json()["scope"] == "team"
        assert aid not in {c["id"] for c in (await call(env, "GET", "/api/hub/cards", email=OTHER)).json()["items"]}
        assert (await call(env, "GET", f"/api/release/agents/{aid}/publish-state", email=DEV)).json()["scope"] == "team"

        # ── 내 대화 목록 (홈 '이어서 하기' 계약) — agent app 경로는 chat 이 앱 상태를 확인 ─────────────────
        assert (await call(env, "GET", f"/api/hub/me/sessions?agent_id={aid}")).json()["items"] == []
    finally:
        env.state.group_resolver = prev
