"""T190E2 live — 함수 편집기 · 전사 공개 승인 → 내리기 · 인증 없는 연결 규칙 · 스킬 가져오기(Git · SKILL.md · 워크스페이스) ·
바로 시험 · 사용 지표 (실제 워크스페이스, 시험 과제 zz-test 안).

  AS_IT_V3E2=1 AS_DASH_SCHEMA=agt_zz_test DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest \\
      apps/shell/tests/test_skills_tools_v3e2_live.py -s -p no:cacheprovider

Makes (idempotent, only zz-): UC functions ``agt_zz_test.zz_e2_add_tax`` · ``zz_e2_slug`` (시험 이름 함수는 시험 뒤 지움),
grant / revoke on ``zz_weather_now`` + its connection for ``agt-zz-test-users`` (account users 아님), 과제 스킬 초안
``zz-e2-tone-check`` · 가져온 공개 스킬 1개(dev-slice), 워크스페이스 파일 ``~/zz-e2-skills/zz-e2-ws-demo/SKILL.md``.
"""

from __future__ import annotations

import os
import time

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_V3E2") != "1", reason="live workspace test")

PROJECT = "zz-test"
GROUP = "agt-zz-test-users"
WEATHER = "zz_weather_now"
TONE_MD = """---
name: zz-e2-tone-check
description: 사내 공지 · 메일 초안의 말투를 존댓말 · 짧은 문장으로 고칠 때 쓴다 (예 "이 공지 말투 고쳐 줘")
---
# 말투 고치기

1. 문장마다 존댓말(-습니다)로 맞춘다
2. 한 문장은 40자 안으로 자른다
3. 고친 글 맨 앞에 [말투 고침] 을 붙인다
"""


@pytest.fixture(scope="module")
def env():
    from localenv import build, ensure_project

    app, state, w, me, user_token = build()
    yield type("E", (), {"app": app, "state": state, "w": w, "me": me, "tok": user_token, "ensure": ensure_project})


async def call(env, method, path, **kw):
    h = {"X-Forwarded-Email": env.me, "X-Forwarded-Access-Token": env.tok()}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://shell", timeout=400) as c:
        return await c.request(method, path, headers=h, **kw)


def log(t0, msg):
    print(f"[{time.time() - t0:6.1f}s] {msg}")


def privs(w, sec, full, principal):
    d = w.api_client.do("GET", f"/api/2.1/unity-catalog/permissions/{sec}/{full}", query={"principal": principal})
    return sorted({p for a in d.get("privilege_assignments") or [] if a.get("principal") == principal for p in a.get("privileges") or []})


async def test_v3e2_flow(env, monkeypatch):
    try:
        await _flow(env, monkeypatch)
    finally:
        await env.state.engine.dispose()


