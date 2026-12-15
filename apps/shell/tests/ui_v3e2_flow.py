"""T190E2 UI 흐름 — 스킬 가져오기(붙여 넣기 · Git) → 올리기 → 바로 시험 → 사용 지표, 함수 편집기 시험 → 만들기,
연결 설정 · 개요 지표, 새 연결 '인증 없음' 규칙. 로컬 셸(vite :5752 → :8752, 실제 워크스페이스)을 headless 브라우저로.

  AS_DASH_SCHEMA=agt_zz_test DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python apps/shell/tests/e2e/local_server.py \\
      --port 8752 --ui vite --ui-port 5752
  .venv311/bin/python apps/shell/tests/ui_v3e2_flow.py
Screens → deck/screens/v3-e2/*.png
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("AS_E2_UI", "http://127.0.0.1:5752")
OUT = Path(__file__).resolve().parents[3] / "deck" / "screens" / "v3-e2"
STAMP = time.strftime("%H%M%S")
CONN = "agt_zz_test_zz_v3e_meteo"
MD = """---
name: zz-e2-ui-tone
description: 사내 공지 말투를 존댓말 · 짧은 문장으로 고칠 때 쓴다 (예 "이 공지 말투 고쳐 줘")
---
# 말투 고치기

1. 문장마다 존댓말(-습니다)로 맞춘다
2. 고친 글 맨 앞에 [말투 고침] 을 붙인다
"""


def shot(page, name):
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)


def step(msg, t0=[time.time()]):
    print(f"[{time.time() - t0[0]:6.1f}s] {msg}", flush=True)


def main():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1440, "height": 900})
        errs: list[str] = []
        page.on("console", lambda m: m.type == "error" and "favicon" not in m.text and errs.append(m.text))
        page.set_default_timeout(180_000)
        expect.set_options(timeout=180_000)

        # 1 스킬 목록 → 가져오기 → SKILL.md 붙여 넣기 → 찾기 → 검사 → 올리기
        page.goto(f"{BASE}/skills")
        expect(page.get_by_text("담당자 연결 안내").first).to_be_visible()  # L-07: 작업 트리 목록이 비지 않음
        expect(page.get_by_role("tab", name="인증 대기(전체)")).to_be_visible()  # L-14 라벨
        step("skills list shows items")
        page.get_by_role("button", name="스킬 가져오기").click()
        expect(page.get_by_role("heading", name="스킬 가져오기")).to_be_visible()
        shot(page, "01-import-start")
        page.get_by_role("button", name="SKILL.md 하나").click()
        page.get_by_label("SKILL.md 내용").fill(MD)
        page.get_by_role("button", name="SKILL.md 찾기").click()
        expect(page.get_by_text("찾은 1개")).to_be_visible()
        page.get_by_role("button", name="고른 1개 검사").click()
        expect(page.get_by_role("columnheader", name="판정")).to_be_visible()
        page.get_by_label("올릴 과제").select_option("zz-test")
        page.wait_for_timeout(300)
        if page.get_by_role("button", name="고른 1개 검사").count():  # 과제를 바꾸면 다시 검사
            page.get_by_role("button", name="고른 1개 검사").click()
            expect(page.get_by_role("columnheader", name="판정")).to_be_visible()
        if page.get_by_text("초안 덮어쓰기").count():
            page.get_by_text("초안 덮어쓰기").click()
        shot(page, "02-import-checked")
        step("import checked")
        page.get_by_role("button", name="1개 올리기").click()
        expect(page.get_by_text("개를 올렸습니다")).to_be_visible()
        shot(page, "03-import-done")
        step("import uploaded")

        # 2 바로 시험 — 스킬 켬 · 끔 나란히
        page.get_by_role("button", name="바로 시험").first.click()
        page.get_by_label("시험 질문").fill("이 공지 말투 고쳐 줘: 내일 회의 10시임. 늦지 마셈.")
        page.get_by_role("button", name="실행", exact=True).click()
        expect(page.get_by_text("스킬 켬", exact=True)).to_be_visible()
        expect(page.get_by_text("스킬 끔", exact=True)).to_be_visible()
        loaded = page.get_by_text("스킬을 불러 씀").count() > 0
        shot(page, "04-skill-try")
        step(f"try done — loaded={loaded}")

        # 3 사용 지표 탭
        page.get_by_role("tab", name="사용 지표").or_(page.get_by_role("link", name="사용 지표")).first.click()
        page.wait_for_timeout(500)
        expect(page.get_by_text("쓰는 에이전트").or_(page.get_by_text("집계 준비 중")).first).to_be_visible()
        shot(page, "05-skill-metrics")
        step("metrics tab")

        # 4 Git 저장소 찾기 · 검사 (올리지 않음)
        page.goto(f"{BASE}/skills/import")
        page.get_by_label("저장소 주소").fill("https://github.com/anthropics/skills")
        page.get_by_label("찾을 폴더").fill("skills")
        page.get_by_role("button", name="SKILL.md 찾기").click()
        expect(page.get_by_text("github.com/anthropics/skills")).to_be_visible()
        page.get_by_role("button", name="검사", exact=False).filter(has_text="검사").first.click()
        expect(page.get_by_role("columnheader", name="판정")).to_be_visible()
        shot(page, "06-import-git-checked")
        step("git scan + check")

        # 5 함수 편집기 — 시험 호출 → 만들기
        page.goto(f"{BASE}/connections")
        page.get_by_role("button", name="새 함수 도구").click()
        page.get_by_label("과제").select_option("zz-test")
        page.get_by_label("함수 이름").fill(f"zz_e2_ui_{STAMP}")
        page.get_by_label("함수 설명").fill("금액에 부가세 10%를 더한 값")
        page.get_by_label("입력 1 이름").fill("amount")
        page.get_by_label("입력 1 형식").select_option("DOUBLE")
        page.get_by_label("돌려주는 형식").select_option("DOUBLE")
        page.get_by_label("함수 본문").fill("round(amount * 1.1, 2)")
        page.get_by_label("시험 값 amount").fill("100")
        page.get_by_role("button", name="시험 호출").click()
        expect(page.get_by_text("110.0")).to_be_visible()
        shot(page, "07-fn-try")
        page.get_by_role("button", name="과제 스키마에 만들기").click()
        expect(page.get_by_role("button", name="고쳐서 저장")).to_be_visible()
        shot(page, "08-fn-saved")
        step("function created")

        # 6 연결 — 개요 지표 · 설정
        page.goto(f"{BASE}/connections/uc/{CONN}/overview")
        expect(page.get_by_text("사용 · 상태 (30일)")).to_be_visible()
        page.wait_for_timeout(2500)
        shot(page, "09-conn-overview-metrics")
        page.goto(f"{BASE}/connections/uc/{CONN}/settings")
        expect(page.get_by_text("공개 범위").first).to_be_visible()
        shot(page, "10-conn-settings")
        step("connection overview · settings")

        # 7 새 연결 — 인증 없음 규칙
        page.goto(f"{BASE}/connections/new?kind=http")
        page.get_by_label("연결 주소").fill("https://api.open-meteo.com/v1/forecast?latitude=37.5&longitude=127&current=temperature_2m")
        expect(page.get_by_text("허용 도메인", exact=False).first).to_be_visible()
        shot(page, "11-new-conn-noauth-rule")
        step("no-auth rule note")

        b.close()
        mine = [e for e in errs if "/api/" not in e]
        step(f"console errors: {len(errs)} ({len(mine)} non-api)")
        for e in errs[:8]:
            print("  ", e[:200])


if __name__ == "__main__":
    main()
