"""T190K2 UI 흐름 — 기존 코드 옮기기 6단계를 로컬 셸(vite :5762 → local_server :8762, 실제 워크스페이스)에서 별도
headless 브라우저로 끝까지 클릭. 시험 실행(서버리스)까지 기다리므로 5~10분.

  DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python apps/shell/tests/e2e/local_server.py --port 8762 --ui vite --ui-port 5762
  .venv311/bin/python apps/shell/tests/ui_v3k2_flow.py
Screens → deck/screens/v3-k2/*.png
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("AS_K2_UI", "http://127.0.0.1:5762")
SRC = "/Workspace/Users/me@example.com/zz-t190k-migrate-src"
OUT_DIR = "/Workspace/Users/me@example.com/zz-t190k2-migrated-ui"
SHOTS = Path(__file__).resolve().parents[3] / "deck" / "screens" / "v3-k2"


def step(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:6.1f}s] {msg}", flush=True)


def shot(page, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def main(skip_test: bool = False):
    errors: list[str] = []
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_page(viewport={"width": 1440, "height": 1000})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
        page.goto(f"{BASE}/create/code/migrate?project=zz-test")
        expect(page.get_by_role("heading", name="기존 코드 옮기기")).to_be_visible(timeout=30_000)
        page.get_by_placeholder("/Workspace/Users/me@company.com/cs-agents").fill(SRC)
        shot(page, "1-source")
        page.get_by_role("button", name="에이전트 찾기", exact=True).click()
        expect(page.get_by_text("저장소에서 찾은 에이전트")).to_be_visible(timeout=60_000)
        expect(page.locator("tr.mig-ag")).to_have_count(2)
        page.wait_for_timeout(6000)  # 계획(고르기 API) 불러오기
        shot(page, "2-found")
        step("찾음 — 2개")
        page.get_by_role("button", name="옮길 계획 만들기", exact=True).click()
        sel = page.get_by_label("google_search 바꿀 도구")
        expect(sel).to_be_visible(timeout=60_000)
        v = sel.input_value()
        step(f"웹 검색 교체 기본값 = {v}")
        assert v == "mcp:system.ai.web_search", v
        expect(page.get_by_text("cs_router/tests/cs_router.evalset.json")).to_be_visible()
        page.get_by_label("refund_policy 바꿀 도구").select_option("later")
        shot(page, "3-plan")
        page.get_by_role("button", name="에이전트 2개 옮기기").click()
        expect(page.get_by_text("옮기기", exact=True).first).to_be_visible()
        page.wait_for_timeout(3000)
        shot(page, "4-running")
        expect(page.get_by_role("button", name="바꿀 코드 보기")).to_be_enabled(timeout=240_000)  # T190K3 이름 바뀜
        n_ok = page.locator(".mig-row").filter(has_text="끝").count()
        step(f"옮기기 끝 — 끝난 줄 {n_ok}")
        shot(page, "4-done")
        page.get_by_role("button", name="바꿀 코드 보기").click()
        page.get_by_role("button", name="남은 2개 모두 확인").click()  # T190K3 — 확인한 에이전트만 저장
        expect(page.locator(".mig-review")).to_contain_text("확인함", timeout=30_000)
        page.get_by_placeholder("/Workspace/Users/me@company.com/agents").fill(OUT_DIR)
        page.locator(".mig-ws").get_by_role("button").click()
        expect(page.locator(".mig-ws a.tp-link").first).to_be_visible(timeout=60_000)
        expect(page.locator(".mig-git")).to_contain_text("Git 폴더가 아닙니다", timeout=30_000)
        assert "/zip" in (page.locator(".mig-zip a.btn").get_attribute("href") or "")
        shot(page, "5-dest")
        step("저장 · zip 링크 · Git 안내 확인")
        page.get_by_role("button", name="확인으로").click()
        expect(page.locator(".mig-try")).to_be_visible()
        shot(page, "6-check-before")
        if not skip_test:
            page.locator(".mig-try").get_by_role("button", name="시험 실행").click()
            page.wait_for_timeout(4000)
            step("시험 실행 시작")
            t1 = time.time()
            while time.time() - t1 < 900:
                txt = page.locator(".mig-try").inner_text()
                if "실행 중" not in txt and ("통과" in txt or "실패" in txt):
                    break
                page.wait_for_timeout(15_000)
            step(f"시험 끝 — {round(time.time() - t1)}초")
            shot(page, "6-check-tested")
        page.locator(".mig-drafts").get_by_role("button", name="초안으로 등록").click()
        expect(page.locator(".mig-drafts").get_by_role("button", name="구성 보기").first).to_be_visible(timeout=120_000)
        shot(page, "6-check-registered")
        step("초안 등록 — " + page.locator(".mig-drafts").inner_text()[:400].replace("\n", " / "))
        page.locator(".mig-drafts").get_by_role("button", name="구성 보기").first.click()
        page.wait_for_url("**/agents/**/build", timeout=30_000)
        page.wait_for_timeout(4000)
        shot(page, "7-draft-build")
        step(f"구성 탭 열림 — {page.url}")
        b.close()
    step(f"콘솔 오류 {len(errors)}: {errors[:5]}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main(skip_test="--skip-test" in sys.argv))
