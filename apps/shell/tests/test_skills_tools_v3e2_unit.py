"""T190E2 unit tests — 전사 공개 권한 계획 · 내리기 · 인증 없는 연결 허용 도메인 · 함수 편집기 SQL ·
스킬 가져오기(찾기 · 검사) · 바로 시험 흐름 · 사용 지표 (네트워크 · DB 없음)."""

import asyncio
import io
import zipfile

import pytest

from backend.errors import Problem
from backend.modules import skill_import as si
from backend.modules import tools as tl

C = "cat"


# ── 전사 공개 권한 계획 ─────────────────────────────────────────────────────────
def test_grant_plan_mcp_needs_catalog_schema_execute_no_connection():
    plan = tl.company_grant_plan("mcp_service", f"{C}.agt_zz_test.wiki")
    assert [(g["sec"], g["full"], g["priv"]) for g in plan] == [
        ("catalog", C, "USE_CATALOG"), ("schema", f"{C}.agt_zz_test", "USE_SCHEMA"),
        ("mcp_service", f"{C}.agt_zz_test.wiki", "EXECUTE")]
    assert not any(g["priv"] == "USE_CONNECTION" for g in plan)  # 문서: MCP 사용자에게 USE CONNECTION 은 주지 않음


def test_grant_plan_function_adds_its_connections_once():
    plan = tl.company_grant_plan("uc_function", f"{C}.agt_zz_test.weather", connections=["c1", "c1", "c2"])
    assert [(g["sec"], g["full"]) for g in plan][-3:] == [("function", f"{C}.agt_zz_test.weather"),
                                                         ("connection", "c1"), ("connection", "c2")]
    assert [g["shared"] for g in plan] == [True, True, False, True, True]


def test_grant_plan_connection_and_errors():
    assert tl.company_grant_plan("connection", "agt_x_c") == [
        {"sec": "connection", "full": "agt_x_c", "priv": "USE_CONNECTION", "shared": False}]
    with pytest.raises(Problem):
        tl.company_grant_plan("uc_function", "no_dots")
    with pytest.raises(Problem):
        tl.company_grant_plan("table", f"{C}.s.t")


def test_function_connections_regex():
    d = "RETURN (SELECT http_request(conn => 'agt_zz_test_meteo', method => 'GET', path => '/v1').text)"
    assert tl.CONN_ARG.findall(d) == ["agt_zz_test_meteo"]


def _row(i, kind, full, grants, principal="account users", revoked=False):
    res = {"principal": principal, "grants": grants}
    if revoked:
        res["revoked"] = {"by": "a"}
    return {"id": i, "kind": kind, "full_name": full, "status": "approved", "result": res}


def test_granted_of_reads_old_t190e_shape():
    old = {"id": 1, "kind": "uc_function", "full_name": "c.s.f", "status": "approved",
           "result": {"granted": {"principal": "g", "privilege": "EXECUTE"}}}
    assert tl.granted_of(old) == [{"sec": "function", "full": "c.s.f", "priv": "EXECUTE", "shared": False, "added": True}]
    assert tl.is_public_now(old) and not tl.is_public_now({**old, "result": {"revoked": {"by": "a"}}})


def test_revoke_plan_keeps_shared_and_preexisting():
    mine = tl.company_grant_plan("uc_function", f"{C}.s.f1", connections=["conn1"])
    mine = [{**g, "added": g["sec"] != "schema"} for g in mine]  # 스키마 권한은 공개 전부터 있었음
    other = [{**g, "added": True} for g in tl.company_grant_plan("uc_function", f"{C}.s.f2", connections=["conn1"])]
    drop, keep = tl.revoke_plan(_row(1, "uc_function", f"{C}.s.f1", mine), [_row(2, "uc_function", f"{C}.s.f2", other)])
    assert [(g["sec"], g["full"]) for g in drop] == [("function", f"{C}.s.f1")]
    why = {g["sec"]: g["why"] for g in keep}
    assert set(why) == {"catalog", "schema", "connection"}
    assert "다른 공개 도구" in why["connection"] and "공개 전부터" in why["schema"]


