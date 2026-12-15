import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Outlet, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { AssistantButton, AssistantDock } from '../objects/home/assistant'
import { BrandMark, Drawer, EmptyState, ErrorState, Icon, Loading, Toaster, fmtAgo } from '../shared/kit'
import { useWho } from '../shared/role'
import { isAdminPath } from './adminNav'
import { useInbox, type InboxItem } from './inboxApi'
import { NoticeBand, type Notice } from './NoticeBand'
import { routeOf } from './routeOf'
import { AdminSidebar, Sidebar } from './Sidebar'

export { useInbox } from './inboxApi'
export type { InboxItem, InboxResp } from './inboxApi'

/** 머리 막대 · 왼쪽 메뉴 접기 — 목업 디자인 층(design.js consoleShell)의 <html data-nav="collapsed"> 그대로 */
const NAV_KEY = 'as.nav'
function useNavCollapse() {
  const [shut, setShut] = useState(() => { try { return localStorage.getItem(NAV_KEY) === 'collapsed' } catch { return false } })
  useEffect(() => {
    const h = document.documentElement
    if (shut) h.dataset.nav = 'collapsed'; else delete h.dataset.nav
    try { localStorage.setItem(NAV_KEY, shut ? 'collapsed' : '') } catch { /* 기억 못 해도 됨 */ }
  }, [shut])
  return [shut, () => setShut((x) => !x)] as const
}

/** 목업 프로필 메뉴(.as-prof) — 이름 · 메일 · 내 역할 + 실제 있는 화면만 (목업의 둘러보기 · 언어 등 앱에 없는 기능은 뺌) */
function ProfileMenu({ onClose, admin }: { onClose: () => void; admin: boolean }) {
  const who = useWho()
  const nav = useNavigate()
  const me = who.me
  const name = me?.display_name || me?.email || ''
  const go = (to: string) => { onClose(); nav(to) }
  const roleV = who.isAdmin ? '관리자' : '과제마다 다름'
  const roleD = who.isAdmin ? '플랫폼 설정 · 정책 · 승인 규칙을 관리합니다. 과제 안 역할은 과제마다 다릅니다.'
    : '과제마다 사용자 · 과제 오너 · 만드는 사람 중 하나입니다. 데이터는 내 Databricks 권한대로 보입니다.'
  return (
    <div className="as-prof" role="menu" onMouseDown={(e) => e.stopPropagation()}>
      <div className="pf-h"><div className="pf-av">{(name[0] || '?').toUpperCase()}</div><div><div className="pf-nm">{name}</div><div className="pf-em">{me?.email}</div></div></div>
      <div className="pf-role"><div className="pf-k">내 역할</div><div className="pf-rv">{roleV}</div><div className="pf-rd">{roleD}</div></div>
      <button type="button" role="menuitem" onClick={() => go('/me/accounts')}><Icon name="link" size={16} />내 연결</button>
      <button type="button" role="menuitem" onClick={() => go('/me/memory')}><Icon name="memory" size={16} />내 기억 보기 · 지우기</button>
      <button type="button" role="menuitem" onClick={() => go('/me/menu')}><Icon name="settings" size={16} />메뉴 편집</button>
      {who.isAdmin && (admin
        ? <button type="button" role="menuitem" onClick={() => go('/home')}><Icon name="chevron-left" size={16} />Agent Studio 로 돌아가기</button>
        : <button type="button" role="menuitem" onClick={() => go('/admin/overview')}><Icon name="admin" size={16} />관리 콘솔</button>)}
    </div>
  )
}

type NtfTab = 'todo' | 'note' | 'notice'
const badgeText = (n: number) => (n > 9 ? '9+' : String(n))
const RECENT = 5

