"""T190E live — 고르기 API · 연결 · HTTP 연결 → 함수 도구 · 전사 공개 승인 (실제 워크스페이스, 시험 과제 zz-test 안).

  AS_IT_V3E=1 DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest \\
      apps/shell/tests/test_skills_tools_v3e_live.py -s -p no:cacheprovider

Makes (idempotent, only in agt_zz_test): UC function ``zz_weather_now``, UC HTTP connection ``agt_zz_test_zz_v3e_meteo``,
grant EXECUTE on the function to ``agt-zz-test-users`` (scope approval path, not account users).
"""

from __future__ import annotations

import json
import os
import time

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_V3E") != "1", reason="live workspace test")

PROJECT = "zz-test"
METEO_CONN = "agt_zz_test_open_meteo_public_api_1a02"  # existing test-project connection (base /v1/forecast)
FN = "zz_weather_now"
NEW_CONN = "zz_v3e_meteo"


@pytest.fixture(scope="module")
def env():
    from localenv import build, ensure_project
    import asyncio

    app, state, w, me, user_token = build()
    asyncio.get_event_loop_policy()
    yield type("E", (), {"app": app, "state": state, "w": w, "me": me, "tok": user_token, "ensure": ensure_project})


async def call(env, method, path, *, email=None, **kw):
    h = {"X-Forwarded-Email": email or env.me, "X-Forwarded-Access-Token": env.tok()}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=300) as c:
        return await c.request(method, path, headers=h, **kw)


async def test_v3e_flow(env):
    try:
        await _flow(env)
    finally:
        await env.state.engine.dispose()


def log(t0, msg):
    print(f"[{time.time() - t0:5.1f}s] {msg}")