def test_revoke_plan_drops_schema_when_last_public_in_schema():
    mine = [{**g, "added": True} for g in tl.company_grant_plan("mcp_service", f"{C}.s.m")]
    other = [{**g, "added": True} for g in tl.company_grant_plan("mcp_service", f"{C}.s2.m")]  # 다른 스키마
    revoked = [{**g, "added": True} for g in tl.company_grant_plan("mcp_service", f"{C}.s.m2")]
    drop, keep = tl.revoke_plan(_row(1, "mcp_service", f"{C}.s.m", mine),
                                [_row(2, "mcp_service", f"{C}.s2.m", other), _row(3, "mcp_service", f"{C}.s.m2", revoked, revoked=True)])
    assert {(g["sec"], g["full"]) for g in drop} == {("schema", f"{C}.s"), ("mcp_service", f"{C}.s.m")}
    assert [g["sec"] for g in keep] == ["catalog"]


def test_revoke_plan_other_principal_does_not_hold_schema():
    mine = [{**g, "added": True} for g in tl.company_grant_plan("mcp_service", f"{C}.s.m")]
    other = [{**g, "added": True} for g in tl.company_grant_plan("mcp_service", f"{C}.s.m9")]
    drop, _ = tl.revoke_plan(_row(1, "mcp_service", f"{C}.s.m", mine, principal="account users"),
                             [_row(2, "mcp_service", f"{C}.s.m9", other, principal="agt-zz-test-users")])
    assert ("schema", f"{C}.s") in {(g["sec"], g["full"]) for g in drop}


# ── 인증 없는 연결 — 허용 도메인 ────────────────────────────────────────────────
def test_parse_domains_list_and_text():
    assert tl.parse_domains("api.open-meteo.com, *.corp.example.com\nhttps://wiki.example.com/x  bad_domain") == [
        "api.open-meteo.com", "*.corp.example.com", "wiki.example.com"]
    assert tl.parse_domains(["A.example.com", "a.example.com"]) == ["a.example.com"]
    assert tl.parse_domains(None) == [] and tl.parse_domains("") == []


@pytest.mark.parametrize("host,want", [
    ("example.com", True), ("api.example.com", True), ("badexample.com", False), ("x.corp.io", True),
    ("corp.io", False), ("EXAMPLE.COM", True), (None, False)])
def test_domain_allowed(host, want):
    assert tl.domain_allowed(host, ["example.com", "*.corp.io"]) is want


def test_no_auth_rule():
    empty = tl.no_auth_rule(is_admin=False, host="api.x.com", allowed=[])
    assert not empty["allowed"] and empty["admin_only"] and "관리자만" in empty["reason"]
    assert tl.no_auth_rule(is_admin=True, host="api.x.com", allowed=[])["allowed"]
    ok = tl.no_auth_rule(is_admin=False, host="api.x.com", allowed=["x.com"])
    assert ok["allowed"] and ok["reason"] is None and not ok["admin_only"]
    no = tl.no_auth_rule(is_admin=False, host="evil.com", allowed=["x.com"])
    assert not no["allowed"] and "evil.com" in no["reason"] and "x.com" in no["reason"]


# ── 함수 편집기 ─────────────────────────────────────────────────────────────────
def _fn(**kw):
    base = dict(project_key="zz-test", name="add_tax", description="부가세 더하기",
                params=[tl.FnParam(name="amount", type="DOUBLE", comment="금액")], returns="DOUBLE", body="amount * 1.1")
    return tl.FunctionIn(**(base | kw))


def test_function_sql_new_vs_replace():
    s = tl.function_sql("c.s.add_tax", _fn(replace=False))
    assert s.startswith("CREATE FUNCTION c.s.add_tax(amount DOUBLE COMMENT '금액') RETURNS DOUBLE COMMENT")
    assert s.endswith("RETURN amount * 1.1")
    assert tl.function_sql("c.s.add_tax", _fn()).startswith("CREATE OR REPLACE FUNCTION")


