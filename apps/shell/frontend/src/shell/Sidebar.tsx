// 왼쪽 메뉴 — 목업 Sidebar · AdminConsole 메뉴 마크업 · class 그대로 (T190A 항목 · T194S 모양). 셸 머리 · 작업함 · 검색은 Shell.tsx.
import { Fragment, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { Icon, type IconName } from '../shared/kit'
import { useWho } from '../shared/role'
import { ADMIN_MENU, adminActive, type AdminEntry } from './adminNav'
import { served, useMyMenu, useSaveMyMenu } from './menuApi'
import { activeNav, projectPath, type ResolvedGroup, type ResolvedItem } from './nav'
import { ownerTodo, useInbox } from './inboxApi'
import './menu.css'

interface Pin { id: string; display_name: string; access: string }

function useShortcuts() {
  const pins = useQuery({ queryKey: ['me', 'pins'], queryFn: () => api<{ items: Pin[] }>('/api/me/pins'), staleTime: 60_000 })
  const noPins = pins.isSuccess && pins.data.items.length === 0
  const turns = useQuery({ queryKey: ['hub', 'me', 'turns'], queryFn: () => api<{ items: any[] }>('/api/hub/me/turns'), staleTime: 60_000, enabled: noPins })
  const cards = useQuery({ queryKey: ['hub', 'cards', 'all'], queryFn: () => api<{ items: { id: string; access: string }[] }>('/api/hub/cards?scope=all'), staleTime: 60_000, enabled: noPins })
  return useMemo(() => {
    if (pins.data?.items.length) return pins.data.items.map((p) => ({ id: p.id, name: p.display_name, access: p.access }))
    const seen = new Map<string, string>()
    const live = new Set((cards.data?.items || []).filter((c) => c.access === 'ok').map((c) => c.id))
    for (const t of turns.data?.items || []) if (!seen.has(t.agent_id) && live.has(String(t.agent_id))) seen.set(t.agent_id, t.agent_display_name)
    return [...seen.entries()].slice(0, 4).map(([id, name]) => ({ id, name, access: 'ok' }))
  }, [pins.data, turns.data, cards.data])
}

/** 목업 묶음 제목(접기) — <button class="nav-group">제목<I down|right 13/></button> */
function Fold({ label, shut, onClick }: { label: string; shut: boolean; onClick: () => void }) {
  return (
    <button type="button" className="nav-group" aria-expanded={!shut} onClick={onClick}>
      {label}<Icon name={shut ? 'chevron-right' : 'chevron-down'} size={13} />
    </button>
  )
}

/** 목업 디자인 층 NAV_IC — 묶음 안 메뉴도 이름으로 아이콘을 붙임(design.js consoleShell). 표에 없으면 메뉴 정의의 아이콘 */
const NAV_IC: Record<string, IconName> = {
  '노코드': 'wand', '스킬': 'skill', '프레임워크(코드)': 'code', '멀티 에이전트': 'flow', '데이터 질문(Genie)': 'table', '문서 Q&A': 'doc',
  '에이전트': 'agent', '데이터 · 지식': 'dataset', '연결': 'link', '품질 현황': 'quality', '비용': 'cost', '사용량': 'activity',
  '현황 대시보드': 'chart', '과제': 'project',
}
const navIcon = (it: ResolvedItem): IconName => NAV_IC[it.label] || (it.icon === 'sparkles' ? 'skill' : it.icon)

/** 왼쪽 메뉴 — 목업 Sidebar 마크업 · class 그대로 (.sidebar.grouped 아래 평평하게: 새 에이전트 · 메뉴 · 묶음 제목 · 바로가기 · 사내 링크 · side-foot).
 *  항목 · 조건 · 숫자는 nav.ts · menuApi(트랙 A). '내 과제 관리' = 오너 과제가 있을 때만, 하위 4개는 nav-sub2 */
export function Sidebar() {
  const who = useWho()
  const loc = useLocation()
  const nav = useNavigate()
  const { groups, q, me } = useMyMenu()
  const save = useSaveMyMenu()
  const inbox = useInbox()
  const shortcuts = useShortcuts()
  const [closedLocal, setClosedLocal] = useState<string[]>([])
  const visibleItems = groups.flatMap((g) => g.items.filter((i) => i.visible))
  const on = activeNav(loc.pathname, loc.search, visibleItems)
  const links = q.data?.platform?.config.links || []
  const own = me.shortcuts || []
  const collapsed = new Set([...(me.collapsed || []), ...closedLocal])
  const toggle = (id: string) => {
    if (groups.some((g) => g.id === id)) {
      const c = new Set(me.collapsed || [])
      if (c.has(id)) c.delete(id); else c.add(id)
      save.mutate({ ...me, collapsed: [...c] })
    } else setClosedLocal((x) => (x.includes(id) ? x.filter((y) => y !== id) : [...x, id]))
  }
  const count = (id: string) => (id === 'inbox' ? inbox.data?.todo.length || 0
    : id === 'my-projects-approvals' ? ownerTodo(inbox.data?.todo || [], (k) => who.pjRole(k) === 'owner').length : 0)
  const item = (it: ResolvedItem, head: boolean) => {
    const n = count(it.id)
    const mine = it.id === 'my-projects'
    const sub = mine || !!it.sub
    const cls = ['nav-item', head ? '' : 'txt', sub ? 'nav-sub' : '', it.sub ? 'nav-sub2' : '', on === it.id ? 'on' : ''].filter(Boolean).join(' ')
    return (
      <button type="button" key={it.id} data-ic={sub ? undefined : navIcon(it)} className={cls}
        onClick={() => nav(it.perProject ? projectPath(it.to, null) : it.to)} aria-current={on === it.id ? 'page' : undefined} title={it.desc}>
        {!sub && <Icon name={navIcon(it)} size={17} />}{it.label}{n > 0 && <span className="count">{n}</span>}
      </button>
    )
  }
  const group = (g: ResolvedGroup) => {
    const items = g.items.filter((i) => i.visible)
    if (!items.length) return null
    if (g.id === 'head') return <Fragment key={g.id}>{items.map((i) => item(i, true))}</Fragment>
    const shut = collapsed.has(g.id)
    return (
      <Fragment key={g.id}>
        <Fold label={g.label} shut={shut} onClick={() => toggle(g.id)} />
        {!shut && items.map((i) => item(i, false))}
      </Fragment>
    )
  }
  const pinsShut = collapsed.has('shortcuts')
  return (
    <nav className="sidebar grouped menu-v2" aria-label="주 메뉴">
      <button type="button" className={`new-btn ${/^\/(new|create)(\/|$)/.test(loc.pathname) ? 'on' : ''}`}
        onClick={() => nav(served('new') ? '/new' : '/agents/new')}>
        <Icon name="plus" size={17} strokeWidth={2.4} />새 에이전트
      </button>
      {(q.data?.warnings || []).slice(0, 1).map((w) => <div key={w} className="menu-warn" role="status">{w}</div>)}
      {groups.map(group)}
      <Fold label="바로가기" shut={pinsShut} onClick={() => toggle('shortcuts')} />
      {!pinsShut && shortcuts.length === 0 && own.length === 0 && <div className="xsmall muted" style={{ padding: '2px 8px 6px' }}>허브에서 별표를 누르면 여기에 고정됩니다</div>}
      {!pinsShut && shortcuts.map((s) => (
        <div key={s.id} className="pin" role="link" tabIndex={0} title={s.access === 'ok' ? s.name : '접근 필요'}
          onClick={() => nav(`/hub/${s.id}/${s.access === 'ok' ? 'chat' : 'about'}`)} onKeyDown={(e) => e.key === 'Enter' && nav(`/hub/${s.id}/chat`)}>
          <span className="as-nav-ic" style={{ display: 'inline-flex' }}><Icon name="chat" size={16} /></span>
          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.name}</span>
          {s.access !== 'ok' && <span className="badge amber" style={{ marginLeft: 'auto' }}>접근 필요</span>}
        </div>
      ))}
      {!pinsShut && own.map((s) => (
        <div key={s.to} className="pin" role="link" tabIndex={0} onClick={() => nav(s.to)} onKeyDown={(e) => e.key === 'Enter' && nav(s.to)}>
          <span className="as-nav-ic" style={{ display: 'inline-flex' }}><Icon name="chat" size={16} /></span>
          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.label}</span>
        </div>
      ))}
      {links.length > 0 && <div className="nav-group" style={{ cursor: 'default' }}>사내 링크</div>}
      {links.map((l) => (
        <a key={l.id} className="nav-item ext txt" title={l.url} href={l.url} target={l.new_tab === false ? undefined : '_blank'} rel="noopener noreferrer" style={{ textDecoration: 'none' }}>
          <Icon name="external" size={17} />{l.label}{l.new_tab !== false && <span className="ext-ar">↗</span>}
        </a>
      ))}
      <div className="side-foot">
        <div className="nav-sep" />
        <button type="button" className={`nav-item ${loc.pathname === '/me/menu' ? 'on' : ''}`} onClick={() => nav('/me/menu')}><Icon name="settings" size={16} />메뉴 편집</button>
      </div>
    </nav>
  )
}

