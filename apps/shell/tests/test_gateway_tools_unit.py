"""T192 unit tests — 도구 · MCP 를 Unity Gateway 로 모으는 공통 함수 (네트워크 · DB 없음, DBX 바꿔 끼움)."""

import asyncio
import json

import pytest

from backend.errors import Problem
from backend.modules import gateway_tools as gt
from backend.modules import skills as sk

FULL = "cat.agt_zz_test.zz_wiki"


# ── 1. 종류별 경로 ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("tool,kind,via", [
    ({"kind": "mcp_service", "service": "system.ai.github"}, "system_mcp", True),
    ({"kind": "mcp_service", "service": "system.ai.dbsql"}, "dbsql", True),
    ({"kind": "mcp_service", "service": FULL}, "external_mcp", True),
    ({"kind": "mcp", "full_name": FULL}, "external_mcp", True),  # 카탈로그 · 고르기 항목 모양도
    ({"kind": "uc_function", "function": "cat.s.f"}, "uc_function", False),
    ({"kind": "fn", "key": "cat.s.f"}, "uc_function", False),
    ({"kind": "genie_agent", "space_id": "x"}, "genie_agent", False),
    ({"kind": "a2a", "agent": "hub://abc"}, "hub_agent", False),
    ({"kind": "a2a", "agent": "https://x/.well-known/agent.json"}, "external_a2a", False),
    ({"kind": "http"}, "http", False),
    ({"kind": "ai_search"}, "ai_search", False),
    ({"kind": "skills"}, "skills_mcp", False),
    ({"kind": "app_mcp"}, "app_mcp", False),
    ({"kind": "something_new"}, "http", False),  # 모르는 종류는 밖으로 셈 (Gateway 경유라고 속이지 않음)
])
def test_route_of(tool, kind, via):
    r = gt.route_of(tool)
    assert r["kind"] == kind and r["via_gateway"] is via
    assert r["managed_by"]
    if not via:
        assert r["reason"] and r["missing"], "Gateway 밖이면 이유와 빠지는 것을 적어야 함"


def test_routes_missing_words_come_from_govern():
    for k, r in gt.ROUTES.items():
        for m in r["missing"]:
            assert any(m.startswith(g) for g in gt.GOVERN), (k, m)


def test_split_by_route_matches_harness_rule():
    tools = [{"id": "wiki", "kind": "mcp_service", "service": FULL}, {"id": "tax", "kind": "uc_function"},
             {"id": "g", "kind": "genie_agent"}, {"id": "gh", "kind": "mcp_service", "service": "system.ai.github"}]
    assert gt.split_by_route(tools) == {"gateway": ["wiki", "gh"], "outside": ["tax", "g"]}


# ── 2. 주소 · 본문 ───────────────────────────────────────────────────────────────
def test_paths():
    assert gt.mcp_path(FULL) == "/ai-gateway/mcp-services/cat.agt_zz_test.zz_wiki"
    assert gt.mcp_url("https://h.example/", "system.ai.dbsql") == "https://h.example/ai-gateway/mcp-services/system.ai.dbsql"
    assert gt.login_path(FULL) == "/mcp-service-login?name=cat.agt_zz_test.zz_wiki"
    with pytest.raises(Problem):
        gt.mcp_path("cat.only")


def test_request_tags_header():
    h = gt.request_tags_header({"agent_studio_agent": "a1", "empty": "", "none": None, "n": 3})
    assert list(h) == [gt.REQUEST_TAGS_HEADER]
    assert json.loads(h[gt.REQUEST_TAGS_HEADER]) == {"agent_studio_agent": "a1", "n": "3"}
    assert gt.request_tags_header({}) == {}


@pytest.mark.parametrize("sel,want", [
    (["read_x", "get_*", "read_x"], ["read_x", "get_*"]),
    ([" ask_wiki_question "], ["ask_wiki_question"]),
])
def test_normalize_selectors(sel, want):
    assert gt.normalize_selectors(sel) == want


@pytest.mark.parametrize("bad", [["!delete_*"], ["a b"], [""], ["*x"], [3]])
def test_normalize_selectors_rejects(bad):
    with pytest.raises(Problem):
        gt.normalize_selectors(bad)


def test_empty_selectors_mean_all_tools_and_need_explicit_ok():
    with pytest.raises(Problem) as e:
        gt.normalize_selectors([])
    assert e.value.code == "SELECTORS_REQUIRED"
    assert gt.normalize_selectors([], allow_all=True) == []