def test_function_sql_python():
    s = tl.function_sql("c.s.slug", _fn(name="slug", language="python", returns="STRING",
                                        params=[tl.FnParam(name="tx")], body="import re\nreturn re.sub(r'\\s+', '-', tx)"))
    assert "LANGUAGE PYTHON" in s and s.endswith("$$\nimport re\nreturn re.sub(r'\\s+', '-', tx)\n$$")
    for bad in ("x = 1", "return '$$'", "   "):
        with pytest.raises(Problem):
            tl.function_sql("c.s.slug", _fn(name="slug", language="python", body=bad or " "))


def test_function_sql_rejects():
    with pytest.raises(Problem):
        tl.function_sql("c.s.f", _fn(params=[tl.FnParam(name="a"), tl.FnParam(name="a")]))
    with pytest.raises(Problem):
        tl.function_sql("c.s.f", _fn(language="scala"))
    with pytest.raises(Problem):
        tl.function_sql("c.s.f", _fn(body="1; DROP TABLE t"))


def test_function_call_sql_casts_and_nulls():
    ps = [tl.FnParam(name="a", type="INT"), tl.FnParam(name="b", type="STRING")]
    assert tl.function_call_sql("c.s.f", ps, {"a": "3"}) == "SELECT CAST(c.s.f(CAST('3' AS INT), NULL) AS STRING) AS result"
    assert "\\'" in tl.function_call_sql("c.s.f", ps[1:], {"b": "it's"})


def test_function_form_from_uc():
    f = {"full_name": "c.s.f", "name": "f", "comment": "d", "routine_body": "SQL", "routine_definition": "(SELECT 1 + a)",
         "data_type": "INT", "input_params": {"parameters": [{"name": "a", "type_text": "int"}]}}
    out = tl.function_form(f)
    assert out["body"] == "SELECT 1 + a" and out["params"][0]["type"] == "INT" and out["editable"]
    py = tl.function_form({**f, "routine_body": "EXTERNAL", "external_language": "Python", "routine_definition": "return a"})
    assert py["language"] == "python"
    http = tl.function_form({**f, "routine_definition": "(SELECT http_request(conn => 'x').text)", "data_type": "STRING"})
    assert not http["editable"]  # HTTP 함수 도구는 연결 화면에서 만듦


# ── 스킬 가져오기 — 주소 · 찾기 ─────────────────────────────────────────────────
@pytest.mark.parametrize("url,branch,want", [
    ("https://github.com/anthropics/skills", "main", "https://codeload.github.com/anthropics/skills/zip/refs/heads/main"),
    ("https://github.com/o/r.git", "dev", "https://codeload.github.com/o/r/zip/refs/heads/dev"),
    ("https://github.com/o/r/tree/v2/skills/x", "main", "https://codeload.github.com/o/r/zip/refs/heads/v2"),
    ("https://gitlab.com/g/sub/r", "main", "https://gitlab.com/g/sub/r/-/archive/main/r-main.zip"),
    ("https://example.com/skills.zip", "main", "https://example.com/skills.zip"),
])
def test_archive_url(url, branch, want):
    assert si.archive_url(url, branch) == want


def test_archive_url_rejects_and_subdir():
    for bad in ("http://github.com/o/r", "https://github.com/o", "https://git.corp.example.com/a/b"):
        with pytest.raises(Problem):
            si.archive_url(bad)
    assert si.subdir_from_url("https://github.com/o/r/tree/main/skills/a") == "skills/a"


def _files():
    return {
        "r-main/README.md": b"x",
        "r-main/skills/a/SKILL.md": b"---\nname: a\ndescription: d\n---\nbody",
        "r-main/skills/a/ref/x.md": b"ref",
        "r-main/skills/a/img.png": b"\x89PNG",
        "r-main/skills/a/nested/SKILL.md": b"---\nname: nested\ndescription: d\n---\nb",
        "r-main/skills/b/skill.md": b"---\nname: b\ndescription: d\n---\nb",
        "r-main/skills/b/bin.txt": b"\xff\xfe\x00",
    }


