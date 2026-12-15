/* 설명 모드 — 메뉴 · 버튼 · 입력칸에 마우스를 올리면 툴팁 + 구현 상태.
 * 데이터는 help.js(window.AS_HELP). 요소는 화면 주소 + 보이는 글자 라벨로 찾으므로 index.html 구조를 바꾸지 않는다.
 * 켜기: 머리글 "설명 모드" 단추 또는 주소에 ?explain=1. 기본 끔.
 * 스타일은 모두 .asx- 접두사로 이 파일 안에서만 정의(design.css 와 겹치지 않음).
 */
(function () {
  'use strict';
  var BASE = 'button, a, input, textarea, select, .tab, .kind-card';
  var COLORS = { y: '#00A972', p: '#D9822B', n: '#8B95A5' };
  var on = false, layer = null, tip = null, panel = null, toggleBtn = null, cur = null, scanQ = 0;

  function help() { return window.AS_HELP || { items: [], screens: [], labels: {} }; }
  function path() { var h = (location.hash || '#/home').replace(/^#\/?/, '').split('?')[0]; return h || 'home'; }
  function norm(s) { return String(s || '').replace(/\s+[\d,]+$/, '').replace(/[↗›]/g, '').replace(/\s+/g, '').toLowerCase(); }
  function arr(x) { return x == null ? [] : Array.isArray(x) ? x : [x]; }

  /* ---------- 라벨 · 구역 · 묶음 ---------- */
  function labelOf(el) {
    if (el.matches('.kind-card')) { var kt = el.querySelector('.kt'); if (kt) return kt.innerText; }
    var tag = el.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      var ph = el.getAttribute('placeholder') || el.getAttribute('aria-label');
      if (ph) return ph;
      var f = el.closest('.field, .kv-row'), fl = f && f.querySelector('.label, .k');
      if (fl) return fl.innerText;
      return tag === 'SELECT' && el.options[0] ? el.options[0].text : '';
    }
    var t = (el.innerText || '').trim().split('\n')[0];
    if (/^[\d,]+$/.test(t.trim())) t = '';
    if (norm(t)) return t;
    var at = el.getAttribute('title') || el.getAttribute('aria-label');
    if (at) return at;
    var ic = el.querySelector('[data-ic]');
    return ic ? '@' + ic.getAttribute('data-ic') : '';
  }
  function zoneOf(el) { return el.closest('.sidebar') ? 'side' : el.closest('.topbar') ? 'top' : 'main'; }
  function groupOf(el) {
    var n = el.closest('.sidebar') ? el : null;
    while (n && n.parentElement && !n.parentElement.classList.contains('sidebar')) n = n.parentElement;
    for (var p = n && n.previousElementSibling; p; p = p.previousElementSibling) if (p.classList.contains('nav-group')) return norm(ko(p.innerText.trim()));
    return '';
  }
  var tl = function (k, v) { return window.D && window.D.t ? window.D.t(k, v) : k; };
  var ko = function (x) { return window.D && window.D.tKo ? window.D.tKo(x) : x; }; /* 영어 라벨 → 한국어 원문으로 help.js 항목 찾기 */
  function textMatch(pats, label) {
    var L = norm(ko(label));
    for (var i = 0; i < pats.length; i++) {
      var p = String(pats[i]);
      if (p.charAt(0) === '~') { if (L.indexOf(norm(p.slice(1))) >= 0) return true; }
      else if (p.slice(-1) === '*') { if (L.indexOf(norm(p.slice(0, -1))) === 0) return true; }
      else if (L === norm(p)) return true;
    }
    return false;
  }

  /* ---------- 화면 · 항목 찾기 ---------- */
  var cache = { p: null, items: [], sel: BASE };
  function routeItems() {
    var p = path();
    if (cache.p === p) return cache;
    var items = help().items.filter(function (it) { return !it.r || new RegExp(it.r).test(p); });
    var sels = [BASE];
    items.forEach(function (it) { if (it.c && sels.indexOf(it.c) < 0) sels.push(it.c); });
    cache = { p: p, items: items, sel: sels.join(', ') };
    return cache;
  }
  function screenOf() {
    var p = path(), ss = help().screens || [];
    for (var i = 0; i < ss.length; i++) if (new RegExp(ss[i].m).test(p)) return ss[i];
    return null;
  }
  function findItem(el) {
    if (!el || el.closest('.asx-ui')) return null;
    var rc = routeItems(), z = zoneOf(el), label = null, grp = null;
    for (var i = 0; i < rc.items.length; i++) {
      var it = rc.items[i];
      if (it.z && it.z !== z) continue;
      if (it.c && !el.matches(it.c)) continue;
      if (!it.c && !el.matches(BASE)) continue;
      if (it.t) { if (label === null) label = labelOf(el); if (!textMatch(arr(it.t), label)) continue; }
      if (it.g) { if (grp === null) grp = groupOf(el); if (!textMatch(arr(it.g), grp)) continue; }
      return it;
    }
    return null;
  }
  function targetOf(node) {
    var sel = routeItems().sel;
    for (var el = node && node.closest ? node.closest(sel) : null, k = 0; el && k < 8; k++) {
      var it = findItem(el);
      if (it) return { el: el, it: it };
      el = el.parentElement && el.parentElement.closest(sel);
    }
    return null;
  }

  /* ---------- 스타일 ---------- */
  function injectStyle() {
    if (document.getElementById('asx-style')) return;
    var css = [
      '.asx-toggle{display:inline-flex;align-items:center;gap:6px;height:30px;padding:0 11px;margin-right:8px;border-radius:7px;',
      'border:1px solid rgba(255,255,255,.28);background:transparent;color:#fff;font:600 12.5px/1 inherit;cursor:pointer;white-space:nowrap}',
      '.asx-toggle .asx-sw{width:26px;height:15px;border-radius:9px;background:rgba(255,255,255,.3);position:relative;transition:background .15s}',
      '.asx-toggle .asx-sw:after{content:"";position:absolute;top:2px;left:2px;width:11px;height:11px;border-radius:50%;background:#fff;transition:left .15s}',
      '.asx-toggle[aria-pressed="true"]{background:#fff;color:#0B2026;border-color:#fff}',
      '.asx-toggle[aria-pressed="true"] .asx-sw{background:#FF3621}.asx-toggle[aria-pressed="true"] .asx-sw:after{left:13px}',
      '.asx-toggle.asx-float{position:fixed;left:14px;bottom:14px;z-index:10001;background:#0B2026}',
      '.asx-layer{position:fixed;inset:0;pointer-events:none;z-index:9998}',
      '.asx-dot{position:fixed;width:7px;height:7px;border-radius:50%;box-shadow:0 0 0 1.5px #fff;opacity:.95}',
      '.asx-hl{position:fixed;border:1.5px dashed #FF3621;border-radius:6px;pointer-events:none;z-index:9999}',
      '.asx-tip{position:fixed;z-index:10002;max-width:300px;padding:10px 12px;border-radius:8px;background:#0B2026;color:#fff;',
      'font:13px/1.45 "Pretendard Variable",Pretendard,"DM Sans",sans-serif;box-shadow:0 8px 24px rgba(11,32,38,.28);pointer-events:none;word-break:keep-all}',
      '.asx-tip .asx-w{font-weight:700;margin-bottom:3px}.asx-tip .asx-u{color:#C9D3DB}',
      '.asx-tip .asx-d{margin-top:6px;font-size:11.5px;color:#9FB0BC}.asx-tip .asx-d b{color:#DCE3E8;font-weight:600}',
      '.asx-tip .asx-v{margin-top:4px;font-size:11.5px;color:#9FB0BC}.asx-tip .asx-v b{color:#DCE3E8;font-weight:600}',
      '.asx-badge{display:inline-block;margin-top:7px;padding:2px 7px;border-radius:9px;font-size:11px;font-weight:700;color:#fff}',
      '.asx-panel{position:fixed;right:14px;bottom:14px;z-index:10001;max-width:360px;padding:10px 12px;border-radius:8px;background:#fff;',
      'border:1px solid #DCE0E5;box-shadow:0 6px 20px rgba(11,32,38,.14);font:12.5px/1.45 "Pretendard Variable",Pretendard,sans-serif;color:#1B3139;word-break:keep-all}',
      '.asx-panel{pointer-events:none;transition:opacity .15s}.asx-panel.asx-fade{opacity:.12}',
      '.asx-panel .asx-pt{font-weight:700;margin-bottom:4px;display:flex;align-items:center;gap:6px}',
      '.asx-panel .asx-pb{color:#5A6F77}.asx-panel .asx-leg{margin-top:6px;display:flex;gap:10px;font-size:11.5px;color:#5A6F77}',
      '.asx-panel .asx-leg i{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:4px;vertical-align:1px}',
    ].join('');
    var st = document.createElement('style'); st.id = 'asx-style'; st.textContent = css; document.head.appendChild(st);
  }

  /* ---------- 점 표시 ---------- */
  function scan() {
    scanQ = 0;
    if (!on || !layer) return;
    var rc = routeItems(), frag = document.createDocumentFragment(), seen = [], n = 0;
    var vw = window.innerWidth, vh = window.innerHeight;
    document.querySelectorAll(rc.sel).forEach(function (el) {
      if (el.closest('.asx-ui')) return;
      var it = findItem(el); if (!it) return;
      for (var p = el.parentElement; p; p = p.parentElement) if (seen.indexOf(p) >= 0) return;
      var r = el.getBoundingClientRect();
      if (!r.width || !r.height || r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) return;
      var cx = Math.min(vw - 1, Math.max(0, r.left + r.width / 2)), cy = Math.min(vh - 1, Math.max(0, r.top + Math.min(r.height / 2, 10)));
      var top = document.elementFromPoint(cx, cy);
      if (top && top.closest && top.closest('.asx-ui')) { layer.style.display = 'none'; top = document.elementFromPoint(cx, cy); layer.style.display = ''; }
      if (top && !el.contains(top) && !top.contains(el)) return;
      seen.push(el); n++;
      var d = document.createElement('span'); d.className = 'asx-dot';
      d.style.left = (r.right - 5) + 'px'; d.style.top = (r.top - 2) + 'px';
      d.style.background = COLORS[it.s || (screenOf() || {}).s || 'n'];
      frag.appendChild(d);
    });
    layer.innerHTML = ''; layer.appendChild(frag);
    layer.setAttribute('data-count', n);
    renderPanel();
  }
  function queue() { if (on && !scanQ) scanQ = requestAnimationFrame(scan); }

  /* ---------- 툴팁 · 화면 패널 ---------- */
  function esc(s) { return String(s || '').replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }
  function badge(s) { return '<span class="asx-badge" style="background:' + COLORS[s] + '">' + esc(tl(help().labels[s] || s)) + '</span>'; }
  function show(el, it) {
    var s = it.s || (screenOf() || {}).s || 'n';
    tip.innerHTML = '<div class="asx-w">' + esc(it.w) + '</div>' + (it.u && it.u !== '—' ? '<div class="asx-u">' + esc(it.u) + '</div>' : '') +
      (it.d && it.d !== '—' ? '<div class="asx-d"><b>Databricks</b> ' + esc(it.d) + '</div>' : '') +
      badge(s); /* T187AF — v(다른 플랫폼 이름 대응)는 고객 화면에 그리지 않음. */
    tip.style.display = 'block'; tip.style.left = '0px'; tip.style.top = '0px';
    var r = el.getBoundingClientRect(), tw = tip.offsetWidth, th = tip.offsetHeight;
    var x = Math.min(Math.max(8, r.left), window.innerWidth - tw - 8);
    var y = r.bottom + 8 + th > window.innerHeight ? r.top - th - 8 : r.bottom + 8;
    if (zoneOf(el) === 'side') { x = r.right + 10; y = Math.min(Math.max(8, r.top), window.innerHeight - th - 8); }
    tip.style.left = x + 'px'; tip.style.top = Math.max(8, y) + 'px';
    var hl = layer.querySelector('.asx-hl') || layer.appendChild(Object.assign(document.createElement('div'), { className: 'asx-hl' }));
    hl.style.left = (r.left - 3) + 'px'; hl.style.top = (r.top - 3) + 'px'; hl.style.width = (r.width + 6) + 'px'; hl.style.height = (r.height + 6) + 'px';
  }
  function hide() { cur = null; if (tip) tip.style.display = 'none'; var hl = layer && layer.querySelector('.asx-hl'); if (hl) hl.remove(); }
  function renderPanel() {
    if (!panel) return;
    var sc = screenOf();
    var leg = '<div class="asx-leg"><span><i style="background:' + COLORS.y + '"></i>' + tl('구현됨') + '</span><span><i style="background:' + COLORS.p + '"></i>' + tl('일부') + '</span><span><i style="background:' + COLORS.n + '"></i>' + tl('기획 화면') + '</span><span>· ' + tl('점 {n}개', { n: layer.getAttribute('data-count') || 0 }) + '</span></div>';
    panel.innerHTML = sc ? '<div class="asx-pt">' + tl('이 화면') + ' · ' + esc(sc.n) + ' ' + badge(sc.s).replace('margin-top:7px', '') + '</div><div class="asx-pb">' + esc(sc.b) + '</div>' + leg
      : '<div class="asx-pt">' + tl('이 화면') + ' · ' + tl('설명 준비 전') + '</div>' + leg;
  }

  /* ---------- 켜기 / 끄기 ---------- */
  function onMove(e) {
    if (!on || !panel) return;
    var r = panel.getBoundingClientRect(), inside = e.clientX >= r.left - 12 && e.clientX <= r.right && e.clientY >= r.top - 12 && e.clientY <= r.bottom;
    panel.classList.toggle('asx-fade', inside);
  }
  function onOver(e) {
    if (!on) return;
    var hit = targetOf(e.target);
    if (!hit) { if (cur && !(cur.contains && cur.contains(e.target))) hide(); return; }
    if (hit.el === cur) return;
    cur = hit.el; show(hit.el, hit.it);
  }
  function set(v) {
    on = !!v;
    if (toggleBtn) toggleBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    document.documentElement.classList.toggle('asx-on', on);
    if (on) {
      if (!layer) { layer = document.createElement('div'); layer.className = 'asx-layer asx-ui'; document.body.appendChild(layer); }
      if (!tip) { tip = document.createElement('div'); tip.className = 'asx-tip asx-ui'; tip.style.display = 'none'; document.body.appendChild(tip); }
      if (!panel) { panel = document.createElement('div'); panel.className = 'asx-panel asx-ui'; document.body.appendChild(panel); }
      layer.style.display = panel.style.display = '';
      queue();
    } else {
      hide();
      if (layer) { layer.innerHTML = ''; layer.style.display = 'none'; }
      if (panel) panel.style.display = 'none';
    }
  }
  function mountToggle() {
    /* T181A 머리글 "시연" 묶음(.demo-grp) 안 — 목업 전용임이 보이게. 없으면 예전 자리 */
    var grp = document.querySelector('.topbar .demo-grp');
    var host = grp || document.querySelector('.topbar .top-actions') || document.querySelector('.topbar');
    if (toggleBtn && toggleBtn.isConnected && (!host || host.contains(toggleBtn))) return;
    if (!toggleBtn) {
      toggleBtn = document.createElement('button');
      toggleBtn.type = 'button'; toggleBtn.className = 'asx-toggle asx-ui';
      toggleBtn.title = tl('메뉴 · 버튼 · 입력칸 설명과 구현 상태 보기');
      toggleBtn.innerHTML = '<span class="asx-sw"></span>' + tl('설명 모드');
      toggleBtn.addEventListener('click', function () { set(!on); });
    }
    toggleBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (grp) { toggleBtn.classList.remove('asx-float'); if (toggleBtn.parentNode !== grp || grp.lastChild !== toggleBtn) grp.appendChild(toggleBtn); }
    else if (host) { toggleBtn.classList.remove('asx-float'); host.insertBefore(toggleBtn, host.firstChild); }
    else { toggleBtn.classList.add('asx-float'); document.body.appendChild(toggleBtn); }
  }
  function wanted() {
    var q = location.search + '&' + (location.hash.split('?')[1] || '');
    return /(^|[?&])explain=1(&|$)/.test(q);
  }
  function start() {
    injectStyle();
    var root = document.getElementById('root') || document.body;
    var mo = new MutationObserver(function (muts) {
      for (var i = 0; i < muts.length; i++) if (!(muts[i].target.closest && muts[i].target.closest('.asx-ui'))) { mountToggle(); queue(); return; }
    });
    mo.observe(root, { childList: true, subtree: true });
    mountToggle();
    document.addEventListener('mouseover', onOver, true);
    document.addEventListener('focusin', onOver, true);
    document.addEventListener('mousemove', onMove, true);
    window.addEventListener('scroll', function () { hide(); queue(); }, true);
    window.addEventListener('resize', queue);
    window.addEventListener('hashchange', function () { hide(); cache.p = null; if (wanted()) set(true); queue(); });
    if (wanted()) set(true);
  }
  window.ASExplain = { set: set, isOn: function () { return on; }, find: function (el) { return findItem(el); }, count: function () { return layer ? +layer.getAttribute('data-count') : 0; } };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
