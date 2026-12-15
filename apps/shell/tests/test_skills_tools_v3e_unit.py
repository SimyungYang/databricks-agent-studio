"""T190E unit tests — 연결 · 고르기 API 의 순수 함수 (네트워크 · DB 없음)."""

import pytest

from agent_spec import validate_spec
from backend.errors import Problem
from backend.modules import pick
from backend.modules import skill_hub as sh
from backend.modules import tools as tl


# ── 위험도 낱말 · 붙이기 규칙 ─────────────────────────────────────────────────────
@pytest.mark.parametrize("name,ext,want", [
    ("list_issues", False, "read"), ("get_forecast", True, "read"), ("search", True, "read"),
    ("create_issue", False, "write"), ("delete-page", False, "write"), ("send_message", True, "external"),
    ("slack_post_message", True, "external"), ("updateRecord", False, "read"),  # camelCase 는 낱말 경계 없음 → 조회
])
def test_infer_tool_risk(name, ext, want):
    assert tl.infer_tool_risk(name, external=ext) == want


def test_infer_risk_reads_description_head():
    assert tl.infer_tool_risk("issue_tool", "Create a new issue in the tracker") == "write"


def test_attach_rule_follows_handoff_decision():
    r = tl.attach_rule("read")
    assert r == {"attach": "now", "confirm_by": None, "approval": "none", "publish_approval": None,
                 "text": "초안에 바로 붙여 시험합니다"}
    w, e = tl.attach_rule("write"), tl.attach_rule("external")
    assert w["attach"] == e["attach"] == "now"  # '나만' 초안에는 쓰기 · 외부 전송도 바로
    assert w["confirm_by"] == "질문한 사람" and e["confirm_by"] == "과제 오너"
    assert w["approval"] == e["approval"] == "ask" and w["publish_approval"] == "과제 오너"


@pytest.mark.parametrize("name,taken,want", [
    ("Open-Meteo 날씨", None, "open_meteo"), ("1abc", None, "t_1abc"), ("x", {"x_t"}, "x_t_2"),
    ("deepwiki", {"deepwiki"}, "deepwiki_2"), ("가나다", None, "t_t"), ("a" * 80, None, "a" * 38),
])
def test_tool_id_of_matches_spec_pattern(name, taken, want):
    out = tl.tool_id_of(name, taken)
    assert out == want
    assert tl.IDENT.match(out) or len(out) >= 2


# ── 연결 · 과제 매칭 · 화면 모양 ──────────────────────────────────────────────────
SCHEMAS = {"zz-test": "agt_zz_test", "hr-regs": "agt_hr_regs"}


@pytest.mark.parametrize("c,want", [
    ({"name": "agt_zz_test_deepwiki"}, "zz-test"),
    ({"name": "other", "comment": 'x [agent-studio] {"display_name":"a","project":"hr-regs"}'}, "hr-regs"),
    ({"name": "other2", "comment": "Agent Studio external MCP (zz-test)"}, "zz-test"),
    ({"name": "agt_zz_testing_x"}, None),  # 접두어만 비슷한 다른 과제 연결은 아님
    ({"name": "someone_else"}, None),
])
def test_connection_project(c, want):
    assert tl.connection_project(c, SCHEMAS) == want


def test_conn_view_mcp_and_http():
    mcp = tl.conn_view({"name": "agt_zz_test_deepwiki", "credential_type": "BEARER_TOKEN",
                        "options": {"host": "https://mcp.deepwiki.com", "is_mcp_connection": "true"}},
                       project="zz-test", mcp={"full_name": "c.agt_zz_test.deepwiki"})
    assert mcp["kind"] == "mcp" and mcp["kind_label"] == "MCP 서버" and mcp["auth_label"] == "과제 공용 토큰"
    assert mcp["mcp_service"] == "c.agt_zz_test.deepwiki" and not mcp["user_login"]
    http = tl.conn_view({"name": "agt_zz_test_x", "credential_type": "BEARER_TOKEN", "options": {"host": "https://a.b"},
                         "comment": 'Open API [agent-studio] {"display_name":"날씨 API","project":"zz-test","auth":"no-auth"}'},
                        project="zz-test", functions=[{"full_name": "c.s.get_weather"}])
    assert http["kind"] == "http" and http["display_name"] == "날씨 API" and http["auth"] == "NONE"
    assert http["comment"] == "Open API" and http["functions"] == ["c.s.get_weather"]
    u2m = tl.conn_view({"name": "n", "credential_type": "OAUTH_U2M_MAPPING", "options": {}}, project=None)
    assert u2m["user_login"] and u2m["login_url"].endswith("/explore/connections/n")


def _cin(**kw):
    base = dict(project_key="zz-test", kind="mcp", name="wiki", url="https://mcp.example.com/mcp", auth="bearer",
                bearer_token="t0ken")
    return tl.ConnectionIn(**(base | kw))


