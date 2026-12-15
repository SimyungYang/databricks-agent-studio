"""T190A — /api/me 모양 · 과제 역할 3개 · 작업함 등록 규약 (DB 없이 순수 함수 · 가짜 원천)."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from backend.deps import Ctx, project_role
from backend.errors import Problem
from backend.modules import inbox as I
from backend.modules.me import me_view
from platform_core.identity import Caller


def ctx_(email="a@x.com", groups=(), admin=False, token="t") -> Ctx:
    return Ctx(caller=Caller(email, token), groups=frozenset(groups), is_admin=admin)


def proj(key, owner="o@x.com", status="active"):
    return {"id": uuid.uuid4(), "key": key, "name": key.upper(), "status": status, "owner_email": owner}


# ── 과제 역할 · /api/me ─────────────────────────────────────────────────────────────────────────
def test_project_role_from_account_groups_and_owner_email():
    p = proj("sales")
    assert project_role(ctx_(groups=["agt-sales-owners", "agt-sales-users"]), p) == "owner"
    assert project_role(ctx_(groups=["agt-sales-developers"]), p) == "builder"
    assert project_role(ctx_(groups=["agt-sales-users"]), p) == "user"
    assert project_role(ctx_(groups=["agt-other-owners"]), p) is None
    assert project_role(ctx_(email="O@x.com"), p) == "owner"  # owner_email = 과제 오너 (대소문자 무시)
    assert project_role(ctx_(admin=True), p) is None  # 관리자는 과제 역할과 따로


def test_me_view_roles_admin_flags_and_projects():
    ps = [proj("sales"), proj("hr"), proj("draft-one", status="pending_approval")]
    x = ctx_(groups=["agt-sales-owners", "agt-hr-users", "admins", "some-team"])
    v = me_view(x, ps, "admins", {"display_name": "에이", "user_id": "1"})
    assert v["display_name"] == "에이" and v["is_workspace_admin"] is True and v["is_admin"] is False
    assert v["roles"] == ["user", "owner"] and v["owns_projects"] is True and v["owner_of"] == ["sales"]
    by = {p["key"]: p for p in v["projects"]}
    assert set(by) == {"sales", "hr"}
    assert by["sales"]["role"] == "owner" and by["sales"]["role_label"] == "과제 오너"
    assert by["hr"]["role"] == "user" and by["hr"]["role_label"] == "쓰는 사람"
    assert by["sales"]["id"] == str(ps[0]["id"])
    assert "some-team" not in v["groups"] and "admins" in v["groups"]


def test_me_view_admin_sees_all_projects_without_role_and_name_fallback():
    ps = [proj("sales"), proj("hr")]
    v = me_view(ctx_(email="boss@x.com", admin=True), ps, "admins", {})
    assert v["display_name"] == "boss" and v["roles"] == ["user", "admin"] and v["owns_projects"] is False
    assert [p["role"] for p in v["projects"]] == [None, None]


def test_me_view_owner_of_inactive_project_is_not_owns_projects():
    v = me_view(ctx_(groups=["agt-new-owners"]), [proj("new", status="pending_approval")], "admins", {})
    assert v["owns_projects"] is False and v["projects"][0]["role"] == "owner"


# ── 작업함 등록 규약 ────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(I, "REGISTRY", {})
    return I.REGISTRY


def run(c):
    return asyncio.run(c)


def test_register_collect_self_request_filter_order_counts(registry):
    async def pub(x):
        return [I.item("publish", "1", "게시 요청 A", "/agents/a/publish", by="b@x.com", at="2026-12-15T10:00", project={"key": "k", "name": "K"}),
                I.item("publish", "2", "내 게시 요청", "/agents/b/publish", by="A@x.com", at="2026-12-15T11:00")]

    async def tool(x):
        return [I.item("tool_run", "9", "도구 실행 확인", "/hub/a/chat", at="2026-12-14T09:00")]

    async def mine(x):
        return [I.item("publish", "2", "내 게시 요청", "/agents/b/publish", by=x.email, status="pending", status_label="대기")]

    async def broken(x):
        raise RuntimeError("boom")

    async def dec(x, ref, action, comment):
        return {"ref": ref, "action": action, "comment": comment}

    I.register(I.InboxKind("publish", "게시 승인", "todo", pub, dec, I.APPROVE, "owner", "r-pub", 20))
    I.register(I.InboxKind("tool_run", "도구 실행 확인", "todo", tool, approver="self", order=10))
    I.register(I.InboxKind("publish", "게시 승인", "mine", mine))
    I.register(I.InboxKind("budget", "예산 변경", "todo", broken))
    with pytest.raises(ValueError):
        I.register(I.InboxKind("x", "x", "nowhere", tool))

    r = run(I.collect(ctx_()))
    assert [i["id"] for i in r["todo"]] == ["tool_run:9", "publish:1"]  # order 10 → 20, 자기 요청(publish:2) 빠짐
    assert r["mine"][0]["id"] == "publish:2" and r["mine"][0]["status_label"] == "대기"
    assert r["counts"] == {"tool_run": 1, "publish": 1}
    assert r["warnings"] == ["예산 변경을(를) 읽지 못해 일부만 보입니다"]
    pubi = r["todo"][1]
    assert pubi["kind_label"] == "게시 승인" and pubi["rule"] == "r-pub" and pubi["screen"] is False
    assert [a["id"] for a in pubi["actions"]] == ["approved", "rejected"] and pubi["actions"][1]["reason"] is True
    assert r["todo"][0]["screen"] is True and r["todo"][0]["actions"] == []
    assert {k["kind"] for k in r["kinds"]} == {"publish", "tool_run", "budget"}

    # decide: 종류로 넘김 · 화면 전용 · 없는 처리 · 반려 사유 필수
    out = run(I.decide_one(ctx_(), I.DecideIn(id="publish:1", action="approved")))
    assert out["result"] == {"ref": "1", "action": "approved", "comment": None}
    for body, code in ((I.DecideIn(id="tool_run:9", action="approved"), "INBOX_SCREEN_ONLY"),
                       (I.DecideIn(id="nope:1", action="approved"), "INBOX_KIND_UNKNOWN"),
                       (I.DecideIn(id="publish:1", action="explode"), "INBOX_ACTION_INVALID"),
                       (I.DecideIn(id="publish:1", action="rejected", comment="  "), "INBOX_REASON_REQUIRED")):
        with pytest.raises(Problem) as e:
            run(I.decide_one(ctx_(), body))
        assert e.value.code == code
    many = run(I.decide_many(I.DecideManyIn(ids=["publish:1", "tool_run:9"], action="approved"), ctx_()))
    assert many["ok"] == 1 and many["failed"] == 1 and many["items"][1]["code"] == "INBOX_SCREEN_ONLY"


def test_can_approve_blocks_self_and_non_owners():
    p = proj("sales")
    owner = ctx_(groups=["agt-sales-owners"])
    assert I.can_approve(owner, p, "b@x.com") is True
    assert I.can_approve(owner, p, "A@X.com") is False  # 자기 요청
    assert I.can_approve(ctx_(groups=["agt-sales-developers"]), p, "b@x.com") is False
    assert I.can_approve(ctx_(admin=True), None, "b@x.com") is True


def test_shell_kinds_registered():
    keys = set(I.REGISTRY)
    for k in (("todo", "access_request"), ("mine", "access_request"), ("todo", "tool_run"), ("todo", "skill_review"),
              ("todo", "project_register"), ("todo", "connector_request"), ("mine", "connector_request"),
              ("notices", "job")):
        assert k in keys, k
    assert I.REGISTRY[("todo", "tool_run")].decide is None  # 대화에서 재개 — 화면 처리


# ── reconcile: 에이전트 전용 앱 게시 결과 → deployments.target 은 CHECK 안의 값 ──────────────────────
def test_agent_app_deployment_target_satisfies_check():
    import re
    from pathlib import Path

    from sqlalchemy.dialects import postgresql

    from backend import reconcile

    mig = Path(__file__).resolve().parents[3] / "packages/platform-core/src/platform_core/migrations/versions/0001_slice.py"
    allowed = set(re.findall(r"'(\w+)'", re.search(r"target text NOT NULL CHECK \(target IN \(([^)]*)\)\)", mig.read_text()).group(1)))
    assert allowed == {"shared", "dedicated", "genie", "job"} and reconcile.AGENT_APP_TARGET in allowed

    seen = []

    class Conn:
        async def execute(self, stmt):
            seen.append(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}).string)

    asyncio.run(reconcile._agent_app_side_effects(Conn(), {"id": "00000000-0000-0000-0000-000000000001"}, {"agent_id": "a"},
                                                  {"app_name": "agent-bricks-x"}))
    assert "target='dedicated'" in seen[0] and "runtime_app='agent-bricks-x'" in seen[0]


# ── 자기 승인 (단독 관리자) — 리드 결정 2026-12-16 ───────────────────────────────────────────────────
@pytest.fixture
def selfapp(monkeypatch):
    import backend.deps as D

    monkeypatch.setattr(D, "_setting_reader", None)
    monkeypatch.setattr(D, "_admin_counter", None)
    monkeypatch.setattr(D, "_cache", {})
    state = {"on": False, "n": 1}

    async def setting():
        return state["on"]

    async def count():
        return state["n"]

    D.register_admin_counter(count)
    return D, state, setting


def test_self_approve_rule_off_by_default_and_needs_single_admin(selfapp):
    D, state, setting = selfapp
    adm = ctx_("boss@x.com", admin=True)
    assert run(D.self_approve_allowed(adm, "publish")) is False  # no setting source registered = off
    D.register_self_approve_setting(setting)
    assert run(D.self_approve_allowed(adm, "publish")) is False  # rule off
    state["on"] = True; D._cache.clear()
    assert run(D.self_approve_allowed(adm, "publish")) is True
    assert run(D.self_approve_allowed(ctx_("o@x.com", groups=["agt-p-owners"]), "publish")) is False  # owner, not admin
    state["n"] = 2; D._cache.clear()
    assert run(D.self_approve_allowed(adm, "publish")) is False  # two admins → the other one approves
    state["on"] = {"project_register": True}; state["n"] = 1; D._cache.clear()
    assert run(D.self_approve_allowed(adm, "project_register")) is True
    assert run(D.self_approve_allowed(adm, "publish")) is False


def test_check_self_approve_reason_and_audit(selfapp):
    D, state, setting = selfapp
    adm = ctx_("boss@x.com", admin=True)
    assert run(D.check_self_approve(adm, "publish", "other@x.com", None)) == {}  # not a self request
    with pytest.raises(Problem) as e:
        run(D.check_self_approve(adm, "publish", "BOSS@x.com", "ok"))
    assert e.value.code == "SELF_APPROVE_DENIED"
    D.register_self_approve_setting(setting); state["on"] = True; D._cache.clear()
    with pytest.raises(Problem) as e:
        run(D.check_self_approve(adm, "publish", "boss@x.com", "  "))
    assert e.value.code == "SELF_APPROVE_REASON"
    assert run(D.check_self_approve(adm, "publish", "boss@x.com", "혼자 운영 중"))["self_approve"] == "single_admin"
    st = run(D.self_approve_state(adm))
    assert st == {"rule_on": True, "single_admin": True, "allowed": True, "label": "자기 승인(단독 관리자)", "admins": 1}


def test_inbox_keeps_self_items_only_when_single_admin_rule_on(registry, selfapp):
    D, state, setting = selfapp

    async def src(x):
        return [I.item("publish", "1", "내 게시 요청", "/a", by=x.email), I.item("publish", "2", "남의 요청", "/b", by="o@x.com")]

    async def dec(x, ref, action, comment):
        return {}

    I.register(I.InboxKind("publish", "게시 승인", "todo", src, dec, I.APPROVE))
    adm = ctx_("boss@x.com", admin=True)
    assert [i["id"] for i in run(I.collect(adm))["todo"]] == ["publish:2"]
    D.register_self_approve_setting(setting); state["on"] = True; D._cache.clear()
    todo = run(I.collect(adm))["todo"]
    mine = next(i for i in todo if i["id"] == "publish:1")
    assert mine["self_approve"] is True and mine["self_approve_label"] == "자기 승인(단독 관리자)"
    assert all(a["reason"] for a in mine["actions"])
    assert next(i for i in todo if i["id"] == "publish:2")["self_approve"] is False


# ── L-12 reconcile: 없는 run · 제출 안 된 오래된 행은 실패로 닫음, 새 행 먼저 ─────────────────────────────
def test_reconcile_closes_missing_and_stale_runs(monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import timedelta
    from types import SimpleNamespace

    from backend import reconcile, repo

    applied = []

    class Engine:
        @asynccontextmanager
        async def begin(self):
            yield object()

    async def get_job_run(conn, jid, for_update=False):
        return {"id": jid, "state": "running", "job_kind": "x"}

    async def apply(conn, state, jr, st):
        applied.append((jr["id"], st.state, st.error))

    monkeypatch.setattr(repo, "get_job_run", get_job_run)
    monkeypatch.setattr(reconcile, "apply_result", apply)

    class Jobs:
        def get(self, run_id):
            if run_id == 5004:
                raise KeyError(run_id)
            if run_id == 7001:
                raise type("ResourceDoesNotExist", (Exception,), {})("Run 7001 does not exist.")
            raise RuntimeError("network")

    st = SimpleNamespace(jobs=Jobs(), engine=Engine())
    now = repo.now()
    run(reconcile.reconcile_one(st, {"id": "a", "state": "running", "run_id": 5004, "submitted_at": now}))
    run(reconcile.reconcile_one(st, {"id": "b", "state": "running", "run_id": 7001, "submitted_at": now}))
    run(reconcile.reconcile_one(st, {"id": "c", "state": "queued", "run_id": None, "submitted_at": now - timedelta(hours=2)}))
    fresh = {"id": "d", "state": "queued", "run_id": None, "submitted_at": now}
    assert run(reconcile.reconcile_one(st, fresh)) is fresh  # just submitted — leave it
    with pytest.raises(RuntimeError):  # transient errors are not "missing" — retried next loop
        run(reconcile.reconcile_one(st, {"id": "e", "state": "running", "run_id": 1, "submitted_at": now}))
    assert [(i, s) for i, s, _ in applied] == [("a", "failed"), ("b", "failed"), ("c", "failed")]
    assert "찾을 수 없어" in applied[0][2] and "제출 기록이 없어" in applied[2][2]


# ── D2: 다시 게시 실패 → 이미 서 있는 게시본(활성 배치)은 published 유지 ─────────────────────────────────
@pytest.mark.parametrize("live,want", [(True, "published"), (False, "failed")])
def test_republish_failure_keeps_live_version(monkeypatch, live, want):
    from types import SimpleNamespace

    from backend import reconcile, repo
    from platform_core import audit

    seen = {}

    async def noop(*a, **k):
        return None

    async def get_version(conn, vid):
        return {"id": vid, "agent_id": "ag"}

    async def set_status(conn, vid, status, **k):
        seen["status"] = status

    async def finish(conn, jid, status, **k):
        seen["deployment"] = status

    async def live_pl(conn, version):
        return live

    monkeypatch.setattr(repo, "update_job_run", noop)
    monkeypatch.setattr(repo, "get_version", get_version)
    monkeypatch.setattr(repo, "set_version_status", set_status)
    monkeypatch.setattr(repo, "finish_deployment", finish)
    monkeypatch.setattr(reconcile, "_live_placement", live_pl)
    monkeypatch.setattr(audit, "record", noop)
    st = SimpleNamespace(state="failed", result=None, error="runtime source missing")
    run(reconcile.apply_result(object(), SimpleNamespace(), {"id": "j", "job_kind": "agent_publish", "subject_id": "v"}, st))
    assert seen == {"status": want, "deployment": "failed"}


def test_default_admin_count_people_only(monkeypatch):
    """SCIM members: people count, service principals don't — with or without $ref."""
    import sys
    import types
    from types import SimpleNamespace as N

    import backend.deps as D

    g = N(members=[N(value="u1", ref="Users/u1"), N(value="sp1", ref="ServicePrincipals/sp1"),
                   N(value="u2", ref=None), N(value="sp2", ref=None)])

    class W:
        groups = N(list=lambda **k: [g])
        service_principals = N(list=lambda **k: [N(id="sp1"), N(id="sp2")])

    monkeypatch.setitem(sys.modules, "databricks.sdk", types.SimpleNamespace(WorkspaceClient=lambda: W()))
    monkeypatch.setattr(D, "get_state", lambda: N(settings=N(admin_group="admins")))
    monkeypatch.delenv("AS_ADMIN_EMAILS", raising=False)
    assert run(D._default_admin_count()) == 2
