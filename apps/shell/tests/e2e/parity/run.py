"""Mockup ↔ real app screen parity (T194P): capture both at 1440×900, place side by side, score the structure.

  .venv311/bin/python apps/shell/tests/e2e/parity/run.py --target local --round r0
  .venv311/bin/python apps/shell/tests/e2e/parity/run.py --target deployed --round r1-deployed
  options: --only agent,admin.models,H (screen id · id prefix · track letter · group)  --tier 1  --ui/--api (local ports)

Pairs come from screens.yaml next to this file. Per pair:
- shots/<id>.m.png (mockup) · <id>.a.png (app) · <id>.sbs.jpg (side by side) · <id>.t.jpg (thumbnail)
- structure from inside ``.main``: head title (h1) · headings · tabs/chips · buttons · table headers · field labels ·
  major mockup classes (classes the mockup CSS defines and the mockup screen uses) · left menu (nav pairs only)
- score 0~100 = weighted recall of the mockup's items found in the app (same kind = 1, only somewhere in the app's
  screen text = 0.5). Numbers · dates are removed before comparing (demo data differs by design).
Output: out/<round>/index.html (side by side + score + missing list) · report.md (grouped by track) · results.json
"""

from __future__ import annotations

import argparse
import collections
import html
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx
import yaml

HERE = Path(__file__).resolve().parent
E2E = HERE.parent
REPO = HERE.parents[4]
sys.path.insert(0, str(E2E))

from mockup_diff import norm  # noqa: E402  (same normalisation as the track L word diff)

CSS_FILES = [REPO / "docs/ui-v2-mockups-design/styles.css", REPO / "docs/ui-v2-mockups-design/design.css"]
# utility / state classes — present everywhere, say nothing about the screen's structure
UTIL = re.compile(r"^(m[tblrxy]?\d+|p[tblrxy]?\d+|g\d|gap\d*|w\d+|small|muted|row|between|xs|sm|lg|on|off|name|click|"
                  r"ghost|primary|danger|outline|green|amber|red|cool|gray|grey|blue|navy|warn|info|ok|err|tiny|bold|"
                  r"right|left|center|mono|ellipsis|nowrap|hide|hidden|show|active|disabled|sel|open|closed|n|em|k|v|"
                  r"as-hide|ic|ci|alert|check|more)$")
WEIGHTS = {"title": 10, "heading": 10, "tab": 15, "button": 20, "column": 15, "label": 15, "cls": 15, "nav": 10}
KINDS = [("tab", "탭 · 칩"), ("button", "단추"), ("column", "표 머리 칸"), ("label", "입력 칸 · 이름표"),
         ("heading", "제목"), ("cls", "주요 class"), ("nav", "왼쪽 메뉴")]
TRACKS = {"A": "기반 · 통합 · 배포 (셸 · 메뉴 · 작업함)", "B": "과제", "C": "만들기 · 미리보기", "D": "게시 · 허브 · 대화",
          "E": "스킬 · 연결", "F": "품질 · 운영", "G": "데이터 · 지식", "H": "관리 콘솔", "I": "홈 · 도우미 · 플레이그라운드",
          "J": "여러 에이전트 · 흐름", "K": "코딩 에이전트 · 코드", "L": "시험 · QA"}

COLLECT = """(nav) => {
  const m = document.querySelector('.main') || document.querySelector('main') || document.body;
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const inModal = e => !!e.closest('.scrim, .modal, .drawer, [role=dialog]');
  const t = e => (e.innerText || e.getAttribute('aria-label') || e.title || '').trim().split('\\n')[0];
  const pick = (sel, root) => [...(root || m).querySelectorAll(sel)].filter(e => vis(e) && !inModal(e)).map(t).filter(Boolean);
  const cls = {};
  [m, ...m.querySelectorAll('*')].filter(e => !inModal(e)).forEach(e => (e.classList || []).forEach(c => { cls[c] = (cls[c] || 0) + 1; }));
  const h1 = [...m.querySelectorAll('h1, .page-title')].filter(vis).map(t).filter(Boolean);
  const side = document.querySelector('.sidebar');
  return {
    title: h1[0] || '',
    heading: pick('h1,h2,h3,h4,.page-title,.card-title,.sec-title'),
    tab: pick('[role=tab],.tabs .tab,.tabs button,.tabs a,.seg button,.chip'),
    button: pick('button:not(.tab):not(.chip),a.btn,[role=button]').filter(Boolean),
    column: pick('th'),
    label: pick('label,dt,.field-label,.lbl,.label,.kv-row .k'),
    nav: nav && side ? [...side.querySelectorAll('.nav-item, .nav-group')].filter(vis).map(t).filter(Boolean) : [],
    cls,
    text: (m.innerText || '').slice(0, 30000),
    url: location.pathname + location.hash,
  };
}"""

