"""관리 콘솔 (T190H) — pure rules: SCIM rows · model service view · guardrail inheritance · app states · audit kinds ·
settings items (blank · validate) · budget view / usage · notice visibility."""

from __future__ import annotations

from types import SimpleNamespace

from backend.modules import admin as A
from backend.modules import announcements as N
from backend.modules import policy as P


def test_project_roles_take_the_highest_role_per_project():
    r = A.project_roles_of(["agt-zz-test-users", "agt-zz-test-developers", "agt-hr-regs-owners", "admins", "agt-x"])
    assert r == [{"key": "hr-regs", "role": "owners", "role_label": "과제 오너"},
                 {"key": "zz-test", "role": "developers", "role_label": "만드는 사람"}]


def test_scim_user_row_and_filter():
    u = {"id": 7, "userName": "a@x.com", "displayName": "에이", "active": False,
         "emails": [{"value": "a@x.com", "primary": True}], "groups": [{"display": "admins"}, {"display": "agt-p-1-users"}]}
    row = A.scim_user_row(u, "admins")
    assert row["is_admin"] and not row["active"] and row["projects"][0]["key"] == "p-1" and row["id"] == "7"
    assert A.user_filter('a"b', "active") == '(userName co "ab" or displayName co "ab") and active eq true'
    assert A.user_filter("", "all") is None


def test_group_rows_and_members():
    g = A.group_row({"id": "1", "displayName": "agt-zz-test-owners", "members": [{}, {}], "meta": {"resourceType": "Group"}}, "admins")
    assert g["kind"] == "project" and g["project_key"] == "zz-test" and g["role"] == "owners" and g["members_n"] == 2
    assert g["source"] == "account"
    a = A.group_row({"id": "2", "displayName": "admins", "meta": {"resourceType": "WorkspaceGroup"}}, "admins")
    assert a["kind"] == "platform" and a["role_label"] == "관리자" and a["source"] == "workspace"
    m = A.member_rows({"members": [{"value": 3, "display": "zeta", "$ref": "Users/3"}, {"value": 4, "display": "grp", "$ref": "Groups/4"},
                                   {"value": 5, "display": "Alpha", "$ref": "Users/5"}]})
    assert [x["name"] for x in m] == ["Alpha", "zeta", "grp"] and m[2]["kind"] == "group"