/** 알림 판 — 목업 디자인 층 .as-ntf: 탭 확인할 일 · 알림 · 공지(최근 5건 · 처리 단추 없음), 아래 작업함 전체 보기 */
function NotifyPanel({ anchor, onClose }: { anchor: DOMRect; onClose: () => void }) {
  const q = useInbox()
  const ann = useQuery({ queryKey: ['announcements'], queryFn: () => api<{ items: Notice[] }>('/api/announcements'), staleTime: 5 * 60_000, retry: 0 })
  const nav = useNavigate()
  const [tab, setTab] = useState<NtfTab>('todo')
  const todo = q.data?.todo || []
  const notes = [...(q.data?.notices || []), ...(q.data?.mine || [])]
  const notices = (ann.data?.items || []).filter((n) => (n.where || 'band') !== 'none')
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    const d = () => onClose()
    document.addEventListener('keydown', k); document.addEventListener('mousedown', d)
    return () => { document.removeEventListener('keydown', k); document.removeEventListener('mousedown', d) }
  }, [onClose])
  const open = (to: string) => { onClose(); nav(to) }
  const row = (key: string, k: string, t: string, sub: string, to: string | null, isNew?: boolean) => (
    <button type="button" key={key} className={`it${isNew ? ' new' : ''}`} onClick={() => (to ? open(to) : onClose())}>
      <div className="k">{k}</div><div className="t">{t}</div>{sub && <div className="s">{sub}</div>}
    </button>
  )
  const sub = (i: InboxItem) => [i.sub, i.at ? fmtAgo(i.at) : ''].filter(Boolean).join(' · ')
  const list = tab === 'todo'
    ? (todo.length ? todo.slice(0, RECENT).map((i) => row(i.id, `${i.kind_label}${i.project ? ` · ${i.project.name}` : ''}`, i.title, sub(i), `/inbox?tab=todo&item=${encodeURIComponent(i.id)}`)) : <div className="em">확인할 일이 없습니다</div>)
    : tab === 'note'
      ? (notes.length ? notes.slice(0, RECENT).map((i) => row(i.id, i.kind_label || '알림', i.title, [i.status_label, sub(i)].filter(Boolean).join(' · '),
        q.data?.notices.includes(i) ? i.to : `/inbox?tab=mine&item=${encodeURIComponent(i.id)}`)) : <div className="em">새 알림이 없습니다</div>)
      : (notices.length ? notices.slice(0, RECENT).map((n) => row(n.id, '공지', n.title, (n.body || '').slice(0, 80), null)) : <div className="em">공지가 없습니다</div>)
  return (
    <div className="as-ntf" role="dialog" aria-label="알림" style={{ top: anchor.bottom + 6, right: Math.max(8, window.innerWidth - anchor.right - 8) }}
      onMouseDown={(e) => e.stopPropagation()}>
      <div className="hd"><b>알림</b></div>
      <div className="tbs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === 'todo'} className={`tb ${tab === 'todo' ? 'on' : ''}`} onClick={() => setTab('todo')}>확인할 일<span className="n">{badgeText(todo.length)}</span></button>
        <button type="button" role="tab" aria-selected={tab === 'note'} className={`tb ${tab === 'note' ? 'on' : ''}`} onClick={() => setTab('note')}>알림<span className="n">{badgeText(notes.length)}</span></button>
        <button type="button" role="tab" aria-selected={tab === 'notice'} className={`tb ${tab === 'notice' ? 'on' : ''}`} onClick={() => setTab('notice')}>공지{notices.length > 0 && <span className="as-badge dot" aria-label="공지 있음" />}</button>
      </div>
      <div className="ls">
        {q.isLoading && <Loading compact />}
        {q.error && <ErrorState error={q.error} compact onRetry={() => q.refetch()} />}
        {(q.data?.warnings || []).slice(0, 1).map((w) => <div key={w} className="note warn" style={{ margin: '6px 12px' }}>{w}</div>)}
        {q.data && list}
      </div>
      <div className="ft"><button type="button" className="all" onClick={() => open(`/inbox${tab === 'note' ? '?tab=mine' : ''}`)}>작업함 전체 보기</button></div>
    </div>
  )
}

/** 머리 막대 — 목업 Topbar + 디자인 층 그대로: 접기 · 로고(Beta) · 검색 · (관리자) 관리 콘솔 · 도우미 · 알림(종) · 사람.
 *  목업의 역할 보기 · 설명 모드는 시연 전용이라 실제 앱에는 없음. 작업함 단추는 목업처럼 숨김(알림 판의 "작업함 전체 보기") */