NOTFOUND = re.compile(r"없는 (주소|화면)|찾을 수 없는 (화면|주소|페이지)|페이지를 찾을 수 없|Not Found|404")
LOADING = ".sb-loading, .statebox.sb-loading, [aria-busy=true], .skeleton, .spinner"


# ---------- setup ----------

def css_vocab() -> set[str]:
    v: set[str] = set()
    for f in CSS_FILES:
        if f.exists():
            v |= set(re.findall(r"\.([a-zA-Z][\w-]*)", re.sub(r"/\*.*?\*/", "", f.read_text(), flags=re.S)))
    return {c for c in v if not UTIL.match(c)}


def resolve_ids(spec: dict, api: str, headers: dict) -> dict[str, str]:
    """Fill {pj} {agent} … from the app's own API (rules in screens.yaml ids)."""
    out: dict[str, str] = {}
    c = httpx.Client(base_url=api, headers=headers, timeout=120)
    for k, r in spec.items():
        val = r.get("default", "none")
        for path in ([r["api"]] if isinstance(r["api"], str) else r["api"]):   # list = try in order
            try:
                d = c.get(path).json()
                rows = d.get("items", []) if isinstance(d, dict) else d
                where = {wk: str(wv).format(**out) for wk, wv in (r.get("where") or {}).items()}
                rows = [x for x in rows if all(str(x.get(wk)) == wv for wk, wv in where.items())]
                vals = [str(x.get(r["field"])) for x in rows if x.get(r["field"]) not in (None, "")]
            except Exception as e:  # noqa: BLE001
                print(f"[ids] {k}: {path} failed — {str(e)[:120]}", flush=True)
                continue
            if vals:
                val = r["prefer"] if r.get("prefer") in vals else vals[0]
                break
        out[k] = val
    return out


# ---------- compare ----------

def nset(xs) -> set[str]:
    return {n for n in (norm(x) for x in xs) if n}


def compare(m: dict, a: dict, vocab: set[str], nav: bool, named: bool = False) -> dict:
    """named = detail page whose head title is an object name (demo data) — title not compared."""
    atext, mtext = norm(a.get("text", "")), norm(m.get("text", ""))
    drop = {norm(m.get("title", "")), norm(a.get("title", ""))} if named else set()
    cats: dict[str, dict] = {}
    for k in ("heading", "tab", "button", "column", "label") + (("nav",) if nav else ()):
        mm, aa = nset(m.get(k, [])) - drop, nset(a.get(k, [])) - drop
        if k == "nav":  # left menu is outside .main — compare against the app's menu only
            atext_k = " ".join(aa)
        else:
            atext_k = atext
        exact = sorted(mm & aa)
        part = sorted(x for x in mm - aa if x in atext_k)
        miss = sorted(x for x in mm - aa if x not in atext_k)
        extra = sorted(x for x in aa - mm if x not in mtext)
        cats[k] = {"n": len(mm), "exact": exact, "partial": part, "missing": miss, "app_only": extra,
                   "score": (len(exact) + 0.5 * len(part)) / len(mm) if mm else None}
    # head title
    mt, at = norm(m.get("title", "")), norm(a.get("title", ""))
    ts = None if not mt or named else 1.0 if mt == at else 0.5 if (at and (mt in at or at in mt)) or mt in atext else 0.0
    cats["title"] = {"n": 1 if mt and not named else 0, "mock": m.get("title", ""), "app": a.get("title", ""), "score": ts,
                     "missing": [mt] if ts == 0 else [], "exact": [], "partial": [], "app_only": []}
    # major mockup classes on this screen
    mc = {c: n for c, n in (m.get("cls") or {}).items() if c in vocab}
    top = [c for c, _ in sorted(mc.items(), key=lambda x: -x[1])[:30]]
    ac = set((a.get("cls") or {}).keys())
    have = [c for c in top if c in ac]
    cats["cls"] = {"n": len(top), "exact": have, "partial": [], "missing": [c for c in top if c not in ac],
                   "app_only": [], "score": len(have) / len(top) if top else None}
    num = sum(WEIGHTS[k] * v["score"] for k, v in cats.items() if v["score"] is not None)
    den = sum(WEIGHTS[k] for k, v in cats.items() if v["score"] is not None)
    return {"cats": cats, "score": round(100 * num / den) if den else 0}