def test_new_connection_body_shapes():
    b = tl.new_connection_body("agt_zz_test_wiki", _cin(display_name="사내 위키"))
    assert b["connection_type"] == "HTTP" and b["options"]["is_mcp_connection"] == "true"
    assert b["options"]["host"] == "https://mcp.example.com" and b["options"]["base_path"] == "/mcp"
    assert b["options"]["bearer_token"] == "t0ken" and '"display_name": "사내 위키"' in b["comment"]
    n = tl.new_connection_body("agt_zz_test_api", _cin(kind="http", auth="none", bearer_token=None))
    assert "is_mcp_connection" not in n["options"] and n["options"]["bearer_token"] == tl.NO_AUTH_PLACEHOLDER
    assert '"auth": "no-auth"' in n["comment"]


@pytest.mark.parametrize("kw,code", [
    ({"url": "http://plain.example.com"}, "INVALID_URL"), ({"bearer_token": None}, "TOKEN_REQUIRED"),
    ({"auth": "oauth_m2m", "client_id": "a"}, "OAUTH_REQUIRED"), ({"auth": "oauth_u2m"}, "AUTH_UNSUPPORTED"),
])
def test_new_connection_body_errors(kw, code):
    with pytest.raises(Problem) as e:
        tl.new_connection_body("x", _cin(**kw))
    assert e.value.code == code


def test_connection_role_need():
    assert tl.connection_role_need("bearer") == "owners" and tl.connection_role_need("oauth_m2m") == "owners"
    assert tl.connection_role_need("none") == "developers"


# ── HTTP 연결 → 함수 도구 SQL ─────────────────────────────────────────────────────
def test_http_function_sql_get_params():
    sql = tl.http_function_sql("c.s.get_weather", "agt_zz_test_api", method="GET", path="", description="날씨",
                               params=[tl.FnParam(name="latitude", comment="위도"), tl.FnParam(name="longitude")])
    assert sql.startswith("CREATE OR REPLACE FUNCTION c.s.get_weather(latitude STRING COMMENT '위도', longitude STRING")
    assert "http_request(conn => 'agt_zz_test_api', method => 'GET', path => ''" in sql
    assert "params => map('latitude', CAST(latitude AS STRING), 'longitude', CAST(longitude AS STRING))" in sql
    assert sql.endswith(".text)")


def test_http_function_sql_post_json_and_rejects():
    sql = tl.http_function_sql("c.s.make", "conn1", method="POST", path="/v1/items", description="d",
                               params=[tl.FnParam(name="title")])
    assert "json => to_json(map('title', CAST(title AS STRING)))" in sql
    for kw in ({"method": "TRACE"}, {"path": "/a?b=1"}, {"path": "/a'; drop"}):
        with pytest.raises(Problem):
            tl.http_function_sql("c.s.f", "conn1", **({"method": "GET", "path": "", "params": [], "description": "d"} | kw))
    with pytest.raises(Problem):
        tl.http_function_sql("c.s.f", "bad name", method="GET", path="", params=[], description="d")
    with pytest.raises(Problem):
        tl.http_function_sql("c.s.f", "c1", method="GET", path="", params=[tl.FnParam(name="Bad")], description="d")


def test_probe_reason_words():
    assert "인증" in tl.probe_reason(401) and "경로" in tl.probe_reason(404) and "상대 서버" in tl.probe_reason(503)
    assert "응답이 없습니다" in tl.probe_reason(None, "Read timed out") and tl.probe_reason(200) == ""


# ── 고르기 API — Spec 조각이 그대로 검증을 통과 ───────────────────────────────────
def _spec(tools):
    return {"apiVersion": "agentstudio/v1", "kind": "Agent",
            "metadata": {"name": "zz-pick", "project": "zz-test", "display_name": "시험"},
            "spec": {"model": {"endpoint": "agt_zz_test.llm"}, "instructions": {"system": "x"}, "tools": tools}}


def test_pick_items_produce_valid_spec_entries():
    taken: set[str] = set()
    fn = pick.fn_item({"full_name": "c.agt_zz_test.get_weather", "name": "get_weather", "description": "날씨"}, "read",
                      "zz-test", taken)
    mcp = pick.mcp_item({"full_name": "system.ai.genie_one_mcp", "name": "genie_one_mcp", "source": "managed"}, "read", taken)
    mcp["spec"]["include_tools"] = ["ask"]  # the picker fills the allowlist from tools_url
    ag = pick.agent_item({"id": "0193-a", "name": "regs-hr", "display_name": "사내 규정 비서"}, taken, source="hub")
    assert fn["spec"] == {"kind": "uc_function", "id": "get_weather", "function": "c.agt_zz_test.get_weather",
                          "auth": "user", "risk": "read", "approval": "none", "description": "날씨"}
    assert mcp["spec"]["kind"] == "mcp_service" and ag["spec"] == {
        "kind": "a2a", "id": "ask_regs_hr", "agent": "hub://0193-a", "auth": "user", "risk": "read", "approval": "none",
        "description": "사내 규정 비서"}
    assert len({fn["spec"]["id"], mcp["spec"]["id"], ag["spec"]["id"]}) == 3
    try:
        r = validate_spec(_spec([fn["spec"], mcp["spec"], ag["spec"]]))
    except Exception as e:  # noqa: BLE001 — spec model drift is a test failure, not an error
        pytest.fail(f"validate_spec raised {e}")
    bad = [e for e in r.errors if e.loc.startswith("spec.tools") or "tool" in e.loc]
    assert not bad, bad


