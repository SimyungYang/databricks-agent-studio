"""T190C 만들기 · 미리보기 — pure helpers: 과제 × 모델 서비스 이름 · 자동 만들기 · 구성 절 · 목록 공개 범위."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.errors import Problem
from backend.modules import builder, model

SCHEMA = "cat.agt_zz_test"


def test_model_key_and_service_name():
    assert model.model_key("system.ai.claude-sonnet-5-5") == "claude_sonnet_5_5"
    assert model.model_key("system.ai.gpt-5-5") == "gpt_5_5"
    assert model.service_for(SCHEMA, "system.ai.gpt-5-5", "system.ai.claude-sonnet-5-5") == (f"{SCHEMA}.gpt_5_5", "model")
    assert model.service_for(SCHEMA, "system.ai.claude-sonnet-5-5", "system.ai.claude-sonnet-5-5") == (f"{SCHEMA}.llm", "base")


def test_route_and_limits_copy():
    body = model.route_body("system.ai.databricks-gpt-5-5")
    d = body["routing"]["destinations"][0]
    assert d["traffic_percentage"] == 100 and d["pay_per_token_config"]["model"] == "models/system.ai.databricks-gpt-5-5"
    raw = {"config": {"routing": {"destinations": [{"is_deleted": True, "pay_per_token_config": {"model": "models/old"}},
                                                   {"pay_per_token_config": {"model": "models/system.ai.databricks-x"}}]},
                      "rate_limits": [{"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "M", "tokens": "2000000"},
                                      {"key": "RATE_LIMIT_KEY_USER", "principal": "a@b", "renewal_period": "M", "requests": "5"}]}}
    assert model.destination_of(raw) == "system.ai.databricks-x"
    assert model.copy_limits(raw) == [{"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "M", "tokens": 2000000},
                                      {"key": "RATE_LIMIT_KEY_USER", "renewal_period": "M", "principal": "a@b", "requests": 5}]
    assert model.copy_limits(None) == []


class FakeApi:
    def __init__(self, existing: dict[str, dict]):
        self.existing, self.calls = existing, []

    def do(self, method, path, query=None, body=None):
        self.calls.append((method, path, query, body))
        if method == "GET":
            name = path.rsplit("/", 1)[-1]
            if name in self.existing:
                return self.existing[name]
            from databricks.sdk.errors import NotFound

            raise NotFound("does not exist")
        if method == "POST" and path.endswith("/model-services"):
            self.existing[f"{query['parent'].removeprefix('schemas/')}.{query['model_service_id']}"] = {"config": body["config"]}
        return {}


class FakeGrants:
    def __init__(self):
        self.updates = []

    def update(self, kind, full, changes):
        self.updates.append((kind, full, changes[0].principal, sorted(p.value for p in changes[0].add)))


def _w(existing):
    return SimpleNamespace(api_client=FakeApi(existing), grants=FakeGrants())


def test_ensure_creates_once_with_base_limits_grants_and_tag():
    base = {"config": {"rate_limits": [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "M", "requests": "120"}]}}
    sysm = {"config": {"routing": {"destinations": [{"pay_per_token_config": {"model": "models/system.ai.databricks-gpt-5-5"}}]}}}
    w = _w({f"{SCHEMA}.llm": base, "system.ai.gpt-5-5": sysm})
    out = model.ensure_service_sync(w, schema_full=SCHEMA, project_key="zz-test", model="system.ai.gpt-5-5")
    assert out["state"] == "created" and out["service"] == f"{SCHEMA}.gpt_5_5"
    assert out["destination"] == "system.ai.databricks-gpt-5-5" and out["rate_limits"][0]["requests"] == 120
    post = next(c for c in w.api_client.calls if c[0] == "POST" and c[1].endswith("/model-services"))
    assert post[2] == {"parent": f"schemas/{SCHEMA}", "model_service_id": "gpt_5_5"}
    assert [(g[2], g[3]) for g in w.grants.updates] == [("agt-zz-test-owners", ["EXECUTE", "MANAGE"]),
                                                        ("agt-zz-test-developers", ["EXECUTE"]), ("agt-zz-test-users", ["EXECUTE"])]
    assert all(g[0] == "model_service" for g in w.grants.updates)
    assert any(c[1].endswith("/entity-tag-assignments") and c[3]["tag_value"] == "zz-test" for c in w.api_client.calls)
    again = model.ensure_service_sync(w, schema_full=SCHEMA, project_key="zz-test", model="system.ai.gpt-5-5")
    assert again["state"] == "have"  # 없을 때만 만든다


def test_ensure_unknown_model():
    with pytest.raises(Problem) as e:
        model.ensure_service_sync(_w({}), schema_full=SCHEMA, project_key="zz-test", model="system.ai.nope")
    assert e.value.code == "MODEL_NOT_FOUND"


def _raw():
    return {"metadata": {"name": "a", "project": "zz-test"},
            "spec": {"model": {"service": f"{SCHEMA}.llm"}, "tools": [], "knowledge": []}}


def test_set_model_service_only_own_project():
    pre = f"{SCHEMA}."
    r = builder.set_model_service(_raw(), f"{SCHEMA}.gpt_5_5", pre)
    assert r["spec"]["model"] == {"service": f"{SCHEMA}.llm", "mode": "fixed", "endpoint": f"{SCHEMA}.gpt_5_5"}
    r = builder.set_model_service(r, f"{SCHEMA}.llm", pre)
    assert r["spec"]["model"] == {"service": f"{SCHEMA}.llm", "mode": "project_default"}
    with pytest.raises(Problem):
        builder.set_model_service(_raw(), "cat.agt_other.llm", pre)
    assert builder.set_model_service(_raw(), None, pre)["spec"]["model"] == {"service": f"{SCHEMA}.llm"}


def test_apply_sections():
    body = SimpleNamespace(model_service=None, tools=[{"kind": "genie_agent", "id": "data_q", "space_id": "s1"}],
                           knowledge=[{"block": f"{SCHEMA}.kb_idx"}], skills_auto_discover={"enabled": True},
                           example_questions=[" 경비 기준은? ", ""])
    raw = _raw()
    raw["spec"]["tools"] = [{"kind": "sandbox", "id": "sandbox"}, {"kind": "genie_agent", "id": "data_q", "space_id": "s0"}]
    r = builder.apply_sections(raw, body, f"{SCHEMA}.")
    assert [t["id"] for t in r["spec"]["tools"]] == ["sandbox", "data_q"]  # 같은 id 는 한 번 (템플릿 것 유지)
    assert r["spec"]["knowledge"] == [{"block": f"{SCHEMA}.kb_idx"}]
    assert r["spec"]["skills_auto_discover"] == {"enabled": True} and r["metadata"]["example_questions"] == ["경비 기준은?"]


def test_visibility_and_draft_hiding():
    assert builder.visibility_of({"hub_status": "private"}) == "me"
    assert builder.visibility_of({"hub_status": "listed"}) == "project"
    p = {"key": "zz-test", "owner_email": "owner@x"}
    dev = SimpleNamespace(email="dev@x", groups=frozenset({"agt-zz-test-developers"}), is_admin=False)
    owner = SimpleNamespace(email="owner@x", groups=frozenset(), is_admin=False)
    other_draft = {"hub_status": "private", "created_by": "someone@x"}
    assert not builder.can_see_draft(dev, p, other_draft)  # 나만 초안은 다른 빌더에게 숨김
    assert builder.can_see_draft(owner, p, other_draft)  # 과제 오너는 봄
    assert builder.can_see_draft(dev, p, {"hub_status": "private", "created_by": "DEV@x"})
    assert builder.can_see_draft(dev, p, {"hub_status": "listed", "created_by": "someone@x"})


# ── T190C2 ───────────────────────────────────────────────────────────────────────────────────────
def test_service_rule_one_function_for_shell_and_console():
    assert model.ensure_service_sync is model.create_project_service_sync  # 셸 · 관리 콘솔이 같은 규칙
    assert model.service_acl_changes("p1") == [("agt-p1-owners", ["EXECUTE", "MANAGE"]),
                                               ("agt-p1-developers", ["EXECUTE"]), ("agt-p1-users", ["EXECUTE"])]
    sysm = {"config": {"routing": {"destinations": [{"pay_per_token_config": {"model": "models/system.ai.databricks-x"}}]}}}
    w = _w({"system.ai.x": sysm})
    lim = [{"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 10}]
    out = model.create_project_service_sync(w, schema_full=SCHEMA, project_key="zz-test", model="system.ai.x", rate_limits=lim)
    post = next(c for c in w.api_client.calls if c[0] == "POST" and c[1].endswith("/model-services"))
    assert post[3]["config"]["rate_limits"] == lim and out["rate_limits"] == lim  # 관리 콘솔이 준 한도가 이김
    assert "grant EXECUTE+MANAGE agt-zz-test-owners" in out["steps"]


def test_apply_acl_keeps_going_when_a_group_is_missing():
    class Grants(FakeGrants):
        def update(self, kind, full, changes):
            if changes[0].principal.endswith("-users"):
                raise RuntimeError("no group")
            super().update(kind, full, changes)

    w = SimpleNamespace(api_client=FakeApi({}), grants=Grants())
    steps = model.apply_service_acl(w, f"{SCHEMA}.x", "zz-test")
    assert steps[-1] == "grant agt-zz-test-users failed: RuntimeError" and len(w.grants.updates) == 2


def test_lifecycle_problem_pending():
    assert builder.lifecycle_of("private", []) == "draft"
    assert builder.lifecycle_of("private", ["publishing", "published"]) == "publishing"
    assert builder.lifecycle_of("listed", ["draft"]) == "published"
    assert builder.lifecycle_of("retired", ["published"]) == "retired"
    a = {"id": "A"}
    assert builder.problem_of(a, [], [])is None
    p = builder.problem_of(a, [], [{"message": "지침이 비었습니다"}, {"message": "x"}])
    assert p["code"] == "SPEC_INVALID" and "2곳" in p["text"] and p["go"] == "/agents/A/build"
    assert builder.problem_of(a, ["failed", "published"], [])["code"] == "PUBLISH_FAILED"
    assert builder.problem_of(a, ["published", "failed"], []) is None  # 마지막 것만 본다
    assert builder.pending_label(None) is None
    assert builder.pending_label({"kind": "publish", "status": "pending_owner"}) == "게시 승인 대기"
    assert builder.pending_label({"kind": "official", "status": "pending_admin"}) == "공식 승인 대기 (관리자)"


def test_apply_sections_language_and_intro():
    body = SimpleNamespace(model_service=None, tools=None, knowledge=None, skills_auto_discover=None,
                           example_questions=None, language="multi", description=" 사내 규정에 답합니다 ")
    raw = {"metadata": {"name": "a", "project": "zz-test"}, "spec": {"model": {"service": f"{SCHEMA}.llm"}}}
    r = builder.apply_sections(raw, body, f"{SCHEMA}.")
    assert r["metadata"]["language"] == "multi" and r["metadata"]["description"] == "사내 규정에 답합니다"


class _Conn:
    pass


@pytest.mark.asyncio
async def test_hidden_draft_is_404_and_direct_publish_is_409(monkeypatch):
    p = {"id": 1, "key": "zz-test", "owner_email": "owner@x", "status": "active"}
    draft = {"id": "A", "project_key": "zz-test", "hub_status": "private", "created_by": "maker@x"}

    async def get_agent(conn, aid):
        return draft if aid == "A" else None

    async def get_project(conn, key):
        return p

    monkeypatch.setattr(builder.repo, "get_agent", get_agent)
    monkeypatch.setattr(builder.repo, "get_project", get_project)
    other = SimpleNamespace(email="dev@x", groups=frozenset({"agt-zz-test-developers"}), is_admin=False)
    maker = SimpleNamespace(email="maker@x", groups=frozenset({"agt-zz-test-developers"}), is_admin=False)
    admin = SimpleNamespace(email="adm@x", groups=frozenset(), is_admin=True)
    with pytest.raises(Problem) as e:
        await builder._agent_for_builder(_Conn(), other, "A")
    assert e.value.status == 404  # 다른 만드는 사람 — 상세 주소로 와도 없음
    assert (await builder._agent_for_builder(_Conn(), maker, "A"))[0] is draft
    assert (await builder._agent_for_builder(_Conn(), admin, "A"))[0] is draft

    class _Eng:
        def connect(self):
            class C:
                async def __aenter__(s):
                    return _Conn()

                async def __aexit__(s, *a):
                    return False
            return C()

    monkeypatch.setattr(builder, "get_state", lambda: SimpleNamespace(engine=_Eng()))
    with pytest.raises(Problem) as e:
        await builder.publish_direct("A", maker)
    assert e.value.status == 409 and e.value.code == "PUBLISH_VIA_RELEASE" and e.value.extra["go"] == "/agents/A/publish"
    with pytest.raises(Problem) as e:
        await builder.publish_direct("A", other)
    assert e.value.status == 404


def test_publish_route_is_the_blocker_and_release_keeps_the_function():
    from backend.modules import release

    paths = {(r.path, tuple(sorted(r.methods))): r.endpoint for r in builder.router.routes}
    assert paths[("/api/builder/agents/{agent_id}/publish", ("POST",))] is builder.publish_direct
    assert release.publish is builder.publish  # 승인 흐름 · 다시 게시는 내부 함수를 그대로 부름


def test_fill_prompt_and_clean():
    from backend.modules import studio

    body = studio.FillIn(project_key="zz-test", field="questions", name="규정 비서", data=["사내 규정"])
    msgs = studio.fill_prompt(body, {"key": "zz-test", "name": "시험 과제"})
    assert msgs[0]["content"] == studio.FILL_SYSTEM["questions"] and "사내 규정" in msgs[1]["content"]
    assert studio.clean_fill("questions", {"questions": [" 연차? ", "", "출장비?"]}) == {"questions": ["연차?", "출장비?"]}
    assert studio.clean_fill("intro", {"text": "x" * 400})["text"] == "x" * 300
    ex = studio.clean_fill("examples", {"examples": [{"name": "경비 비서", "area": "재무", "instructions": "지침", "questions": ["q"]},
                                                     {"name": ""}]})
    assert ex == {"examples": [{"name": "경비 비서", "area": "재무", "instructions": "지침", "questions": ["q"]}]}
    with pytest.raises(ValueError):
        studio.clean_fill("instructions", {"text": " "})


def test_mcp_selectors_only_inside_service():
    assert builder.disallowed([], ["a", "b"]) == []  # 빈 목록 = 모든 기능
    assert builder.disallowed(["get_*", "search"], ["get_page", "search", "delete_page"]) == ["delete_page"]
    old = {"spec": {"tools": [{"kind": "mcp_service", "id": "w", "service": "c.s.wiki", "include_tools": ["search"]}]}}
    new = {"spec": {"tools": [{"kind": "mcp_service", "id": "w", "service": "c.s.wiki", "include_tools": ["search", "x"]},
                              {"kind": "uc_function", "id": "f", "function": "c.s.f"}]}}
    assert builder.mcp_picks(new) == {("w", "c.s.wiki"): ["search", "x"]}
    assert builder.mcp_picks(old) != builder.mcp_picks(new)


@pytest.mark.asyncio
async def test_check_mcp_allowed_reads_only_changed_and_blocks(monkeypatch):
    from backend.modules import gateway_tools as gt

    reads = []

    async def get_svc(token, full):
        reads.append(full)
        return {"name": f"mcp-services/{full}", "config": {"include_tool_selectors": ["search"]}}

    monkeypatch.setattr(gt, "get_mcp_service", get_svc)
    x = SimpleNamespace(caller=SimpleNamespace(user_token="t"))
    same = {"spec": {"tools": [{"kind": "mcp_service", "id": "w", "service": "c.s.wiki", "include_tools": ["search"]}]}}
    await builder.check_mcp_allowed(x, same, same)
    assert reads == []  # 안 바뀐 도구는 읽지 않음
    await builder.check_mcp_allowed(x, same, None)
    assert reads == ["c.s.wiki"]
    bad = {"spec": {"tools": [{"kind": "mcp_service", "id": "w", "service": "c.s.wiki", "include_tools": ["search", "delete"]}]}}
    with pytest.raises(Problem) as e:
        await builder.check_mcp_allowed(x, bad, same)
    assert e.value.code == "TOOL_NOT_ALLOWED_BY_SERVICE" and e.value.extra["blocked"] == ["delete"]
