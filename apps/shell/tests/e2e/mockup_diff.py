"""Mockup ↔ app screen diff (track L): collect the same screen's words in both, list missing tabs · buttons · columns.

  .venv311/bin/python apps/shell/tests/e2e/mockup_diff.py [--app local|deployed] [--only projects,agents] [--out f.md]

- Mockup = http://127.0.0.1:8789/ui-v2-mockups-design/index.html?role=<role>#<route> (hash router, demo data)
- App    = local UI :5710 (local_server.py) or the deployed shell (SDK default auth header)
- Per screen, from inside ``.main``: headings · tabs · buttons · table headers · field labels.
  Numbers and names are demo data (differ by design), so items are compared after removing digits · dates.
- Output: markdown — per screen "목업에만 있음" (빠진 칸 · 단추 후보) and "앱에만 있음", plus a JSON dump.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

MOCK = "http://127.0.0.1:8789/ui-v2-mockups-design/index.html"

# (id, role, mockup route, app path, track) — app placeholders {pj} {agent} filled from the app's own API.
SCREENS = [
    ("home", "member", "/home", "/home", "I"),
    ("projects", "owner", "/projects", "/projects", "B"),
    ("project-new", "owner", "/projects/new", "/projects/new", "B"),
    ("project-overview", "owner", "/projects/finance-ops/overview", "/projects/{pj}/overview", "B"),
    ("project-cost", "owner", "/projects/finance-ops/cost", "/projects/{pj}/cost", "B"),
    ("agents", "owner", "/agents", "/agents", "C"),
    ("new", "member", "/new", "/agents/new", "C"),
    ("new-templates", "member", "/new/templates", "/agents/new?tab=templates", "C"),
    ("agent-build", "owner", "/agents/regs-hr/build", "/agents/{agent}/build", "C"),
    ("agent-publish", "owner", "/agents/regs-hr/publish", "/agents/{agent}/publish", "D"),
    ("agent-quality", "owner", "/agents/regs-hr/quality", "/agents/{agent}/quality", "F"),
    ("agent-activity", "owner", "/agents/cs-reply/activity", "/agents/{agent}/activity", "F"),
    ("hub", "member", "/hub", "/hub", "D"),
    ("skills", "owner", "/skills", "/skills", "E"),
    ("skill-new", "owner", "/skills/new", "/skills/new", "E"),
    ("connections", "owner", "/connections", "/connections", "E"),
    ("knowledge", "owner", "/knowledge", "/knowledge", "G"),
    ("knowledge-new", "owner", "/knowledge/new", "/knowledge/new", "G"),
    ("inbox", "admin", "/inbox", "/inbox", "A"),
    ("dashboard", "owner", "/dashboard", "/quality-center", "F"),
    ("playground", "member", "/playground", "/playground", "I"),
    ("admin", "admin", "/admin/overview", "/admin/overview", "H"),
    ("admin-projects", "admin", "/admin/projects", "/admin/projects", "B"),
    ("admin-approvals", "admin", "/admin/approvals", "/admin/approvals", "H"),
    ("admin-users", "admin", "/admin/users", "/admin/users", "H"),
    ("admin-models", "admin", "/admin/models", "/admin/models", "H"),
    ("admin-policy", "admin", "/admin/policy", "/admin/policy", "H"),
    ("admin-audit", "admin", "/admin/audit", "/admin/audit", "H"),
    ("admin-templates", "admin", "/admin/templates", "/admin/templates", "H"),
    ("admin-notices", "admin", "/admin/notice", "/admin/announcements", "H"),
    ("me-connections", "member", "/me/connections", "/me/accounts", "I"),
]

COLLECT = """() => {
  const m = document.querySelector('.main') || document.body;
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const t = e => (e.innerText || e.getAttribute('aria-label') || e.title || '').trim().split('\\n')[0];
  const pick = (sel) => [...m.querySelectorAll(sel)].filter(vis).map(t).filter(Boolean);
  return {
    heading: pick('h1,h2,h3,h4,.page-title,.card-title,.sec-title'),
    tab: pick('[role=tab],.tab,.tabs button,.tabs a,.seg button,.chip'),
    button: pick('button,a.btn,[role=button]'),
    column: pick('th'),
    label: pick('label,dt,.field-label,.lbl,.k'),
    text: m.innerText.slice(0, 20000),
  };
}"""

NOISE = re.compile(r"[\d,.:%₩]+|\(\s*\)|\s+")


def norm(s: str) -> str:
    s = re.sub(r"^.{1,40} 행 메뉴$", "행 메뉴", s.strip())                # "<데이터 이름> 행 메뉴" → 행 메뉴
    if len(s) > 40:                                                       # sentences = demo data, not a control
        return ""
    s = re.sub(r"\d{1,2}\.\s?\d{1,2}\.?(\s?\([^)]+\))?", "", s)      # 12. 12(금)
    s = NOISE.sub(" ", s).strip(" ·-—")
    return re.sub(r"\s+", " ", s)


def app_ids(target) -> dict[str, str]:
    from support import Api

    a = Api(target)
    pj = next((p["key"] for p in a.items("/api/console/projects") if p.get("status") == "active"), "zz-test")
    ag = next((x["id"] for x in a.items("/api/builder/agents") if x.get("project_key") == pj), None)
    ag = ag or next((x["id"] for x in a.items("/api/builder/agents")), "none")
    return {"pj": pj, "agent": ag}


def grab(page, url: str, wait_ms: int, hash_route: str | None = None) -> dict:
    if hash_route is not None:
        if not page.url.startswith(url.split("#")[0]):
            page.goto(url.split("#")[0])
            page.wait_for_timeout(2500)
        page.evaluate(f"location.hash={json.dumps(hash_route)}")
    else:
        page.goto(url)
    page.wait_for_timeout(wait_ms)
    return page.evaluate(COLLECT)


def diff(m: dict, a: dict) -> dict:
    out = {}
    for k in ("heading", "tab", "button", "column", "label"):
        mm = {norm(x) for x in m.get(k, []) if norm(x)}
        aa = {norm(x) for x in a.get(k, []) if norm(x)}
        atext = norm(a.get("text", ""))
        # "missing" = in the mockup's kind-list and nowhere in the app's screen text at all
        out[k] = {"mock_only": sorted(x for x in mm - aa if x not in atext),
                  "app_only": sorted(aa - mm - {x for x in aa if x in norm(m.get("text", ""))})}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", choices=("local", "deployed"), default="local")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default=f"/tmp/t190l/mockup_diff_{time.strftime('%H%M')}.md")
    ap.add_argument("--wait", type=int, default=2500)
    a = ap.parse_args()

    import os

    os.environ["AS_E2E"] = a.app
    import support

    support.MODE = a.app
    t = support.make_target()
    ids = app_ids(t)
    only = set(filter(None, a.only.split(",")))
    from playwright.sync_api import sync_playwright

    rows, dump = [], {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        mctx = {r: b.new_context(viewport={"width": 1440, "height": 900}) for r in ("member", "owner", "admin")}
        mpages = {r: c.new_page() for r, c in mctx.items()}
        actx = b.new_context(viewport={"width": 1440, "height": 900}, extra_http_headers=t.headers or None)
        apage = actx.new_page()
        for sid, role, mroute, apath, trk in SCREENS:
            if only and sid not in only and trk not in only:
                continue
            mp = mpages[role]
            murl = f"{MOCK}?role={role}#{mroute}"
            m = grab(mp, murl, a.wait, hash_route=mroute)
            aurl = t.ui_base + apath.format(**ids)
            try:
                x = grab(apage, aurl, a.wait)
            except Exception as e:  # noqa: BLE001
                x = {"error": str(e)[:200], "text": ""}
            notfound = bool(re.search(r"없는 (주소|화면)|페이지를 찾을 수 없|Not Found", x.get("text", "")[:400]))
            d = diff(m, x)
            dump[sid] = {"role": role, "mock": murl, "app": aurl, "track": trk, "notfound": notfound, "diff": d}
            miss = sum(len(v["mock_only"]) for v in d.values())
            rows.append((sid, trk, role, apath.format(**ids), notfound, miss, d))
        b.close()

    md = [f"# 목업 대조 {time.strftime('%Y-%m-%d %H:%M')} — 앱 {a.app}", "",
          "| 화면 | 트랙 | 역할 | 앱 주소 | 앱 화면 | 목업에만 (개) |", "|---|---|---|---|---|---|"]
    for sid, trk, role, ap_, nf, miss, _ in rows:
        md.append(f"| {sid} | {trk} | {role} | `{ap_}` | {'없음(404)' if nf else '있음'} | {miss} |")
    for sid, trk, role, ap_, nf, miss, d in rows:
        md += ["", f"## {sid} (트랙 {trk}, {role})", "", "| 종류 | 목업에만 있음 (빠진 것 후보) | 앱에만 있음 |", "|---|---|---|"]
        for k, lab in (("tab", "탭 · 칩"), ("button", "단추"), ("column", "표 칸"), ("label", "입력 칸 · 이름표"),
                       ("heading", "제목")):
            mo, ao = d[k]["mock_only"][:25], d[k]["app_only"][:15]
            if mo or ao:
                md.append(f"| {lab} | {' · '.join(mo) or '—'} | {' · '.join(ao) or '—'} |")
    Path(a.out).write_text("\n".join(md) + "\n")
    Path(a.out).with_suffix(".json").write_text(json.dumps(dump, ensure_ascii=False, indent=1))
    print("\n".join(md[:len(rows) + 4]))
    print("→", a.out)


if __name__ == "__main__":
    main()