/** 목업 AdminConsole 메뉴 아이콘 (이름 → 목업 별칭 반영) — 항목 · 순서 · 숫자는 adminNav.ts(트랙 A) */
const ADMIN_IC: Record<string, IconName> = {
  overview: 'home', projects: 'project', users: 'users', groups: 'users', api: 'key', models: 'agent', coding: 'code', runtime: 'server',
  profiles: 'layers', engines: 'flow', channels: 'chat', templates: 'template', stdskills: 'skill', tools: 'tool', connectors: 'plug',
  official: 'hub', assistant: 'hand', policy: 'shield', approvals: 'check', audit: 'list', retention: 'clock', cost: 'cost', dash: 'chart',
  deploy: 'upload', alerts: 'bell', settings: 'settings', menu: 'list', notice: 'doc', previews: 'eye',
}

/** 관리 콘솔 왼쪽 메뉴 — 목업 AdminConsole .sidebar: 캡션 · 묶음 제목 · 항목(아이콘 17) · side-foot 돌아가기 */
export function AdminSidebar() {
  const loc = useLocation()
  const nav = useNavigate()
  const inbox = useInbox()
  const cur = adminActive(loc.pathname)
  const [closed, setClosed] = useState<Record<string, boolean>>({})
  const groups: { name: string; items: AdminEntry[] }[] = []
  for (const n of ADMIN_MENU) {
    const last = groups[groups.length - 1]
    if (last && last.name === n.group) last.items.push(n); else groups.push({ name: n.group, items: [n] })
  }
  const item = (n: AdminEntry) => {
    const c = n.countKind ? inbox.data?.counts?.[n.countKind] || 0 : 0
    return (
      <button type="button" key={n.id} className={`nav-item ${cur === n.id ? 'on' : ''}`} onClick={() => nav(`/admin/${n.id}`)} aria-current={cur === n.id ? 'page' : undefined}>
        <Icon name={ADMIN_IC[n.id] || n.icon} size={17} />{n.label}{c > 0 && <span className="count badge lava" style={{ height: 18 }}>{c}</span>}
      </button>
    )
  }
  return (
    <nav className="sidebar admin" aria-label="관리 메뉴">
      <div className="nav-caption">관리 콘솔</div>
      {groups.map((g, i) => !g.name ? <Fragment key={`g${i}`}>{g.items.map(item)}</Fragment> : (
        <Fragment key={g.name}>
          <Fold label={g.name} shut={!!closed[g.name]} onClick={() => setClosed({ ...closed, [g.name]: !closed[g.name] })} />
          {!closed[g.name] && g.items.map(item)}
        </Fragment>
      ))}
      <div className="side-foot">
        <div className="nav-sep" />
        <button type="button" className="nav-item" onClick={() => nav('/home')}><Icon name="chevron-left" size={17} />Agent Studio 로 돌아가기</button>
      </div>
    </nav>
  )
}
