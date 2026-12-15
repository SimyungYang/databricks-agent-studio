"""T190B 과제 흐름 — pure rules of backend.modules.projects (no Databricks · no Lakebase)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.errors import Problem
from backend.modules import projects as P


def test_request_state_maps_status_and_decision():
    assert P.request_state("pending_approval", None) == "waiting"
    assert P.request_state("pending_approval", "returned") == "returned"
    assert P.request_state("provisioning", "approved") == "preparing"
    assert P.request_state("active", "approved") == "done"
    assert P.request_state("failed", "approved") == "failed"
    assert P.request_state("rejected", "rejected") == "rejected"
    assert P.request_state("closed", "rejected") == "canceled"


def test_step_states_before_and_after_approval():
    assert P.step_states({}, "pending_approval", None) == ["todo"] * 7
    assert P.step_states({}, "rejected", None) == ["no"] * 7


def test_step_states_while_running_marks_first_gap_run():
    present = {"groups": True, "sp": True, "schema": False, "volumes": False, "model": False, "tags": False, "folder": False}
    s = P.step_states(present, "provisioning", "running")
    assert s == ["ok", "ok", "run", "wait", "wait", "wait", "wait"]
    assert P.steps_summary(s) == "2 / 7 진행"


def test_step_states_failed_and_done_and_missing():
    present = {k: True for k, _ in P.STEPS} | {"model": False}
    assert P.step_states(present, "failed", "failed")[4] == "fail"
    assert P.steps_summary(P.step_states(present, "failed", "failed")) == "실패 1단계"
    assert P.step_states(present, "active", "succeeded")[4] == "missing"
    all_ok = P.step_states({k: True for k, _ in P.STEPS}, "active", "succeeded")
    assert all_ok == ["ok"] * 7 and P.steps_summary(all_ok) == "모두 끝남"
    assert P.step_states({"groups": None}, "active", None)[0] == "unknown"


def test_role_of_and_membership_diff():
    assert P.role_of({"users"}) == "users"
    assert P.role_of({"developers", "users"}) == "developers"
    assert P.role_of({"owners", "developers", "users"}) == "owners"
    assert P.role_of(set()) is None
    assert P.membership_diff({"users"}, "owners") == (["owners", "developers"], [])
    assert P.membership_diff({"owners", "developers", "users"}, "users") == ([], ["owners", "developers"])
    assert P.membership_diff({"developers", "users"}, None) == ([], ["developers", "users"])
    assert P.membership_diff({"users"}, "users") == ([], [])


def test_owners_after_protects_last_owner():
    rows = [{"principal_id": "1", "kind": "user", "groups": ["owners", "developers", "users"]},
            {"principal_id": "2", "kind": "user", "groups": ["users"]},
            {"principal_id": "9", "kind": "sp", "groups": ["owners"]}]  # an SP never counts as an owner
    assert P.owners_after(rows, "1", "users") == 0
    assert P.owners_after(rows, "2", "owners") == 2
    assert P.owners_after(rows, "1", None) == 0


def test_budget_policy_is_usd_list_price_body():
    assert P.budget_policy(None, "o@x.com") is None
    b = P.budget_policy(350, "o@x.com", action="block")
    assert b == {"monthly_usd": 350.0, "alert_pct": 80, "action": "block", "recipients": ["o@x.com"]}


def test_validate_new_rules():
    ok = P.ProjectIn(key="zz-v3b", name="이름", purpose="목적", data_class="internal", expected_users="100명 이하",
                     budget_usd=300, invite=["a@x.com"])
    P.validate_new(ok)
    for bad in (ok.model_copy(update={"key": "ZZ"}), ok.model_copy(update={"data_class": "secret"}),
                ok.model_copy(update={"expected_users": "많음"}), ok.model_copy(update={"budget_usd": 5}),
                ok.model_copy(update={"invite": ["not-an-email"]})):
        with pytest.raises(Problem):
            P.validate_new(bad)


def test_cost_view_pending_without_rows_and_ready_with_month():
    v = P.cost_view(None, "비용 집계 연결 전", None)
    assert v["state"] == "pending" and "집계 준비 중" in v["note"] and v["used_pct"] is None
    c = {"month": {"effective_usd": 40.0, "list_usd": 50.0, "forecast_usd": 90.0}, "daily": [{"day": "2026-12-01"}]}
    v = P.cost_view(c, None, {"monthly_usd": 200, "state": "applied"})
    assert v["state"] == "ready" and v["used_pct"] == 25.0 and v["month_effective_usd"] == 40.0


def test_service_view_reads_route_and_limits():
    raw = {"name": "model-services/c.agt_zz.llm", "id": "1", "effective_owner": "o", "config": {
        "routing": {"destinations": [{"pay_per_token_config": {"model": "models/system.ai.databricks-claude"},
                                      "traffic_percentage": 100}, {"is_deleted": True, "name": "old"}]},
        "rate_limits": [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE",
                         "requests": "120"}]}}
    v = P.service_view(raw)
    assert v["leaf"] == "llm" and v["models"] == ["system.ai.claude"] and v["traffic"] == [100]  # catalog names
    assert v["limits"][0]["who"] == "사람마다 기본" and v["limits"][0]["text"] == "분당 요청 120회"


def test_log_text_readable():
    assert P.log_text({"action": "project.returned", "detail": {"comment": "목적이 분명하지 않음"}}) == "보완 요청 — 목적이 분명하지 않음"
    assert P.log_text({"action": "project.member.role", "detail": {"email": "a@x.com", "role": "owners"}}) == \
        "역할 바꿈 — a@x.com · 과제 오너"
    assert P.log_text({"action": "project.register", "detail": {"budget_usd": 300}}) == "등록 신청 — 월 예산 $300"


class FakeApi:
    def __init__(self):
        self.groups = {"agt-k-owners": "11", "agt-k-developers": "12", "agt-k-users": "13"}
        self.members = {"11": [(1, "USER")], "12": [(1, "USER"), (5, "SERVICE_PRINCIPAL")], "13": [(1, "USER"), (2, "USER")]}

    def do(self, method, path, query=None, body=None):
        if path == "/api/2.0/identity/groups":
            name = query["filter"].split('"')[1]
            return {"groups": [{"group_id": g, "group_name": n} for n, g in self.groups.items() if name in n]}
        if path.endswith("/direct-members"):
            gid = path.split("/")[5]
            return {"direct_group_members": [{"principal_id": pid, "principal_type": t, "display_name": f"p{pid}"}
                                             for pid, t in self.members[gid]]}
        if path.startswith("/api/2.0/identity/users/"):
            return {"username": f"u{path.rsplit('/', 1)[1]}@x.com"}
        raise AssertionError(path)


def test_read_members_merges_groups_into_roles():
    gids, rows = P.read_members(SimpleNamespace(api_client=FakeApi()), "k")
    assert gids == {"owners": "11", "developers": "12", "users": "13"}
    by = {r["principal_id"]: r for r in rows}
    assert by["1"]["role"] == "owners" and by["1"]["email"] == "u1@x.com"
    assert by["2"]["role"] == "users" and by["5"]["kind"] == "sp" and by["5"]["role"] == "developers"
    assert [r["principal_id"] for r in rows][:2] == ["1", "2"]  # people first, owners first


# ── T190B2 ───────────────────────────────────────────────────────────────────────────────────────────
def test_service_view_rules_and_fallbacks():
    raw = {"name": "model-services/c.agt_zz.llm", "config": {
        "routing": {"destinations": [{"pay_per_token_config": {"model": "models/system.ai.databricks-claude-sonnet-5-5"}}],
                    "fallback": {"destinations": [{"pay_per_token_config": {"model": "models/system.ai.databricks-claude-haiku-5-5"}},
                                                  {"name": "x", "is_deleted": True, "pay_per_token_config": {"model": "models/system.ai.databricks-gone"}}]}},
        "rate_limits": [{"key": "RATE_LIMIT_KEY_USER_GROUP", "principal": "agt-zz-users", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_HOUR", "tokens": "500000"},
                        {"key": "RATE_LIMIT_KEY_SERVICE", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": "600"}]}}
    v = P.service_view(raw)
    assert v["rules"] == [{"scope": "service", "principal": None, "period": "minute", "requests": 600, "tokens": None},
                          {"scope": "group", "principal": "agt-zz-users", "period": "hour", "requests": None, "tokens": 500000}]
    assert v["fallbacks"] == ["system.ai.claude-haiku-5-5", "system.ai.gone"] and v["fallbacks_broken"] == ["system.ai.gone"]
    assert v["limits"][0]["who"] == "그룹"  # RATE_LIMIT_KEY_USER_GROUP (SDK enum), not ..._GROUP


def test_rules_body_validates_and_maps():
    R = P.RuleIn
    lim, fb = P.rules_body([R(scope="user_default", requests=60), R(scope="group", principal=" agt-zz-users ", period="hour", tokens=9000)],
                           ["system.ai.claude-haiku-5-5", "system.ai.claude-haiku-5-5"], own_model="system.ai.claude-sonnet-5-5",
                           allowed={"system.ai.claude-haiku-5-5", "system.ai.claude-sonnet-5-5"})
    assert lim == [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 60},
                   {"key": "RATE_LIMIT_KEY_USER_GROUP", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_HOUR", "principal": "agt-zz-users",
                    "tokens": 9000}]
    assert fb == ["system.ai.claude-haiku-5-5"]
    for rules, fbs, code in [([R(scope="group", requests=1)], [], "INVALID_RULE"), ([R(scope="service", principal="a", requests=1)], [], "INVALID_RULE"),
                             ([R(scope="service")], [], "INVALID_RULE"),
                             ([R(scope="user", principal="a@x", requests=1), R(scope="user", principal="A@x", requests=2)], [], "DUPLICATE_RULE"),
                             ([R(scope="group", principal=f"g{i}", requests=1) for i in range(6)], [], "TOO_MANY_GROUP_RULES"),
                             ([], ["system.ai.nope"], "MODEL_NOT_ALLOWED"), ([], ["system.ai.claude-sonnet-5-5"], "FALLBACK_IS_PRIMARY")]:
        with pytest.raises(Problem) as e:
            P.rules_body(rules, fbs, own_model="system.ai.claude-sonnet-5-5",
                         allowed={"system.ai.claude-haiku-5-5", "system.ai.claude-sonnet-5-5"})
        assert e.value.code == code, code


def test_guard_set_payload_follows_preview_approval():
    off = P.gset_payload("pii", {}, "c.s.fn")
    assert off["enabled"] is False and off["pii"] is None and off["guard"] is None
    part = P.gset_payload("pii", {"service_policies": True}, "c.s.fn")
    assert part["enabled"] and part["pii"]["action"] == "MASK" and part["guard"] is None
    on = P.gset_payload("public", {"service_policies": True, "python_policies": True}, "c.s.fn")
    assert on["pii"]["action"] == "BLOCK" and len(on["pii"]["classifiers"]) == 7
    assert on["guard"] == {"function": "c.s.fn", "tier": {"kr_pii": P.KR_ALL, "prompt_attack": True}, "mode": "ENFORCE"}
    assert P.gset_state({})["label"] == "꺼짐 · 관리자 승인 필요"
    assert P.gset_state({"service_policies": True})["state"] == "partial"
    assert P.gset_state({"service_policies": True, "python_policies": True})["state"] == "on"
    assert P.default_gset("restricted", "base") == "pii" and P.default_gset("internal", "public") == "public"
    assert P.default_gset("internal", "") == "base"


def test_conditions_payload_and_validate_approval():
    from datetime import date

    assert P.conditions_payload(["budget_cap", "trial_90", "no_external", "pii_cols"], date(2026, 12, 15)) == \
        {"trial_until": "2027-03-15", "no_external": True}
    assert P.conditions_payload([]) == {}
    profs = [{"published_ref": "readonly@1", "status": "published", "projects": []},
             {"published_ref": "action@1", "status": "published", "projects": ["other"]}]
    P.validate_approval(P.DecideIn(decision="approved", profile="readonly@1", guard_set="pii", conditions=["trial_90"]), profs, "zz")
    for b, code in [(dict(profile="nope@1"), "INVALID_PROFILE"), (dict(profile="action@1"), "PROFILE_NOT_ALLOWED"),
                    (dict(guard_set="x"), "INVALID_GUARD_SET"), (dict(conditions=["x"]), "INVALID_CONDITION")]:
        with pytest.raises(Problem) as e:
            P.validate_approval(P.DecideIn(decision="approved", **b), profs, "zz")
        assert e.value.code == code


def test_life_rules():
    assert P.life_of({"life": {}}) is None and P.life_of({"life": {"state": "archived"}}) == "archived"
    assert P.life_of(None) is None and P.life_of({"life": {"state": "weird"}}) is None
    P.life_check("archive", None, "active", 3, "", "zz")
    P.life_check("restore", "archived", "active", 3, "", "zz")
    P.life_check("delete", "archived", "active", 0, "zz", "zz")
    for args, code in [(("archive", "archived", "active", 0, "", "zz"), "ALREADY_ARCHIVED"),
                       (("archive", None, "pending_approval", 0, "", "zz"), "PROJECT_NOT_READY"),
                       (("restore", None, "active", 0, "", "zz"), "NOT_ARCHIVED"),
                       (("delete", None, "active", 0, "z", "zz"), "CONFIRM_REQUIRED"),
                       (("delete", None, "active", 2, "zz", "zz"), "PROJECT_HAS_AGENTS")]:
        with pytest.raises(Problem) as e:
            P.life_check(*args)
        assert e.value.code == code


def test_month_costs_pending_and_ready():
    assert P.month_costs(None, "현황 대시보드 원천이 아직 준비되지 않았습니다")["state"] == "pending"
    r = P.month_costs({"by_project": [{"project_key": "zz", "effective_usd": 1.5, "list_usd": 2}]}, None)
    assert r["state"] == "ready" and r["items"]["zz"] == {"effective_usd": 1.5, "list_usd": 2.0}


def test_group_write_denied_says_who_and_what(monkeypatch):
    monkeypatch.setenv("AS_SHELL_SP_APP_ID", "app-1")
    e = P.group_write_denied("zz", "PERMISSION_DENIED: x")
    assert e.status == 403 and e.code == "GROUP_WRITE_DENIED" and e.extra["who"] == "플랫폼 관리자"
    assert e.extra["groups"] == ["agt-zz-owners", "agt-zz-developers", "agt-zz-users"] and e.extra["app_sp"] == "app-1"
    assert any("그룹의 관리자" in t for t in e.extra["todo"])


def test_log_text_approval_values():
    t = P.log_text({"action": "project.approved", "detail": {"guard_set": "pii", "profile": "readonly@1",
                                                               "conditions": ["budget_cap", "trial_90"], "comment": "시범"}})
    assert t == "승인 — 개인정보 강화 · readonly@1 · 월 예산 상한 · 90일 시범 · 시범"
    assert P.log_text({"action": "project.archive", "detail": {"why": "종료"}}) == "과제 보관 — 종료"
    assert P.log_text({"action": "project.approved", "detail": {"comment": "좋음"}}) == "승인 — 좋음"


# ── T190B3 과제 종료 · 삭제 요청 · 내 과제 관리 ────────────────────────────────────────────────────────
def test_life_request_rules():
    P.life_request_check("archive", None, "active", 2, None)  # 에이전트가 있어도 종료 요청은 됨
    P.life_request_check("delete", "archived", "active", 0, None)  # 보관된 과제도 삭제 요청은 됨
    with pytest.raises(Problem) as e:
        P.life_request_check("delete", None, "active", 1, None)
    assert e.value.code == "PROJECT_HAS_AGENTS"
    with pytest.raises(Problem) as e:
        P.life_request_check("archive", None, "active", 0, {"action": "delete", "state": "waiting"})
    assert e.value.code == "LIFE_REQUEST_OPEN" and "과제 삭제" in e.value.title
    P.life_request_check("archive", None, "active", 0, {"action": "archive", "state": "rejected"})  # 반려 뒤 다시 요청
    for life, status, code in (("archived", "active", "ALREADY_ARCHIVED"), (None, "pending_approval", "PROJECT_NOT_READY"),
                               ("deleted", "active", "ALREADY_DELETED")):
        with pytest.raises(Problem) as e:
            P.life_request_check("archive", life, status, 0, None)
        assert e.value.code == code


def test_carry_request_closes_open_request():
    w = {"id": "r1", "action": "archive", "state": "waiting", "by": "o@x.com"}
    assert P.carry_request(None, "archive", "a@x.com", "t", None) is None
    via = P.carry_request(w, "archive", "a@x.com", "t", {"comment": "확인"})
    assert via["state"] == "approved" and via["decided_by"] == "a@x.com" and via["comment"] == "확인"
    direct = P.carry_request(w, "archive", "a@x.com", "t", None)
    assert direct["state"] == "approved" and direct["comment"] == "관리자가 직접 처리"
    other = P.carry_request({**w, "action": "delete"}, "archive", "a@x.com", "t", None)
    assert other["state"] == "canceled" and "보관" in other["comment"]
    assert P.carry_request(w, "restore", "a@x.com", "t", None)["state"] == "waiting"  # 되살려도 열린 요청은 그대로
    done = {**w, "state": "rejected"}
    assert P.carry_request(done, "delete", "a@x.com", "t", None) == done  # 끝난 요청은 바꾸지 않고 남김
    assert w["state"] == "waiting"  # 원본 dict 를 바꾸지 않음


def test_life_request_view():
    assert P.life_request_view(None) is None and P.life_request_view({}) is None
    v = P.life_request_view({"id": "r1", "action": "delete", "state": "waiting", "by": "o@x.com", "why": "시험"})
    assert v["label"] == "과제 삭제" and v["state_label"] == "관리자 승인 대기" and v["comment"] == ""


def test_reserved_keys_are_rejected():
    for k in ("costs", "requests", "owned-publish", "new"):
        with pytest.raises(Problem):
            P.validate_new(SimpleNamespace(key=k, data_class="internal", expected_users="", budget_usd=None, invite=[]))


def test_publish_row_scope_and_state():
    a = {"id": "a1", "name": "n", "display_name": "N", "project_key": "pk"}
    assert P.publish_row(a, None, None, None) | {} == P.publish_row(a, None, None, None)
    r = P.publish_row(a, None, None, None)
    assert (r["scope"], r["state"], r["scope_label"], r["state_label"]) == ("private", "draft", "나만", "초안")
    r = P.publish_row(a, {"semver": "1.0.0"}, None, None)
    assert (r["scope"], r["state"], r["semver"]) == ("team", "published", "1.0.0")
    r = P.publish_row(a, {"semver": "1.0.0"}, {"status": "official"}, {"kind": "publish", "status": "pending_owner", "semver": "1.1.0"})
    assert (r["scope"], r["state"], r["open_request"]["semver"]) == ("official", "waiting", "1.1.0")


def test_log_text_life_request():
    t = P.log_text({"action": "project.life_request", "detail": {"what": "archive", "why": "끝남"}})
    assert t == "과제 종료 요청 — 끝남"
    assert P.log_text({"action": "project.life_request.rejected", "detail": {"what": "delete", "why": "아직 씀"}}) == "과제 삭제 요청 반려 — 아직 씀"
    assert P.log_text({"action": "project.life_request.canceled", "detail": {"what": "delete"}}) == "과제 삭제 요청 취소"


# ── 자기 승인 = 트랙 A 공용 함수 self_approve_allowed(who, kind) (리드 12-16) ─────────────────────────────
def test_self_mode_and_reason():
    assert P.self_mode(False, False, False) is None
    assert P.self_mode(True, True, False) == "test"
    assert P.self_mode(True, False, True) == "rule"
    assert P.self_mode(True, False, False) == "blocked"
    P.self_reason_check(None, "")
    P.self_reason_check("test", "")
    P.self_reason_check("rule", "혼자 운영 — 확인함")
    with pytest.raises(Problem) as e:
        P.self_reason_check("rule", "  ")
    assert e.value.code == "SELF_APPROVE_REASON"
    with pytest.raises(Problem) as e:
        P.self_reason_check("blocked", "x")
    assert e.value.code == "SELF_APPROVAL"


async def test_self_rule_uses_shared_function(monkeypatch):
    import backend.deps as D

    x = SimpleNamespace(email="a@x.com", is_admin=True)
    monkeypatch.delattr(D, "self_approve_allowed", raising=False)
    assert await P.self_rule(x, "project_register") is False  # 공용 함수 없으면 닫힘
    seen = []

    async def allowed(who, kind):
        seen.append(kind)
        return kind == "project_register"
    monkeypatch.setattr(D, "self_approve_allowed", allowed, raising=False)
    assert await P.self_rule(x, "project_register") is True and await P.self_rule(x, "project_life") is False
    assert seen == ["project_register", "project_life"]

    def boom(who, kind):
        raise RuntimeError("rule table missing")
    monkeypatch.setattr(D, "self_approve_allowed", boom, raising=False)
    assert await P.self_rule(x, "project_register") is False


def test_log_text_marks_self_approval():
    r = {"action": "project.approved", "detail": {"comment": "혼자 운영", "self_approved": "rule"}}
    assert P.log_text(r) == "승인 — 혼자 운영 · 단독 관리자 자기 승인"
    assert P.log_text({"action": "project.archive", "detail": {"why": "끝", "self_approved": "test"}}) == "과제 보관 — 끝 · 자기 승인(시험)"


def test_self_audit_uses_shared_shape():
    assert P.self_audit(None) == {}
    assert P.self_audit("test") == {"self_approved": "test"}
    d = P.self_audit("rule")
    assert d["self_approved"] == "rule" and d.get("self_approve") == "single_admin"
