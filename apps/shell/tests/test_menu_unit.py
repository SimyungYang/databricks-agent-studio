"""/api/menu — 개인 메뉴(워크스페이스 홈 파일) · 관리자 메뉴(UC 볼륨 버전 파일) with an in-memory store (no network, no DB)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from backend.deps import Ctx, ctx
from backend.errors import Problem, problem_handler
from backend.modules import menu as m
from platform_core.identity import Caller

ADMIN, USER = "admin@x.com", "u@x.com"


class FakeStore:
    def __init__(self):
        self.user: dict[str, dict] = {}
        self.files: dict[str, dict] = {}
        self.fail_read = False

    def read_user(self, token, email):
        if self.fail_read:
            raise RuntimeError("boom")
        return self.user.get(email)

    def write_user(self, token, email, doc):
        self.user[email] = doc

    def list_versions(self, token, directory):
        if self.fail_read:
            raise PermissionError("no")
        return sorted(int(p.rsplit("/v", 1)[1][:-5]) for p in self.files if p.startswith(directory + "/"))

    def read_file(self, token, path):
        return self.files[path]

    def write_file(self, token, path, doc):
        if path in self.files:
            raise RuntimeError("already exists")
        self.files[path] = doc


@pytest.fixture()
def env():
    from backend import state as st
    from platform_core.config import Settings

    old_store, old_state = m.STORE, st._state
    store = FakeStore()
    m.STORE = store
    m._CACHE.clear()
    st.set_state(SimpleNamespace(settings=Settings()))
    app = FastAPI()
    app.add_exception_handler(Problem, problem_handler)
    app.include_router(m.router)
    who = {"email": USER, "groups": frozenset({"agt-p-developers"}), "admin": False, "token": "tok"}

    def fake_ctx():
        return Ctx(caller=Caller(who["email"], who["token"]), groups=who["groups"], is_admin=who["admin"])

    app.dependency_overrides[ctx] = fake_ctx
    yield SimpleNamespace(app=app, store=store, who=who)
    m.STORE = old_store
    m._CACHE.clear()
    st.set_state(old_state)


def call(env, method, path, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url="http://t") as c:
            return await c.request(method, path, **kw)
    return asyncio.new_event_loop().run_until_complete(go())


def as_admin(env):
    env.who.update(email=ADMIN, admin=True, groups=frozenset({"admins"}))


def test_defaults_when_nothing_saved(env):
    r = call(env, "GET", "/api/menu")
    assert r.status_code == 200
    d = r.json()
    assert d["platform"] is None and d["me"] is None and d["warnings"] == []
    assert d["where"]["me"] == f"/Workspace/Users/{USER}/.agent-studio/menu.json"
    assert d["where"]["platform"].endswith("/artifacts/standards/menu")


def test_personal_menu_round_trip_and_validation(env):
    body = {"hidden": ["playground", "playground"], "shown": ["code"], "collapsed": ["ops"],
            "shortcuts": [{"to": "/hub/a1/chat", "label": "사내 규정 비서", "kind": "agent"}],
            "guide": {"done": ["project"]}}
    r = call(env, "PUT", "/api/menu/me", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["config"]["hidden"] == ["playground"]  # de-duplicated
    me = call(env, "GET", "/api/menu").json()["me"]
    assert me["config"]["shortcuts"][0]["label"] == "사내 규정 비서" and me["config"]["guide"]["done"] == ["project"]
    # 9 shortcuts → 422 · bad id → 422 · outside path → 422
    many = [{"to": f"/hub/a{i}/chat", "label": f"a{i}"} for i in range(9)]
    assert call(env, "PUT", "/api/menu/me", json={"shortcuts": many}).status_code == 422
    assert call(env, "PUT", "/api/menu/me", json={"hidden": ["Bad Id"]}).status_code == 422
    assert call(env, "PUT", "/api/menu/me", json={"shortcuts": [{"to": "https://evil.com", "label": "x"}]}).status_code == 422
    # no user token → 403, read failure → warning (screen falls back to role defaults)
    env.who["token"] = None
    assert call(env, "PUT", "/api/menu/me", json={}).status_code == 403
    env.who["token"] = "tok"
    m._CACHE.clear()
    env.store.fail_read = True
    d = call(env, "GET", "/api/menu").json()
    assert d["me"] is None and d["platform"] is None and len(d["warnings"]) == 2


def test_admin_menu_versions_links_restore(env):
    cfg = {"roles": {"builder": {"code": "on", "home": "lock"}}, "groups": {"create": {"label": "에이전트 만들기"}},
           "links": [{"id": "portal", "label": "사내 포털", "url": "https://portal.example.com"},
                     {"id": "dbx", "label": "데이터 워크스페이스", "url": "https://x.cloud.databricks.com", "groups": ["admins"]}],
           "note": "첫 게시"}
    assert call(env, "PUT", "/api/menu/admin", json=cfg).status_code == 403  # not admin
    as_admin(env)
    r = call(env, "PUT", "/api/menu/admin", json=cfg)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1 and r.json()["published_by"] == ADMIN
    # stale base version → 409 · bad state · bad url → 422
    assert call(env, "PUT", "/api/menu/admin", json={**cfg, "base_version": 0}).status_code == 409
    assert call(env, "PUT", "/api/menu/admin", json={"roles": {"builder": {"code": "maybe"}}}).status_code == 422
    assert call(env, "PUT", "/api/menu/admin", json={"roles": {"guest": {}}}).status_code == 422
    assert call(env, "PUT", "/api/menu/admin", json={"links": [{"id": "x", "label": "x", "url": "javascript:alert(1)"}]}).status_code == 422
    r2 = call(env, "PUT", "/api/menu/admin", json={**cfg, "base_version": 1, "split_knowledge": False, "note": "둘째"})
    assert r2.json()["version"] == 2
    a = call(env, "GET", "/api/menu/admin").json()
    assert a["current"]["version"] == 2 and [v["version"] for v in a["versions"]] == [2, 1]
    assert a["versions"][0]["note"] == "둘째"
    # restore v1 → v3 with v1's config
    r3 = call(env, "POST", "/api/menu/admin/versions/1/restore")
    assert r3.status_code == 200 and r3.json()["version"] == 3 and r3.json()["config"]["split_knowledge"] is True
    assert r3.json()["note"] == "v1 로 되돌림"
    assert call(env, "GET", "/api/menu/admin/versions/9").status_code == 404
    # a builder sees only links for everyone; admin sees all
    env.who.update(email=USER, admin=False, groups=frozenset({"agt-p-developers"}))
    p = call(env, "GET", "/api/menu").json()["platform"]
    assert p["version"] == 3 and [ln["id"] for ln in p["config"]["links"]] == ["portal"]
    assert p["config"]["groups"]["create"]["label"] == "에이전트 만들기"
    assert call(env, "GET", "/api/menu/admin").status_code == 403


def test_pure_helpers():
    assert m.next_version([]) == 1 and m.next_version([1, 4, 2]) == 5
    links = [{"id": "a", "groups": []}, {"id": "b", "groups": ["g1"]}]
    assert [x["id"] for x in m.visible_links(links, frozenset({"g2"}), False)] == ["a"]
    assert [x["id"] for x in m.visible_links(links, frozenset({"g1"}), False)] == ["a", "b"]
    assert len(m.visible_links(links, frozenset(), True)) == 2
    assert m.VERSION_RE.search("/Volumes/c/s/artifacts/standards/menu/v0012.json").group(1) == "0012"
    # 역할 4개: 예전 developer 설정은 builder 로 합침 (builder 에 있는 값이 이김)
    assert m.merge_old_roles({"developer": {"code": "on", "home": "off"}, "builder": {"home": "lock"}}) == {"builder": {"home": "lock", "code": "on"}}
    assert m.ROLES == ("user", "builder", "owner", "admin")


def test_old_developer_role_is_read_as_builder(env):
    as_admin(env)
    env.store.files[m.version_path(1)] = {"config": {"roles": {"developer": {"code": "off"}}}, "published_by": ADMIN}
    assert call(env, "GET", "/api/menu/admin").json()["current"]["config"]["roles"] == {"builder": {"code": "off"}}
    r = call(env, "PUT", "/api/menu/admin", json={"roles": {"developer": {"team": "lock"}}, "base_version": 1})
    assert r.status_code == 200 and r.json()["config"]["roles"] == {"builder": {"team": "lock"}}
