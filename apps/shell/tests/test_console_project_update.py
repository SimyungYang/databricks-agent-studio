"""PUT /api/console/projects/{key} on the REAL dev-slice Lakebase (same fixture as test_api_flow)."""

from __future__ import annotations

import uuid

from test_api_flow import ADMIN, OTHER, OWNER, call, env, pytestmark  # noqa: F401 — fixture + skip marker


async def test_owner_updates_name_and_purpose(env):  # noqa: F811
    key = f"t-{uuid.uuid4().hex[:8]}"
    r = await call(env, "POST", "/api/console/projects", json={"key": key, "name": "이전 이름", "purpose": "이전 목적"})
    assert r.status_code == 201
    r = await call(env, "PUT", f"/api/console/projects/{key}", json={"name": "작성 방식 시연",
                                                                    "purpose": "에이전트 작성 방식 시연 (노코드 · 스킬 · 코드)"})
    assert r.status_code == 200 and r.json()["name"] == "작성 방식 시연" and r.json()["purpose"].startswith("에이전트")
    assert (await call(env, "PUT", f"/api/console/projects/{key}", email=OTHER, json={"name": "x"})).status_code == 403
    assert (await call(env, "PUT", f"/api/console/projects/{key}", json={})).status_code == 400
    assert (await call(env, "PUT", "/api/console/projects/no-such-key", email=ADMIN, json={"name": "x"})).status_code == 404
    audit = (await call(env, "GET", f"/api/ops/audit?project={key}&action=project.update")).json()["items"]
    assert audit and audit[0]["detail"]["name"]["to"] == "작성 방식 시연"
