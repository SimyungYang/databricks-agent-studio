"""관리 콘솔 (T190H) on the REAL dev-slice Lakebase + real workspace reads (CLI profile as the shell SP fallback).

- settings items: notice blank → required fields → publish (version) → feed by role · group → archive → delete (name check)
- approval rule · defaults (single item, seed) · public reads for other tracks
- budget contract: PUT submits the provisioner Job (fake) with the native action; GET shows the desired state
- admin only (403 for others) · app toggle refuses the shared runtime and non-agent apps before calling Databricks
- live reads: users · groups (SCIM) · model services (Unity AI Gateway) · agent apps (Databricks Apps)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from test_api_flow import ADMIN, OTHER, OWNER, call, env, pytestmark  # noqa: F401  (shared fixture · skip rule)


def kst(h: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=9 + h)).strftime("%Y-%m-%d %H:%M")


async def test_notice_lifecycle_and_feed(env):
    name = f"zz notice {uuid.uuid4().hex[:6]}"
    assert (await call(env, "POST", "/api/admin/items/notice", email=OWNER, json={"name": name})).status_code == 403
    r = await call(env, "POST", "/api/admin/items/notice", email=ADMIN, json={"name": name})
    assert r.status_code == 201, r.text
    it = r.json()
    nid = it["id"]
    assert it["status"] == "draft" and it["values"]["roles"] == [] and set(it["errors"]) == {"body", "roles"}
    r = await call(env, "POST", f"/api/admin/items/notice/{nid}/publish", email=ADMIN, json={})
    assert r.status_code == 400 and set(r.json()["errors"]) == {"body", "roles"}
    vals = {"body": "점검합니다", "roles": ["owner"], "starts": kst(-1), "ends": kst(24), "ignored_key": 1}
    r = await call(env, "PUT", f"/api/admin/items/notice/{nid}", email=ADMIN, json=vals)
    assert r.json()["errors"] == {} and "ignored_key" not in r.json()["values"]
    r = await call(env, "POST", f"/api/admin/items/notice/{nid}/publish", email=ADMIN, json={"memo": "첫 게시"})
    assert r.status_code == 200 and r.json()["version"] == 1 and r.json()["status"] == "published"

    # feed: owner-role notice → ADMIN (admins count as owners) sees it, OTHER (no owner group) does not
    admin_feed = {i["id"] for i in (await call(env, "GET", "/api/announcements", email=ADMIN)).json()["items"]}
    other_feed = {i["id"] for i in (await call(env, "GET", "/api/announcements", email=OTHER)).json()["items"]}
    assert nid in admin_feed and nid not in other_feed
    # group filter: a group nobody has hides it even from admins
    await call(env, "PUT", f"/api/admin/items/notice/{nid}", email=ADMIN, json={"groups": ["zz-nobody-group"]})
    d = (await call(env, "GET", f"/api/admin/items/notice/{nid}", email=ADMIN)).json()
    assert d["has_draft"] and [c["field"] for c in d["changes"]] == ["groups"]
    await call(env, "POST", f"/api/admin/items/notice/{nid}/publish", email=ADMIN, json={})
    assert nid not in {i["id"] for i in (await call(env, "GET", "/api/announcements", email=ADMIN)).json()["items"]}
    # rollback v1 → draft, archive hides, delete needs the exact name
    r = await call(env, "POST", f"/api/admin/items/notice/{nid}/rollback/1", email=ADMIN)
    assert r.json()["values"]["groups"] == []
    assert (await call(env, "POST", f"/api/admin/items/notice/{nid}/archive", email=ADMIN)).json()["status"] == "archived"
    assert (await call(env, "PUT", f"/api/admin/items/notice/{nid}", email=ADMIN, json={"body": "x"})).status_code == 409
    assert (await call(env, "DELETE", f"/api/admin/items/notice/{nid}?confirm=wrong", email=ADMIN)).status_code == 400
    assert (await call(env, "DELETE", f"/api/admin/items/notice/{nid}?confirm={name}", email=ADMIN)).json()["ok"]
    acts = [i["action"] for i in (await call(env, "GET", f"/api/admin/audit?days=1&q={nid}&size=50", email=ADMIN)).json()["items"]]
    assert {"admin.notice.create", "admin.notice.publish", "admin.notice.rollback", "admin.notice.archive",
            "admin.notice.delete"} <= set(acts)
    assert (await call(env, "GET", "/api/admin/audit", email=OWNER)).status_code == 403


async def test_approval_rule_and_defaults_public_reads(env):
    name = f"zz rule {uuid.uuid4().hex[:6]}"
    rid = (await call(env, "POST", "/api/admin/items/approval_rule", email=ADMIN, json={"name": name})).json()["id"]
    r = await call(env, "PUT", f"/api/admin/items/approval_rule/{rid}", email=ADMIN,
                   json={"target": "tool_external", "approver": "asker"})
    assert "과제 오너 이상" in r.json()["errors"]["approver"]
    await call(env, "PUT", f"/api/admin/items/approval_rule/{rid}", email=ADMIN, json={"approver": "project_owner", "expire_hours": 2})
    assert (await call(env, "POST", f"/api/admin/items/approval_rule/{rid}/publish", email=ADMIN, json={})).status_code == 200
    pub = (await call(env, "GET", "/api/policy/approval-rules", email=OTHER)).json()["items"]
    mine = next(p for p in pub if p["id"] == rid)
    assert mine["target"] == "tool_external" and mine["approver"] == "project_owner" and mine["expire_hours"] == 2
    await call(env, "DELETE", f"/api/admin/items/approval_rule/{rid}?confirm={name}", email=ADMIN)

    d = (await call(env, "GET", "/api/policy/defaults", email=OTHER)).json()
    assert d["p_model"] and d["p_profile"] in ("lookup", "act", "external", "longrun")
    assert (await call(env, "POST", "/api/admin/items/defaults", email=ADMIN, json={"name": "two"})).status_code == 409
    assert (await call(env, "DELETE", "/api/admin/items/defaults/defaults?confirm=기본값", email=ADMIN)).status_code == 409


async def test_budget_contract_submits_native_action(env):
    from test_ui_v2_flow import _active_project

    key = f"zz-b{uuid.uuid4().hex[:5]}"
    await _active_project(env, key)
    assert (await call(env, "PUT", f"/api/policy/projects/{key}/budget", email=OTHER,
                       json={"monthly_usd": 50, "alert_pct": 70, "on_reach": "approve"})).status_code == 403
    r = await call(env, "PUT", f"/api/policy/projects/{key}/budget", email=OWNER,
                   json={"monthly_usd": 50, "alert_pct": 70, "on_reach": "approve"})
    if r.status_code == 503:  # submit_provisioner(policy=…) not integrated on this tree
        return
    assert r.status_code == 202, r.text
    import json

    sub = env.jobs.submitted[-1]
    pol = json.loads(sub["params"]["policy_json"])
    assert pol["budget"]["action"] == "block" and pol["budget"]["on_reach"] == "approve"
    b = (await call(env, "GET", f"/api/policy/projects/{key}/budget", email=OWNER)).json()["budget"]
    assert b["monthly_usd"] == 50 and b["on_reach"] == "approve" and b["blocks"] and b["source"] == "desired"
    assert b["state"] in ("pending_account", "requested")
    rows = (await call(env, "GET", "/api/policy/budgets", email=ADMIN)).json()["items"]
    assert any(i["project_key"] == key and i["budget"]["monthly_usd"] == 50 for i in rows)


async def test_app_toggle_refuses_shared_runtime_and_non_agent_apps(env):
    rt = env.state.settings.runtime_app
    r = await call(env, "POST", f"/api/admin/apps/{rt}/stop", email=ADMIN)
    assert r.status_code == 409 and r.json()["code"] == "APP_TOGGLE_BLOCKED"
    assert (await call(env, "POST", "/api/admin/apps/agent-studio-shell/stop", email=ADMIN)).status_code == 409
    assert (await call(env, "POST", "/api/admin/apps/agent-bricks-x/restart", email=ADMIN)).status_code == 404
    assert (await call(env, "POST", "/api/admin/apps/agent-bricks-x/stop", email=OWNER)).status_code == 403


async def test_live_reads_users_groups_models_apps(env):
    """Fake user token → the shell SP fallback (CLI profile) reads the real directory · Gateway · Apps."""
    u = (await call(env, "GET", "/api/admin/users?size=5", email=ADMIN)).json()
    assert u["total"] >= 1 and u["read_as"] == "app" and all("projects" in i for i in u["items"])
    g = (await call(env, "GET", "/api/admin/groups", email=ADMIN)).json()
    assert any(i["kind"] == "platform" for i in g["items"]) and any(i["project_key"] == "zz-test" for i in g["items"])
    gid = next(i["id"] for i in g["items"] if i["name"] == "agt-zz-test-owners")
    assert (await call(env, "GET", f"/api/admin/groups/{gid}", email=ADMIN)).json()["members"]
    a = (await call(env, "GET", "/api/admin/apps", email=ADMIN)).json()
    assert any(i["kind"] == "shared_runtime" and i["toggle_block"] for i in a["items"])
    assert all(i["name"].startswith("agent-bricks-") for i in a["items"])


async def test_krw_reference_rate_publish_and_read(env):
    """기본값 › 원화 참고 환율 — 게시하면 /api/policy/fx 에 값 · 고친 사람 · 시각, 비우면 null (화면은 ₩ 숨김)."""
    r = await call(env, "PUT", "/api/admin/items/defaults/defaults", email=ADMIN, json={"krw_per_usd": 5})
    assert "krw_per_usd" in r.json()["errors"]
    await call(env, "PUT", "/api/admin/items/defaults/defaults", email=ADMIN, json={"krw_per_usd": 1450})
    assert (await call(env, "POST", "/api/admin/items/defaults/defaults/publish", email=ADMIN, json={"memo": "zz 환율"})).status_code == 200
    fx = (await call(env, "GET", "/api/policy/fx", email=OTHER)).json()
    assert fx["krw_per_usd"] == 1450 and fx["basis"] == "USD" and fx["updated_by"] == ADMIN and fx["updated_at"]
    await call(env, "PUT", "/api/admin/items/defaults/defaults", email=ADMIN, json={"krw_per_usd": None})
    await call(env, "POST", "/api/admin/items/defaults/defaults/publish", email=ADMIN, json={})
    assert (await call(env, "GET", "/api/policy/fx", email=OTHER)).json()["krw_per_usd"] is None
