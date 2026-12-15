"""Agent Studio 도우미 (T190I) — pure routing rules + each route with fake sources (no network, no DB)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from backend.modules import assistant as A


@pytest.mark.parametrize("q,route,intent", [
    ("매출 대시보드 찾아 줘", "disc", "discover"),
    ("Genie 에이전트 어디 있어?", "disc", "discover"),
    ("내가 보낸 요청은?", "asset", "mine"),
    ("과제 등록 신청 들어온 것", "asset", "inbox:project_register"),
    ("커넥터 요청 기다리는 것", "asset", "inbox:connector_request"),
    ("게시 승인 기다리는 것", "asset", "inbox:publish"),
    ("예산 막힌 곳 있어?", "asset", "budget_blocked"),
    ("내가 승인할 것", "asset", "todo"),
    ("재무 과제 예산 얼마 남았어?", "asset", "budget"),
    ("번역 스킬 쓰는 에이전트는?", "asset", "skill"),
    ("주문 테이블 어디 있어?", "asset", "table"),
    ("경비 처리 에이전트 있어?", "asset", "agent"),
    ("VPN 이 자꾸 끊겨요", "hub", "hub"),
    ("연차 며칠 남았어?", "hub", "hub"),
    ("지난달 채널별 매출", "genie", "genie"),
])
def test_classify(q, route, intent):
    assert A.classify(q) == (route, intent)


def test_words_drop_particles_and_stopwords():
    assert A.words("경비 처리 에이전트 있어?") == ["경비"]
    assert A.words("주문 테이블은 어디에") == ["주문"]
    assert "매출" in A.words("지난달 채널별 매출을 알려 줘")


def test_score_and_ranked():
    items = [{"n": "경비 정산 도우미"}, {"n": "IT 헬프데스크"}, {"n": "경비 규정 문답"}]
    out = A.ranked(items, ["경비", "정산"], lambda i: i["n"])
    assert [i["n"] for i in out] == ["경비 정산 도우미", "경비 규정 문답"]
    assert A.ranked(items, ["없는말"], lambda i: i["n"]) == []


def test_genie_answer_moves_links_to_sources():
    final = ("샘플 데이터 운행 건수는 **총 21,932건**입니다. [Query Result](https://h/one/chat/threads/c?o=1#embed-q) "
             "[samples.nyctaxi.trips](https://h/explore/data/samples/nyctaxi/trips)\n\n<!-- agent: x -->")
    text, src = A.genie_answer(final, "https://h/one/chat/threads/c?o=1")
    assert "21,932" in text and "http" not in text and "samples.nyctaxi.trips" in text and "<!--" not in text
    assert src[0] == {"label": "질의 결과", "href": "https://h/one/chat/threads/c?o=1#embed-q"}
    assert src[1]["label"] == "samples.nyctaxi.trips" and src[-1]["label"] == "Genie One 대화"
    assert A.genie_answer(None, None) == ("", [])


def test_budget_text():
    assert A.budget_text("영업", {"month_to_date_usd": 12.5, "budget": {"monthly_usd": 50, "used_pct": 25.0}}) == \
        "영업 과제 이번 달 예산 US$50.00 중 US$37.50 남았습니다 (25.0% 사용)."
    assert "아직 예산이 없습니다" in A.budget_text("영업", {"month_to_date_usd": 3.0, "budget": None})
    assert "아직 계정에 반영 전" in A.budget_text("영업", {"month_to_date_usd": 0, "budget": {"monthly_usd": 10, "applied": False}})


def test_examples_follow_role_and_real_project():
    adm = A.examples_for(is_admin=True, owns=False, project_names=["영업 분석"])
    assert "과제 등록 신청 들어온 것" in adm and "영업 분석 과제 예산 얼마 남았어?" in adm
    own = A.examples_for(is_admin=False, owns=True, project_names=[])
    assert "내가 승인할 것" in own and "우리 과제 예산 얼마 남았어?" in own
    mem = A.examples_for(is_admin=False, owns=False, project_names=["마케팅"])
    assert "내가 보낸 요청은?" in mem and len(mem) == 6
    for q in adm + own + mem:  # every suggestion lands on a real route
        assert A.classify(q)[0] in ("asset", "hub", "disc", "genie")


def test_match_project():
    ps = [{"key": "sales", "name": "영업 분석"}, {"key": "fin", "name": "재무 · 경비"}]
    assert A._match_project(ps, "재무 과제 예산 얼마 남았어?")["key"] == "fin"
    assert A._match_project(ps, "sales 예산")["key"] == "sales"
    assert A._match_project(ps, "예산 얼마?") is None


X = SimpleNamespace(email="me@x.com", is_admin=False, caller=SimpleNamespace(user_token="t"), groups=frozenset())


def run(c):
    return asyncio.run(c)


def test_inbox_routes(monkeypatch):
    box = {"todo": [{"kind": "publish", "kind_label": "게시 승인", "title": "A 게시", "sub": "v1", "to": "/agents/1/publish",
                     "project": {"name": "영업"}},
                    {"kind": "access_request", "kind_label": "접근 요청", "title": "B 접근", "to": "/inbox"}],
           "mine": [], "kinds": [{"kind": "publish", "label": "게시 승인"}, {"kind": "connector_request", "label": "커넥터"}]}

    async def fake(x):
        return box

    monkeypatch.setattr(A, "_inbox", fake)
    a = run(A.ans_todo(X))
    assert a["route"] == "asset" and a["text"] == "처리할 것 2건입니다. 게시 승인 1건 · 접근 요청 1건"
    assert a["cards"][0] == {"kind": "게시 승인", "name": "A 게시", "sub": "영업 · v1", "to": "/agents/1/publish", "href": None}
    assert run(A.ans_todo(X, "publish"))["text"] == "게시 승인 1건이 기다립니다."
    assert run(A.ans_todo(X, "connector_request"))["text"] == "커넥터 기다리는 것이 없습니다."
    assert run(A.ans_mine(X))["text"] == "보낸 요청이 없습니다."
    monkeypatch.setattr(A, "_host", lambda: "https://h")
    d = A.ans_disc()
    assert d["route"] == "disc" and d["actions"][0]["href"] == "https://h/one" and d["path_label"] == "Discover 로 안내"


def test_agent_route(monkeypatch):
    async def fake(x):
        return [{"id": "1", "name": "경비 정산 도우미", "desc": "영수증 확인", "project": "재무", "official": True, "access": "ok",
                 "users": 5, "hub": True, "examples": ""},
                {"id": "2", "name": "주간 보고", "desc": "", "project": "영업", "official": False, "access": "ok",
                 "users": 0, "hub": False, "examples": ""}]

    monkeypatch.setattr(A, "_agents_visible", fake)
    a = run(A.ans_agent(X, "경비 처리 에이전트 있어?"))
    assert a["text"] == "볼 수 있는 에이전트 중 맞는 것 1개입니다."
    assert a["cards"][0]["to"] == "/hub/1" and "허브 공식" in a["cards"][0]["sub"]
    b = run(A.ans_agent(X, "주간 보고 에이전트"))
    assert b["cards"][0]["to"] == "/agents/2" and "초안" in b["cards"][0]["sub"]
    c = run(A.ans_agent(X, "우주 탐사 에이전트"))
    assert c["text"].startswith("볼 수 있는 에이전트 중 맞는 것이 없습니다") and c["actions"][1]["to"] == "/create"


def test_budget_route_permission(monkeypatch):
    p_fin = {"key": "fin", "name": "재무", "owner_email": "boss@x.com", "status": "active", "id": 1}

    async def vis(x):
        return []

    class Conn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(A, "_visible_projects", vis)
    monkeypatch.setattr(A, "get_state", lambda: SimpleNamespace(engine=SimpleNamespace(connect=lambda: Conn())))

    async def lp(conn):
        return [p_fin]

    monkeypatch.setattr(A.repo, "list_projects", lp)
    monkeypatch.setattr(A, "project_roles", lambda x, p: set())
    a = run(A.ans_budget(X, "재무 과제 예산 얼마 남았어?"))
    assert a["text"] == "재무 과제 예산은 과제 오너 · 구성원만 봅니다. 과제 오너는 boss@x.com 님입니다."

    monkeypatch.setattr(A, "project_roles", lambda x, p: {"owners"})

    async def costs(x, key):
        return {"month_to_date_usd": 4.0, "budget": {"monthly_usd": 20, "used_pct": 20.0}, "sources": ["system.billing.usage"]}

    monkeypatch.setattr(A, "_costs", costs)
    b = run(A.ans_budget(X, "재무 과제 예산 얼마 남았어?"))
    assert "US$16.00 남았습니다" in b["text"] and b["cards"][0]["to"] == "/projects/fin/cost"


def test_genie_poll_shapes(monkeypatch):
    from backend.modules import playground as pg

    calls = []

    class GW:
        async def mcp_call(self, token, url, name, args, timeout=60):
            calls.append((name, args))
            if name == "genie_ask":
                return {"structuredContent": {"conversation_id": "c1234567", "response_id": "r1234567", "status": "in_progress"}}
            st = "completed" if len(calls) > 2 else "in_progress"
            return {"structuredContent": {"status": st, "deep_link": "https://h/one/chat/threads/c1234567",
                                          "final_answer": "답은 **3건**입니다." if st == "completed" else None}}

    monkeypatch.setattr(pg, "GW", GW())
    monkeypatch.setattr(A, "_host", lambda: "https://h")
    ids = run(A.genie_ask(X, "지난달 매출", None))
    assert ids == {"conversation_id": "c1234567", "response_id": "r1234567"} and calls[0][1] == {"question": "지난달 매출"}
    p1 = run(A.genie_poll(X, "c1234567", "r1234567"))
    assert p1["pending"] == ids and p1["route"] == "genie"
    p2 = run(A.genie_poll(X, "c1234567", "r1234567"))
    assert "pending" not in p2 and p2["text"] == "답은 **3건**입니다." and p2["sources"][-1]["label"] == "Genie One 대화"
    assert p2["actions"][0]["href"].startswith("https://h/one/chat")


def test_match_project_ignores_generic_words():
    ps = [{"key": "ui-v2", "name": "UI v2 과제"}, {"key": "demo", "name": "데모"}]
    assert A._match_project(ps, "데모 과제 예산 얼마 남았어?")["key"] == "demo"
    assert A._match_project(ps, "과제 예산 얼마?") is None
    assert A.pj_name("UI v2 과제") == "UI v2" and A.pj_name("과제") == "과제"


# ── T190I2 Genie One 하루 한도 ───────────────────────────────────────────────
def test_genie_limit_of_reads_admin_default():
    assert A.genie_limit_of(None) == 50 and A.genie_limit_of({}) == 50
    assert A.genie_limit_of({"ai_genie_per_user_day": 30}) == 30
    assert A.genie_limit_of({"ai_genie_per_user_day": "12"}) == 12
    assert A.genie_limit_of({"ai_genie_per_user_day": 0}) == 50 and A.genie_limit_of({"ai_genie_per_user_day": "x"}) == 50


def test_day_start_is_kst_midnight():
    from datetime import datetime, timezone

    # 12-16 00:30 KST = 12-15 15:30 UTC → 하루 시작 12-15 15:00 UTC
    assert A.day_start_utc(datetime(2026, 12, 15, 15, 30, tzinfo=timezone.utc)) == datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
    # 12-16 08:59 KST = 12-15 23:59 UTC → 같은 하루
    assert A.day_start_utc(datetime(2026, 12, 15, 23, 59, tzinfo=timezone.utc)) == datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
    # 12-15 23:59 KST = 12-15 14:59 UTC → 전날 시작
    assert A.day_start_utc(datetime(2026, 12, 15, 14, 59, tzinfo=timezone.utc)) == datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)


def test_quota_view_and_over_answer():
    q = A.quota_view(3, 50)
    assert q["left"] == 47 and not q["over"] and q["label"] == "오늘 Genie One 질문 3 / 50회"
    o = A.quota_view(50, 50)
    assert o["over"] and o["left"] == 0
    a = A.over_limit_answer(o)
    assert a["route"] == "genie" and a["limited"] and "하루 50회" in a["text"] and "pending" not in a
    assert a["actions"][0]["to"] == "/hub"


def test_ask_over_limit_skips_genie(monkeypatch):
    called = []

    async def quota(email):
        return A.quota_view(50, 50)

    async def ask(*a, **k):
        called.append(1)
        return {"conversation_id": "c", "response_id": "r"}

    monkeypatch.setattr(A, "genie_quota", quota)
    monkeypatch.setattr(A, "genie_ask", ask)
    bg = SimpleNamespace(add_task=lambda *a, **k: None)
    out = run(A.ask(A.AskIn(question="지난달 채널별 매출"), bg, X))
    assert out["limited"] and out["route"] == "genie" and not called


def test_ask_under_limit_counts(monkeypatch):
    counted = []

    async def quota(email):
        return A.quota_view(4, 50)

    async def ask(x, q, conv):
        return {"conversation_id": "c1234567", "response_id": "r1234567"}

    async def count(x, ids, where):
        counted.append((ids["conversation_id"], where))

    monkeypatch.setattr(A, "genie_quota", quota)
    monkeypatch.setattr(A, "genie_ask", ask)
    monkeypatch.setattr(A, "genie_count", count)
    bg = SimpleNamespace(add_task=lambda *a, **k: None)
    out = run(A.ask(A.AskIn(question="지난달 채널별 매출", where="홈"), bg, X))
    assert out["pending"]["conversation_id"] == "c1234567" and out["quota"]["used"] == 5 and counted == [("c1234567", "홈")]


def test_helper_agent_lookup_and_self_exclusion(monkeypatch):
    """도우미 = 허브 공식 에이전트 — 앱 메타에서 찾은 id 는 업무 넘기기 후보에서 빠지고, 공식일 때만 창 링크."""
    A._HELPER.update(at=0.0, v=None)

    async def helper():
        return {"id": "h1", "official": True}

    async def cards(_r, x, scope="official"):
        return {"items": [{"id": "h1", "display_name": "Agent Studio 도우미", "description": "VPN 질문", "source": "internal",
                           "example_questions": ["VPN"]},
                          {"id": "it", "display_name": "IT 헬프데스크", "description": "VPN · 노트북", "source": "internal",
                           "example_questions": ["VPN 이 끊겨요"]}]}

    from backend.modules import hub_access

    monkeypatch.setattr(A, "helper_agent", helper)
    monkeypatch.setattr(hub_access, "cards", cards)
    best = run(A.best_official(X, "VPN 이 자꾸 끊겨요"))
    assert best["id"] == "it"


def test_helper_agent_cache_and_missing_table(monkeypatch):
    A._HELPER.update(at=0.0, v=None)

    def boom():
        raise RuntimeError("no engine")

    monkeypatch.setattr(A, "get_state", boom)
    assert run(A.helper_agent()) is None
    A._HELPER.update(at=__import__("time").monotonic(), v={"id": "x", "official": False})
    assert run(A.helper_agent()) == {"id": "x", "official": False}
    A._HELPER.update(at=0.0, v=None)
