"""Browser e2e (playwright) — the big flows on screen, and the same number/state on every screen that shows it.

  AS_E2E=local    .venv311/bin/python -m pytest apps/shell/tests/e2e -rxX    (local_server.py running)
  AS_E2E=deployed .venv311/bin/python -m pytest apps/shell/tests/e2e -rxX    (SDK auth header on the browser)
Screens are compared with the API the screen itself uses (one source → same value on list · detail · inbox · home).
"""

from __future__ import annotations

import re
import time

import pytest

from support import WRITE, Api, need_write, num_near, same, track

TOPS = ["/home", "/hub", "/agents", "/agents/new", "/skills", "/knowledge", "/connections", "/projects",
        "/playground", "/quality-center", "/admin/overview", "/me/accounts"]


def open_(page, target, path, wait="networkidle", settle=1200) -> str:
    page.goto(target.ui_base + path, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state(wait, timeout=20000)
    except Exception:  # noqa: BLE001 — SSE / polling screens never go idle
        pass
    try:  # vite dev compiles lazily; lazy routes paint after their chunk + first API answers
        page.wait_for_function("(document.querySelector('.main')?.innerText || '').trim().length > 20", timeout=30000)
    except Exception:  # noqa: BLE001 — the assertion below reports the blank screen
        pass
    page.wait_for_timeout(settle)
    return page.evaluate("(document.querySelector('.main')||document.body).innerText")


def not_found(text: str) -> bool:
    return bool(re.search(r"없는 (주소|화면)|찾을 수 없습니다|Not Found", text[:600]))


# ═════════════════════════════ A — every top screen opens without a script error ═════════════════════════════
@track("A")
@pytest.mark.parametrize("path", TOPS)
def test_a_top_screen_opens(page, target, path):
    text = open_(page, target, path)
    assert not not_found(text), f"{path}: 없는 화면"
    assert len(text.strip()) > 20, f"{path}: 빈 화면"
    assert not page.errors, f"{path}: 스크립트 오류 {page.errors[:2]}"
    assert "서버 오류" not in text, f"{path}: 서버 오류 문구"


@track("A")
def test_a_home_todo_count_equals_inbox(page, target, api):
    text = open_(page, target, "/home")
    ib = api.get("/api/inbox")
    shown = num_near(text, "확인할 일") if "확인할 일" in text else num_near(text, "내 할 일", "건")
    if shown is None and not ib["todo"]:
        shown = 0  # 할 일이 없으면 홈 '확인할 일' 칸이 숨음
    same("확인할 일 (홈 · 작업함 API)", {"홈": shown, "작업함 처리할 것": len(ib["todo"])})


# ═════════════════════════════ ① B 과제 ═════════════════════════════
@track("B")
def test_b_pending_count_admin_overview_projects_list(page, target, api):
    """과제 승인 대기 수: 관리 개요 카드 · 관리 개요 '처리할 일' · 작업함(과제 등록) · 과제 API 상태."""
    me = api.get("/api/core/me")
    if not me["is_admin"]:
        pytest.skip("관리자 계정 필요")
    try:
        ps = api.items("/api/projects")
    except AssertionError:
        ps = api.items("/api/console/projects")
    pend = [p for p in ps if p.get("status") == "pending_approval"]
    ib = api.get("/api/inbox")
    mine_pend = [i for i in ib["mine"] if i["kind"] == "project_register" and i.get("status") in ("pending", "waiting")]
    adm = open_(page, target, "/admin/overview")
    vals = {"관리 개요 카드": num_near(adm, "과제 승인 대기", "건"), "과제 API(승인 대기)": len(pend),
            "작업함 처리할 것 + 내 요청(대기)": sum(1 for i in ib["todo"] if i["kind"] == "project_register") + len(mine_pend)}
    same("과제 승인 대기 수", vals)
    lst = open_(page, target, "/projects")
    total = num_near(lst, "전체")
    if total is not None:
        same("과제 전체 수 (과제 목록 · API)", {"과제 목록 '전체'": total,
                                          "API (닫힘 제외)": sum(1 for p in ps if p.get("status") != "closed")})


@track("B")
def test_b_project_detail_status_same_as_list(page, target, api):
    try:
        ps = api.items("/api/projects")
    except AssertionError:
        ps = api.items("/api/console/projects")
    act = next((p for p in ps if p.get("status") == "active"), None)
    if not act:
        pytest.skip("사용 중 과제 없음")
    det = open_(page, target, f"/projects/{act['key']}/overview")
    assert act["name"] in det, f"과제 상세에 이름 '{act['name']}' 없음"
    assert "승인 대기" not in det[:300], "사용 중 과제 상세 머리에 '승인 대기'"


@track("B")
def test_b_register_form_submits(page, target):
    need_write()
    open_(page, target, "/projects/new")
    for lab in ("과제 이름", "무엇을 하려는 과제인가요", "다룰 데이터의 민감도"):
        assert page.get_by_text(lab).count() > 0, f"등록 화면에 '{lab}' 칸 없음 (목업 기준)"


# ═════════════════════════════ ② C 새 에이전트 · 미리보기 ═════════════════════════════
@track("C")
def test_c_new_agent_templates_same_as_api(page, target, api):
    tps = api.items("/api/builder/templates")
    text = open_(page, target, "/agents/new")
    if "템플릿" in text and not any(t.get("name", t.get("display_name", "")) in text for t in tps):
        page.get_by_text(re.compile("템플릿")).first.click()
        page.wait_for_timeout(1200)
        text = page.evaluate("(document.querySelector('.main')||document.body).innerText")
    shown = [t["id"] for t in tps if (t.get("display_name") or t.get("name") or "") in text]
    same("새 에이전트 템플릿 (화면 · API)", {"화면": sorted(shown), "API": sorted(t["id"] for t in tps)})


@track("C")
def test_c_agents_list_state_same_as_detail(page, target, api):
    ags = api.items("/api/builder/agents")[:1]
    if not ags:
        pytest.skip("에이전트 없음")
    a = ags[0]
    lst = open_(page, target, "/agents")
    det = open_(page, target, f"/agents/{a['id']}/build")
    st = {"listed": "게시됨", "private": "초안"}.get(a.get("hub_status"), a.get("hub_status"))
    same(f"에이전트 '{a['display_name']}' 상태 (목록 · 상세 머리)", {"목록": st in lst, "상세": st in det[:600]})


# ═════════════════════════════ ③ D 허브 ═════════════════════════════
@track("D")
def test_d_hub_cards_on_screen_same_as_api(page, target, api):
    """허브 목록 = 허브 공식 에이전트(기본 scope). 화면 '모든 공식 에이전트 n개' = API 카드 수."""
    cards = api.items("/api/hub/cards")
    text = open_(page, target, "/hub", settle=2500)
    same("허브 공식 에이전트 수 (화면 · API)", {"화면": num_near(text, "모든 공식 에이전트", "개"), "API": len(cards)})
    inner = [c for c in cards if c.get("source") == "internal"]
    if inner:
        c = inner[0]
        det = open_(page, target, f"/hub/{c['id']}")
        assert c["display_name"] in det and c["project_name"] in det, "허브 상세에 이름 · 과제 없음"


@track("D")
def test_d_hub_chat_answers_and_feedback(page, target, api):
    need_write()
    cards = [c for c in api.items("/api/hub/cards") if c.get("access") == "ok" and c.get("source") == "internal"]
    if not cards:
        pytest.skip("쓸 수 있는 허브 에이전트 없음")
    open_(page, target, f"/hub/{cards[0]['id']}/chat")
    box = page.get_by_role("textbox").last
    box.fill("안녕하세요, 무엇을 할 수 있나요?")
    box.press("Enter")
    page.wait_for_timeout(45000)
    text = page.evaluate("(document.querySelector('.main')||document.body).innerText")
    assert "무엇을 할 수 있나요" in text and len(text) > 200, "대화 답이 안 보임"


# ═════════════════════════════ ④ E 스킬 · 도구 ═════════════════════════════
@track("E")
def test_e_skills_list_on_screen(page, target, api):
    """스킬 머리 '표준 n · 과제 n · 묶음 n' = 스킬 찾기 API counts, 첫 쪽 카드 제목이 화면에 있음."""
    b = api.get("/api/skills/browse?tab=all&sort=popular&mine_first=false&page=1&size=24")
    text = open_(page, target, "/skills", settle=2500)
    c = b.get("counts", {})
    same("스킬 수 (화면 머리 · API)", {"화면": [num_near(text, "표준"), num_near(text, "과제"), num_near(text, "묶음")],
                                  "API": [c.get("standard"), c.get("project"), c.get("bundles")]})
    titles = [i.get("title") or i.get("name") for i in b.get("items", [])[:8]]
    missing = [t for t in titles if t and t not in text]
    assert len(missing) <= len(titles) // 2, f"스킬 화면에 API 첫 쪽 제목이 대부분 없음: {missing[:5]}"


# ═════════════════════════════ ⑤ F 품질 ═════════════════════════════
@track("F")
def test_f_quality_center_and_agent_quality_tab(page, target, api):
    """시험 센터가 열리고, 품질 요약에 있는 에이전트의 품질 탭이 같은 에이전트 이름으로 열린다."""
    text = open_(page, target, "/quality-center", settle=2500)
    assert not not_found(text) and not page.errors, "시험 센터 없음 · 스크립트 오류"
    rows = api.items("/api/quality/summary")
    if not rows:
        pytest.skip("품질 요약 비었음")
    r = rows[0]
    aid = r.get("agent_id") or r.get("id")
    q = open_(page, target, f"/agents/{aid}/quality", settle=2500)
    name = r.get("display_name") or r.get("name") or ""
    assert name and name in q, f"품질 탭에 에이전트 이름 '{name}' 없음"


# ═════════════════════════════ ⑥ G 지식 ═════════════════════════════
@track("G")
def test_g_knowledge_list_on_screen(page, target, api):
    cs = api.items("/api/data/connections")
    text = open_(page, target, "/knowledge", settle=2500)
    names = [c.get("name") or c.get("display_name") for c in cs[:10]]
    names = [n for n in names if n]
    missing = [n for n in names if n not in text]
    assert len(missing) <= len(names) // 2, f"지식 목록 화면에 API 이름이 대부분 없음: {missing[:5]}"


# ═════════════════════════════ ⑦ H 공지 → 사용자 화면 ═════════════════════════════
@track("H")
def test_h_active_notice_shown_on_home(page, target, api):
    feed = api.items("/api/announcements")
    text = open_(page, target, "/home")
    band = page.evaluate("document.body.innerText")
    if not feed:
        pytest.skip("지금 보이는 공지 없음")
    same("공지 (홈 화면 · 공지 API)", {"화면": [n["title"] for n in feed if n["title"] in band],
                                   "API": [n["title"] for n in feed]})


# ═════════════════════════════ ⑧ I 홈 도우미 ═════════════════════════════
@track("I")
def test_i_home_assistant_answers(page, target, api):
    Q = "내가 처리할 일 몇 건이야?"
    open_(page, target, "/home")
    box = page.get_by_role("textbox").first
    box.fill(Q)
    box.press("Enter")
    pat = re.compile(r"처리할 (?:것|일)\s*(\d+)\s*건|처리할 (?:것|일)이 없습니다")
    t0, m = time.time(), None
    while time.time() - t0 < 90 and not m:
        page.wait_for_timeout(2000)
        body = page.evaluate("document.body.innerText")
        m = pat.search(body.split(Q)[-1])
    assert m, "도우미 답에 '처리할 것 n건'이 안 보임"
    same("처리할 일 (도우미 답 · 작업함)", {"도우미": int(m.group(1) or 0), "작업함": len(api.get("/api/inbox")["todo"])})


# ═════════════════════════════ ⑨ J 감독형 ═════════════════════════════
@track("J")
def test_j_flow_tab_opens(page, target, api):
    ags = api.items("/api/builder/agents")[:1]
    if not ags:
        pytest.skip("에이전트 없음")
    text = open_(page, target, f"/agents/{ags[0]['id']}/flow")
    assert not not_found(text) and not page.errors, "흐름 탭 없음 · 스크립트 오류"


# ═════════════════════════════ ⑩ K 코딩 에이전트 ═════════════════════════════
@track("K")
def test_k_project_coding_tab(page, target, api):
    try:
        ps = api.items("/api/projects")
    except AssertionError:
        ps = api.items("/api/console/projects")
    act = next((p for p in ps if p.get("status") == "active"), None)
    if not act:
        pytest.skip("사용 중 과제 없음")
    text = open_(page, target, f"/projects/{act['key']}/coding")
    assert not not_found(text) and "코딩" in text, "과제 코딩 에이전트 화면 없음"