def test_model_service_view_reads_routing_and_limits():
    raw = {"name": "model-services/c.agt_zz_test.llm", "effective_owner": "o@x.com", "config": {
        "rate_limits": [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": "120"},
                        {"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "tokens": "2000000"}],
        "routing": {"destinations": [{"name": "system.ai.databricks-claude-sonnet-5-5", "traffic_percentage": 100,
                                      "pay_per_token_config": {"model": "models/system.ai.databricks-claude-sonnet-5-5"}},
                                     {"name": "old", "is_deleted": True}]}}}
    v = A.svc_view(raw, "zz-test")
    assert v["key"] == "llm" and v["made_by"] == "project" and v["model"] == "system.ai.claude-sonnet-5-5"
    assert not v["traffic_split"] and v["limits"][0] == {"scope": "user", "principal": None, "period": "minute",
                                                         "requests": 120, "tokens": None}
    assert v["limits"][1]["tokens"] == 2_000_000
    assert A.svc_view({"name": "model-services/c.agt_zz_test.gpt-5-5", "config": {}}, "zz-test")["made_by"] == "auto"


def test_guardrails_are_inherited_plus_service_adds():
    sch = [{"name": "g", "on": "SCHEMA"}]
    own = [{"name": "strict", "on": "MODEL_SERVICE"}]
    assert A.guard_state([], sch, own, True)["state"] == "inherited_plus"
    assert A.guard_state([], sch, [], True)["inherited"][0]["from"] == "과제 스키마"
    assert A.guard_state([], [], [], True)["state"] == "none"
    off = A.guard_state([], sch, own, False)
    assert off["state"] == "off" and "미리 보기" in off["label"]


def test_app_states_kinds_and_toggle_rules():
    assert A.app_status("RUNNING", "ACTIVE") == "running"
    assert A.app_status(None, "STOPPED") == "stopped"
    assert A.app_status("CRASHED", "ACTIVE") == "error"
    assert A.app_status("DEPLOYING", "ACTIVE") == "deploying"
    assert A.app_status(None, "STARTING") == "starting"
    rt = "agent-bricks-agent-studio-rt"
    assert A.app_kind(rt, rt) == "shared_runtime" and A.app_kind("agent-bricks-as-sample-review", rt) == "test"
    assert A.app_kind("agent-bricks-regs-helper-2e63", rt) == "agent"
    assert A.toggle_block(rt, rt) and A.toggle_block("example-custdb", rt) and A.toggle_block("agent-bricks-x", rt) is None


def test_audit_kind_words():
    assert A.audit_kind("project.register") == "과제 등록"
    assert A.audit_kind("project.member.add") == "구성원"
    assert A.audit_kind("admin.notice.publish") == "공지"
    assert A.audit_kind("admin.app.stop") == "앱 시작 · 중지"
    assert A.audit_kind("unknown.x") == "설정"


def test_new_items_start_blank_and_need_required_fields():
    n = A.blank("notice", "점검 안내")
    assert n["title"] == "점검 안내" and n["body"] == "" and n["roles"] == [] and n["kind"] == "info"
    e = A.validate("notice", n)
    assert set(e) == {"body", "roles"}
    ok = {**n, "body": "본문", "roles": ["user"]}
    assert A.validate("notice", ok) == {}
    assert A.validate("notice", {**ok, "ends": ok["starts"]})["ends"] == "끝이 시작보다 늦어야 합니다"
    assert "link" in A.validate("notice", {**ok, "link": "javascript:x"})

    r = A.blank("approval_rule", "외부 메일")
    assert A.validate("approval_rule", r) == {"target": "대상을 고르세요"}
    r = {**r, "target": "tool_external", "approver": "asker"}
    assert "과제 오너 이상" in A.validate("approval_rule", r)["approver"]
    r = {**r, "approver": "group"}
    assert "approver_groups" in A.validate("approval_rule", r)
    r = {**r, "approver": "admin", "cond": "amount", "amount": 0}
    assert "amount" in A.validate("approval_rule", r)
    assert A.validate("approval_rule", {**r, "amount": 1_000_000, "scope": ["*", "zz-test"]})["scope"].startswith('"모든 과제"')

    d = A.blank("defaults", "기본값", default_model="system.ai.claude-sonnet-5-5")
    assert A.validate("defaults", d) == {}
    assert "p_budget_usd" in A.validate("defaults", {**d, "p_budget_usd": 0})


def test_item_ids_and_diff():
    assert A.item_id("Maintenance Notice!", set(), "notice") == "maintenance-notice"
    assert A.item_id("Maintenance Notice", {"maintenance-notice"}, "notice") == "maintenance-notice-2"
    assert A.item_id("점검", set(), "notice").startswith("notice-")
    assert A.diff({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4}) == [{"field": "b", "from": 2, "to": 3},
                                                                    {"field": "c", "from": None, "to": 4}]


def test_budget_view_contract():
    acct = {"id": "b1", "monthly_usd": 100.0, "alert_pct": 80, "action": "block", "recipients": ["o@x.com"]}
    v = P.budget_view(account=acct, want={"on_reach": "approve"}, last=None, linked=True)
    assert v["state"] == "applied" and v["source"] == "account" and v["blocks"] and v["on_reach"] == "approve"
    v = P.budget_view(account={**acct, "action": "alert"}, want={"on_reach": "block"}, last=None, linked=True)
    assert v["on_reach"] == "alert" and not v["blocks"]  # 원본이 막지 않으면 막는다고 보이지 않음
    want = {"monthly_usd": 50, "alert_pct": 70, "action": "block", "on_reach": "block", "recipients": ["o@x.com"]}
    v = P.budget_view(account=None, want=want, last=None, linked=False)
    assert v["state"] == "pending_account" and v["source"] == "desired" and "계정 예산 연결 대기" in v["reason"]
    assert P.budget_view(account=None, want=want, last={"state": "failed", "reason": "403"}, linked=True)["state"] == "failed"
    assert P.budget_view(account=None, want=None, last=None, linked=True) is None
    body = P.BudgetSetIn(monthly_usd=10, alert_pct=50, on_reach="approve")
    assert P.budget_request(body, {"owner_email": "O@x.com"}) == {"monthly_usd": 10, "alert_pct": 50, "action": "block",
                                                                  "on_reach": "approve", "recipients": ["o@x.com"]}


def test_budget_usage_uses_list_price():
    b = {"monthly_usd": 100, "alert_pct": 80, "blocks": True, "state": "applied"}
    assert A.budget_usage(b, {"list_usd": 85, "effective_usd": 60}) == {"used_pct": 85.0, "list_usd": 85,
                                                                        "effective_usd": 60, "state": "alert", "blocked": False}
    assert A.budget_usage(b, {"list_usd": 120})["blocked"] is True
    assert A.budget_usage({**b, "state": "pending_account"}, {"list_usd": 120})["blocked"] is False
    assert A.budget_usage(None, {"list_usd": 1})["state"] == "none"
    assert A.budget_usage(b, None)["used_pct"] is None


def test_notice_visibility_by_period_roles_groups():
    x = SimpleNamespace(groups=frozenset({"agt-zz-test-owners", "team-a"}), is_admin=False)
    assert N.caller_roles(x) == {"user", "owner"}
    assert N.caller_roles(SimpleNamespace(groups=frozenset(), is_admin=True)) == {"user", "owner", "admin"}
    n = {"id": "n", "title": "t", "roles": ["owner"], "groups": [], "starts": "2026-12-15 09:00", "ends": "2026-12-20 18:00"}
    assert N.visible(n, "2026-12-16 10:00", {"user", "owner"}, x.groups)
    assert not N.visible(n, "2026-12-21 10:00", {"user", "owner"}, x.groups)
    assert not N.visible(n, "2026-12-16 10:00", {"user"}, x.groups)
    assert not N.visible({**n, "groups": ["team-b"]}, "2026-12-16 10:00", {"user", "owner"}, x.groups)
    assert N.visible({**n, "groups": ["team-a"]}, "2026-12-16 10:00", {"owner"}, x.groups)
    f = N.feed_item({**n, "kind": "urgent", "roles": ["user", "admin"]})
    assert f["pinned"] and f["audience"] == "all" and f["where"] == "band"


def test_seed_rules_are_valid_and_audit_kinds_cover_agents():
    for rid, name, tgt, who, h, act in A.SEED_RULES:
        v = {**A.blank("approval_rule", name), "target": tgt, "approver": who, "expire_hours": h, "on_expire": act}
        assert A.validate("approval_rule", v) == {}, rid
    assert len({r[2] for r in A.SEED_RULES}) == len(A.SEED_RULES)
    assert A.audit_kind("hub.chat") == "대화" and A.audit_kind("agent.publish.request") == "게시"
    assert A.audit_kind("agent.workflow.save") == "에이전트 구성"


def test_krw_reference_rate_is_optional_and_bounded():
    d = A.blank("defaults", "기본값", default_model="system.ai.claude-sonnet-5-5")
    assert d["krw_per_usd"] is None and A.validate("defaults", d) == {}
    assert A.validate("defaults", {**d, "krw_per_usd": 1450}) == {}
    assert "krw_per_usd" in A.validate("defaults", {**d, "krw_per_usd": 5})
    assert A.fx_view(None)["krw_per_usd"] is None
    v = A.fx_view({"published": {"krw_per_usd": 1450}, "updated_by": "a@x.com", "updated_at": "t", "version": 2})
    assert v == {"krw_per_usd": 1450.0, "basis": "USD", "updated_by": "a@x.com", "updated_at": "t", "version": 2}
    assert A.fx_view({"published": {"krw_per_usd": None}, "updated_by": "a@x.com", "version": 3})["updated_by"] is None