# ---------- capture ----------

def settle_app(page, max_ms: int) -> bool:
    """Wait for the app screen to finish loading. True = still showing a loading state at the end."""
    busy = False
    try:
        page.wait_for_load_state("networkidle", timeout=max_ms)
    except Exception:  # noqa: BLE001  (polling screens never go idle)
        pass
    t0 = time.time()
    while time.time() - t0 < 8:
        busy = page.evaluate(f"() => !!document.querySelector({json.dumps(LOADING)}) || "
                             "/불러오는 중|로딩 중/.test((document.querySelector('.main')||document.body).innerText.slice(0, 3000))")
        if not busy:
            break
        page.wait_for_timeout(500)
    page.wait_for_timeout(600)
    return bool(busy)


def side_by_side(mp: Path, ap: Path, out: Path, thumb: Path, title: str, ms: int, sc: int):
    from PIL import Image, ImageDraw, ImageFont

    m, a = Image.open(mp).convert("RGB"), Image.open(ap).convert("RGB")
    bar, gap = 34, 12
    W = m.width + a.width + gap
    H = max(m.height, a.height) + bar
    img = Image.new("RGB", (W, H), (232, 236, 240))
    img.paste(m, (0, bar))
    img.paste(a, (m.width + gap, bar))
    d = ImageDraw.Draw(img)
    font = None
    for f in ("/System/Library/Fonts/AppleSDGothicNeo.ttc", "/System/Library/Fonts/Supplemental/AppleGothic.ttf"):
        if Path(f).exists():
            font = ImageFont.truetype(f, 18)
            break
    font = font or ImageFont.load_default()
    d.text((12, 7), f"목업 — {title}", fill=(27, 49, 57), font=font)
    d.text((m.width + gap + 12, 7), f"앱 — 점수 {sc}", fill=(27, 49, 57), font=font)
    img.save(out, quality=80)
    t = img.copy()
    t.thumbnail((640, 640))
    t.save(thumb, quality=75)