@pytest.mark.parametrize("sel,tool,ok", [
    ([], "anything", True), (["get_*"], "get_issue", True), (["get_*"], "list_issue", False),
    (["read_wiki_structure"], "read_wiki_structure", True), (["read_wiki_structure"], "read_wiki_contents", False),
])
def test_selector_allows(sel, tool, ok):
    assert gt.selector_allows(sel, tool) is ok


def test_connection_body_no_auth_uses_unused_header():
    b = gt.connection_body("zz_wiki", "cat.agt_zz_test", "https://mcp.deepwiki.com/mcp")
    assert b["parent"] == "schemas/cat.agt_zz_test" and b["connection_type"] == "HTTP"
    o = b["options"]
    assert o["host"] == "https://mcp.deepwiki.com" and o["port"] == "443" and o["base_path"] == "/mcp"
    assert o["auth_header_name"] == gt.NO_AUTH_HEADER and o["bearer_token"] == gt.NO_AUTH_PLACEHOLDER
    assert "is_mcp_connection" not in o  # 스키마 단위 연결은 이 칸을 받지 않음 (400, 실측)


def test_connection_body_auth_kinds():
    b = gt.connection_body("c1", "cat.s", "https://api.example.com:8443/v1/mcp", auth="bearer", bearer_token="t",
                           auth_header_name="X-Api-Key")
    assert b["options"] == {"host": "https://api.example.com", "port": "8443", "base_path": "/v1/mcp",
                            "bearer_token": "t", "auth_header_name": "X-Api-Key"}
    m = gt.connection_body("c2", "cat.s", "https://x.example/mcp", auth="oauth_m2m", client_id="i", client_secret="s",
                           token_endpoint="https://x.example/token")
    assert m["options"]["client_id"] == "i" and m["options"]["oauth_scope"] == ""
    d = gt.connection_body("c3", "cat.s", "https://x.example/mcp", auth="dcr")
    assert set(d["options"]) == {"host", "port", "base_path"}


@pytest.mark.parametrize("kw", [
    {"url": "http://x.example/mcp"}, {"url": "https://x/mcp", "auth": "bearer"},
    {"url": "https://x/mcp", "auth": "oauth_m2m", "client_id": "i"}, {"url": "https://x/mcp", "auth": "u2m"},
])
def test_connection_body_rejects(kw):
    url = kw.pop("url")
    with pytest.raises(Problem):
        gt.connection_body("c", "cat.s", url, **kw)