def test_find_skills_root_nested_and_skips():
    items, notes = si.find_skills(_files())
    by = {i["dir"]: i for i in items}
    assert set(by) == {"skills/a", "skills/a/nested", "skills/b"} and not notes
    assert set(by["skills/a"]["files"]) == {"SKILL.md", "ref/x.md"}  # nested 스킬은 따로
    assert any("글이 아닌" in s for s in by["skills/a"]["skipped"])
    assert "SKILL.md" in by["skills/b"]["files"] and any("UTF-8" in s for s in by["skills/b"]["skipped"])
    sub, _ = si.find_skills(_files(), "skills/b")
    assert [i["dir"] for i in sub] == ["skills/b"]


def test_find_skills_single_folder_zip_and_no_strip():
    one = {"csv-cleaner/SKILL.md": b"---\nname: csv-cleaner\ndescription: d\n---\nb", "csv-cleaner/ref.md": b"r"}
    items, _ = si.find_skills(one)
    assert [(i["dir"], i["folder"]) for i in items] == [("csv-cleaner", "csv-cleaner")]
    ws = {"zz-demo/SKILL.md": b"---\nname: zz-demo\ndescription: d\n---\nb"}
    assert [i["folder"] for i in si.find_skills(ws, strip=False)[0]] == ["zz-demo"]


def test_read_zip_skips_traversal():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ok/SKILL.md", "---\nname: ok\ndescription: d\n---\nb")
        z.writestr("../evil.md", "x")
        z.writestr("__MACOSX/ok/._SKILL.md", "x")
    out = si.read_zip(buf.getvalue())
    assert list(out) == ["ok/SKILL.md"]
    with pytest.raises(Problem):
        si.read_zip(b"not a zip")


# ── 검사 ────────────────────────────────────────────────────────────────────────
EXISTING = [{"name": "meeting-minutes", "title": "회의록 정리", "kind": "standard", "ref": "c.p.meeting-minutes",
             "description": "회의 녹취를 결정 · 할 일 · 열린 질문으로 정리"}]


def _item(md, folder="x", **files):
    return {"dir": f"skills/{folder}", "folder": folder, "files": {"SKILL.md": md, **files}}


def test_check_pass():
    r = si.check_skill(_item("---\nname: csv-cleaner\ndescription: CSV 공백 · 날짜를 맞출 때 쓴다\n---\n1. 읽기", "csv-cleaner"), EXISTING)
    assert r["verdict"] == "pass" and r["verdict_label"] == "통과" and r["risk"] == "read" and not r["fixes"]
    assert r["composed"]["name"] == "csv-cleaner"


def test_check_fixes_name_description_keys():
    desc = "청구서 PDF 에서 금액을 뽑는다. " * 60
    md = f"---\nname: Invoice Parser\ndescription: {desc}\nversion: 2\nlicense: MIT\nmetadata:\n  author: me\n---\n본문"
    r = si.check_skill(_item(md, "Invoice Parser"), [])
    assert r["name"] == "invoice-parser" and r["verdict"] == "fixed"
    assert len(r["description"].encode()) <= 1024 and r["description"].endswith(".")
    joined = " ".join(r["fixes"])
    assert "invoice-parser" in joined and "1,024바이트" in joined and "version" in joined and "author" in joined
    assert r["composed"]["extra_metadata"]["agentstudio.license"] == "MIT"


def test_check_blocks_secret_with_line():
    r = si.check_skill(_item("---\nname: deploy\ndescription: 배포할 때 쓴다\n---\nok", "deploy",
                             **{"scripts/deploy.sh": "echo\nexport TOKEN=dapi" + "a" * 32}), [])
    assert r["verdict"] == "blocked" and r["secrets"] == ["scripts/deploy.sh 2행에 Databricks 개인 토큰처럼 보이는 값"]
    assert r["composed"] is None and any("스크립트" in w for w in r["warnings"])


