"""T190K3 UI 흐름 — 기존 코드 옮기기 6단계(원래 기능표 · 옮기기 모델 · 세션 · 기억 · 비밀 값 · 평가 변환 미리보기 ·
바꿀 코드 차이 → 확인 뒤 저장 · 시험 실행 · 초안 등록)를 로컬 셸(vite :5763 → :8763, 실제 워크스페이스)에서 headless 로 끝까지.

  DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python apps/shell/tests/e2e/local_server.py --port 8763 --ui vite --ui-port 5763
  .venv311/bin/python apps/shell/tests/ui_v3k3_flow.py [--skip-test]
Screens → deck/screens/v3-k3/*.png
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("AS_K3_UI", "http://127.0.0.1:5763")
SRC = "/Workspace/Users/me@example.com/zz-t190k-migrate-src"
OUT_DIR = "/Workspace/Users/me@example.com/zz-t190k3-migrated-ui"
SHOTS = Path(__file__).resolve().parents[3] / "deck" / "screens" / "v3-k3"


def step(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:6.1f}s] {msg}", flush=True)


def shot(page, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def pick_option(sel, contains: str) -> str:
    expect(sel.locator("option", has_text=contains).first).to_be_attached(timeout=60_000)
    v = next(o.get_attribute("value") for o in sel.locator("option").all() if contains in (o.text_content() or ""))
    sel.select_option(v)
    return v


def main(skip_test: bool = False):
    errors: list[str] = []
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
        page.goto(f"{BASE}/create/code/migrate?project=zz-test")
        expect(page.get_by_role("heading", name="기존 코드 옮기기")).to_be_visible(timeout=30_000)
        page.get_by_placeholder("/Workspace/Users/me@company.com/cs-agents").fill(SRC)
        page.get_by_role("button", name="에이전트 찾기", exact=True).click()
        expect(page.get_by_text("저장소에서 찾은 에이전트")).to_be_visible(timeout=60_000)
        feat = page.locator(".mig-feat")
        expect(feat).to_contain_text("원래 쓰던 기능이 여기서 되나")
        for label in ("모델 호출", "대화 세션", "장기 기억", "웹 검색", "비밀 값 · 인증", "평가 세트"):
            expect(feat).to_contain_text(label)
        llm = page.get_by_label("옮기기에 쓸 모델")
        v = pick_option(llm, "claude_haiku")
        step(f"찾음 — 기능표 {page.locator('.mig-feat-row').count()}줄 · 옮기기 모델 {v}")
        shot(page, "2-found-features")
        assert "Vertex" not in feat.inner_text() and "Google" not in feat.inner_text()

        page.get_by_role("button", name="옮길 계획 만들기", exact=True).click()
        expect(page.get_by_label("google_search 바꿀 도구")).to_be_visible(timeout=60_000)
        expect(page.get_by_label("옮긴 에이전트가 쓸 모델")).to_be_visible()
        mem = page.get_by_label("장기 기억")
        mem.select_option("managed")
        pick_option(page.get_by_label("기억 저장소"), "zz-test")
        expect(page.get_by_label("CRM_API_KEY 처리")).to_have_value("secret")
        expect(page.get_by_label("GOOGLE_API_KEY 처리")).to_have_value("drop")
        page.get_by_label("CRM_API_KEY 시크릿 범위").fill("zz-t190k3")
        rows = page.locator(".mig-ev-row")
        expect(rows).to_have_count(3)
        rows.nth(2).click()  # 셋째 행 빼기
        page.get_by_role("button", name="들어 있기만").click()
        expect(page.locator(".mig-scorer")).to_contain_text("all(any(same(g, w) for g in got) for w in want)")
        expect(page.locator(".mig-ev")).to_contain_text("2 / 3행 고름")
        shot(page, "3-plan-cs")
        page.locator("button.chip", has_text="faq_bot").click()
        page.get_by_label("대화 세션").select_option("managed")
        pick_option(page.get_by_label("세션 저장소"), "agent-studio")
        shot(page, "3-plan-faq")
        step("계획 — 기억 관리형 · 시크릿 범위 · 평가 2행 · 들어 있기만 · faq 세션 관리형")

        page.get_by_role("button", name="에이전트 2개 옮기기").click()
        try:
            expect(page.get_by_role("button", name="바꿀 코드 보기")).to_be_enabled(timeout=300_000)
        except AssertionError:
            shot(page, "x-run-failed")
            print(page.locator(".stack").first.inner_text()[:1500])
            raise
        shot(page, "4-done")
        step("옮기기 끝 — " + page.locator(".mig-row").first.inner_text().replace("\n", " "))
        page.get_by_role("button", name="바꿀 코드 보기").click()

        expect(page.locator(".mig-diff")).to_be_visible()
        expect(page.locator(".mig-diff-h")).to_contain_text("cs_router/agent.py → agent.py")
        expect(page.locator(".mig-ws").get_by_role("button")).to_be_disabled()
        shot(page, "5-diff-agent")
        page.locator(".mig-diff-file", has_text="app.yaml").click()
        expect(page.locator(".mig-diff-view")).to_contain_text("valueFrom: crm-api-key")
        shot(page, "5-diff-app-yaml")
        page.locator(".mig-diff-file", has_text="requirements.txt").click()
        shot(page, "5-diff-req")
        page.get_by_role("button", name="남은 2개 모두 확인").click()
        expect(page.locator(".mig-review")).to_contain_text("확인함", timeout=30_000)
        page.get_by_placeholder("/Workspace/Users/me@company.com/agents").fill(OUT_DIR)
        page.locator(".mig-ws").get_by_role("button", name="확인한 2개 저장").click()
        expect(page.locator(".mig-ws a.tp-link").first).to_be_visible(timeout=60_000)
        shot(page, "5-saved")
        step("차이 확인 → 저장")
        page.get_by_role("button", name="확인으로").click()
        expect(page.locator(".mig-try")).to_be_visible()
        if not skip_test:
            page.locator(".mig-try").get_by_role("button", name="시험 실행").click()
            page.wait_for_timeout(4000)
            t1 = time.time()
            while time.time() - t1 < 900:
                txt = page.locator(".mig-try").inner_text()
                if "실행 중" not in txt and ("통과" in txt or "실패" in txt or "여기서 실행 못 함" in txt):
                    break
                page.wait_for_timeout(15_000)
            step(f"시험 끝 — {round(time.time() - t1)}초 · " + page.locator(".mig-try").inner_text()[:300].replace("\n", " / "))
            shot(page, "6-tested")
        page.locator(".mig-drafts").get_by_role("button", name="초안으로 등록").click()
        expect(page.locator(".mig-drafts").get_by_role("button", name="구성 보기").first).to_be_visible(timeout=120_000)
        shot(page, "6-registered")
        step("초안 등록 — " + page.locator(".mig-drafts").inner_text()[:300].replace("\n", " / "))
        page.locator(".mig-drafts").get_by_role("button", name="구성 보기").first.click()
        page.wait_for_url("**/agents/**/build", timeout=30_000)
        page.wait_for_timeout(4000)
        shot(page, "7-draft-build")
        b.close()
    step(f"콘솔 오류 {len(errors)}: {errors[:5]}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main(skip_test="--skip-test" in sys.argv))