function Topbar({ onInbox, onSearch, admin, onCollapse, collapsed }:
  { onInbox: () => void; onSearch: () => void; admin: boolean; onCollapse: () => void; collapsed: boolean }) {
  const who = useWho()
  const inbox = useInbox()
  const nav = useNavigate()
  const [prof, setProf] = useState(false)
  const [ntf, setNtf] = useState<DOMRect | null>(null)
  const bell = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!prof) return
    const f = () => setProf(false)
    document.addEventListener('mousedown', f)
    return () => document.removeEventListener('mousedown', f)
  }, [prof])
  const todo = inbox.data?.todo.length || 0
  const me = who.me
  const name = me?.display_name || me?.email || ''
  const collapse = (
    <button type="button" className="icon-btn as-collapse" title={collapsed ? '메뉴 펼치기' : '메뉴 접기'} aria-label={collapsed ? '메뉴 펼치기' : '메뉴 접기'} aria-pressed={collapsed} onClick={onCollapse}>
      <Icon name="sidebar" size={18} />
    </button>
  )
  const brand = <a href="/home" className="brand-link" onClick={(e) => { e.preventDefault(); nav('/home') }} style={{ display: 'flex' }}><BrandMark badge={admin ? null : 'Beta'} /></a>
  const avatar = (
    <div className="avatar" role="button" tabIndex={0} title={me?.email} aria-label="내 메뉴" aria-haspopup="menu" aria-expanded={prof}
      onMouseDown={(e) => e.stopPropagation()} onClick={() => setProf((x) => !x)} onKeyDown={(e) => { if (e.key === 'Enter') setProf((x) => !x) }}>
      {(name[0] || '?').toUpperCase()}
    </div>
  )
  return (
    <>
      <div className="topbar">
        {collapse}
        {brand}
        {admin
          ? <span className="badge amber">관리 콘솔</span>
          : (
            <div className="searchbox" role="button" tabIndex={0} style={{ cursor: 'pointer' }} onClick={onSearch} onKeyDown={(e) => { if (e.key === 'Enter') onSearch() }}>
              <Icon name="search" size={16} />에이전트 · 스킬 · 데이터 · 과제 검색<span className="kbd">{/Mac/i.test(navigator.platform) ? '⌘K' : 'Ctrl K'}</span>
            </div>
          )}
        <div className="top-actions">
          {!admin && who.isAdmin && <button type="button" className="btn sm" style={{ marginRight: 4 }} onClick={() => nav('/admin/overview')}>관리 콘솔</button>}
          <AssistantButton />
          {admin
            ? <button type="button" className="btn sm" onClick={() => nav('/home')}>Agent Studio 로 돌아가기</button>
            : <>
              <button type="button" className="icon-btn" data-k="inbox" title="작업함" aria-label="작업함" onClick={onInbox}><Icon name="inbox" size={19} />{todo > 0 && <span className="dot">{todo}</span>}</button>
              <button type="button" ref={bell} className="icon-btn" data-k="bell" title="알림" aria-haspopup="dialog" aria-expanded={!!ntf}
                aria-label={todo > 0 ? `알림 · 확인할 일 ${todo}건` : '알림'}
                onMouseDown={(e) => e.stopPropagation()} onClick={() => setNtf(ntf ? null : bell.current!.getBoundingClientRect())}>
                <Icon name="bell" size={19} /><span className="as-badge" hidden={todo <= 0}>{badgeText(todo)}</span>
              </button>
            </>}
          {avatar}
        </div>
      </div>
      {prof && <ProfileMenu admin={admin} onClose={() => setProf(false)} />}
      {ntf && <NotifyPanel anchor={ntf} onClose={() => setNtf(null)} />}
    </>
  )
}

type DrawerTab = 'todo' | 'mine'