def test_pick_write_tool_gets_ask_approval():
    it = pick.fn_item({"full_name": "c.s.create_ticket", "name": "create_ticket"}, "write", "zz-test", set())
    assert it["spec"]["approval"] == "ask" and it["rule"]["confirm_by"] == "질문한 사람" and it["risk_label"] == "쓰기"


def test_pick_http_item_needs_function():
    it = pick.http_item({"name": "agt_zz_test_api", "display_name": "날씨 API", "functions": []})
    assert it["spec"] is None and it["make_url"] == "/api/tools/http-functions" and "함수 도구" in it["hint"]


def test_pick_paging_and_match():
    rows, total = pick.page_of(list(range(120)), 2, 50)
    assert total == 120 and rows[0] == 50 and len(rows) == 50
    assert pick.page_of([1], 1, 0)[0] == [1]
    assert pick.match("날씨", "x", "오늘 날씨 API") and not pick.match("비", "x", None)


def test_skill_pick_item_uses_title():
    it = pick.skill_pick_item({"ref": "c.agent_platform.escalation-guide", "name": "escalation-guide", "scope": "standard",
                               "risk": "read", "certified": True}, {"escalation-guide": "담당자 연결 안내"})
    assert it["title"] == "담당자 연결 안내" and it["spec"] == {"ref": "c.agent_platform.escalation-guide"}
    assert it["kind"] == "standard" and it["risk_label"] == "조회"


# ── 표준 스킬 화면 이름 (이름 바꾼 표) ────────────────────────────────────────────
def test_title_renames_and_heading_fallback():
    assert sh.title_of("escalation-guide", "# 사람에게 넘기기 (에스컬레이션)") == "담당자 연결 안내"
    assert sh.title_of("web-search", "앞줄\n# 웹 검색\n") == "웹 검색"
    assert sh.title_of("code-x", "# 코드 실행 (계산 · 분석)") == "코드 실행"
    assert sh.title_of("none", "") == "none"
    t = sh.std_titles()
    assert t["agent-spec-review"] == "에이전트 게시 전 점검" and t["structured-output"] == "정해진 형식(JSON)으로 답하기"
    assert len(t) >= 25


# ── 자산 쪽에서 붙이기 ─────────────────────────────────────────────────────────────
def test_attach_to_spec_skill_and_tool_no_duplicates():
    s0 = {"spec": {"skills": [{"ref": "c.s.a"}], "tools": [{"kind": "uc_function", "id": "get_weather", "function": "c.s.f"}]}}
    s1, ch = pick.attach_to_spec(s0, skill="c.s.a")
    assert not ch and s1 == s0
    s2, ch = pick.attach_to_spec(s0, skill="c.s.b")
    assert ch and [i["ref"] for i in s2["spec"]["skills"]] == ["c.s.a", "c.s.b"] and len(s0["spec"]["skills"]) == 1
    s3, ch = pick.attach_to_spec(s0, tool={"kind": "uc_function", "id": "get_weather", "function": "c.s.f"})
    assert not ch
    s4, ch = pick.attach_to_spec(s0, tool={"kind": "uc_function", "id": "get_weather", "function": "c.s.g"})
    assert ch and s4["spec"]["tools"][-1]["id"] == "get_weather_2"
    with pytest.raises(Problem):
        pick.attach_to_spec(s0)


class _X:
    def __init__(self, email, groups=(), admin=False):
        self.email, self.groups, self.is_admin = email, frozenset(groups), admin


def test_can_edit_agent_roles():
    p = {"key": "zz-test", "owner_email": "owner@x"}
    a_mine = {"created_by": "u@x", "hub_status": "private"}
    assert pick.can_edit_agent(_X("dev@x", ["agt-zz-test-developers"]), {"created_by": "o", "hub_status": "published"}, p)
    assert pick.can_edit_agent(_X("u@x", ["agt-zz-test-users"]), a_mine, p)  # 쓰는 사람의 '나만' 초안
    assert not pick.can_edit_agent(_X("u@x", ["agt-zz-test-users"]), {**a_mine, "hub_status": "project"}, p)
    assert not pick.can_edit_agent(_X("v@x", ["agt-zz-test-users"]), a_mine, p)
    assert not pick.can_edit_agent(_X("u@x"), a_mine, p)  # 과제 구성원 아님