def run(a) -> Path:
    cfg = yaml.safe_load((HERE / "screens.yaml").read_text())
    tgt = cfg["app"][a.target]
    ui, api = (a.ui or tgt["ui"]).rstrip("/"), (a.api or tgt["api"]).rstrip("/")
    headers: dict[str, str] = {}
    if a.target == "deployed":
        from support import auth_headers

        headers = auth_headers()
    out = HERE / "out" / a.round
    shots = out / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    ids = resolve_ids(cfg.get("ids") or {}, api, headers)
    print("[ids]", ids, flush=True)
    vocab = css_vocab()
    only = [x for x in a.only.split(",") if x]

    def wanted(s):
        if a.tier and int(s.get("tier", 1)) > a.tier:
            return False
        return not only or any(s["id"] == o or s["id"].startswith(o + ".") or s["id"].startswith(o) and o.endswith(".")
                               or s["track"] == o or s["group"] == o for o in only)

    screens = [s for s in cfg["screens"] if wanted(s)]
    as_ = cfg.get("as") or {}
    from playwright.sync_api import sync_playwright

    results = []
    t_start = time.time()
    with sync_playwright() as p:
        b = p.chromium.launch()
        vp = {"width": 1440, "height": 900}
        mpages, apages, aerr = {}, {}, collections.defaultdict(list)
        for role in ("member", "owner", "admin"):
            mpages[role] = b.new_context(viewport=vp).new_page()
            h = dict(headers)
            if a.target == "local" and as_.get(role):
                h["X-E2E-As"] = as_[role]
            ctx = b.new_context(viewport=vp, extra_http_headers=h or None)
            pg = ctx.new_page()
            pg.on("pageerror", lambda e, r=role: aerr[r].append(str(e)[:200]))
            apages[role] = pg
        for i, s in enumerate(screens, 1):
            sid, role = s["id"], s["role"]
            nav = bool(s.get("nav"))
            mp = mpages[role]
            murl = f"{cfg['mockup']}?role={role}#{s['mock']}"
            if not mp.url.startswith(cfg["mockup"]):
                mp.goto(f"{cfg['mockup']}?role={role}#/home")
                mp.wait_for_timeout(3000)
            mp.evaluate(f"location.hash={json.dumps('#' + s['mock'])}")
            mp.wait_for_timeout(a.mock_wait)
            mp.evaluate("() => { const m = document.querySelector('.main'); if (m) m.scrollTop = 0; window.scrollTo(0, 0); }")
            mdat = mp.evaluate(COLLECT, nav)
            mp.screenshot(path=str(shots / f"{sid}.m.png"))
            apath = s["app"].format(**ids)
            aurl = ui + apath
            ap = apages[role]
            n_err = len(aerr[role])
            try:
                ap.goto(aurl, timeout=45000)
                stuck = settle_app(ap, a.app_wait)
                adat = ap.evaluate(COLLECT, nav)
                err = ""
            except Exception as e:  # noqa: BLE001
                adat, err, stuck = {"text": "", "title": ""}, str(e)[:300], False
            try:
                ap.screenshot(path=str(shots / f"{sid}.a.png"))
            except Exception:  # noqa: BLE001
                pass
            notfound = bool(NOTFOUND.search((adat.get("text") or "")[:600])) or (not err and not (adat.get("text") or "").strip())
            cmp = compare(mdat, adat, vocab, nav, named="{" in s["app"])
            if notfound or err:
                cmp["score"] = 0
            r = {"id": sid, "role": role, "track": s["track"], "group": s["group"], "tier": int(s.get("tier", 1)),
                 "mock_url": murl, "app_url": aurl, "app_final": adat.get("url", ""), "notfound": notfound, "error": err,
                 "page_errors": aerr[role][n_err:], "loading_stuck": stuck, "score": cmp["score"], "cats": cmp["cats"],
                 "mock_title": mdat.get("title", ""), "app_title": adat.get("title", "")}
            if (shots / f"{sid}.a.png").exists():
                side_by_side(shots / f"{sid}.m.png", shots / f"{sid}.a.png", shots / f"{sid}.sbs.jpg", shots / f"{sid}.t.jpg",
                             mdat.get("title") or sid, 0, r["score"])
            results.append(r)
            print(f"[{i}/{len(screens)}] {sid:28s} {r['score']:3d}{'  (없음)' if notfound else ''}{'  ERR ' + err[:60] if err else ''}",
                  flush=True)
        b.close()
    meta = {"round": a.round, "target": a.target, "ui": ui, "at": time.strftime("%Y-%m-%d %H:%M"), "ids": ids,
            "seconds": round(time.time() - t_start), "as": as_ if a.target == "local" else {}, "pairs": len(results)}
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=1))
    write_html(out, meta, results)
    write_md(out, meta, results)
    return out


# ---------- reports ----------

def esc(x) -> str:
    return html.escape(str(x))


