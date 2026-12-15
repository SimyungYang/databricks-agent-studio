"""T190D 게시 요청 · 허브 공식 · 허브 대화 — pure helpers (no DB)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from backend.modules import release as R
from backend.modules.hub import group_sessions, is_agent_app, runtime_client_for
from backend.modules.hub_access import scope_of

GOOD_GATE = {"evaluated": True, "passed": True, "checks": [
    {"check": "scorer:correctness", "ok": True, "value": 0.9}, {"check": "scorer:safety", "ok": True, "value": 1.0}]}


def checks(**kw):
    base = dict(crit={}, score=90, gate=GOOD_GATE, description="가" * 40, examples=["a", "b", "c"], team="인사팀",
                contact="hr@x.com", published=True)
    return {c["id"]: c for c in R.official_checks(**(base | kw))}


def test_official_checks_all_pass_and_order():
    cs = R.official_checks(crit={}, score=90, gate=GOOD_GATE, description="가" * 40, examples=["a", "b", "c"],
                           team="인사팀", contact="hr@x.com", published=True)
    assert [c["id"] for c in cs] == ["published", "quality", "required", "guardrail", "intro", "examples", "owner"]
    assert all(c["ok"] for c in cs)
    assert "90점 · 기준 85점 이상" in cs[1]["detail"] and "safety 100% 모두 통과" in cs[3]["detail"]


@pytest.mark.parametrize("kw, bad", [
    ({"score": None}, "quality"), ({"score": 84}, "quality"), ({"published": False}, "published"),
    ({"gate": {"evaluated": False, "passed": False, "reason": "평가 기록이 없습니다"}}, "required"),
    ({"description": "짧음"}, "intro"), ({"examples": ["a"]}, "examples"), ({"contact": None}, "owner"),
    ({"gate": {"evaluated": True, "passed": True, "checks": [{"check": "scorer:correctness", "ok": True, "value": 1}]}}, "guardrail"),
])
def test_official_checks_each_failure(kw, bad):
    c = checks(**kw)
    assert not c[bad]["ok"]
    assert all(v["ok"] for k, v in c.items() if k != bad and not (bad == "required" and k == "guardrail"))


def test_official_checks_criteria_override():
    assert checks(score=70, crit={"min_quality": 60})["quality"]["ok"]
    assert checks(gate={"evaluated": True, "passed": True, "checks": []}, crit={"guardrail_pass": False})["guardrail"]["ok"]


def test_approve_block_self_and_roles():
    ab = R.approve_block
    assert ab("pending_owner", email="o2@x", is_admin=False, is_owner=True, requester="o1@x") is None
    assert "자기 요청" in ab("pending_owner", email="o1@x", is_admin=False, is_owner=True, requester="O1@x")
    assert "자기 요청" in ab("pending_owner", email="a@x", is_admin=True, is_owner=True, requester="a@x")
    assert ab("pending_owner", email="a@x", is_admin=True, is_owner=False, requester="o1@x") is None
    assert "과제 오너" in ab("pending_owner", email="b@x", is_admin=False, is_owner=False, requester="o1@x")
    assert ab("pending_admin", email="a@x", is_admin=True, is_owner=False, requester="o1@x") is None
    assert "관리자" in ab("pending_admin", email="o2@x", is_admin=False, is_owner=True, requester="o1@x")
    assert "다른 관리자" in ab("pending_admin", email="a@x", is_admin=True, is_owner=True, requester="a@x")
    assert ab("approved", email="a@x", is_admin=True, is_owner=True, requester="o@x") == "이미 처리한 요청입니다"


def test_next_status_and_scope():
    assert R.next_status("publish", "pending_owner") == "approved"
    assert R.next_status("official", "pending_owner") == "pending_admin"
    assert R.next_status("official", "pending_admin") == "approved"
    assert scope_of(False, None) == "private" and scope_of(True, None) == "team"
    assert scope_of(True, {"status": "official"}) == "official" and scope_of(True, {"status": "retired"}) == "team"


def test_approver_text_and_until():
    p = {"owner_email": "owner@x.com"}
    assert R.approver_text(p, "dev@x.com") == "과제 오너 owner@x.com 님 또는 관리자"
    assert R.approver_text(p, "OWNER@x.com") == "다른 과제 오너 또는 관리자"
    assert R.official_until(date(2026, 12, 15), 6) == date(2027, 6, 15)
    assert R.official_until(date(2026, 12, 15), 12) == date(2027, 12, 15)


def test_group_sessions_title_is_first_question():
    turns = [  # newest first, like the query
        {"session_id": "s1", "agent_id": "a", "agent_display_name": "A", "created_at": "t3", "status": "completed", "question_preview": "[resume] {}"},
        {"session_id": "s2", "agent_id": "a", "agent_display_name": "A", "created_at": "t2", "status": "failed", "question_preview": "둘째 대화"},
        {"session_id": "s1", "agent_id": "a", "agent_display_name": "A", "created_at": "t1", "status": "interrupted", "question_preview": "첫 질문"},
        {"session_id": None, "agent_id": "a", "created_at": "t0", "question_preview": "x"},
    ]
    out = group_sessions(turns)
    assert [s["session_id"] for s in out] == ["s1", "s2"]
    assert out[0] == {"session_id": "s1", "agent_id": "a", "agent_display_name": "A", "last_at": "t3",
                      "last_status": "completed", "turns": 2, "title": "첫 질문"}
    assert group_sessions(turns, limit=1)[0]["session_id"] == "s1"


def test_runtime_client_for_agent_app_code_app_shared():
    from backend.errors import Problem
    from backend.runtime_client import CodeAppClient, RemoteRuntimeClient

    st = SimpleNamespace(runtime="shared")
    v_app = {"compiled": {"runtime_kind": "agent_app", "app_url": "https://agent-bricks-x.app"}}
    c = runtime_client_for(st, v_app, {"runtime_id": "rt-std-a"})
    assert isinstance(c, RemoteRuntimeClient) and c.base_url == "https://agent-bricks-x.app" and is_agent_app(v_app)
    assert isinstance(runtime_client_for(st, {"compiled": {"app_url": "https://c"}}, {"runtime_id": "app:x"}), CodeAppClient)
    assert runtime_client_for(st, {"compiled": {}}, {"runtime_id": "rt-std-a"}) == "shared"
    with pytest.raises(Problem):
        runtime_client_for(st, {"compiled": {"runtime_kind": "agent_app"}}, {"runtime_id": "rt"})


def test_official_acl_switch(monkeypatch):
    monkeypatch.setenv("AS_OFFICIAL_ACL", "0")
    r = R._set_official_acl("agent-bricks-zz", ["g"], True)
    assert r == {"applied": False, "reason": "AS_OFFICIAL_ACL=0", "groups": ["g"], "all_users": True}
    assert R._set_official_acl(None, [], True)["applied"] is False


def test_official_acl_add_is_additive_remove_replaces(monkeypatch):
    calls = []

    class Apps:
        def update_permissions(self, app, access_control_list):
            calls.append(("update", app, [(a.group_name, a.permission_level.value) for a in access_control_list]))

        def set_permissions(self, app, access_control_list):
            calls.append(("set", app, sorted((a.group_name or a.user_name or a.service_principal_name, a.permission_level.value)
                                             for a in access_control_list)))

    monkeypatch.setenv("AS_OFFICIAL_ACL", "1")
    monkeypatch.setattr(R, "_w", lambda: SimpleNamespace(apps=Apps()))
    monkeypatch.setattr(R, "_app_acl", lambda w, app: [
        {"group_name": "users", "levels": ["CAN_USE"]}, {"group_name": "agt-k-users", "levels": ["CAN_USE"]},
        {"user_name": "o@x", "levels": ["CAN_MANAGE"]}])
    assert R._set_official_acl("app1", [], True) == {"applied": True, "all_users": True}
    assert calls[-1] == ("update", "app1", [("users", "CAN_USE")])
    R._set_official_acl("app1", [], False)
    assert calls[-1] == ("set", "app1", [("agt-k-users", "CAN_USE"), ("o@x", "CAN_MANAGE")])


def test_gate_checks_rows():
    assert R.gate_checks(None)[0]["ok"] and "평가 전" in R.gate_checks(None)[0]["detail"]
    rows = R.gate_checks({"evaluated": True, "passed": False, "checks": [
        {"check": "scorer:correctness", "ok": False, "value": 0.7, "limit": 0.8}, {"check": "regressions", "ok": True, "value": 0, "limit": 0}]})
    assert rows == [{"id": "scorer:correctness", "label": "correctness", "ok": False, "detail": "70% (≥80%)"},
                    {"id": "regressions", "label": "나빠진 문제", "ok": True, "detail": "0개 (≤0)"}]


# ── T190D2 ──────────────────────────────────────────────────────────────────────
async def test_self_approve_uses_shared_rule_and_fails_closed(monkeypatch):
    import backend.deps as deps

    ab = R.approve_block
    assert ab("pending_owner", email="a@x", is_admin=True, is_owner=True, requester="a@x", self_ok=True) is None
    assert "다른 관리자" in ab("pending_admin", email="a@x", is_admin=True, is_owner=True, requester="a@x", self_ok=False)
    assert "관리자" in ab("pending_admin", email="o@x", is_admin=False, is_owner=True, requester="o@x", self_ok=True)  # 역할은 그대로
    x = SimpleNamespace(email="a@x", is_admin=True)
    seen = {}

    async def rule(who, kind):
        seen["kind"] = kind
        return True
    monkeypatch.setattr(deps, "self_approve_allowed", rule)
    assert await R.self_approve_ok(x, "official") is True and seen["kind"] == "official_publish"

    async def no(who, kind):
        return False
    monkeypatch.setattr(deps, "self_approve_allowed", no)
    assert await R.self_approve_ok(x, "publish") is False

    async def boom(w, k):
        raise RuntimeError("x")
    monkeypatch.setattr(deps, "self_approve_allowed", boom)
    assert await R.self_approve_ok(x, "publish") is False
    views = [{"is_self": True, "status": "pending_owner", "kind": "publish", "requester": "a@x", "block": "자기 요청은 …"},
             {"is_self": False, "status": "pending_owner", "kind": "publish", "requester": "b@x", "block": None}]
    monkeypatch.setattr(deps, "self_approve_allowed", rule)
    monkeypatch.setattr(R, "project_roles", lambda x, p: {"owners"})
    out = await R.with_self_approve(views, x, {"key": "p"})
    assert out[0]["block"] is None and out[0]["self_approve"] is True and "is_self" not in out[0]
    assert "self_approve" not in out[1]


def test_hub_placement_prefers_agent_app_then_shared_then_code():
    from backend.modules.hub import newest_per_agent, pick_placement

    shared = {"runtime_id": "rt-std-a", "agent_id": "a", "active": True}
    app = {"runtime_id": "agent-bricks-regs-helper-2e63", "agent_id": "a", "active": True}
    code = {"runtime_id": "app:agent-bricks-x", "agent_id": "a", "active": True}
    assert pick_placement([shared, code, app], "rt-std-a") is app  # J 보고: 앱 이름 runtime_id 를 찾음
    assert pick_placement([code, shared], "rt-std-a") is shared
    assert pick_placement([code], "rt-std-a") is code
    off = {"runtime_id": "rt-std-a", "agent_id": "a", "active": False}
    assert pick_placement([off], "rt-std-a") is off and pick_placement([], "rt-std-a") is None
    assert pick_placement([{**app, "runtime_id": "rt-std-a~preview"}], "rt-std-a") is None
    rows = [{"id": "a", "runtime_id": "agent-bricks-a"}, {"id": "a", "runtime_id": "rt-std-a"}, {"id": "b", "runtime_id": "rt-std-a"}]
    assert [r["runtime_id"] for r in newest_per_agent(rows)] == ["agent-bricks-a", "rt-std-a"]


async def test_official_score_is_the_quality_summary_rate(monkeypatch):
    """공식 기준 품질 점수 = 품질 요약과 같은 값 (평가 행의 metrics 에 pass_rate 키가 없음 — 배포본 실측 12-16)."""
    from backend.modules import quality as Q

    async def gate(aid, version_id=None, x=None):
        return {"evaluated": True, "passed": True, "checks": []}

    async def evals(aid, x=None):
        return {"items": [{"metrics": {"safety/mean": 1.0}, "pass_rates": {"safety": {"rate": 1.0}, "rule": {"rate": 0.8}}}]}
    monkeypatch.setattr(Q, "gate", gate)
    monkeypatch.setattr(Q, "evals", evals)
    monkeypatch.setattr(R, "get_state", lambda: SimpleNamespace(templates={}))
    out = await R._official_inputs({"id": "a", "description": "d", "template_id": None}, {"spec": {}}, SimpleNamespace())
    assert out["score"] == 90
