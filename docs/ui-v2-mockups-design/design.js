// 디자인 적용 층 — 원본 목업 위에서 화면을 그린 뒤 시각 규칙만 적용한다 (구조 · 문구는 그대로).
// 규칙 원본: docs/design-system.md "0. 아이콘은 꼭 필요할 때만" · "4. 아바타" · "6. 강조색"
// 1) 이모지 제거: 아바타 이모지 → 상세 머리 · 허브 카드만 이니셜 타일, 그 밖은 숨김 / 글 속 이모지 → 지움 (👍👎 → 낱말)
// 2) 아이콘 줄이기: 메뉴 · 헤더 도구 · 아이콘만 있는 버튼 · 상태 표시 · 펼침 화살표만 남김
// 3) 강조색: 같은 이름의 주 버튼이 여러 개이거나 표 · 목록 행 안에 있으면 보조 버튼으로 내림
// 4) 쪽 이동 · 5) 단순화: 카드 메타 1개 · 필터 하나로 · 2차 정보는 마우스 오버 (docs/ui-simplify.md)
// 6) 콘솔형 틀(T54): 접기 단추 · 밝은 로고 · 왼쪽 메뉴 아이콘 · 프로필 메뉴 · 모달 닫기 (docs/design-system.md 콘솔형 기준)
// 7) 알림 판(T82): 머리 아이콘은 종 하나 — 판 탭 확인할 일 · 알림 · 공지(최근 5건 · 처리 단추 없음), 아래 작업함 전체 보기(#/inbox) · 배지 9+
(function () {
  // T60A 언어 — 번역은 data.js D.t, 한국어 라벨로 찾는 표(NAV_IC · ROLE_DESC)는 D.tKo 로 되돌려 찾음
  const tl = (k, v) => (window.D && window.D.t ? window.D.t(k, v) : String(k).replace(/^[a-z]+\|/, ''));
  const ko = (s) => (window.D && window.D.tKo ? window.D.tKo(s) : s);
  // 0. 웹 글꼴 끄기(T92): 콘솔과 같은 시스템 글꼴만 쓰도록 원본의 DM Sans · DM Mono · Pretendard 링크를 뗀다 (design.css --font-sans)
  document.querySelectorAll('link[href*="fonts.googleapis.com"], link[href*="pretendard"]').forEach(l => l.remove());
  const EMOJI =/(?:[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}\u{2B50}\u{2B06}\u{2194}\u{2190}-\u{2199}]️?)/u;
  const EMOJI_G = new RegExp(EMOJI.source, 'gu');
  const KEEP_EMOJI = /[→↑↓↔←✓✗★]/; // 글자 기호는 유지
  const WORD = { '👍': '좋아요', '👎': '아쉬움' };
  const PICK_ICON = { '📘': 'book', '🧾': 'list', '🌴': 'calendar', '⚖️': 'shield', '⚖': 'shield', '📈': 'chart', '🏨': 'table' };

  const ico = (n, s) => {
    const node = (window.AS_ICONS || {})[n] || [];
    return `<svg class="as-ic" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${s <= 14 ? 2 : 1.75}" stroke-linecap="round" stroke-linejoin="round">` +
      node.map(([t, a]) => `<${t} ${Object.entries(a).map(([k, v]) => `${k.replace(/[A-Z]/g, m => '-' + m.toLowerCase())}="${v}"`).join(' ')}/>`).join('') + '</svg>';
  };
  const initialOf = (txt) => { const t = (txt || '').replace(EMOJI_G, '').replace(/^[\s"'“(]+/, '').trim(); return t ? Array.from(t)[0].toUpperCase() : '·'; };

  // ---------- 1. 아바타 ----------
  function avatars(root) {
    root.querySelectorAll('.agent-ico:not([data-as])').forEach(el => {
      el.dataset.as = '1';
      const card = el.closest('.agent-card');
      const head = el.closest('.detail-head');
      const ws = el.closest('.page-head');
      // 이니셜 타일은 에이전트 정체성이 필요한 곳(허브 카드 · 에이전트 상세 머리)에만. 스킬 · 데이터 · 과제 · 외부 원천은 글자만
      const h = location.hash || '#/home';
      const agentPage = /^#\/(hub|agents)\//.test(h) || (!!card && /^#\/(home|hub)\b/.test(h));
      if ((card || head || ws) && agentPage && !el.closest('.kind-card')) {
        let name = '';
        if (card) name = (card.querySelector('.nm') || {}).textContent;
        else if (head) name = (head.querySelector('h1, .page-title, h2') || {}).textContent;
        else name = (ws.querySelector('h1, .page-title') || {}).textContent;
        el.textContent = initialOf(name);
        el.classList.add('as-initial');
        el.style.background = '';
        el.style.fontSize = '';
      } else {
        el.classList.add('as-hide');
        const td = el.closest('td');
        if (td && !td.textContent.replace(EMOJI_G, '').trim()) {
          td.classList.add('as-hide');
          const th = td.closest('table') && td.closest('table').querySelector('thead tr');
          if (th && th.cells[td.cellIndex] && !th.cells[td.cellIndex].textContent.trim()) th.cells[td.cellIndex].classList.add('as-hide');
        }
      }
    });
    root.querySelectorAll('.pin .em:not([data-as])').forEach(el => { el.dataset.as = '1'; el.classList.add('as-hide'); });
  }

  // ---------- 1b. 글 속 이모지 ----------
  function emojis(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: n => (EMOJI.test(n.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT),
    });
    const list = []; while (walker.nextNode()) list.push(walker.currentNode);
    list.forEach(t => {
      const p = t.parentElement; if (!p || p.closest('.as-hide, script, style')) return;
      const raw = t.nodeValue; const only = raw.trim();
      // 아이콘 고르기 칸 (과제 아이콘 등): 이모지 하나만 든 작은 타일 → 선 아이콘
      if (PICK_ICON[only] && p.children.length === 0 && !p.closest('td, .att, .todo, .chip, .src, .file-row')) {
        p.innerHTML = ico(PICK_ICON[only], 18); p.classList.add('as-pick'); return;
      }
      let v = raw.replace(EMOJI_G, m => (KEEP_EMOJI.test(m) ? m : (WORD[m.replace('️', '')] || '')));
      v = v.replace(/^\s+(?=\S)/, raw.match(/^\s*/)[0].length && p.firstChild !== t ? ' ' : '').replace(/\s{2,}/g, ' ');
      if (v !== raw) t.nodeValue = v;
      if (!v.trim() && p.childNodes.length === 1 && p.tagName === 'SPAN') p.classList.add('as-hide');
    });
  }

  // ---------- 2. 아이콘 줄이기 ----------
  const KEEP = [
    '.sidebar .nav-item', '.sidebar .new-btn', '.topbar', '.icon-btn', '.check .ci', '.composer .send', '.send',
    '.empty .ico', '.searchbox', '.hub-search', '.crumb', '.sel-box', '.toggle', '.note', '.approve-card .row:first-child',
    '.score-ring', '.statebox', '.as-pick', '.wstep .n', '.typing', '.gen-step', '.drawer-h', '.modal-h > button', '.ask-bar .send', '.pager',
  ].join(',');
  const DISCLOSURE = /^(chevron-right|chevron-down|chevron-left|chevron-up)$/;
  function icons(root) {
    root.querySelectorAll('svg.as-ic:not([data-as])').forEach(svg => {
      svg.dataset.as = '1';
      const key = svg.dataset.ic || '';
      if (svg.closest(KEEP)) return;
      const ctl = svg.closest('button, a, .btn, .chip, .tab, .step-pill');
      // 아이콘만 있는 버튼 (닫기 · 더보기 · 보내기 등)
      if (ctl && !ctl.textContent.trim()) return;
      // 펼침 · 이동 화살표 (기능 신호)
      if (DISCLOSURE.test(key) && !(ctl && ctl.textContent.trim().length > 0 && ctl.classList.contains('btn'))) return;
      // 상태 표시: 성공 · 주의 · 오류 아이콘이 배지 · 안내 안에서 뜻을 더할 때
      svg.classList.add('as-hide');
    });
    // 아이콘만 담던 상자 (섹션 머리 · 종류 카드 · 할 일 행)
    root.querySelectorAll('.sec-h .ic-box, .sec-h > .ic, .kind-card > .ki, .todo > .t-ico, .stp .flag').forEach(b => {
      if (!b.dataset.as) { b.dataset.as = '1'; if (!b.textContent.trim()) b.classList.add('as-hide'); }
    });
  }

  // ---------- 3. 강조색 ----------
  function accents(root) {
    const prim = Array.from(root.querySelectorAll('.btn.primary, .btn.green'));
    const byLabel = {};
    prim.forEach(b => { const k = b.textContent.trim(); (byLabel[k] = byLabel[k] || []).push(b); });
    prim.forEach(b => {
      const k = b.textContent.trim();
      const inRow = b.closest('td, .todo, .file-row, .att, .agent-card .ft, .kind-card, .grid > .card .row');
      if ((byLabel[k].length > 1 || inRow) && !b.closest('.modal-f, .page-head, .detail-head .actions')) b.classList.add('as-quiet');
    });
  }

  // ---------- 4. 쪽 이동: 목록 바닥의 얇은 줄 · 한 쪽이면 "전체 N개"만 ----------
  function pagers(root) {
    root.querySelectorAll('.pager').forEach(p => {
      const nums = Array.from(p.querySelectorAll('.pgb')).filter(b => /^\d+$/.test(b.textContent.trim()));
      const single = nums.length <= 1;
      p.classList.toggle('as-single', single);
      // 원본 글자 노드는 건드리지 않음 (React 가 계속 갱신) — 한 쪽이면 data-total 로 "전체 N개"를 겹쳐 보임
      const lab = p.querySelector(':scope > span');
      if (lab) {
        const m = lab.textContent.match(/\/\s*([\d,]+)개/);
        if (single && m) { lab.dataset.total = `전체 ${m[1]}개`; lab.classList.add('as-total'); }
        else { delete lab.dataset.total; lab.classList.remove('as-total'); }
      }
      const box = p.parentElement;
      if (box && box.classList.contains('card') && box.children.length === 1) box.classList.add('as-pager-box');
    });
  }


  // ---------- 5. 단순화 (docs/ui-simplify.md) — 구조 · 문구는 그대로, 표시만 줄인다 ----------
  // 카드 메타: 숫자 1개(별점, 없으면 사용자 수)만 보이고 나머지는 마우스 오버 · 분류 태그는 숨김
  // 허브 필터: 도메인 칩 한 줄만, 출처(사내 · 외부)는 "필터" 버튼 안으로 · 템플릿 띠는 한 줄 링크로
  function simplify(root) {
    root.querySelectorAll('.agent-card:not([data-simp])').forEach(card => {
      card.dataset.simp = '1';
      const ft = card.querySelector('.ft'); if (!ft) return;
      const kids = Array.from(ft.children);
      const star = ft.querySelector('.stars');
      let primary = [];
      if (star) primary = [star, star.nextElementSibling].filter(Boolean);
      else { const u = kids.find(k => /사용자/.test(k.textContent)); if (u) primary = [u]; }
      kids.forEach(k => {
        if (primary.includes(k)) k.classList.add('as-meta-main');
        else if (k.classList.contains('badge')) k.classList.add('as-meta-tag');
        else k.classList.add('as-meta-more');
      });
      const ds = card.querySelector('.ds'); if (ds && !ds.title) ds.title = ds.textContent;
      card.querySelectorAll('.top .badge.blue').forEach(b => b.classList.add('as-quiet-badge'));
    });
    // 허브 필터 줄
    root.querySelectorAll('.hub-search').forEach(hs => {
      const row = hs.nextElementSibling;
      if (!row || row.dataset.simp || !row.classList.contains('between')) return;
      const groups = row.querySelectorAll(':scope > .chips');
      if (groups.length < 2) return;
      row.dataset.simp = '1'; row.classList.add('as-filter-row');
      groups[0].classList.add('as-chips-quiet');
      const more = groups[1]; more.classList.add('as-filter-pop', 'as-chips-quiet');
      const btn = document.createElement('button');
      btn.className = 'btn sm as-filter-btn'; btn.type = 'button';
      const label = () => { const on = more.querySelector('.chip.on'); const v = on ? on.textContent.trim() : '전체'; btn.textContent = v === '전체' ? '필터' : '필터 · ' + v; };
      label();
      btn.addEventListener('click', e => { e.stopPropagation(); row.classList.toggle('as-pop-open'); });
      more.addEventListener('click', () => setTimeout(() => { label(); row.classList.remove('as-pop-open'); }, 0));
      document.addEventListener('click', e => { if (!row.contains(e.target)) row.classList.remove('as-pop-open'); });
      const tools = row.querySelector(':scope > .hub-tools'); // 보기 전환 · 정렬(T59)은 필터 단추 오른쪽
      if (tools) row.insertBefore(btn, tools); else row.appendChild(btn);
    });
    // 방식 배지(노코드 · 코드 · 스킬 기반 · 외부 에이전트)는 상태가 아니므로 글자만
    root.querySelectorAll('.badge:not([data-simp])').forEach(b => {
      b.dataset.simp = '1';
      if (/^(노코드|코드|스킬 기반|노코드 · 흐름|외부 에이전트)$/.test(b.textContent.trim())) b.classList.add('as-quiet-badge');
    });
    const hb = root.querySelector('.hub-search .badge'); if (hb) hb.classList.add('as-hide');
    // 템플릿 띠 → 한 줄 링크
    root.querySelectorAll('.page > .card:not([data-simp])').forEach(c => {
      const b = c.querySelector(':scope > div > b');
      if (b && b.textContent.trim() === '템플릿으로 만들기') { c.dataset.simp = '1'; c.classList.add('as-tpl-line'); }
    });
  }


  // ---------- 5b. 칩 아이콘 (T183A) — 의미 있는 칩(즐겨찾기 · 별점 · 인증 · 공식 · 인기 · 최근)에만 작은 색 아이콘, 나머지 칩은 글자만 ----------
  // 색은 아이콘에만 (design.css --c-ico-*). 아이콘 세트에 불꽃이 없어 여기서 더함 (lucide flame, ISC)
  if (window.AS_ICONS && !window.AS_ICONS.flame) window.AS_ICONS.flame = [['path', { d: 'M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.07-2.14-.22-4.05 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.15.43-2.29 1-3a2.5 2.5 0 0 0 2.5 2.5z' }]];
  const CHIP_IC = [
    [/^(즐겨찾기|별점)/, 'star', 'fav'], [/^(인증|공식|새로 공식)/, 'success', 'cert'],
    [/^(많이 쓰는|인기)/, 'flame', 'hot'], [/^최근/, 'clock', 'recent'],
  ];
  function chipIcons(root) {
    root.querySelectorAll('.chip').forEach(c => {
      const lab = ko(Array.from(c.childNodes).filter(n => n.nodeType === 3).map(n => n.nodeValue).join('').trim());
      if (c.dataset.asCi === lab) return;
      const old = c.querySelector(':scope > .as-chip-ic'); if (old) old.remove();
      c.dataset.asCi = lab;
      const hit = CHIP_IC.find(([re]) => re.test(lab)); if (!hit) return;
      const w = document.createElement('span'); w.className = 'as-chip-ic ' + hit[2]; w.setAttribute('aria-hidden', 'true'); w.innerHTML = ico(hit[1], 14);
      w.firstChild.dataset.as = '1'; c.insertBefore(w, c.firstChild);
    });
  }

  // ---------- 6. 콘솔형 틀 (T54) — 밝은 상단 막대 · 왼쪽 메뉴 아이콘 · 프로필 메뉴 · 모달 닫기 ----------
  // 구조 · 문구는 그대로 두고 껍데기 요소만 덧붙인다. 아이콘은 왼쪽 메뉴에만 (본문은 icons() 규칙 그대로)
  const NAV_IC = {
    '노코드': 'wand', '스킬': 'skill', '프레임워크(코드)': 'code', '멀티 에이전트': 'flow', '데이터 질문(Genie)': 'table',
    '문서 Q&A': 'doc', '문서 Q&A': 'doc', '에이전트': 'agent', '데이터 · 지식': 'dataset', '연결': 'link',
    '품질 현황': 'quality', '비용': 'cost', '사용량': 'activity', '사내 포털': 'globe', 'IT 헬프데스크': 'help',
    'Databricks 워크스페이스': 'external', '현황 대시보드': 'chart', '과제': 'project',
  };
  /* T175E — 표에 없는 메뉴도 원본 MENU 의 아이콘 이름(data-ic)으로 그림 — 아이콘 빠진 메뉴 0 */
  const NAV_DIC = { sparkles: 'skill', bot: 'agent', db: 'knowledge', briefcase: 'project', store: 'hub' };
  const navDic = (el) => { const d = el.dataset && el.dataset.ic; if (!d) return null; const k = NAV_DIC[d] || d; return (window.AS_ICONS || {})[k] ? k : null; };
  const ROLE_DESC = {
    '사용자': '허브에서 쓰고, 새 에이전트를 만들어 시험하고, 과제에 게시를 요청합니다. 데이터는 내 Databricks 권한대로 보입니다.',
    '과제 오너': '게시를 승인하고 품질 · 예산 · 구성원을 관리합니다.',
    '관리자': '플랫폼 설정 · 정책 · 엔진 사용 여부를 관리합니다.',
  };
  function navLabel(el) { return Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.nodeValue).join('').trim(); }
  function consoleShell() {
    const top = document.querySelector('.topbar');
    if (top && !top.querySelector('.as-collapse')) {
      const b = document.createElement('button');
      b.className = 'icon-btn as-collapse'; b.type = 'button'; b.title = tl('메뉴 접기'); b.innerHTML = ico('sidebar', 18); b.dataset.as = '1';
      b.addEventListener('click', () => { const h = document.documentElement; h.dataset.nav = h.dataset.nav === 'collapsed' ? '' : 'collapsed'; });
      top.insertBefore(b, top.firstChild);
    }
    // 로고: Databricks 겹층 마크 + 앱 이름 + Beta (자체 "A" 로고는 쓰지 않음)
    document.querySelectorAll('.topbar .brand img').forEach(img => {
      if (!/databricks-mark\.svg$/.test(img.getAttribute('src') || '')) { img.setAttribute('src', 'brand/databricks-mark.svg'); img.setAttribute('height', '20'); img.setAttribute('alt', 'Databricks'); }
      const br = img.parentElement;
      if (br && !br.querySelector('.as-app-name')) { const t = document.createElement('span'); t.className = 'as-app-name'; t.textContent = 'Agent Studio'; br.appendChild(t); }
      if (br && !br.querySelector('.as-beta') && !top.querySelector('.badge.amber')) { const t = document.createElement('span'); t.className = 'as-beta'; t.textContent = 'Beta'; br.appendChild(t); }
    });
    // 알림(종) 하나로 (T82) — 작업함 · 공지 단추는 두지 않고, 종 배지 = 확인할 일 수
    bellBadge(top);
    document.querySelectorAll('.sidebar .nav-item').forEach(el => {
      if (el.querySelector('svg')) return;
      const n = NAV_IC[ko(navLabel(el))] || navDic(el) || (el.classList.contains('ext') ? 'external' : null);
      if (!n) return;
      const w = document.createElement('span'); w.className = 'as-nav-ic'; w.style.display = 'inline-flex'; w.innerHTML = ico(n, el.closest('.side-foot') ? 16 : 17); /* T175E 묶음 밖 메뉴(17)와 같은 크기 */
      w.firstChild.dataset.as = '1'; el.insertBefore(w, el.firstChild);
    });
    document.querySelectorAll('.sidebar .pin').forEach(el => {
      if (el.querySelector('.as-nav-ic')) return;
      const w = document.createElement('span'); w.className = 'as-nav-ic'; w.style.display = 'inline-flex'; w.innerHTML = ico('chat', 16);
      w.firstChild.dataset.as = '1'; el.insertBefore(w, el.firstChild);
    });
    // 모달: 오른쪽 위 닫기(X) — 덮개를 누른 것과 같게 닫음
    document.querySelectorAll('.scrim > .modal > .modal-h').forEach(h => {
      if (h.querySelector('.as-modal-x, button')) return;
      const x = document.createElement('button'); x.type = 'button'; x.className = 'as-modal-x'; x.title = tl('닫기'); x.innerHTML = ico('close', 16);
      x.firstChild.dataset.as = '1';
      x.addEventListener('click', e => { e.stopPropagation(); const sc = h.closest('.scrim'); if (sc) sc.click(); });
      h.appendChild(x);
    });
  }
  // ---------- 7. 알림 판 (T82) ----------
  const badgeText = (n) => (n > 9 ? '9+' : String(n));
  const RECENT = 5;
  const NOTICES = [
    { k: '공지', t: '12. 15 (월) 02:00~04:00 플랫폼 정기 점검', s: '점검 중에는 대화 · 게시가 잠시 멈춥니다 · 관리자 · 오늘', isNew: true },
    { k: '공지', t: '표준 스킬 3종 새로 인증 — 출장비 계산 · 설비 이력 조회 · 회의록 요약', s: '스킬 메뉴에서 바로 쓸 수 있습니다 · 12. 09' },
  ];
  const STATIC_NOTES = [
    { k: '내 요청', t: '"부품 납기 위험 알림" 접근 요청', s: '정민호 님 승인 대기 · 어제' },
    { k: '내 요청', t: '"사내 규정 · 인사 헬프데스크" v3 게시 요청 승인됨', s: '12. 08 09:10' },
    { k: '내 요청', t: '"작업자 정보" 표 권한 요청', s: '인사팀 승인 대기 · 오늘 23:40' },
  ];
  /* global inboxOf, PUB */
  function todoItems() {
    const role = window.__role || 'member';
    try { if (typeof inboxOf === 'function') return inboxOf(role); } catch (e) { /* 원본 범위 밖이면 데이터로 */ }
    return ((window.D || {}).inbox || []).filter(i => i.id !== 6 && i.roles.split(',').includes(role));
  }
  function noteItems() {
    let pub = [];
    try { if (typeof PUB === 'object' && PUB) pub = PUB.notes.map(n => ({ k: '알림', t: n.t, s: n.sub, go: '#/agents/regs-hr/publish', isNew: true })); } catch (e) { pub = []; }
    return [...pub, ...STATIC_NOTES];
  }
  function todoCount(top) {
    const d = top.querySelector('.icon-btn[data-k="inbox"] > .dot');
    const n = d ? parseInt(d.textContent, 10) : NaN;
    return Number.isFinite(n) ? n : todoItems().length;
  }
  function bellBadge(top) {
    const bell = top && top.querySelector('.icon-btn[data-k="bell"]'); if (!bell) return;
    bell.setAttribute('aria-haspopup', 'dialog');
    let b = bell.querySelector(':scope > .as-badge');
    if (!b) { b = document.createElement('span'); b.className = 'as-badge'; b.dataset.as = '1'; bell.appendChild(b); }
    const n = todoCount(top);
    const txt = badgeText(n);
    if (b.textContent !== txt) b.textContent = txt;
    b.hidden = n <= 0;
    bell.setAttribute('aria-label', n > 0 ? tl('알림 · 확인할 일 {n}건', { n }) : tl('알림'));
  }
  function closeNtf() { const p = document.querySelector('.as-ntf'); if (p) p.remove(); const b = document.querySelector('.topbar .icon-btn[data-k="bell"]'); if (b) b.setAttribute('aria-expanded', 'false'); }
  function openNtf(bell, tab) {
    closeNtf();
    const top = bell.closest('.topbar');
    const todos = todoItems(), notes = noteItems();
    const p = document.createElement('div'); p.className = 'as-ntf'; p.setAttribute('role', 'dialog'); p.setAttribute('aria-label', tl('알림'));
    const r = bell.getBoundingClientRect();
    p.style.top = (r.bottom + 6) + 'px'; p.style.right = Math.max(8, window.innerWidth - r.right - 8) + 'px';
    const esc = (v) => String(v == null ? '' : v).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const row = (i, k) => `<button type="button" class="it${i.isNew ? ' new' : ''}" data-go="${esc(i.go || '')}"><div class="k">${esc(k || i.k)}</div><div class="t">${esc(i.title || i.t)}</div><div class="s">${esc(i.sub || i.s)}</div></button>`;
    const LIST = {
      // 최근 몇 건만 빠른 확인용 · 처리 단추 없음 — 누르면 작업함 페이지(#/inbox, T83)의 그 항목으로
      todo: todos.length ? todos.slice(0, RECENT).map(i => row({ ...i, go: '#/inbox?item=' + encodeURIComponent(i.id) }, i.kind)).join('') : '<div class="em">' + tl('확인할 일이 없습니다') + '</div>',
      note: notes.length ? notes.slice(0, RECENT).map((i, k) => row({ ...i, go: '#/inbox?tab=note&item=n' + k })).join('') : '<div class="em">' + tl('새 알림이 없습니다') + '</div>',
      notice: NOTICES.slice(0, RECENT).map((i, k) => row({ ...i, go: '#/inbox?tab=notice&item=a' + k })).join(''),
    };
    const n = todoCount(top);
    p.innerHTML = `<div class="hd"><b>${tl('알림')}</b></div>` +
      `<div class="tbs" role="tablist">` +
      `<button type="button" class="tb" data-t="todo" role="tab">${tl('확인할 일')}<span class="n">${badgeText(n)}</span></button>` +
      `<button type="button" class="tb" data-t="note" role="tab">${tl('알림')}<span class="n">${badgeText(notes.length)}</span></button>` +
      `<button type="button" class="tb" data-t="notice" role="tab">${tl('공지')}${NOTICES.some(x => x.isNew) ? '<span class="as-badge dot" aria-label="' + tl('새 공지') + '"></span>' : ''}</button></div>` +
      `<div class="ls"></div><div class="ft"><button type="button" class="all">${tl('작업함 전체 보기')}</button></div>`;
    const ls = p.querySelector('.ls');
    const show = (t) => { p.querySelectorAll('.tb').forEach(x => { const on = x.dataset.t === t; x.classList.toggle('on', on); x.setAttribute('aria-selected', on); }); ls.innerHTML = LIST[t]; p.dataset.tab = t; };
    p.addEventListener('click', ev => {
      ev.stopPropagation();
      const tb = ev.target.closest('.tb'); if (tb) { show(tb.dataset.t); return; }
      const it = ev.target.closest('.it'); if (it) { closeNtf(); if (it.dataset.go) location.hash = it.dataset.go; return; }
      if (ev.target.closest('.all')) { closeNtf(); location.hash = '#/inbox' + (p.dataset.tab && p.dataset.tab !== 'todo' ? '?tab=' + p.dataset.tab : ''); }   // 작업함 페이지 (T83)
    });
    show(tab || 'todo');
    document.body.appendChild(p);
    bell.setAttribute('aria-expanded', 'true');
  }
  // 종 클릭은 원본(작업함 서랍 열기)보다 먼저 잡아 판을 연다 — 캡처 단계에서 멈춤
  document.addEventListener('click', e => {
    const bell = e.target.closest && e.target.closest('.topbar .icon-btn[data-k="bell"]');
    if (bell) {
      e.stopPropagation(); e.preventDefault();
      if (document.querySelector('.as-ntf')) closeNtf(); else openNtf(bell);
      return;
    }
    if (!e.target.closest || !e.target.closest('.as-ntf')) closeNtf();
  }, true);
  document.addEventListener('keydown', e => { if (e.key === 'Escape') closeNtf(); });
  window.addEventListener('hashchange', closeNtf);
  window.AS_NTF_OPEN = (tab) => { const b = document.querySelector('.topbar .icon-btn[data-k="bell"]'); if (b) openNtf(b, tab); };

  function profileMenu(e) {
    const av = e.target.closest('.topbar .avatar');
    const menu = document.querySelector('.as-prof');
    if (menu && !av && !e.target.closest('.as-prof')) { menu.remove(); return; }
    if (!av) return;
    if (menu) { menu.remove(); return; }
    /* T181A 시연 인물 — 이름 · 메일 · 과제마다 역할 (원본 window.__persona · __personaSum) */
    const P = window.__persona || { name: '정다온', mail: 'daon.jung@hanbit.example' };
    const role = P.admin ? '관리자' : '과제마다 다름';
    const D = window.D || {}, cur = D.lang || 'ko', mine = D.userLang ? D.userLang() : '';
    const m = document.createElement('div'); m.className = 'as-prof';
    m.innerHTML = `<div class="pf-h"><div class="pf-av">${av.textContent.trim()}</div><div><div class="pf-nm">${P.name}</div><div class="pf-em">${P.mail || ''}</div></div></div>` +
      `<div class="pf-role"><div class="pf-k">${tl('내 역할')}</div><div class="pf-rv">${tl(role)}</div><div class="pf-rd">${window.__personaSum ? window.__personaSum() : (ROLE_DESC[role] || '')}</div></div>` +
      `<button type="button" data-go="#/me/connections">${ico('link', 16)}${tl('내 연결')}</button><button type="button" data-go="#/me/calls">${ico('history', 16)}${tl('통화 기록')}</button>` +
      `<button type="button" data-go="#/me/settings" class="pf-dlg">${ico('users', 16)}${tl('부재 중 대리 승인')}<span class="pf-dlg-st" style="margin-left:auto;font-size:11.5px;opacity:.7">${D.deleg && D.deleg.mine && D.deleg.mine.on ? tl('켜짐') : tl('꺼짐')}</span></button>` + /* T140D */
      `<button type="button" data-go="#/me/settings">${ico('settings', 16)}${tl('설정')}</button><button type="button">${ico('play', 16)}${tl('둘러보기')}</button>` +
      /* T60A 언어(빠른 바꾸기, T174B 이름 "언어"로 — 자세한 곳은 설정 › 언어 · 형식) — 고르면 내 언어로 저장(localStorage as-lang) 후 새로 고침, 안 고르면 조직 기본 언어 → 브라우저 언어 */
      `<div class="pf-lang"><div class="pf-k">${ico('globe', 14)}${tl('언어')}</div><div class="pf-seg" role="radiogroup">` +
      (D.LANGS || [['ko', '한국어'], ['en', 'English']]).map(([k, l]) => `<button type="button" role="radio" class="pf-lg${cur === k ? ' on' : ''}" aria-checked="${cur === k}" data-lang="${k}">${l}</button>`).join('') +
      `</div>${mine ? `<button type="button" class="pf-lg-reset" data-lang="">${tl('조직 기본 언어 따름')}</button>` : ''}</div>` +
      `<button type="button">${ico('logout', 16)}${tl('로그아웃')}</button>`;
    m.querySelectorAll('svg').forEach(s => { s.dataset.as = '1'; });
    m.addEventListener('click', ev => { const bt = ev.target.closest('button'); if (bt && bt.dataset.lang !== undefined) { m.remove(); if (window.D && window.D.setLang && (bt.dataset.lang || '') !== (window.D.userLang ? window.D.userLang() : '')) window.D.setLang(bt.dataset.lang); return; } if (bt) { if (bt.dataset.go) location.hash = bt.dataset.go; m.remove(); } }); /* T129B 내 연결 · 통화 기록 */
    document.body.appendChild(m);
  }
  document.addEventListener('click', profileMenu);

  function route() {
    const h = (location.hash || '#/home').replace(/^#\//, '').split(/[?]/)[0].split('/');
    const r = h[0] === 'hub' && h[1] ? 'hub-detail' : h[0] === 'agents' && h[1] && h[1] !== 'new' ? 'agent-detail' : h[0] || 'home';
    document.documentElement.dataset.route = r;
  }
  window.addEventListener('hashchange', route);

  function mode() {
    const admin = /^#\/admin/.test(location.hash);
    document.documentElement.dataset.mode = admin ? 'admin' : '';
  }
  window.addEventListener('hashchange', mode);

  function run() {
    const root = document.getElementById('root'); if (!root) return;
    mode(); route();
    obs.disconnect();
    try { avatars(root); emojis(root); icons(root); accents(root); pagers(root); simplify(root); chipIcons(root); consoleShell(); } finally { obs.observe(root, { childList: true, subtree: true, characterData: true }); }
  }
  let t = 0;
  const obs = new MutationObserver(() => { cancelAnimationFrame(t); t = requestAnimationFrame(run); });
  document.addEventListener('DOMContentLoaded', () => {
    const root = document.getElementById('root');
    obs.observe(root, { childList: true, subtree: true, characterData: true });
    setTimeout(run, 50);
  });
  window.AS_DESIGN_RUN = run;
})();
