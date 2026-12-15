"""관리 콘솔 2차 (T190H2) — pure rules: 기본값 새 칸(허용 도메인 · 기본 세트) · 가드레일 세트 원본 · 사용자 규칙 ·
개인 한도 합치기 · 승인 내역 낱말 · 가드레일 판정 행 · 서비스 주체 행 · CSV · 미접속."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from backend.modules import admin as A


def test_defaults_http_domains_and_gset():
    v = A.blank("defaults", "기본값", default_model="system.ai.x-1")
    assert v["http_allowed_domains"] == [] and v["p_gset"] == "base"
    base = {**v, "ai_model": "system.ai.x-1", "p_model": "system.ai.x-1"}
    assert "http_allowed_domains" not in A.validate("defaults", {**base, "http_allowed_domains": ["api.open-meteo.com", "*.example.co.kr"]})
    e = A.validate("defaults", {**base, "http_allowed_domains": ["https://x.com", "nodot"]})
    assert "https://x.com" in e["http_allowed_domains"]
    assert "http_allowed_domains" in A.validate("defaults", {**base, "http_allowed_domains": "x.com"})
    assert "p_gset" in A.validate("defaults", {**base, "p_gset": "Bad Id!"})
    assert not A.validate("defaults", base)


def test_builtin_guard_sets_match_the_old_project_list():
    from backend.modules import projects as PJ

    got = {g["id"]: g for g in A.builtin_gsets()}
    for old in PJ.GUARD_SETS:  # 같은 모양 · 같은 값 — B 가 원본을 바꿔 끼워도 프로비저너 입력이 그대로
        g = got[old["id"]]
        assert g["label"] == old["label"] and g["desc"] == old["desc"]
        assert (g["pii"] and {**g["pii"], "classifiers": sorted(g["pii"]["classifiers"])}) == (
            old["pii"] and {**old["pii"], "classifiers": sorted(old["pii"]["classifiers"])})
        assert g["guard"] == old["guard"]
    for gid, name, d, a, pii, kr, atk in A.BUILTIN_GSETS:  # 기본 세트는 게시할 수 있는 값
        assert not A.validate("guard_set", A.gset_values(d, a, pii, kr, atk)), gid


def test_new_guard_set_starts_blank_and_needs_a_guard():
    v = A.blank("guard_set", "새 세트")
    e = A.validate("guard_set", v)
    assert {"desc", "kr_pii"} <= set(e)
    e = A.validate("guard_set", {**v, "desc": "x", "pii_action": "MASK"})
    assert "pii_classifiers" in e
    ok = {**v, "desc": "x", "pii_action": "BLOCK", "pii_classifiers": ["email_address"], "mode": "ENFORCE"}
    assert not A.validate("guard_set", ok)
    assert "kr_pii" in A.validate("guard_set", {**ok, "kr_pii": ["ssn"]})
    c = A.gset_contract("g1", "새 세트", ok)
    assert c["pii"] == {"action": "BLOCK", "classifiers": ["email_address"]} and c["guard"]["mode"] == "ENFORCE"
    assert A.gset_contract("g2", "n", {**ok, "pii_action": ""})["pii"] is None


def test_user_rules_values():
    v = A.blank("user_rules", "사용자 규칙")
    assert not A.validate("user_rules", v)
    assert "access_groups" in A.validate("user_rules", {**v, "access": "groups"})
    assert "rate_qpm" in A.validate("user_rules", {**v, "rate_qpm": 5})
    assert "idle_days" in A.validate("user_rules", {**v, "idle_days": 7})
    assert set(A.SINGLE) == {"defaults", "user_rules"} and "guard_set" in A.KINDS


def test_merge_person_limit_replaces_only_that_person_and_period():
    rules = [{"scope": "user_default", "principal": None, "period": "minute", "requests": 60, "tokens": None},
             {"scope": "user", "principal": "A@x.com", "period": "minute", "requests": 10, "tokens": None},
             {"scope": "user", "principal": "a@x.com", "period": "hour", "requests": 500, "tokens": None},
             {"scope": "user", "principal": "b@x.com", "period": "minute", "requests": 30, "tokens": None}]
    out = A.merge_person_limit(rules, "a@x.com", 300)
    assert [r for r in out if r["principal"] and r["principal"].lower() == "a@x.com" and r["period"] == "minute"] == [
        {"scope": "user", "principal": "a@x.com", "period": "minute", "requests": 300, "tokens": None}]
    assert len(out) == 4
    out = A.merge_person_limit(rules, "a@x.com", None)
    assert len(out) == 3 and not any(r["principal"] == "A@x.com" for r in out)


def test_person_limits_view():
    svc = {"name": "c.agt_p.llm", "key": "llm", "model": "m",
           "limits": [{"scope": "user", "principal": None, "period": "minute", "requests": 60, "tokens": None},
                      {"scope": "person", "principal": "a@x.com", "period": "minute", "requests": 5, "tokens": None}]}
    assert A.person_limits(svc, "A@x.com")["applies"] == "own"
    assert A.person_limits(svc, "b@x.com")["applies"] == "default"
    assert A.person_limits({**svc, "limits": []}, "b@x.com")["applies"] == "none"


def test_spec_service():
    assert A.spec_service({"model": {"mode": "fixed", "endpoint": "c.s.gpt"}}, "c.s.llm") == "c.s.gpt"
    assert A.spec_service({"model": {"mode": "project_default"}}, "c.s.llm") == "c.s.llm"
    assert A.spec_service(None, "c.s.llm") == "c.s.llm"


def test_decision_words():
    assert A.decision_target("project.approved") == "project_register"
    assert A.decision_target("release.publish.approve") == "agent_publish"
    assert A.decision_target("release.official.reject") == "hub_official"
    assert A.decision_target("hub.access.reject") == "access"
    assert A.decision_target("budget.request.approved") == "budget_raise"
    assert A.decision_target("tool.scope.approve") == "tool_public"
    assert A.decision_of("hub.access.approve", None) == "approved"
    assert A.decision_of("skill.certify.rejected", None) == "rejected"
    assert A.decision_of("agent.workflow.decide", {"decision": "approve"}) == "approved"
    assert set(A.decision_target(p.replace("%", "publish")) for p in A.DECISION_PATTERNS) <= set(A.APR_TARGETS)


def test_guard_row_and_sp_row():
    r = A.guard_row({"event_time": "t", "requester": "a", "service_name": "cat.agt_zz_v3b.llm", "policy": "agent_studio_guard",
                     "phase": "pre_call", "decision": "DENY", "reason": "rrn"}, "cat")
    assert r["project_schema"] == "agt_zz_v3b" and r["decision_label"] == "막음" and r["phase_label"] == "요청"
    s = A.sp_row({"id": 9, "displayName": "agt-zz-test-api", "applicationId": "abc", "groups": [{"display": "agt-zz-test-users"}]})
    assert s["project_key"] == "zz-test" and s["kind"] == "api" and s["groups"] == ["agt-zz-test-users"]
    assert A.sp_row({"id": 1, "displayName": "agt-p-1-sp"})["kind"] == "sp"
    assert A.sp_row({"id": 1, "displayName": "other"})["project_key"] is None
    exp = (datetime.now(timezone.utc) + timedelta(days=10, hours=1)).isoformat()
    rows = A.secret_rows([SimpleNamespace(id="s1", status=SimpleNamespace(value="ACTIVE"), create_time="c", expire_time=exp)])
    assert rows[0]["days_left"] == 10 and rows[0]["status"] == "ACTIVE"


def test_csv_and_idle():
    t = A.csv_text([{"a": "한글", "b": {"x": 1}, "c": None}], [("a", "가"), ("b", "나"), ("c", "다")])
    assert t.startswith("﻿가,나,다") and "한글" in t and '"{""x"": 1}"' in t
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    assert A.is_idle(None, 30, now) and A.is_idle(now - timedelta(days=31), 30, now)
    assert not A.is_idle(now - timedelta(days=3), 30, now) and not A.is_idle((now - timedelta(days=3)).isoformat(), 30, now)


def test_budget_request_view_and_gset_of_desired():
    r = {"id": "b-1", "status": "pending", "created_by": "o@x.com", "created_at": "t",
         "draft": {"project_key": "p", "project_name": "P", "monthly_usd": 900, "current_usd": 700, "reason": "행사"}}
    v = A.breq_view(r)
    assert v["status_label"] == "대기" and v["monthly_usd"] == 900 and v["requested_by"] == "o@x.com"
    assert A._breq_rows(v)[0] == ["지금 예산", "US$700"]
    assert A.gset_of_desired({"guard_set": {"id": "pii"}}) == "pii" and A.gset_of_desired({"guard_set": "base"}) == "base"
    assert A.gset_of_desired({}) is None


def test_inbox_budget_change_registered():
    from backend.modules import inbox

    assert ("todo", "budget_change") in inbox.REGISTRY and ("mine", "budget_change") in inbox.REGISTRY
    k = inbox.REGISTRY[("todo", "budget_change")]
    assert k.approver == "admin" and k.rule == "r-bud" and k.decide is not None


def test_genie_daily_and_single_admin_self_approve(monkeypatch):
    v = A.blank("defaults", "기본값", default_model="system.ai.x-1")
    assert v["ai_genie_per_user_day"] == 50 and v["single_admin_self_approve"] is False
    base = {**v, "ai_model": "system.ai.x-1", "p_model": "system.ai.x-1"}
    assert "ai_genie_per_user_day" in A.validate("defaults", {**base, "ai_genie_per_user_day": 0})
    assert "ai_genie_per_user_day" in A.validate("defaults", {**base, "ai_genie_per_user_day": True})
    assert "single_admin_self_approve" in A.validate("defaults", {**base, "single_admin_self_approve": "yes"})
    monkeypatch.setenv("AS_SINGLE_ADMIN_SELF_APPROVE_DEFAULT", "1")
    assert A.blank("defaults", "기본값")["single_admin_self_approve"] is True