def test_rate_limits():
    rl = gt.rate_limits(service_qpm=60, user_qpm=10, groups={"agt-zz-test-users": 30})
    assert rl[0] == {"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 60}
    assert rl[1]["key"] == "RATE_LIMIT_KEY_USER_DEFAULT" and rl[2]["principal"] == "agt-zz-test-users"
    assert gt.rate_limits() == []
    with pytest.raises(Problem):
        gt.rate_limits(user_qpm=0)
    with pytest.raises(Problem):
        gt.rate_limits(groups={f"g{i}": 1 for i in range(6)})


def test_service_body():
    b = gt.service_body("cat.agt_zz_test.zz_wiki", ["ask_*"], comment="위키", limits=gt.rate_limits(user_qpm=5))
    assert b["config"]["source_connection"] == {"name": "connections/cat.agt_zz_test.zz_wiki"}
    assert b["config"]["include_tool_selectors"] == ["ask_*"] and b["config"]["rate_limits"][0]["requests"] == 5
    assert gt.service_body("connections/old_conn", ["x"])["config"]["source_connection"]["name"] == "connections/old_conn"
    with pytest.raises(Problem):
        gt.service_body("c", [])


def test_grant_plan_execute_only():
    assert gt.grant_plan(FULL, "agt-zz-test-users") == {"changes": [{"principal": "agt-zz-test-users", "add": ["EXECUTE"]}]}
    for bad in ("USE_CONNECTION", "MANAGE", "ALL_PRIVILEGES"):
        with pytest.raises(Problem) as e:
            gt.grant_plan(FULL, "g", bad)
        assert e.value.code == "PRIVILEGE_NOT_ALLOWED"


def test_callers_of_marks_inherited():
    eff = {"privilege_assignments": [
        {"principal": "agt-zz-test-users", "privileges": [
            {"privilege": "EXECUTE"},
            {"privilege": "EXECUTE", "inherited_from_type": "SCHEMA", "inherited_from_name": "cat.agt_zz_test"}]},
        {"principal": "account users", "privileges": [{"privilege": "READ_METADATA", "inherited_from_name": "ms"}]}]}
    assert gt.callers_of(eff) == [
        {"principal": "agt-zz-test-users", "privilege": "EXECUTE", "inherited_from": None},
        {"principal": "agt-zz-test-users", "privilege": "EXECUTE", "inherited_from": "cat.agt_zz_test"}]


def test_service_view():
    s = {"name": f"mcp-services/{FULL}", "effective_owner": "o", "etag": "e",
         "config": {"source_connection": {"name": "connections/cat.agt_zz_test.zz_wiki", "url": "https://u:443/mcp",
                                          "securable_kind": "CONNECTION_HTTP_BEARER"}, "include_tool_selectors": []}}
    v = gt.service_view(s)
    assert v["full_name"] == FULL and v["connection"] == "cat.agt_zz_test.zz_wiki" and v["all_tools"] is True


# ── 3. 사용량 ────────────────────────────────────────────────────────────────────
def test_usage_sql_is_parameterized():
    stmt, params = gt.usage_sql([FULL, "system.ai.web_search"], days=500)
    assert "service_name IN (:s0, :s1)" in stmt and "service_type = 'MCP_SERVICE'" in stmt
    assert "json_rpc_method = 'tools/call'" in stmt and FULL not in stmt
    assert params["s0"] == FULL and params["days"] == "90" and params["agent_tag"] == "agent_studio_agent"
    with pytest.raises(Problem):
        gt.usage_sql([])
    with pytest.raises(Problem):
        gt.usage_sql(["x'; DROP"])


def test_audit_sql():
    stmt, params = gt.audit_sql([FULL], hours=100)
    assert "action_name = 'mcpCall'" in stmt and params == {"s0": FULL, "hours": "48"}


def test_summarize_usage_counts_status_kinds():
    rows = [  # 실측 모양: 숫자가 문자열로 옴
        {"day": "2026-12-15", "service_name": FULL, "tool": "read_wiki_structure", "agent": "t192", "status_code": "200", "calls": "5"},
        {"day": "2026-12-15", "service_name": FULL, "tool": "ask_wiki_question", "agent": "", "status_code": "403", "calls": "1"},
        {"day": "2026-12-15", "service_name": FULL, "tool": "read_wiki_structure", "agent": "", "status_code": "429", "calls": "1"},
        {"day": "2026-12-16", "service_name": "system.ai.dbsql", "tool": "execute_sql", "agent": "t192", "status_code": "500", "calls": "2"},
    ]
    s = gt.summarize_usage(rows)
    assert (s["calls"], s["ok"], s["blocked"], s["limited"], s["errors"]) == (9, 5, 1, 1, 2)
    assert s["by_service"][0] == {"key": FULL, "calls": 7}
    assert s["by_agent"][0] == {"key": "t192", "calls": 7}
    assert [d["day"] for d in s["by_day"]] == ["2026-12-15", "2026-12-16"]


# ── 4. Databricks 호출 (DBX 바꿔 끼움) ───────────────────────────────────────────
class FakeDBX:
    def __init__(self, fail: dict | None = None):
        self.calls: list[tuple] = []
        self.fail = fail or {}

    def do(self, token, method, path, *, query=None, body=None, sp_fallback=False):
        self.calls.append((method, path, query, body))
        for key, exc in self.fail.items():
            if key == (method, path.split("?")[0]):
                raise exc
        if method == "GET" and path == "/api/2.1/unity-catalog/mcp-services":
            if not (query or {}).get("page_token"):
                return {"mcp_services": [{"name": "mcp-services/a.b.c1"}], "next_page_token": "p2"}
            return {"mcp_services": [{"name": "mcp-services/a.b.c2"}]}
        if method == "GET" and "/policies/MCP_SERVICE/" in path:
            return {"policies": [{"name": "pii", "on_securable_type": "SCHEMA", "on_securable_fullname": "cat.agt_zz_test",
                                  "service": {"phases": ["PRE_CALL", "POST_CALL"], "mode": "ENFORCE"},
                                  "to_principals": ["account users"]}]}
        if method == "GET":
            return {"name": f"mcp-services/{path.rsplit('/', 1)[-1]}", "config": {}}
        return {"ok": True}


@pytest.fixture
def fake(monkeypatch):
    f = FakeDBX()
    monkeypatch.setattr(sk, "DBX", f)
    return f


def run(c):
    return asyncio.run(c)


def test_register_mcp_service_body(fake):
    out = run(gt.register_mcp_service("tok", "cat.agt_zz_test", "zz_wiki", "cat.agt_zz_test.zz_wiki", ["ask_*"]))
    assert out["full_name"] == FULL and out["created"] is True
    m, path, q, body = fake.calls[0]
    assert (m, path) == ("POST", "/api/2.1/unity-catalog/mcp-services")
    assert q == {"parent": "schemas/cat.agt_zz_test", "mcp_service_id": "zz_wiki"}
    assert body["config"]["include_tool_selectors"] == ["ask_*"]


def test_register_existing_returns_current(monkeypatch):
    f = FakeDBX(fail={("POST", "/api/2.1/unity-catalog/mcp-services"): RuntimeError("RESOURCE_ALREADY_EXISTS: already exists")})
    monkeypatch.setattr(sk, "DBX", f)
    out = run(gt.register_mcp_service("tok", "cat.agt_zz_test", "zz_wiki", "c", ["x"]))
    assert out["created"] is False and out["service"]["name"] == f"mcp-services/{FULL}"


def test_register_permission_error(monkeypatch):
    f = FakeDBX(fail={("POST", "/api/2.1/unity-catalog/mcp-services"): RuntimeError("PERMISSION_DENIED: no CREATE SERVICE")})
    monkeypatch.setattr(sk, "DBX", f)
    with pytest.raises(Problem) as e:
        run(gt.register_mcp_service("tok", "cat.agt_zz_test", "zz_wiki", "c", ["x"]))
    assert e.value.status == 403


def test_register_rejects_bad_names(fake):
    with pytest.raises(Problem):
        run(gt.register_mcp_service("tok", "cat", "zz", "c", ["x"]))
    with pytest.raises(Problem):
        run(gt.register_mcp_service("tok", "cat.s", "Bad-Name", "c", ["x"]))
    assert fake.calls == []


def test_list_pages(fake):
    out = run(gt.list_mcp_services("tok", "system.ai"))
    assert [s["name"] for s in out] == ["mcp-services/a.b.c1", "mcp-services/a.b.c2"]
    assert fake.calls[1][2]["page_token"] == "p2"


def test_set_allowed_tools_mask_and_etag(fake):
    run(gt.set_allowed_tools("tok", FULL, ["read_*"], etag="E1"))
    m, path, q, body = fake.calls[0]
    assert m == "PATCH" and path.endswith(FULL)
    assert q == {"update_mask": "config.include_tool_selectors", "etag": "E1"}
    assert body == {"config": {"include_tool_selectors": ["read_*"]}}
    with pytest.raises(Problem):
        run(gt.set_allowed_tools("tok", FULL, []))


def test_set_rate_limits(fake):
    run(gt.set_rate_limits("tok", FULL, gt.rate_limits(user_qpm=2)))
    assert fake.calls[0][2] == {"update_mask": "config.rate_limits"}
    assert fake.calls[0][3]["config"]["rate_limits"][0]["requests"] == 2


def test_grant_and_revoke(fake):
    run(gt.grant_execute("tok", FULL, "agt-zz-test-users"))
    run(gt.revoke_execute("tok", FULL, "agt-zz-test-users"))
    assert fake.calls[0][1] == f"/api/2.1/unity-catalog/permissions/mcp_service/{FULL}"
    assert fake.calls[0][3]["changes"][0]["add"] == ["EXECUTE"]
    assert fake.calls[1][3]["changes"][0]["remove"] == ["EXECUTE"]


def test_policies_on_marks_inherited(fake):
    out = run(gt.policies_on("tok", FULL))
    assert out == [{"name": "pii", "on": "SCHEMA", "on_name": "cat.agt_zz_test", "inherited": True,
                    "phases": ["PRE_CALL", "POST_CALL"], "mode": "ENFORCE", "to": ["account users"]}]
    assert fake.calls[0][2] == {"include_inherited": "true"}


def test_read_usage_with_runner():
    seen = {}

    def runner(token, wh, stmt, params):
        seen.update(token=token, wh=wh, params=params)
        return [{"day": "2026-12-15", "service_name": FULL, "tool": "t", "agent": "", "status_code": "200", "calls": "3"}]

    out = run(gt.read_usage("tok", "wh1", [FULL], days=3, runner=runner))
    assert out["calls"] == 3 and out["source"] == "system.ai_gateway.usage" and seen["wh"] == "wh1"
    assert seen["params"]["days"] == "3"


def test_read_usage_error_is_problem():
    def runner(*a):
        raise RuntimeError("INSUFFICIENT_PERMISSIONS")

    with pytest.raises(Problem) as e:
        run(gt.read_usage("tok", "wh1", [FULL], runner=runner))
    assert e.value.code == "USAGE_QUERY_FAILED"