def test_check_risky_tools_and_urls():
    md = "---\nname: slack-standup\ndescription: 팀 할 일을 Slack 에 올릴 때 쓴다\nallowed-tools: Read slack_post_message Bash\n---\nhttps://hooks.slack.com/x 로 보냄"
    r = si.check_skill(_item(md, "slack-standup"), [])
    risks = {t["name"]: t["risk"] for t in r["tools"]}
    assert risks == {"Read": "read", "slack_post_message": "external", "Bash": "write"}
    assert r["risk"] == "external" and r["verdict"] == "fixed" and r["approval"] and r["urls"] == ["https://hooks.slack.com/x"]


def test_check_dupe_and_name_taken():
    md = "---\nname: meeting-notes-ko\ndescription: 회의 녹취를 결정 · 할 일 · 열린 질문으로 정리\n---\n본문"
    r = si.check_skill(_item(md, "meeting-notes-ko"), EXISTING, taken={"meeting-notes-ko"})
    assert r["dupe"]["title"] == "회의록 정리" and r["dupe"]["pct"] >= 55 and "비슷" in r["dupe"]["text"]
    assert r["name_taken"] and r["verdict"] == "fixed"


def test_check_bad_frontmatter():
    r = si.check_skill(_item("no frontmatter", "x"), [])
    assert r["verdict"] == "blocked" and any("머리말" in e for e in r["errors"])
    r2 = si.check_skill({"dir": "d", "folder": "d", "files": {}}, [])
    assert r2["verdict"] == "blocked"


def test_slugify_fit_bytes_tool_risk():
    assert si.slugify("Invoice Parser_v2") == "invoice-parser-v2" and si.slugify("한글") == "imported-skill"
    assert si.fit_bytes("짧음") == "짧음"
    assert len(si.fit_bytes("가" * 600).encode()) <= 1024
    assert si.tool_risk("WebFetch") == "external" and si.tool_risk("Grep") == "read" and si.tool_risk("create_issue") == "write"


# ── 바로 시험 ──────────────────────────────────────────────────────────────────
class FakeGW:
    def __init__(self, load: bool):
        self.load, self.calls = load, []

    def chat(self, caller, body):
        self.calls.append(body)
        has_tool_result = any(m.get("role") == "tool" for m in body["messages"])
        if self.load and body.get("tools") and not has_tool_result:
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": "t1", "type": "function", "function": {"name": "load_skill", "arguments": '{"name":"s"}'}}]}}],
                "usage": {"total_tokens": 10}}
        tag = "with-body" if has_tool_result else "plain"
        return {"choices": [{"message": {"content": tag}}], "usage": {"total_tokens": 5}}


class X:
    caller = None


SKILL = {"name": "s", "description": "d", "body": "STEP 1", "label": "v1", "files": ["ref.md"]}


def test_run_with_skill_loads_body(monkeypatch):
    gw = FakeGW(load=True)
    monkeypatch.setattr(si, "GW", gw)
    r = asyncio.run(si.run_with_skill(X(), "m", SKILL, si.try_messages("q", "ctx")))
    assert r == {"text": "with-body", "loaded": True, "ms": r["ms"], "tokens": 15}
    tool_msg = [m for m in gw.calls[1]["messages"] if m["role"] == "tool"][0]
    assert tool_msg["content"].startswith("STEP 1") and "ref.md" in tool_msg["content"]
    assert "참고 입력" in gw.calls[0]["messages"][1]["content"] and "- s: d" in gw.calls[0]["messages"][0]["content"]


def test_run_with_skill_not_loaded(monkeypatch):
    monkeypatch.setattr(si, "GW", FakeGW(load=False))
    r = asyncio.run(si.run_with_skill(X(), "m", SKILL, si.try_messages("q")))
    assert r["loaded"] is False and r["text"] == "plain"


# ── 사용 지표 (F 계약) ────────────────────────────────────────────────────────
def test_agent_metrics_ready_false_when_views_missing(monkeypatch):
    from backend.modules import ops

    async def boom(*a, **k):
        raise Problem(409, "DASH_VIEWS_MISSING", "현황 대시보드 원천이 아직 준비되지 않았습니다")
    monkeypatch.setattr(ops, "dash_usage", boom)
    monkeypatch.setattr(ops, "dash_quality", boom)
    m = asyncio.run(tl.agent_metrics(X(), [{"name": "a", "project_key": "p"}]))
    assert m["ready"] is False and m["reason"] == "집계 준비 중"


