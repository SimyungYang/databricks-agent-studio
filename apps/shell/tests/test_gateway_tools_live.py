"""T192 live — gateway_tools 공통 함수를 실제 워크스페이스에서 (시험 과제 zz-test 스키마 안만).

  AS_IT_T192=1 DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest \\
      apps/shell/tests/test_gateway_tools_live.py -s -p no:cacheprovider

만드는 것: 스키마 단위 연결 + MCP 서비스 ``agt_zz_test.zz_t192_mod`` (공개 deepwiki, 인증 없음) — 있으면 다시 씀.
토큰은 CLI 프로필에서 받아 프로세스 안에서만 (화면 · 기록에 남기지 않음) — 앱 OBO 와 같은 경로.
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_T192") != "1", reason="live workspace test")

CAT, SCH = "agent_studio", "agt_zz_test"
SCHEMA = f"{CAT}.{SCH}"
SVC = "zz_t192_mod"
FULL = f"{SCHEMA}.{SVC}"
WH = "0123456789abcdef"


@pytest.fixture(scope="module")
def env():
    from databricks.sdk import WorkspaceClient

    from backend.modules import skills as sk

    w = WorkspaceClient(profile=os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT"))
    os.environ.setdefault("DATABRICKS_HOST", w.config.host)

    def tok() -> str:
        return w.config.authenticate()["Authorization"].split(" ", 1)[1]

    return type("E", (), {"w": w, "tok": staticmethod(tok), "sk": sk})


def run(c):
    return asyncio.run(c)


def test_register_call_restrict_limit_usage(env):
    from backend.errors import Problem
    from backend.modules import gateway_tools as gt

    tok = env.tok()
    body = gt.connection_body(SVC, SCHEMA, "https://mcp.deepwiki.com/mcp", comment="T192 live (gateway_tools)")
    try:
        run(gt.create_connection(tok, body))
    except Problem as e:
        assert e.code == "CONNECTION_EXISTS"
    reg = run(gt.register_mcp_service(tok, SCHEMA, SVC, f"{SCHEMA}.{SVC}", ["read_wiki_structure", "ask_*"],
                                      comment="T192 live"))
    assert reg["full_name"] == FULL
    v = gt.service_view(run(gt.get_mcp_service(tok, FULL)))
    print("service", v)
    assert v["connection"] == f"{SCHEMA}.{SVC}"

    # 허용 기능 좁히기 → tools/list 가 그만큼만
    run(gt.set_allowed_tools(tok, FULL, ["read_wiki_structure"]))
    names = [t["name"] for t in env.sk.DBX.mcp_tools(tok, gt.mcp_path(FULL))]
    print("tools after narrow", names)
    assert names == ["read_wiki_structure"]
    run(gt.set_allowed_tools(tok, FULL, ["read_wiki_structure", "ask_*"]))
    names = sorted(t["name"] for t in env.sk.DBX.mcp_tools(tok, gt.mcp_path(FULL)))
    assert names == ["ask_wiki_question", "read_wiki_structure"]

    # 한도 넣고 빼기
    run(gt.set_rate_limits(tok, FULL, gt.rate_limits(user_qpm=30)))
    assert gt.service_view(run(gt.get_mcp_service(tok, FULL)))["rate_limits"][0]["requests"] in (30, "30")
    run(gt.set_rate_limits(tok, FULL, []))
    assert gt.service_view(run(gt.get_mcp_service(tok, FULL)))["rate_limits"] == []

    # 권한 (EXECUTE 만) — 과제 그룹은 스키마 EXECUTE 상속도 있음
    run(gt.grant_execute(tok, FULL, "agt-zz-test-users"))
    callers = run(gt.execute_callers(tok, FULL))
    print("callers", callers)
    assert any(c["principal"] == "agt-zz-test-users" for c in callers)
    print("policies", run(gt.policies_on(tok, FULL)))

    # tools/call 이 인증 없는 공개 MCP 에 실제로 닿는지 (자리표시 토큰을 쓰지 않는 머리글로 보냄)
    import httpx

    from backend.modules.skills import _host, _rpc_json

    url = _host() + gt.mcp_path(FULL)
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/json, text/event-stream",
         "Content-Type": "application/json", **gt.request_tags_header({"agent_studio_agent": "t192-live"})}
    r = httpx.post(url, headers=h, timeout=60, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t192-live", "version": "0"}}})
    sid = r.headers.get("mcp-session-id")
    h2 = h | ({"Mcp-Session-Id": sid} if sid else {})
    httpx.post(url, headers=h2, timeout=60, json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
    t0 = time.time()
    r = httpx.post(url, headers=h2, timeout=90, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": "read_wiki_structure", "arguments": {"repoName": "modelcontextprotocol/python-sdk"}}})
    msg = _rpc_json(r)
    print("call", r.status_code, round(time.time() - t0, 2), str(msg)[:160])
    assert r.status_code == 200 and not (msg.get("result") or {}).get("isError") and "error" not in msg

    # 사용량 (일괄 적재 — 방금 호출은 몇 분 뒤에 들어옴, 지난 호출만 확인)
    def runner(token, wh, stmt, params):
        from databricks.sdk.service.sql import StatementParameterListItem
        rr = env.w.statement_execution.execute_statement(
            statement=stmt, warehouse_id=wh, wait_timeout="50s",
            parameters=[StatementParameterListItem(name=k, value=str(v)) for k, v in params.items()])
        cols = [c.name for c in rr.manifest.schema.columns]
        return [dict(zip(cols, row)) for row in (rr.result.data_array or [])] if rr.result else []

    u = run(gt.read_usage(tok, WH, [f"{SCHEMA}.zz_t192_wiki", FULL], days=2, runner=runner))
    print("usage", {k: u[k] for k in ("calls", "ok", "blocked", "limited", "errors")}, u["by_agent"][:3])
    assert u["calls"] >= 1  # zz_t192_wiki 실측 호출(12-16)이 이미 들어 있음