async def _flow(env):
    from agent_spec import validate_spec

    t0 = time.time()
    await env.ensure(env.state, env.me, PROJECT)
    cat = env.state.settings.catalog

    # 1 고르기 — 스킬 (표준 + 과제 스킬, UC 에 게시된 것만)
    r = await call(env, "GET", f"/api/pick/skills?project={PROJECT}&size=200")
    assert r.status_code == 200, r.text
    sk = r.json()
    kinds = {i["kind"] for i in sk["items"]}
    proj = [i for i in sk["items"] if i["kind"] == "project"]
    log(t0, f"pick/skills total={sk['total']} kinds={sorted(kinds)} project={[i['name'] for i in proj]}")
    assert "standard" in kinds and any(i["name"].startswith("zz-leave") for i in proj)
    std = next(i for i in sk["items"] if i["name"] == "escalation-guide")
    assert std["title"] == "담당자 연결 안내" and std["spec"]["ref"].endswith(".escalation-guide")

    # 2 HTTP 연결 시험 (등록된 연결, 내 권한 — http_request SQL)
    r = await call(env, "POST", f"/api/tools/connections/{METEO_CONN}/test",
                   json={"path": "", "params": {"latitude": "37.57", "longitude": "126.98", "current": "temperature_2m"}})
    assert r.status_code == 200, r.text
    t = r.json()
    log(t0, f"connection test {METEO_CONN}: ok={t['ok']} code={t.get('code')} via={t.get('via')} {t['ms']}ms")
    assert t["ok"] and t["code"] == 200 and '"current"' in t["response"]

    # 3 HTTP 연결 → 함수 도구 (UC SQL 함수 + http_request), 내 권한
    r = await call(env, "POST", "/api/tools/http-functions", json={
        "project_key": PROJECT, "connection": METEO_CONN, "name": FN, "description": "좌표의 지금 기온을 알려 줌 (Open-Meteo)",
        "method": "GET", "path": "", "params": [{"name": "latitude", "comment": "위도"}, {"name": "longitude", "comment": "경도"}]})
    assert r.status_code == 201, r.text
    fn = r.json()
    log(t0, f"http function {fn['full_name']} risk={fn['risk']}")
    from backend.modules.tools import SQL

    q = await __import__("asyncio").to_thread(SQL.query, env.tok(), env.state.settings.warehouse_id,
                                             f"SELECT {fn['full_name']}('37.57', '126.98')")
    assert q["state"] == "SUCCEEDED", q
    body = json.loads(q["rows"][0][0])
    log(t0, f"function call → latitude={body.get('latitude')} keys={sorted(body)[:4]}")
    assert "latitude" in body

    # 4 고르기 — 도구 4탭: 함수 · HTTP 연결 · MCP · 에이전트
    r = await call(env, "GET", f"/api/pick/tools?project={PROJECT}&size=200")
    assert r.status_code == 200, r.text
    tools = r.json()
    log(t0, f"pick/tools counts={tools['counts']} role={tools['my_role']}")
    fn_it = next(i for i in tools["items"] if i["kind"] == "fn" and i["key"] == fn["full_name"])
    assert fn_it["spec"]["kind"] == "uc_function" and fn_it["risk"] == "read"
    http_it = next(i for i in tools["items"] if i["kind"] == "http" and i["key"] == METEO_CONN)
    assert fn["full_name"] in http_it["functions"]
    mcps = [i for i in tools["items"] if i["kind"] == "mcp"]
    assert any(i["source"] == "managed" for i in mcps) and any(i["key"].endswith(".deepwiki") for i in mcps)
    # spec 조각 = 그대로 검증 통과 (MCP 는 기능 고르기 뒤)
    deep = next(i for i in mcps if i["key"].endswith(".deepwiki"))
    r = await call(env, "GET", deep["tools_url"])
    names = [x["name"] for x in r.json()["tools"] if x["selectable"]]
    log(t0, f"deepwiki tools via Unity AI Gateway: {names}")
    deep["spec"]["include_tools"] = names[:2]
    spec = {"apiVersion": "agentstudio/v1", "kind": "Agent",
            "metadata": {"name": "zz-v3e-pick", "project": PROJECT, "display_name": "고르기 시험"},
            "spec": {"model": {"endpoint": "agt_zz_test.llm"}, "instructions": {"system": "x"},
                     "tools": [fn_it["spec"], deep["spec"]]}}
    v = validate_spec(spec)
    tool_errs = [e for e in v.errors if "tool" in e.loc]
    log(t0, f"spec validation tool errors={[(e.rule, e.message) for e in tool_errs]}")
    assert not tool_errs

    # 5 과제 구성원이 아니면 과제 도구를 고르지 못함
    env.state.groups._d.clear() if hasattr(env.state.groups, "_d") else None
    r = await call(env, "GET", f"/api/pick/tools?project={PROJECT}", email="zz-outsider@example.com")
    log(t0, f"outsider pick/tools → {r.status_code}")
    assert r.status_code in (403,) or r.json().get("my_role") is None

    # 6 등록 전 시험 호출 (MCP · HTTP) — 저장 없음
    r = await call(env, "POST", "/api/tools/connections/probe", json={"kind": "mcp", "url": "https://mcp.deepwiki.com/mcp", "auth": "none"})
    p = r.json()
    log(t0, f"probe mcp deepwiki ok={p['ok']} tools={[ (x['name'], x['risk_label']) for x in p.get('tools', [])]} {p['ms']}ms")
    assert p["ok"] and p["tools"]
    r = await call(env, "POST", "/api/tools/connections/probe",
                   json={"kind": "http", "url": "https://api.open-meteo.com/v1/forecast?latitude=37.5&longitude=127&current=temperature_2m", "auth": "none"})
    p = r.json()
    log(t0, f"probe http open-meteo ok={p['ok']} code={p['code']}")
    assert p["ok"]
    r = await call(env, "POST", "/api/tools/connections/probe", json={"kind": "http", "url": "https://api.open-meteo.com/v0/notfound", "auth": "none"})
    p = r.json()
    log(t0, f"probe 404 → ok={p['ok']} reason={p['reason']}")
    assert not p["ok"] and "경로" in p["reason"]

    # 7 새 HTTP 연결 (인증 없음 = 만드는 사람 이상, 사용자 권한) → 목록 · 상세 · 시험
    r = await call(env, "POST", "/api/tools/connections", json={
        "project_key": PROJECT, "kind": "http", "name": NEW_CONN, "display_name": "날씨 API (시험)",
        "description": "공개 날씨 API", "url": "https://api.open-meteo.com/v1/forecast", "auth": "none", "scope": "project"})
    assert r.status_code in (201, 409), r.text
    log(t0, f"create connection → {r.status_code} {r.json().get('connection') or r.json().get('title')}")
    r = await call(env, "GET", f"/api/tools/connections?project={PROJECT}")
    lst = r.json()["items"]
    mine = next(c for c in lst if c["name"] == f"agt_zz_test_{NEW_CONN}")
    log(t0, f"connections in project: {[(c['display_name'], c['kind'], len(c['used_by'])) for c in lst]}")
    assert mine["kind"] == "http" and mine["auth"] == "NONE" and mine["display_name"] == "날씨 API (시험)"
    r = await call(env, "POST", f"/api/tools/connections/agt_zz_test_{NEW_CONN}/test",
                   json={"params": {"latitude": "35.1", "longitude": "129.0", "current": "temperature_2m"}})
    log(t0, f"new connection test ok={r.json()['ok']} code={r.json().get('code')}")
    assert r.json()["ok"]
    r = await call(env, "GET", f"/api/tools/connections/agt_zz_test_{NEW_CONN}")
    assert r.status_code == 200 and any(a["action"] == "tool.connection.create" for a in r.json()["audit"])

    # 8 공개 범위 — 과제 = 바로(UC tag), 전사 = 관리자 승인 요청 → 승인(시험은 과제 그룹에 권한)
    r = await call(env, "PUT", "/api/tools/scope", json={"kind": "uc_function", "full_name": fn["full_name"],
                                                         "project_key": PROJECT, "scope": "project"})
    log(t0, f"scope project → {r.json()}")
    assert r.json()["scope"] == "project"
    r = await call(env, "PUT", "/api/tools/scope", json={"kind": "uc_function", "full_name": fn["full_name"],
                                                         "project_key": PROJECT, "scope": "company", "reason": "시험"})
    req = r.json()["scope_request"]
    log(t0, f"scope company → request {req}")
    assert req["status"] == "pending"
    r = await call(env, "GET", "/api/tools/scope-requests")
    assert any(i["id"] == req["id"] for i in r.json()["items"]) and r.json()["can_decide"]
    r = await call(env, "POST", f"/api/tools/scope-requests/{req['id']}/decide",
                   json={"decision": "approve", "principal": "agt-zz-test-users", "comment": "시험 승인"})
    log(t0, f"decide → {r.status_code} {r.json()}")
    assert r.status_code == 200 and r.json()["result"]["granted"]["privilege"] == "EXECUTE"

    # 9 스킬 상세 — 감사 · 쓰는 곳, 표준 스킬 이름
    lib = (await call(env, "GET", f"/api/skills?project={PROJECT}")).json()["items"]
    s = next(i for i in lib if i["name"] == "zz-leave-e2e" and i["id"])
    d = (await call(env, "GET", f"/api/skills/{s['id']}")).json()
    log(t0, f"skill {s['name']}: versions={len(d['versions'])} audit={[a['label'] for a in d['audit']][:6]} usage={len(d['usage'])}")
    assert d["audit"]
    st = (await call(env, "GET", "/api/skills/standard/escalation-guide")).json()
    assert st["skill"]["title"] == "담당자 연결 안내"
    b = (await call(env, "GET", "/api/skills/browse?tab=all&q=담당자&size=5")).json()
    assert any(i["name"] == "escalation-guide" for i in b["items"])
    log(t0, "done")