async def _flow(env, monkeypatch):
    from backend.modules import tools as tl

    t0 = time.time()
    await env.ensure(env.state, env.me, PROJECT)
    cat = env.state.settings.catalog
    sch = f"{cat}.agt_zz_test"

    # ── 1 함수 편집기: 시험 호출(SQL · Python) → 만들기(덮어쓰기 막힘) → 편집기로 열기 ─────────────────
    fn = {"project_key": PROJECT, "name": "zz_e2_add_tax", "description": "금액에 부가세 10%를 더한 값", "returns": "DOUBLE",
          "params": [{"name": "amount", "type": "DOUBLE", "comment": "부가세 전 금액"}], "body": "round(amount * 1.1, 2)",
          "args": {"amount": "100"}, "replace": False}
    r = await call(env, "POST", "/api/tools/functions/try", json=fn)
    assert r.status_code == 200 and r.json()["ok"], r.text
    assert float(r.json()["result"]) == 110.0
    log(t0, f"함수 시험(SQL) {r.json()['result']} · {r.json()['ms']}ms · 호출 {r.json()['call']}")
    py = {"project_key": PROJECT, "name": "zz_e2_slug", "description": "글을 소문자 - 로 이은 주소 조각으로", "language": "python",
          "params": [{"name": "text", "type": "STRING"}], "body": "import re\nreturn re.sub(r'\\s+', '-', text.strip().lower())",
          "args": {"text": "  Hello Agent Studio "}, "replace": False}
    r = await call(env, "POST", "/api/tools/functions/try", json=py)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["result"] == "hello-agent-studio", r.text
    log(t0, f"함수 시험(Python) {r.json()['result']} · {r.json()['ms']}ms")
    bad = await call(env, "POST", "/api/tools/functions/try", json={**fn, "body": "amount * nosuchcol"})
    assert bad.status_code == 200 and not bad.json()["ok"]
    log(t0, f"함수 시험(틀린 본문) ok=False stage={bad.json()['stage']} reason={bad.json()['reason']}")
    left = [f["name"] for f in env.w.functions.list(catalog_name=cat, schema_name="agt_zz_test") if f.name.startswith("zz_try_")]
    assert not left, left  # 시험용 함수는 남지 않음
    for body in (fn, py):
        r = await call(env, "POST", "/api/tools/functions", json=body)
        if r.status_code == 409:
            assert r.json()["code"] == "FUNCTION_EXISTS"
            r = await call(env, "POST", "/api/tools/functions", json={**body, "replace": True})
        assert r.status_code == 201, r.text
        assert r.json()["spec"]["function"] == f"{sch}.{body['name']}"
    r = await call(env, "POST", "/api/tools/functions", json=fn)
    assert r.status_code == 409 and r.json()["code"] == "FUNCTION_EXISTS"
    r = await call(env, "GET", f"/api/tools/functions/{sch}.zz_e2_slug")
    form = r.json()
    assert r.status_code == 200 and form["language"] == "python" and form["params"][0]["name"] == "text" and form["editable"]
    log(t0, f"함수 만들기 2 · 덮어쓰기 409 · 편집기 열기 language={form['language']} risk={form['risk']} scope={form['scope']}")

    # ── 2 전사 공개: 요청 → 승인(시험 그룹) → 권한 확인 → 내리기 → 권한 확인 ─────────────────────
    full = f"{sch}.{WEATHER}"
    conns = tl.CONN_ARG.findall(env.w.functions.get(full).routine_definition or "")
    assert conns, "zz_weather_now 은 HTTP 연결을 부르는 함수"
    if await tl.public_state(full):  # T190E 때 승인한 옛 행 — 옛 모양으로 내리기
        r = await call(env, "POST", "/api/tools/public/revoke", json={"kind": "uc_function", "full_name": full, "reason": "E2 재시험"})
        assert r.status_code == 200, r.text
        log(t0, f"옛 공개 내리기 removed={[g['sec'] for g in r.json()['revoked']['removed']]}")
    before = {"schema": privs(env.w, "schema", sch, GROUP), "catalog": privs(env.w, "catalog", cat, GROUP),
              "function": privs(env.w, "function", full, GROUP), "connection": privs(env.w, "connection", conns[0], GROUP)}
    log(t0, f"승인 전 {GROUP}: {before}")
    r = await call(env, "PUT", "/api/tools/scope", json={"kind": "uc_function", "full_name": full, "project_key": PROJECT,
                                                         "scope": "company", "reason": "E2 전사 공개 시험"})
    rid = r.json()["scope_request"]["id"]
    r = await call(env, "POST", f"/api/tools/scope-requests/{rid}/decide",
                   json={"decision": "approve", "comment": "E2", "principal": GROUP})
    assert r.status_code == 200, r.text
    grants = r.json()["result"]["grants"]
    after = {"schema": privs(env.w, "schema", sch, GROUP), "catalog": privs(env.w, "catalog", cat, GROUP),
             "function": privs(env.w, "function", full, GROUP), "connection": privs(env.w, "connection", conns[0], GROUP)}
    log(t0, f"승인 뒤 {GROUP}: {after} · 더함={[(g['sec'], g['priv']) for g in grants if g['added']]}")
    assert "EXECUTE" in after["function"] and "USE_CONNECTION" in after["connection"]
    assert "USE_SCHEMA" in after["schema"] and "USE_CATALOG" in after["catalog"]
    r = await call(env, "GET", f"/api/tools/public?project={PROJECT}")
    assert any(i["full_name"] == full and i["principal"] == GROUP for i in r.json()["items"]), r.text
    r = await call(env, "GET", f"/api/tools/functions/{full}")
    assert r.json()["public"]["principal"] == GROUP
    r = await call(env, "PUT", "/api/tools/scope", json={"kind": "uc_function", "full_name": full, "project_key": PROJECT,
                                                         "scope": "project", "reason": "E2 공개 내리기"})
    assert r.status_code == 200 and r.json()["revoked"], r.text
    rv = r.json()["revoked"]
    end = {"schema": privs(env.w, "schema", sch, GROUP), "catalog": privs(env.w, "catalog", cat, GROUP),
           "function": privs(env.w, "function", full, GROUP), "connection": privs(env.w, "connection", conns[0], GROUP)}
    log(t0, f"내린 뒤 {GROUP}: {end} · 뺌={[(g['sec'], g['priv']) for g in rv['removed']]} · 남김={[(g['sec'], g['why']) for g in rv['kept']]}")
    assert "EXECUTE" not in end["function"] or "EXECUTE" in before["function"]
    assert end["schema"] == after["schema"]  # 스키마 권한은 공개 전부터 있었음 → 남김
    assert not await tl.public_state(full)
    r = await call(env, "POST", "/api/tools/public/revoke", json={"kind": "uc_function", "full_name": full})
    assert r.status_code == 409

    # ── 3 인증 없는 연결 규칙 (허용 도메인) ───────────────────────────────────────────────
    r = await call(env, "GET", "/api/tools/connection-rules?url=https://api.open-meteo.com/v1/forecast")
    nr = r.json()["no_auth"]
    log(t0, f"허용 도메인 지금={nr['domains']} admin_only={nr['admin_only']} 관리자 판정={nr['allowed']}")
    assert r.status_code == 200 and nr["allowed"]  # 관리자는 목록과 무관

    async def fake_domains():
        return ["open-meteo.com"]
    monkeypatch.setattr(tl, "allowed_domains", fake_domains)
    r = await call(env, "POST", "/api/tools/connections/probe",
                   json={"kind": "http", "url": "https://api.open-meteo.com/v1/forecast?latitude=37.5&longitude=127&current=temperature_2m",
                         "auth": "none"})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["no_auth"]["allowed"] and not r.json()["no_auth"]["admin_only"]
    log(t0, f"시험 호출(인증 없음 · 허용 도메인 open-meteo.com) {r.json()['code']} · {r.json()['ms']}ms")

    monkeypatch.undo()

    # ── 3b Gateway 경로 (T192 대응표): 새 MCP = 과제 스키마 단위 연결 · 빈 허용 목록 400 · 인증 없음 머리글 · tools/call ──
    r = await call(env, "POST", "/api/tools/connections", json={"project_key": PROJECT, "kind": "mcp", "name": "zz_e2_wiki_x",
                                                               "url": "https://mcp.deepwiki.com/mcp", "auth": "none", "include_tools": []})
    assert r.status_code == 400 and r.json()["code"] == "SELECTORS_REQUIRED", r.text
    full_conn = f"{sch}.zz_e2_wiki"
    r = await call(env, "POST", "/api/tools/connections", json={"project_key": PROJECT, "kind": "mcp", "name": "zz_e2_wiki",
                                                               "display_name": "DeepWiki (E2)", "url": "https://mcp.deepwiki.com/mcp",
                                                               "auth": "none", "include_tools": ["read_wiki_structure"]})
    assert r.status_code in (201, 409), r.text
    log(t0, f"MCP 연결 만들기 {r.status_code} · 이름 {r.json().get('connection') or r.json().get('code')}")
    c = env.w.api_client.do("GET", f"/api/2.1/unity-catalog/connections/{full_conn}")
    assert c["full_name"] == full_conn and c["options"].get("auth_header_name") and "is_mcp_connection" not in c["options"]
    svc = env.w.api_client.do("GET", f"/api/2.1/unity-catalog/mcp-services/{full_conn}")
    assert svc["config"]["include_tool_selectors"] == ["read_wiki_structure"]
    r = await call(env, "GET", f"/api/tools/connections/{full_conn}")
    assert r.status_code == 200 and r.json()["kind"] == "mcp" and r.json()["auth"] == "NONE", r.text
    r = await call(env, "POST", f"/api/tools/connections/{full_conn}/test",
                   json={"tool": "read_wiki_structure", "arguments": {"repoName": "databricks/databricks-sdk-py"}})
    tc = r.json()
    log(t0, f"tools/call read_wiki_structure (인증 없음 · Gateway) ok={tc['ok']} {tc['code']} {tc['ms']}ms → {tc['response'][:60]!r}")
    assert tc["ok"], tc
    r = await call(env, "POST", f"/api/tools/connections/{full_conn}/test", json={"tool": "ask_question", "arguments": {}})
    log(t0, f"허용 안 한 기능 ask_question ok={r.json()['ok']} {r.json().get('code')} {r.json().get('response', '')[:60]!r}")
    assert not r.json()["ok"]
    r = await call(env, "POST", "/api/tools/connections", json={"project_key": PROJECT, "kind": "http", "name": "zz_e2_meteo",
                                                               "url": "https://api.open-meteo.com/v1", "auth": "none"})
    assert r.status_code in (201, 409), r.text
    o = env.w.api_client.do("GET", "/api/2.1/unity-catalog/connections/agt_zz_test_zz_e2_meteo")["options"]
    assert o.get("auth_header_name"), o
    r = await call(env, "POST", "/api/tools/connections/agt_zz_test_zz_e2_meteo/test",
                   json={"path": "/forecast", "params": {"latitude": "37.5", "longitude": "127", "current": "temperature_2m"}})
    log(t0, f"HTTP 연결(인증 없음 머리글) http_request {r.json().get('code')} ok={r.json()['ok']}")
    assert r.json()["ok"], r.text

    # ── 4 스킬 가져오기 — Git(공개 저장소) ─────────────────────────────────────────────────
    r = await call(env, "POST", "/api/skills/import/scan", json={"source": "git", "url": "https://github.com/anthropics/skills",
                                                                 "branch": "main", "path": "skills"})
    assert r.status_code == 200, r.text
    scan = r.json()
    log(t0, f"Git 찾기 {scan['total']}개: {[i['name'] for i in scan['items']][:12]}")
    assert scan["total"] >= 3
    r = await call(env, "POST", "/api/skills/import/check", json={"scan_id": scan["scan_id"], "project_key": PROJECT})
    chk = r.json()
    assert r.status_code == 200, r.text
    log(t0, f"검사 {chk['counts']}")
    for c in chk["items"][:20]:
        log(t0, f"  {c['dir']:32s} {c['verdict_label']:6s} 위험={c['risk_label']} 도구={[t['name'] for t in c['tools']][:3]} "
                f"고침={len(c['fixes'])} 겹침={(c['dupe'] or {}).get('text', '')[:40]} 막힘={c['errors'][:1]}")
    ok = [c for c in chk["items"] if c["verdict"] != "blocked"]
    assert ok
    pick = next((c for c in ok if c["risk"] == "read" and not c["name_taken"]), ok[0])
    r = await call(env, "POST", "/api/skills/import/commit", json={"scan_id": scan["scan_id"], "dirs": [pick["dir"]],
                                                                   "project_key": PROJECT, "overwrite": [pick["dir"]]})
    assert r.status_code == 201, r.text
    git_done = r.json()["items"][0]
    log(t0, f"올리기(Git) {git_done}")
    assert git_done["status"] in ("created", "overwritten") and git_done["version"]

    # ── 5 외부 SKILL.md 붙여 넣기 → 올리기 → 바로 시험 ─────────────────────────────────────
    r = await call(env, "POST", "/api/skills/import/scan", json={"source": "md", "md": TONE_MD})
    s2 = r.json()
    r = await call(env, "POST", "/api/skills/import/check", json={"scan_id": s2["scan_id"], "project_key": PROJECT})
    c2 = r.json()["items"][0]
    log(t0, f"붙여 넣기 검사 {c2['name']} {c2['verdict_label']} 고침={c2['fixes']} 이름 겹침={c2['name_taken']}")
    r = await call(env, "POST", "/api/skills/import/commit", json={"scan_id": s2["scan_id"], "dirs": [c2["dir"]],
                                                                   "project_key": PROJECT, "overwrite": [c2["dir"]]})
    tone = r.json()["items"][0]
    assert tone["status"] in ("created", "overwritten"), tone
    r = await call(env, "POST", "/api/skills/try", json={"skill_id": tone["skill_id"],
                                                          "question": "이 공지 말투 고쳐 줘: 내일 회의 10시임. 늦지 마셈."})
    assert r.status_code == 200, r.text
    tr = r.json()
    log(t0, f"바로 시험 모델={tr['model']} 켬 loaded={tr['with_skill']['loaded']} {tr['with_skill']['ms']}ms "
            f"→ {tr['with_skill']['text'][:80]!r} · 끔 {tr['without_skill']['ms']}ms → {tr['without_skill']['text'][:60]!r}")
    assert tr["with_skill"]["text"] and tr["without_skill"]["text"]
    assert tr["with_skill"]["loaded"] and "[말투 고침]" in tr["with_skill"]["text"]
    r = await call(env, "POST", "/api/skills/try", json={"skill_id": tone["skill_id"], "question": "서울 인구가 몇 명이야?",
                                                          "compare": False})
    log(t0, f"맞지 않는 질문 loaded={r.json()['with_skill']['loaded']} → {r.json()['with_skill']['text'][:50]!r}")
    r = await call(env, "POST", "/api/skills/try", json={"standard": "escalation-guide", "project_key": PROJECT,
                                                          "question": "급여 오류인데 누구에게 물어봐야 해?", "compare": False})
    assert r.status_code == 200, r.text
    log(t0, f"표준 스킬 바로 시험 loaded={r.json()['with_skill']['loaded']} · {r.json()['skill']['label']}")

    # ── 6 워크스페이스 폴더 ─────────────────────────────────────────────────────────────
    import io

    from databricks.sdk.service.workspace import ImportFormat

    root = f"/Users/{env.me}/zz-e2-skills"
    env.w.workspace.mkdirs(f"{root}/zz-e2-ws-demo")
    env.w.workspace.upload(f"{root}/zz-e2-ws-demo/SKILL.md", io.BytesIO(TONE_MD.replace("zz-e2-tone-check", "zz-e2-ws-demo").encode()),
                           format=ImportFormat.AUTO, overwrite=True)
    r = await call(env, "POST", "/api/skills/import/scan", json={"source": "workspace", "path": f"/Workspace{root}"})
    assert r.status_code == 200 and r.json()["items"][0]["name"] == "zz-e2-ws-demo", r.text
    log(t0, f"워크스페이스 찾기 {[i['dir'] for i in r.json()['items']]}")

    # ── 7 사용 지표 · 연결 성공률 (F 계약) ──────────────────────────────────────────────────
    async with env.state.engine.connect() as conn:
        from sqlalchemy import select

        from backend.modules import skills as sk
        sid = (await conn.execute(select(sk.T_SKILLS.c.id).where(sk.T_SKILLS.c.name == "zz-leave-e2e"))).scalar()
    r = await call(env, "GET", f"/api/skills/metrics?skill_id={sid}&days=30")
    m = r.json()
    log(t0, f"스킬 지표 zz-leave-e2e ready={m['ready']} 대화={m.get('conversations')} 만족={m.get('satisfaction')} "
            f"에이전트={m.get('agents')} {m.get('reason') or ''} {m.get('detail') or ''}")
    assert r.status_code == 200
    r = await call(env, "GET", "/api/tools/connections/agt_zz_test_zz_v3e_meteo/metrics")
    cm = r.json()
    log(t0, f"연결 지표 ready={cm['ready']} 성공률={cm['success_rate']} · {cm['success_reason']}")
    assert r.status_code == 200 and cm["success_rate"] is None
    log(t0, "끝")
