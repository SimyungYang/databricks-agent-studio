"""원본 목업(docs/ui-v2-mockups) → 디자인 적용 목업(docs/ui-v2-mockups-design) 재생성.

원본이 바뀌면 다시 돌린다:  python3 docs/ui-v2-mockups-design/_build/apply_design.py
- 원본 index.html · data.js · styles.css 를 복사하며 색 · 아이콘 · 로고만 바꾼다 (구조 · 문구 그대로)
- 손으로 쓰는 디자인 층: tokens.css(구현 토큰 사본) · design.css · design.js · icons.js · brand/
"""
import re
import shutil
from pathlib import Path

DST = Path(__file__).resolve().parent.parent
SRC = DST.parent / "ui-v2-mockups"
ROOT = DST.parent.parent
THEME = ROOT / "apps/shell/frontend/src/shared/theme"

# 원본 변수 → 디자인 토큰 (tokens.css)
VAR_MAP = """
  --navy: var(--c-heading); --navy-2: var(--c-dark-2); --navy-3: var(--c-neutral-ink);
  --lava: var(--c-primary); --lava-2: var(--c-primary-hover); --coral: var(--c-primary);
  --lava-bg: var(--c-primary-soft); --lava-line: var(--c-primary-line);
  --oat: var(--c-bg); --oat-2: var(--c-bg-muted); --canvas: var(--c-surface-2);
  --line: var(--c-line); --line-2: var(--c-line-soft);
  --ink: var(--c-text); --ink-2: var(--c-text-2); --slate: var(--c-muted); --mute: var(--c-faint);
  --cool-bg: var(--c-neutral-bg); --cool-line: var(--c-line-strong);
  --green: var(--c-ok); --green-bg: var(--c-ok-bg);
  --amber: var(--c-warn); --amber-bg: var(--c-warn-bg); --amber-line: var(--c-warn-line);
  --red: var(--c-err); --red-bg: var(--c-err-bg);
  --blue: var(--c-info); --blue-bg: var(--c-info-bg);
  --r: var(--radius); --r-lg: var(--radius-lg);
"""

# 원본에 박힌 색 → 토큰 (CSS · 인라인 스타일 · SVG 속성 공통)
HEX_MAP = {
    "#FF3621": "var(--c-primary)", "#FF5F46": "var(--c-primary)", "#E52E1A": "var(--c-primary-hover)",
    "#FF8A73": "var(--c-faint)", "#FFF5F2": "var(--c-primary-soft)", "#F3C9D1": "var(--c-err-line)",
    "#8A99A3": "var(--c-faint)", "#618794": "var(--c-muted)", "#1B3139": "var(--c-heading)",
    "#B97A00": "var(--c-warn)", "#E59A00": "var(--c-warn)", "#FFAB00": "var(--c-warn)",
    "#7A5200": "var(--c-warn-ink)", "#00A972": "var(--c-ok)", "#00865A": "var(--c-ok-ink)",
    "#00664A": "var(--c-ok-ink)", "#E5F6EF": "var(--c-ok-bg)", "#7DE3BC": "#7AD6AE",
    "#C4CCD6": "var(--c-line-strong)", "#EEEDE9": "var(--c-bg-muted)", "#8A2414": "var(--c-primary-ink)",
    "#F5A524": "var(--c-rating)", "#FBFAF8": "var(--c-surface-2)", "#3A3838": "var(--c-text)",
    "#24434D": "var(--c-hero-mid)", "#3A2E33": "var(--c-hero-to)", "#B9C8CE": "var(--c-header-dim)",
    "#DCE6EA": "var(--c-header-dim)", "#8FA6AE": "var(--c-header-dim)", "#E3ECEF": "var(--c-header-text)",
    # 아바타 파스텔 → 중립 타일 (design.js 가 이니셜로 바꿈)
    "#FFE3DB": "var(--avatar-bg)", "#DDF3EA": "var(--avatar-bg)", "#FFF1D6": "var(--avatar-bg)",
    "#E3EAFB": "var(--avatar-bg)", "#F2E8FB": "var(--avatar-bg)", "#E5F3F7": "var(--avatar-bg)",
    "#EAF4FF": "var(--avatar-bg)", "#E9EEF1": "var(--avatar-bg)", "#FFE9D6": "var(--avatar-bg)",
    "#EEE": "var(--avatar-bg)",
}
RGBA_MAP = [
    (r"rgba\(255,\s*95,\s*70,\s*\.35\)", "var(--c-hero-glow)"),
    (r"rgba\(255,\s*95,\s*70,\s*\.(\d+)\)", r"rgba(34,114,180,.\1)"),
    (r"rgba\(255,\s*54,\s*33,\s*\.(\d+)\)", "rgba(16,34,42,.06)"),
]


def recolor(text: str, quoted_only: bool) -> str:
    for h, v in sorted(HEX_MAP.items(), key=lambda kv: -len(kv[0])):
        pat = re.compile(re.escape(h) + r"(?![0-9A-Fa-f])", re.I)
        text = pat.sub(v, text)
    for p, v in RGBA_MAP:
        text = re.sub(p, v, text)
    return text