def write_html(out: Path, meta: dict, rs: list[dict]):
    rs = sorted(rs, key=lambda r: (r["score"], r["id"]))
    avg = round(sum(r["score"] for r in rs) / len(rs)) if rs else 0
    by_t = collections.defaultdict(list)
    for r in rs:
        by_t[r["track"]].append(r["score"])
    trows = "".join(f"<tr><td>{t}</td><td>{esc(TRACKS.get(t, ''))}</td><td>{len(v)}</td><td><b>{round(sum(v) / len(v))}</b></td></tr>"
                    for t, v in sorted(by_t.items()))

    def bar(v):
        if v is None:
            return '<span class="na">—</span>'
        pct = round(100 * v)
        tone = "lo" if pct < 40 else "mid" if pct < 70 else "hi"
        return f'<span class="bar"><i class="{tone}" style="width:{pct}%"></i></span><span class="pct">{pct}</span>'

    cards = []
    for r in rs:
        c = r["cats"]
        miss = "".join(f"<tr><th>{lab}</th><td>{esc(' · '.join(c[k]['missing'][:30])) or '—'}</td>"
                       f"<td class='muted'>{esc(' · '.join(c[k].get('partial', [])[:15])) or '—'}</td>"
                       f"<td class='muted'>{esc(' · '.join(c[k].get('app_only', [])[:15])) or '—'}</td></tr>"
                       for k, lab in KINDS if k in c and (c[k]["missing"] or c[k].get("partial") or c[k].get("app_only")))
        flags = (" <span class='flag'>앱 화면 없음</span>" if r["notfound"] else "") + \
                (f" <span class='flag'>열기 실패</span>" if r["error"] else "") + \
                (f" <span class='flag soft'>스크립트 오류 {len(r['page_errors'])}</span>" if r["page_errors"] else "") + \
                (" <span class='flag soft'>불러오는 중에 멈춤</span>" if r.get("loading_stuck") else "")
        cats = "".join(f"<div class='cat'><span class='cl'>{lab}</span>{bar(c[k]['score'] if k in c else None)}</div>"
                       for k, lab in [("title", "머리 제목")] + KINDS if k in c)
        sc = r["score"]
        tone = "lo" if sc < 40 else "mid" if sc < 70 else "hi"
        cards.append(f"""
<details class="pair" id="{esc(r['id'])}"><summary>
  <span class="score {tone}">{sc}</span>
  <span class="sid"><b>{esc(r['id'])}</b> <span class="muted">트랙 {r['track']} · {esc(r['group'])} · {r['role']}</span>{flags}<br>
  <span class="muted small">목업 “{esc(r['mock_title'])}” · 앱 “{esc(r['app_title'])}”</span></span>
  <img class="thumb" loading="lazy" src="shots/{esc(r['id'])}.t.jpg" alt="">
</summary>
<div class="body">
  <div class="cats">{cats}</div>
  <a href="shots/{esc(r['id'])}.sbs.jpg" target="_blank"><img class="sbs" loading="lazy" src="shots/{esc(r['id'])}.sbs.jpg" alt=""></a>
  <div class="small links">목업 <a href="{esc(r['mock_url'])}" target="_blank">{esc(r['mock_url'])}</a> ·
    앱 <a href="{esc(r['app_url'])}" target="_blank">{esc(r['app_url'])}</a>{(' → ' + esc(r['app_final'])) if r['app_final'] and r['app_final'] not in r['app_url'] else ''} ·
    <a href="shots/{esc(r['id'])}.m.png" target="_blank">목업 원본</a> · <a href="shots/{esc(r['id'])}.a.png" target="_blank">앱 원본</a></div>
  {'<div class="err small">' + esc(r['error']) + '</div>' if r['error'] else ''}
  {'<div class="err small">' + esc(' / '.join(r['page_errors'][:3])) + '</div>' if r['page_errors'] else ''}
  <table class="miss"><tr><th>종류</th><th>목업에만 있음 (빠진 것)</th><th>앱 화면 글자에만 비슷하게 있음 (반만 셈)</th><th>앱에만 있음</th></tr>{miss or '<tr><td colspan=4>빠진 것 없음</td></tr>'}</table>
</div></details>""")
    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>화면 대조 {esc(meta['round'])}</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;700&display=swap" rel="stylesheet">
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.css" rel="stylesheet">
<style>
body{{font-family:'DM Sans','Pretendard',sans-serif;margin:0;background:#f5f7f9;color:#1b3139;font-size:14px}}
header{{background:#fff;border-bottom:1px solid #dce0e4;padding:16px 28px}} h1{{margin:0 0 6px;font-size:20px}}
main{{padding:18px 28px;max-width:1500px}} .muted{{color:#5a6872}} .small{{font-size:12px}}
.sum{{display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start}} table{{border-collapse:collapse}}
.tt td,.tt th{{border:1px solid #dce0e4;padding:4px 10px;background:#fff;text-align:left}}
.pair{{background:#fff;border:1px solid #dce0e4;border-radius:8px;margin:8px 0}}
.pair summary{{display:flex;gap:14px;align-items:center;padding:8px 12px;cursor:pointer;list-style:none}}
.pair summary::-webkit-details-marker{{display:none}} .sid{{flex:1}}
.score{{display:inline-block;min-width:44px;text-align:center;font-weight:700;font-size:18px;border-radius:6px;padding:6px 4px;color:#fff}}
.score.lo,.bar i.lo{{background:#c0392b}} .score.mid,.bar i.mid{{background:#d68910}} .score.hi,.bar i.hi{{background:#1e8449}}
.thumb{{width:300px;border:1px solid #dce0e4;border-radius:4px}} .body{{padding:4px 14px 14px}}
.sbs{{width:100%;border:1px solid #dce0e4;margin:8px 0}} .cats{{display:flex;flex-wrap:wrap;gap:4px 18px;margin:6px 0}}
.cat{{display:flex;align-items:center;gap:6px}} .cl{{width:96px;color:#5a6872;font-size:12px}}
.bar{{display:inline-block;width:110px;height:8px;background:#e6eaee;border-radius:4px;overflow:hidden}} .bar i{{display:block;height:100%}}
.pct{{font-size:12px;width:26px}} .na{{color:#9aa5ad}}
.miss{{width:100%;margin-top:8px}} .miss th,.miss td{{border:1px solid #e3e7ea;padding:5px 8px;text-align:left;vertical-align:top;font-size:12.5px}}
.miss th{{background:#f0f3f5;white-space:nowrap}} .flag{{background:#fdecea;color:#a93226;border-radius:4px;padding:1px 6px;font-size:12px}}
.flag.soft{{background:#fef5e7;color:#9c640c}} .err{{color:#a93226}} .links a{{color:#2272b4}}
</style></head><body>
<header><h1>목업 ↔ 실제 앱 화면 대조 — {esc(meta['round'])}</h1>
<div class="muted">{esc(meta['at'])} · 앱 {esc(meta['target'])} ({esc(meta['ui'])}) · 짝 {meta['pairs']}개 · 평균 점수 <b>{avg}</b> · {meta['seconds']}초 ·
점수 = 목업에 있는 제목 · 탭 · 단추 · 표 칸 · 입력 칸 · 주요 class 중 앱에 있는 비율(같은 종류 1, 화면 글자에만 0.5) · 낮은 순</div></header>
<main><div class="sum"><table class="tt"><tr><th>트랙</th><th>흐름</th><th>짝</th><th>평균</th></tr>{trows}</table>
<div class="small muted" style="max-width:640px">짝을 누르면 나란히 보기(왼쪽 목업 · 오른쪽 앱)와 빠진 것 목록이 열립니다.<br>
자리 채우기: {esc(' · '.join(f'{k}={v}' for k, v in meta['ids'].items()))}<br>
역할 요청자(로컬): {esc(' · '.join(f'{k}={v or "CLI 사용자"}' for k, v in meta.get('as', {}).items())) or 'CLI 사용자 한 명'}</div></div>
{''.join(cards)}</main></body></html>"""
    (out / "index.html").write_text(page)


def write_md(out: Path, meta: dict, rs: list[dict]):
    avg = round(sum(r["score"] for r in rs) / len(rs)) if rs else 0
    md = [f"# 화면 대조 {meta['round']} — 앱 {meta['target']}", "",
          f"- {meta['at']} · 짝 {meta['pairs']}개 · 평균 점수 {avg} · 나란히 보기 `index.html`",
          "- 점수 = 목업의 머리 제목 · 탭 · 단추 · 표 머리 칸 · 입력 칸 · 주요 class 중 앱에 있는 비율 (0 ~ 100)",
          "- 빠진 것 = 목업 그 종류 목록에 있고 앱 화면 글자 어디에도 없는 것 (시연 데이터 이름이 섞일 수 있어 후보로 읽음)", "",
          "## 트랙별 요약", "", "| 트랙 | 흐름 | 짝 | 평균 | 앱 화면 없음 | 가장 낮은 화면 |", "|---|---|---|---|---|---|"]
    by_t = collections.defaultdict(list)
    for r in rs:
        by_t[r["track"]].append(r)
    for t, v in sorted(by_t.items()):
        low = sorted(v, key=lambda r: r["score"])[:3]
        md.append(f"| {t} | {TRACKS.get(t, '')} | {len(v)} | {round(sum(r['score'] for r in v) / len(v))} | "
                  f"{sum(r['notfound'] for r in v)} | {' · '.join(str(r['id']) + ' ' + str(r['score']) for r in low)} |")
    md += ["", "## 점수 하위 20", "", "| # | 화면 | 트랙 | 점수 | 앱 주소 | 비고 |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(sorted(rs, key=lambda r: (r["score"], r["id"]))[:20], 1):
        note = "앱 화면 없음" if r["notfound"] else ("열기 실패" if r["error"] else "불러오는 중에 멈춤" if r.get("loading_stuck")
                                                 else f"목업 “{r['mock_title']}” · 앱 “{r['app_title']}”")
        md.append(f"| {i} | {r['id']} | {r['track']} | {r['score']} | `{r['app_url'].split('//', 1)[-1].split('/', 1)[-1]}` | {note} |")
    for t, v in sorted(by_t.items()):
        md += ["", f"## 트랙 {t} — {TRACKS.get(t, '')}", ""]
        cnt = collections.Counter()
        for r in v:
            for k, _ in KINDS:
                if k in r["cats"] and k != "cls":
                    cnt.update(f"{k}:{x}" for x in r["cats"][k]["missing"])
        common = [x.split(":", 1)[1] for x, n in cnt.most_common(12) if n > 1]
        if common:
            md += [f"- 여러 화면에서 빠진 것: {' · '.join(common)}", ""]
        md += ["| 화면 | 역할 | 점수 | 빠진 탭 · 칩 | 빠진 단추 | 빠진 표 칸 · 입력 칸 | 빠진 class |", "|---|---|---|---|---|---|---|"]
        for r in sorted(v, key=lambda r: r["score"]):
            c = r["cats"]
            j = lambda k, n=8: " · ".join(c[k]["missing"][:n]) if k in c else ""  # noqa: E731
            cl = " · ".join(x for x in [j("column", 6), j("label", 6)] if x)
            mark = " (앱 화면 없음)" if r["notfound"] else ""
            md.append(f"| {r['id']}{mark} | {r['role']} | {r['score']} | {j('tab') or '—'} | {j('button') or '—'} | {cl or '—'} | {j('cls', 6) or '—'} |")
    (out / "report.md").write_text("\n".join(md) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=("local", "deployed"), default="local")
    ap.add_argument("--round", default=time.strftime("r%m%d-%H%M"))
    ap.add_argument("--ui", default="")
    ap.add_argument("--api", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--tier", type=int, default=0, help="1 = tier 1 만, 0 = 전부")
    ap.add_argument("--mock-wait", type=int, default=1200)
    ap.add_argument("--app-wait", type=int, default=10000)
    ap.add_argument("--rebuild", action="store_true", help="results.json 으로 index.html · report.md 만 다시 만듦")
    a = ap.parse_args()
    if a.rebuild:
        out = HERE / "out" / a.round
        d = json.loads((out / "results.json").read_text())
        write_html(out, d["meta"], d["results"])
        write_md(out, d["meta"], d["results"])
    else:
        out = run(a)
    print("→", out / "index.html")
    print("→", out / "report.md")


if __name__ == "__main__":
    os.environ.setdefault("AS_E2E", "")
    main()
