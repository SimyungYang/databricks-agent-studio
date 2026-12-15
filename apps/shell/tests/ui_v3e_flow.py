"""T190E UI 흐름 — 로컬 셸(vite :5173 → localenv :8000, 실제 워크스페이스)을 별도 headless 브라우저로 끝까지 클릭.

  .venv311/bin/python apps/shell/tests/ui_v3e_flow.py   (localenv.py · vite dev 가 떠 있어야 함)
Screens → deck/screens/v3-e/*.png
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = "http://localhost:5173"
API = "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parents[3] / "deck" / "screens" / "v3-e"
AGENT = "01a25f58-31e2-75bd-b877-783e45f09b51"  # zz-test 「연차 e2e」 초안 (스킬 e2e 가 만든 것)
CONN = "agt_zz_test_zz_v3e_meteo"
STAMP = time.strftime("%H%M%S")


def get(path):
    with urllib.request.urlopen(API + path, timeout=300) as r:
        return json.loads(r.read())


def shot(page, name):
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=False)


def step(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:6.1f}s] {msg}", flush=True)


def main():
    sid = next(i["id"] for i in get("/api/skills?project=zz-test")["items"] if i["name"] == "zz-leave-e2e" and i["id"])
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1440, "height": 900})
        errs = []
        page.on("console", lambda m: m.type == "error" and "favicon" not in m.text and errs.append(m.text))
        page.set_default_timeout(120_000)
        expect.set_options(timeout=120_000)

        # 1 스킬 목록 — 카드 · 분류 · 표 · 인증 대기 탭
        page.goto(f"{BASE}/skills")
        expect(page.get_by_text("담당자 연결 안내").first).to_be_visible()
        step("skills list cards")
        shot(page, "01-skills-cards")
        page.get_by_role("button", name="표", exact=True).click()
        expect(page.locator("table.tbl")).to_be_visible()
        page.locator(".sk-cat", has_text="응답 품질").click()
        expect(page.locator("table.tbl tbody tr").first).to_be_visible()
        shot(page, "02-skills-table-category")
        page.get_by_role("tab", name="인증 대기(전체)").click()
        page.wait_for_timeout(1500)
        step("skills table · category · review tab")

        # 2 표준 스킬 상세 — 개요 · 내용
        page.goto(f"{BASE}/skills/std/escalation-guide/overview")
        expect(page.get_by_role("heading", name="언제 쓰나")).to_be_visible()
        expect(page.get_by_text("담당자 연결 안내").first).to_be_visible()
        shot(page, "03-skill-std-overview")
        page.get_by_role("tab", name="내용", exact=True).click()
        expect(page.get_by_text("SKILL.md").first).to_be_visible()
        step("standard skill overview · content")

        # 3 과제 스킬 상세 — 탭 전부 + 에이전트에 붙이기
        for tab in ("overview", "test", "uses", "versions", "settings", "audit"):
            page.goto(f"{BASE}/skills/{sid}/{tab}")
            page.wait_for_load_state("networkidle")
            expect(page.locator("[role=tabpanel]")).to_be_visible()
            shot(page, f"04-skill-{tab}")
        expect(page.get_by_text("게시 완료").first).to_be_visible()
        page.get_by_role("button", name="에이전트에 붙이기").first.click()
        dlg = page.get_by_role("dialog")
        row = dlg.locator(".att-row", has_text="연차 e2e").first
        expect(row).to_be_visible()
        if row.get_by_role("button", name="붙이기").count():
            row.get_by_role("button", name="붙이기").click()
        expect(row.get_by_text("붙음")).to_be_visible()
        shot(page, "05-skill-attach")
        dlg.get_by_role("button", name="닫기").last.click()
        step("project skill tabs · attach to agent")

        # 4 연결 목록 → HTTP 연결 상세 · 시험 · 함수 도구 만들기
        page.goto(f"{BASE}/connections")
        expect(page.get_by_text("날씨 API (시험)")).to_be_visible()
        shot(page, "06-connections")
        page.get_by_text("날씨 API (시험)").click()
        expect(page.get_by_role("heading", name="날씨 API (시험)")).to_be_visible()
        shot(page, "07-conn-overview")
        page.get_by_role("tab", name="시험", exact=True).click()
        page.get_by_placeholder("latitude=37.57&longitude=126.98").fill("latitude=37.57&longitude=126.98&current=temperature_2m")
        page.get_by_role("button", name="내 권한으로 불러 보기").click()
        expect(page.get_by_text("성공 — 200")).to_be_visible()
        shot(page, "08-conn-test")
        step("connection list · detail · test (http_request)")
        page.locator("[role=tab]", has_text="기능").first.click()
        fn = f"zz_ui_weather_{STAMP}"
        page.get_by_label("함수 이름").fill(fn)
        page.get_by_label("하는 일").fill("좌표의 지금 기온 (화면 시험)")
        page.get_by_label("매개변수").fill("latitude, longitude")
        page.get_by_role("button", name="함수 도구 만들기").click()
        expect(page.locator("td.name", has_text=fn)).to_be_visible()
        shot(page, "09-conn-http-function")
        step(f"http function {fn} made from the screen")

        # 5 새 연결 마법사 — MCP (deepwiki, 인증 없음) → 시험 호출 → 기능 → 허용 범위 → 등록
        page.goto(f"{BASE}/connections/new")
        page.locator(".kind-card", has_text="MCP 서버").click()
        page.get_by_role("button", name="다음").click()
        page.get_by_label("연결 주소").fill("https://mcp.deepwiki.com/mcp")
        page.get_by_role("button", name="다음").click()
        page.get_by_role("button", name="시험 호출").click()
        expect(page.get_by_text("시험 호출 성공")).to_be_visible()
        shot(page, "10-new-probe")
        page.get_by_role("button", name="다음").click()
        expect(page.get_by_text("ask_wiki_question")).to_be_visible()
        shot(page, "11-new-tools")
        page.get_by_role("button", name="다음").click()
        page.get_by_label("소속 과제").select_option("zz-test")
        page.get_by_label("연결 이름").fill(f"zz_ui_wiki_{STAMP}")
        page.get_by_label("보일 이름").fill("공개 위키 (화면 시험)")
        shot(page, "12-new-scope")
        page.get_by_role("button", name="등록", exact=True).click()
        expect(page.get_by_role("heading", name="공개 위키 (화면 시험)")).to_be_visible()
        page.locator("[role=tab]", has_text="기능").first.click()
        expect(page.get_by_text("read_wiki_structure")).to_be_visible()
        shot(page, "13-new-mcp-detail-tools")
        step("new MCP connection wizard → registered → tools via Unity AI Gateway")

        # 6 도구 추가 창 — 4탭, MCP 기능 고르기 → 붙이기 · UC 함수 붙이기
        page.goto(f"{BASE}/connections/add-to/{AGENT}")
        dlg = page.get_by_role("dialog")
        expect(dlg.get_by_text("도구 추가")).to_be_visible()
        expect(dlg.locator(".att-row").first).to_be_visible()
        shot(page, "14-picker-mcp")
        dlg.locator("nav button", has_text="UC 함수").click()
        r = dlg.locator(".att-row", has_text=fn)
        expect(r).to_be_visible()
        r.get_by_role("button", name="붙이기").click()
        expect(r.get_by_text("붙임")).to_be_visible()
        dlg.locator("nav button", has_text="MCP 서버").click()
        r = dlg.locator(".att-row", has_text="공개 위키 (화면 시험)")
        if not r.count():
            r = dlg.locator(".att-row", has_text=f"zz_ui_wiki_{STAMP}")
        r.get_by_role("button", name="기능 고르기").click()
        expect(dlg.get_by_text("ask_wiki_question")).to_be_visible()
        dlg.locator(".att-sub").get_by_role("button", name="붙이기").click()
        expect(r.get_by_text("붙임")).to_be_visible()
        dlg.locator("nav button", has_text="HTTP 연결").click()
        expect(dlg.locator(".att-row").first).to_be_visible()
        dlg.locator("nav button", has_text="에이전트").click()
        expect(dlg.locator(".att-row").first).to_be_visible()
        shot(page, "15-picker-agents")
        step("tool picker: fn + mcp attached, http · agent tabs listed")

        b.close()
    spec = get(f"/api/pick/agents?project=zz-test")
    a = next(x for x in spec["items"] if x["id"] == AGENT)
    step(f"agent draft tools now: {a['tools']} skills: {a['skills']}")
    assert any(fn in (t or "") for t in a["tools"]), a["tools"]
    if errs:
        print("console errors:", errs[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