def build_css() -> None:
    css = (SRC / "styles.css").read_text(encoding="utf-8")
    css = re.sub(r":root\s*\{.*?\n\}", ":root {" + VAR_MAP + "}", css, count=1, flags=re.S)
    css = recolor(css, False)
    head = "/* 원본 목업 styles.css 의 사본 — 변수만 디자인 토큰으로 바꿈 (_build/apply_design.py 가 생성). 고치지 말 것 */\n"
    (DST / "styles.css").write_text(head + css, encoding="utf-8")


ICON_FN = r'''/* ================= 아이콘 (디자인 적용: lucide 한 계열 · icons.js) ================= */
const IC_ALIAS = { store: 'hub', bot: 'agent', sparkles: 'skill', db: 'knowledge', briefcase: 'project', right: 'chevron-right', down: 'chevron-down', left: 'chevron-left', up: 'thumbs-up', dn: 'thumbs-down', brain: 'memory', tag: 'term', x: 'close', coin: 'cost', assistant: 'sparkles' }; /* T182C assistant = SparkleDoubleIcon(콘솔 도우미 단추) */
/* 스키마 = 원통(데이터베이스) 선 아이콘 — 아이콘 세트에 없어서 여기서 더함 (T78) */
if (window.AS_ICONS && !window.AS_ICONS.database) window.AS_ICONS.database = [['path', { d: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3' }]];
function I({ n, s = 18, c, w = 1.75, style }) {
  const key = IC_ALIAS[n] || n; const node = (window.AS_ICONS || {})[key] || (window.AS_ICONS || {}).more || [];
  const sw = s <= 14 ? Math.max(w > 2.2 ? 2.2 : w, 2) : Math.min(w, 2);
  return (
    <svg className={'as-ic as-ic-' + key} data-ic={key} width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={sw}
      strokeLinecap="round" strokeLinejoin="round" style={{ flex: 'none', color: c, ...style }}>
      {node.map(([t, a], i) => React.createElement(t, { key: i, ...a }))}
    </svg>
  );
}
'''


def build_html() -> None:
    html = (SRC / "index.html").read_text(encoding="utf-8")
    html = html.replace("<title>Agent Studio UI v2 목업</title>", "<title>Agent Studio UI v2 목업 — 디자인 적용</title>\n<link rel=\"icon\" href=\"brand/favicon.svg\" type=\"image/svg+xml\">")
    html = html.replace(
        '<link href="styles.css" rel="stylesheet">',
        '<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable.css" rel="stylesheet">\n'
        '<link href="tokens.css" rel="stylesheet">\n<link href="styles.css" rel="stylesheet">\n<link href="design.css" rel="stylesheet">',
    )
    # T40 설명 모드(status.js · help.js) — 파일이 있을 때만 붙임(없으면 404 콘솔 오류)
    extra = "".join(f'\n<script src="{f}"></script>' for f in ("status.js", "help.js") if (DST / f).exists())
    html = html.replace('<script src="data.js"></script>', '<script src="data.js"></script>\n<script src="icons.js"></script>\n<script src="design.js"></script>' + extra)
    # 아이콘 그림 교체 (P 사전 + I 함수)
    html, n = re.subn(r"/\* =+ 아이콘 =+ \*/\nconst P = \{.*?\n\};\nfunction I\(.*?\n\}\n", lambda m: ICON_FN, html, count=1, flags=re.S)
    assert n == 1, "아이콘 블록을 찾지 못함"
    # 로고
    html = html.replace('<div className="brand"><div className="brand-mark"><i /></div>Agent Studio</div>',
                        '<div className="brand"><img src="brand/logo-horizontal-dark.svg" height="26" alt="Agent Studio" /></div>')
    # 커넥터 · 외부 원천 표기: 상표색 글자 타일을 쓰지 않음 — 원천 이름 + 분류 배지 글자만 (design-system.md 5장)
    html = re.sub(r"<span style=\{\{ (width: \d+, height: \d+, borderRadius: \d+, background: (?:col|c\[5\]))",
                  r'<span className="as-hide" style={{ \1', html)
    # 연결 방식은 분류 — 상태색 대신 중립 외곽선
    html = re.sub(r"const mb = \{[^}]*\};", "const mb = { '복제 적재': 'outline', '실시간 조회': 'outline', '도구로 호출': 'outline' };", html)
    for lab in ("복제 적재", "실시간 조회", "도구로 호출"):
        html = re.sub(r'<span className="badge (?:blue|green|lava)">' + lab + "</span>", '<span className="badge outline">' + lab + "</span>", html)
    html = re.sub(r"fontWeight: 800", "fontWeight: 700", html)
    html = recolor(html, True)
    (DST / "index.html").write_text(html, encoding="utf-8")


def build_data() -> None:
    js = (SRC / "data.js").read_text(encoding="utf-8")
    (DST / "data.js").write_text(recolor(js, True), encoding="utf-8")


def sync_assets() -> None:
    shutil.copy(THEME / "tokens.css", DST / "tokens.css")
    (DST / "brand").mkdir(exist_ok=True)
    for f in (THEME / "brand").glob("*.svg"):
        shutil.copy(f, DST / "brand" / f.name)


if __name__ == "__main__":
    sync_assets()
    build_css()
    build_html()
    build_data()
    print("ok →", DST)