/** 작업함 서랍 — 목업 Inbox(): 탭 처리할 것 · 내 요청 · 알림, 행 = .todo, 아래 "작업함 전체 보기" */
export function InboxDrawer({ onClose, tab0 = 'todo' }: { onClose: () => void; tab0?: DrawerTab | 'notices' }) {
  const q = useInbox()
  const nav = useNavigate()
  const [tab, setTab] = useState<DrawerTab>(tab0 === 'todo' ? 'todo' : 'mine')
  const items = (tab === 'todo' ? q.data?.todo || [] : [...(q.data?.mine || []), ...(q.data?.notices || [])]) as InboxItem[]
  const open = (to: string) => { onClose(); nav(to) }
  return (
    <Drawer title="작업함" onClose={onClose}
      head={
        <div style={{ padding: '6px 18px 0' }}>
          <div className="tabs" style={{ marginBottom: 6 }}>
            <button type="button" className={`tab ${tab === 'todo' ? 'on' : ''}`} onClick={() => setTab('todo')}>처리할 것<span className="n alert">{q.data?.todo.length ?? 0}</span></button>
            <button type="button" className={`tab ${tab === 'mine' ? 'on' : ''}`} onClick={() => setTab('mine')}>내 요청 · 알림<span className="n">{(q.data?.mine.length ?? 0) + (q.data?.notices.length ?? 0)}</span></button>
          </div>
        </div>
      }
      foot={<a className="tp-link" role="button" tabIndex={0} onClick={() => open(`/inbox${tab === 'mine' ? '?tab=mine' : ''}`)}>작업함 전체 보기</a>}>
      {q.isLoading && <Loading />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {(q.data?.warnings || []).map((w) => <div key={w} className="note warn mb8">{w}</div>)}
      {q.data && items.length === 0 && <EmptyState icon="check" title={tab === 'todo' ? '모두 처리했습니다' : '보낸 요청 · 새 알림이 없습니다'} />}
      <div style={{ margin: '0 -18px' }}>
        {items.slice(0, 30).map((i) => {
          const notice = q.data?.notices.includes(i)
          return (
            <div key={i.id} className="todo" style={{ cursor: 'pointer', padding: '13px 18px' }} role="link" tabIndex={0}
              onClick={() => open(notice ? i.to : `/inbox?tab=${tab}&item=${encodeURIComponent(i.id)}`)}>
              <div className="t-main">
                <div className="small t-kind" style={{ fontSize: 11.5 }}>{i.kind_label}{i.project ? ` · ${i.project.name}` : ''}</div>
                <div className="t-title">{i.title}</div><div className="t-sub">{[i.sub, i.at ? fmtAgo(i.at) : ''].filter(Boolean).join(' · ')}</div>
              </div>
              {i.status_label ? <span className={`badge ${i.status === 'approved' ? 'green' : i.status === 'rejected' ? 'red' : 'amber'}`}>{i.status_label}</span> : <Icon name="chevron-right" size={16} className="faint" />}
            </div>
          )
        })}
      </div>
    </Drawer>
  )
}

interface SearchGroup { kind: string; label: string; items: { id: string; title: string; sub?: string; to: string }[] }
const HF_N = 4

/** 머리 검색(⌘K · Ctrl K) — 목업 HeadFind: .scrim > .modal.pk-modal.hf-modal, 종류별 4개, 위아래 · Enter */
export function SearchPalette({ onClose }: { onClose: () => void }) {
  const [q, setQ] = useState('')
  const [deb, setDeb] = useState('')
  const nav = useNavigate()
  useEffect(() => { const t = setTimeout(() => setDeb(q.trim()), 220); return () => clearTimeout(t) }, [q])
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [onClose])
  const r = useQuery({ queryKey: ['search', deb], queryFn: () => api<{ groups: SearchGroup[]; warnings?: string[] }>(`/api/search?q=${encodeURIComponent(deb)}`), enabled: deb.length > 0 })
  const groups = (r.data?.groups || []).filter((g) => g.items.length)
  const flat = groups.flatMap((g) => g.items.slice(0, HF_N).map((i) => ({ ...i, kind: g.kind })))
  const n = groups.reduce((t, g) => t + g.items.length, 0)
  const [cur, setCur] = useState(0)
  useEffect(() => setCur(0), [deb])
  const go = (to: string) => { onClose(); nav(to) }
  return (
    <div className="scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="modal pk-modal hf-modal" role="dialog" aria-label="검색">
        <div className="modal-b">
          <div className="hub-search pk-search">
            <Icon name="search" size={15} />
            <input autoFocus aria-label="검색" value={q} onChange={(e) => setQ(e.target.value)} placeholder="에이전트 · 스킬 · 데이터 · 지식 · 연결 · 과제 찾기"
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') { e.preventDefault(); setCur((c) => Math.min(c + 1, flat.length - 1)) }
                if (e.key === 'ArrowUp') { e.preventDefault(); setCur((c) => Math.max(c - 1, 0)) }
                if (e.key === 'Enter' && flat[cur]) go(flat[cur].to)
              }} />
            {deb && r.data && <span className="small muted">{n}개</span>}
          </div>
          <div className="pk-list hf-list mt8" style={{ maxHeight: 380 }}>
            {!deb && <div className="pk-empty small muted">이름 일부만 써도 됩니다 — 내 권한으로 볼 수 있는 것만 나옵니다</div>}
            {deb && r.isLoading && <Loading compact />}
            {r.error && <ErrorState error={r.error} compact />}
            {deb && r.data && n === 0 && <div className="pk-empty small muted">볼 수 있는 것 중 맞는 것이 없습니다</div>}
            {groups.map((g) => (
              <div key={g.kind}>
                <div className="hf-g small muted" style={{ padding: '6px 12px 4px', background: 'var(--oat, #F7F5F2)', fontWeight: 600 }}>
                  {g.label} · {g.items.length}개{g.items.length > HF_N ? ` — ${HF_N}개만 보임` : ''}
                </div>
                {g.items.slice(0, HF_N).map((i) => {
                  const idx = flat.findIndex((f) => f.kind === g.kind && f.id === i.id)
                  return (
                    <div key={i.id} className={`pk-row hf-row ${idx === cur ? 'on' : ''}`} data-k={g.kind} onMouseEnter={() => setCur(idx)} onClick={() => go(i.to)}>
                      <div className="pk-txt"><div className="pk-n">{i.title}</div>{i.sub && <div className="pk-m">{i.sub}</div>}</div>
                    </div>
                  )
                })}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

export function AdminDenied() {
  const nav = useNavigate()
  return (
    <div className="page wide">
      <h1 className="page-title mb12">관리 콘솔</h1>
      <div className="card">
        <EmptyState icon="lock" title="권한 없음 — 관리 콘솔은 플랫폼 관리자만 볼 수 있습니다"
          action={<button type="button" className="btn" onClick={() => nav('/home')}>Agent Studio 로 돌아가기</button>}>
          플랫폼 관리자 그룹 가입은 관리자에게 요청하세요.
        </EmptyState>
      </div>
    </div>
  )
}

export function Shell() {
  const who = useWho()
  const [params, setParams] = useSearchParams()
  const [drawer, setDrawer] = useState<DrawerTab | null>(params.get('inbox') === '1' ? 'todo' : null)
  const [search, setSearch] = useState(false)
  const [collapsed, toggleNav] = useNavCollapse()
  const loc = useLocation()
  const onAdmin = isAdminPath(loc.pathname)
  const admin = onAdmin && who.isAdmin
  const denied = onAdmin && who.ready && !who.isAdmin
  useEffect(() => { if (admin) document.documentElement.dataset.mode = 'admin'; else delete document.documentElement.dataset.mode }, [admin])
  useEffect(() => { document.documentElement.dataset.route = routeOf(loc.pathname) }, [loc.pathname])
  useEffect(() => {
    if (params.get('inbox') === '1') {
      setDrawer('todo')
      params.delete('inbox')
      setParams(params, { replace: true })
    }
  }, [params, setParams])
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'k') { e.preventDefault(); setSearch(true) } }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [])
  useEffect(() => { document.querySelector('.main')?.scrollTo?.(0, 0) }, [loc.pathname])
  // 목업 App: .app > .topbar + .body(.sidebar + .main) — 관리 콘솔은 .app.admin-mode
  return (
    <div className={`app${admin ? ' admin-mode' : ''}`}>
      <Topbar onInbox={() => setDrawer('todo')} onSearch={() => setSearch(true)} admin={admin} onCollapse={toggleNav} collapsed={collapsed} />
      <div className="body">
        {admin ? <AdminSidebar /> : <Sidebar />}
        <main className="main">
          {who.me && !who.me.has_user_token && <div className="note warn" role="status" style={{ margin: '14px 34px 0' }}>내 권한으로 대화 · 데이터 조회를 할 수 없는 상태입니다 — 관리자에게 앱 사용자 권한 설정을 요청하세요.</div>}
          {!admin && <NoticeBand />}
          {denied ? <AdminDenied /> : onAdmin && !who.ready ? <Loading /> : <Outlet />}
        </main>
      </div>
      {drawer && <InboxDrawer tab0={drawer} onClose={() => setDrawer(null)} />}
      {search && <SearchPalette onClose={() => setSearch(false)} />}
      <AssistantDock />
      <Toaster />
    </div>
  )
}

export function NotFound() {
  // 목업: <div class="page"><div class="card"><StateBox kind="empty" title="찾을 수 없는 화면입니다" …/></div></div>
  return <div className="page"><div className="card"><EmptyState title="찾을 수 없는 화면입니다" action={<a className="btn sm primary" href="/home">홈으로</a>}>주소가 바뀌었거나 없는 화면입니다</EmptyState></div></div>
}

