"""Mockup design layer → app base style (T194S). Re-run when the mockup design layer changes:

    python3 apps/shell/frontend/scripts/sync_mockup_style.py

Copies, unchanged, from docs/ui-v2-mockups-design (built by its _build/apply_design.py):
- styles.css  → src/shared/theme/mockup/styles.css   (mockup classes, variables mapped to tokens)
- design.css  → src/shared/theme/mockup/design.css   (console-style design layer, wins over everything)
- icons.js    → src/shared/theme/consoleIcons.ts     (Databricks console icon drawings, same names)
- brand/databricks-mark.svg → src/shared/theme/brand/databricks-mark.svg
Do not edit the copies — app-only rules go in src/shared/kit/app.css (loaded before the copies).
"""
import json
import re
import shutil
from pathlib import Path

FRONT = Path(__file__).resolve().parents[1]
REPO = FRONT.parents[2]
SRC = REPO / "docs/ui-v2-mockups-design"
THEME = FRONT / "src/shared/theme"
HEAD = "/* 목업 디자인 층 사본 — docs/ui-v2-mockups-design/{name} 그대로 (scripts/sync_mockup_style.py 가 생성). 고치지 말 것 */\n"

# icons the mockup adds at runtime (index.html ICON_FN · design.js chipIcons)
EXTRA = {
    "database": [["path", {"d": "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"}]],
    "flame": [["path", {"d": "M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.07-2.14-.22-4.05 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.15.43-2.29 1-3a2.5 2.5 0 0 0 2.5 2.5z"}]],
}


def css() -> None:
    (THEME / "mockup").mkdir(exist_ok=True)
    for name in ("styles.css", "design.css"):
        text = (SRC / name).read_text(encoding="utf-8")
        (THEME / "mockup" / name).write_text(HEAD.format(name=name) + text, encoding="utf-8")


def icons() -> None:
    js = (SRC / "icons.js").read_text(encoding="utf-8")
    i = js.index("window.AS_ICONS")
    data, _ = json.JSONDecoder().raw_decode(js, js.index("{", i))
    for k, v in EXTRA.items():
        data.setdefault(k, v)
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    out = (
        "// Databricks 콘솔 아이콘 — docs/ui-v2-mockups-design/icons.js 사본 (scripts/sync_mockup_style.py 가 생성). 고치지 말 것\n"
        "// 원본: @databricks/design-system 2.0.19 dist/assets/icons (ISC) · 16 격자 채움 도형을 24 격자로 1.5배\n"
        "export type IconNode = [string, Record<string, string>]\n"
        f"export const CONSOLE_ICONS: Record<string, IconNode[]> = {body}\n"
    )
    (THEME / "consoleIcons.ts").write_text(out, encoding="utf-8")


def brand() -> None:
    shutil.copy(SRC / "brand/databricks-mark.svg", THEME / "brand/databricks-mark.svg")


if __name__ == "__main__":
    css(); icons(); brand()
    print("ok →", THEME)