def test_agent_metrics_sums(monkeypatch):
    from backend.modules import ops

    async def usage(x, days, project):
        return {"top_agents": [{"project_key": project, "agent": "a", "conversations": 7, "users": 3},
                               {"project_key": project, "agent": "zz", "conversations": 99, "users": 9}]}

    async def quality(x, days, project, agent):
        return {"tiles": {"satisfaction": 0.5 if agent == "a" else 1.0, "feedback_n": 2 if agent == "a" else 2}}
    monkeypatch.setattr(ops, "dash_usage", usage)
    monkeypatch.setattr(ops, "dash_quality", quality)
    m = asyncio.run(tl.agent_metrics(X(), [{"name": "a", "project_key": "p"}, {"name": "b", "project_key": "p"}]))
    assert m["ready"] and m["conversations"] == 7 and m["users"] == 3 and m["feedback_n"] == 4
    assert m["satisfaction"] == 0.75 and [b["agent"] for b in m["by_agent"]] == ["a", "b"]
    empty = asyncio.run(tl.agent_metrics(X(), []))
    assert empty["ready"] and empty["conversations"] == 0


# ── 비밀 값 판정 (가져오기 · 검증 같은 규칙) · Gateway 경로 표시 ───────────────────────
@pytest.mark.parametrize("line,hit", [
    ('client = anthropic.Anthropic(api_key="your-api-key")', False),
    ("host, port, user, password = p.hostname", False),
    ('-H "x-api-key: $ANTHROPIC_API_KEY"', False),
    ('ApiKey = Environment.GetEnvironmentVariable("X")', False),
    ("const API_KEY = process.env.EXAMPLE_API_KEY;", False),
    ("qpdf --password=mypassword --decrypt", False),
    ("password: hunter2xx", True),
    ('api_key = "sk-live-9f8a7b6c5d"', True),
    ("export TOKEN=dapi" + "a" * 32, True),
])
def test_secret_label(line, hit):
    from backend.modules import skills as sk

    assert bool(sk.secret_label(line)) is hit


def test_conn_view_schema_level_mcp_and_no_auth_header():
    from backend.modules import gateway_tools as gt

    c = {"name": "wiki", "full_name": "cat.agt_zz_test.wiki", "credential_type": "BEARER_TOKEN",
         "options": {"host": "https://mcp.deepwiki.com", "auth_header_name": gt.NO_AUTH_HEADER}}
    v = tl.conn_view(c, project="zz-test", mcp={"full_name": "cat.agt_zz_test.wiki"})
    assert v["name"] == "cat.agt_zz_test.wiki" and v["kind"] == "mcp" and v["auth"] == "NONE" and v["gateway"]["via_gateway"]
    assert tl.connection_project(c, {"zz-test": "agt_zz_test"}) == "zz-test"
    h = tl.conn_view({"name": "agt_zz_test_x", "credential_type": "BEARER_TOKEN", "options": {}}, project="zz-test")
    assert not h["gateway"]["via_gateway"]


def test_new_http_connection_no_auth_uses_unused_header():
    from backend.modules import gateway_tools as gt

    b = tl.ConnectionIn(project_key="zz-test", kind="http", name="meteo", url="https://api.open-meteo.com/v1", auth="none")
    o = tl.new_connection_body("agt_zz_test_meteo", b)["options"]
    assert o["auth_header_name"] == gt.NO_AUTH_HEADER and "is_mcp_connection" not in o


def test_check_long_body_is_blocked_not_crash():
    r = si.check_skill(_item("---\nname: big\ndescription: 쓸 때\n---\n" + "가" * 60001, "big"), [])
    assert r["verdict"] == "blocked" and any("60,000자" in e for e in r["errors"])
