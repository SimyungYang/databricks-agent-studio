// 허브 — 공식 에이전트를 찾아 쓰는 화면 (설계 결정 "허브 = 공식 에이전트", 목업 HubList · HubDetail · HubAbout · 대화).
// 목록 = 허브 공식 + 등록된 외부 A2A (GET /api/hub/cards), 상세는 과제 · 팀 공개 에이전트도 링크로 열림(scope=all).
// 대화 = SSE (사용자 권한 그대로), 도구 실행 확인 카드 승인 · 거절 재개, 도움 됨 · 아쉬움 = MLflow 피드백(같은 트레이스).
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, DetailHead, DetailTabs, Details, EmptyState, EntityAvatar, ErrorState, Field, Icon, Loading, Modal,
  Note, PageHead, Pagination, fmtAgo, fmtTime, paginate, toast, usePageParams,
} from '../../shared/kit'
import { useWho } from '../../shared/role'
import { ChatPanel, turnsFromHistory } from './ChatPanel'
import { HelperChat, useHelperId } from './HelperChat'
import { hubSort, isHelperCard, recommend, type HubSort } from './hub'

export interface HubApp { name: string; url?: string | null; state: string; down: boolean; detail?: string | null }
export interface HubCard {
  id: string; source: 'internal' | 'external'; display_name: string; name: string; description: string; project_key?: string | null
  project_name: string; owner_email?: string; category: string; authoring_mode: string; runtime: string; semver: string
  access: 'ok' | 'locked' | 'requested'; request?: { id: string; status: string } | null
  rating: { score: number | null; votes: number; up: number; down: number }; users: number; example_questions: string[]
  published_at?: string; is_builder: boolean; card_url?: string; uses?: { skills: string[]; tools: string[]; knowledge: string[] }
  recent?: { semver: string; status: string; created_at: string }[]; card?: any; model?: string | null
  scope?: 'official' | 'team' | 'private'; official?: { team: string; contact?: string | null; since?: string | null; until?: string | null } | null
  app?: HubApp | null
}
export interface HubSession { session_id: string; agent_id: string; agent_display_name?: string; title: string; last_at: string; last_status: string; turns: number }

export function useCards() {
  return useQuery({ queryKey: ['hub', 'cards'], queryFn: () => api<{ items: HubCard[] }>('/api/hub/cards'), staleTime: 30_000 })
}
export function usePins() {
  return useQuery({ queryKey: ['me', 'pins'], queryFn: () => api<{ items: { id: string }[] }>('/api/me/pins'), staleTime: 60_000, retry: 0 })
}
export function useMySessions(agentId?: string) {
  return useQuery({ queryKey: ['hub', 'me', 'sessions', agentId || 'all'],
    queryFn: () => api<{ items: HubSession[] }>(`/api/hub/me/sessions${agentId ? `?agent_id=${agentId}` : ''}`), staleTime: 15_000 })
}

export function PinButton({ id }: { id: string }) {
  const pins = usePins()
  const qc = useQueryClient()
  const on = !!pins.data?.items.some((p) => p.id === id)
  const m = useMutation({
    mutationFn: () => api(`/api/me/pins/${encodeURIComponent(id)}`, { method: on ? 'DELETE' : 'POST' }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['me', 'pins'] }); toast(on ? '즐겨찾기에서 뺐습니다' : '즐겨찾기에 넣었습니다') },
  })
  return (
    <button type="button" className={`icon-ghost ${on ? 'on' : ''}`} aria-pressed={on} title={on ? '즐겨찾기 빼기' : '즐겨찾기'} disabled={m.isPending || pins.isError}
      onClick={(e) => { e.stopPropagation(); m.mutate() }}><Icon name="star" size={16} /></button>
  )
}

const owner = (c: HubCard) => c.official ? `담당 ${c.official.team}` : c.source === 'external' ? `외부 · ${c.project_name}` : c.project_name

export function AgentCard({ c, why }: { c: HubCard; why?: string }) {
  const nav = useNavigate()
  return (
    <div className="card agent-card" role="link" tabIndex={0} onClick={() => nav(`/hub/${c.id}/about`)} onKeyDown={(e) => e.key === 'Enter' && nav(`/hub/${c.id}/about`)}>
      <div className="top">
        <EntityAvatar kind={c.source === 'external' ? 'external' : 'agent'} seed={c.id} label={c.display_name} />
        <div><div className="nm">{c.display_name}</div><div className="by">{owner(c)} · 누적 사용자 {c.users.toLocaleString()}명</div></div>
        <div className="row nowrap">
          {c.access === 'locked' && <Badge tone="warn" icon="lock">접근 필요</Badge>}
          {c.access === 'requested' && <Badge tone="info">요청함</Badge>}
          {c.source === 'external' && <Badge tone="info">외부</Badge>}
        </div>
      </div>
      <div className="ds">{c.description || '소개가 아직 없습니다'}</div>
      {why && <div className="small strong">{why}</div>}
      <div className="ft">
        {c.rating.score != null ? <><span className="rating">★ {c.rating.score}</span><span>({c.rating.votes})</span></> : <span>의견 {c.rating.votes}건</span>}
        <span className="badge outline" style={{ marginLeft: 'auto' }}>{c.category}</span>
      </div>
    </div>
  )
}

const SORTS: [HubSort, string][] = [['users', '많이 쓰는 순'], ['new', '새 공식 됨'], ['rating', '별점 높은 순'], ['name', '이름 순']]

export function HubList() {
  const who = useWho()
  const nav = useNavigate()
  const [sp, setSp] = useSearchParams()
  const pg = usePageParams(24)
  const q = useCards()
  const ses = useMySessions()
  const [text, setText] = useState(sp.get('q') || '')
  const [ext, setExt] = useState(false)
  const cat = sp.get('cat') || '전체'
  const src = sp.get('src') || '전체'
  const view = sp.get('view') === 'table' ? 'table' : 'card'
  const sort = (sp.get('sort') as HubSort) || 'users'
  const set = (k: string, v: string, dflt = '전체') => { const n = new URLSearchParams(sp); if (v && v !== dflt) n.set(k, v); else n.delete(k); n.delete('page'); setSp(n) }
  const items = q.data?.items || []
  const cats = useMemo(() => ['전체', ...new Set(items.map((c) => c.category))], [items])
  const t = text.trim().toLowerCase()
  const list = hubSort(items.filter((c) => (cat === '전체' || c.category === cat) && (src === '전체' || (src === '외부' ? c.source === 'external' : c.source === 'internal'))
    && (!t || `${c.display_name} ${c.description} ${c.project_name} ${c.official?.team || ''}`.toLowerCase().includes(t))), sort)
  const page = paginate(list, pg.page, pg.size)
  const plain = cat === '전체' && src === '전체' && !t && sort === 'users' && view === 'card'
  const rec = plain ? recommend(items, ses.data?.items || []) : []
  const canRegister = who.isAdmin || (who.me?.projects || []).some((p) => p.roles.includes('owners'))
  return (
    <div className="page list-area">
      <PageHead title="허브" actions={<>
        {canRegister && <Button onClick={() => setExt(true)}>외부 에이전트 등록</Button>}
        <Button onClick={() => nav('/agents')}>내 에이전트</Button></>} />
      <div className="hub-search"><Icon name="search" size={19} className="faint" />
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="무엇을 하는 에이전트를 찾으세요? 예) 경비 정산 · 계약서 검토" aria-label="에이전트 찾기" /></div>
      <div className="between">
        <div className="chips">{cats.map((c) => <Chip key={c} on={cat === c} onClick={() => set('cat', c)}>{c}</Chip>)}</div>
        <div className="row">
          <div className="chips">{['전체', '사내', '외부'].map((s) => <Chip key={s} size="sm" on={src === s} onClick={() => set('src', s)}>{s}</Chip>)}</div>
          <div className="seg" role="group" aria-label="보기">{[['card', '카드'], ['table', '표']].map(([k, l]) =>
            <button key={k} type="button" className={view === k ? 'on' : ''} onClick={() => set('view', k, 'card')}>{l}</button>)}</div>
        </div>
      </div>
      {q.isLoading && <Loading rows={3} height={120} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {rec.length > 0 && <><h3 className="mt8">추천</h3><div className="grid g3">{rec.map(({ c, why }) => <AgentCard key={c.id} c={c} why={why} />)}</div></>}
      {q.data && <div className="between mt8"><h3 style={{ margin: 0 }}>{src === '외부' ? '공식 외부 에이전트' : '모든 공식 에이전트'} <span className="muted small">{list.length}개</span></h3>
        <div className="chips" role="group" aria-label="정렬">{SORTS.map(([k, l]) => <Chip key={k} size="sm" on={sort === k} onClick={() => set('sort', k, 'users')}>{l}</Chip>)}</div></div>}
      {q.data && list.length === 0 && (
        <Card><EmptyState icon="search" title={t || cat !== '전체' || src !== '전체' ? '조건에 맞는 공식 에이전트가 없습니다' : '아직 허브 공식 에이전트가 없습니다'}
          action={<Button variant="primary" onClick={() => nav('/agents/new')}>새 에이전트</Button>}>
          과제 · 팀으로 게시한 에이전트는 공식 게시 승인을 받으면 여기에 보입니다.</EmptyState></Card>
      )}
      {view === 'table' && page.rows.length > 0 ? (
        <Card pad={false}><table className="tbl">
          <thead><tr><th>이름</th><th>담당 팀</th><th>업무 분류</th><th>평점</th><th>누적 사용자</th><th>공식 된 날</th></tr></thead>
          <tbody>{page.rows.map((c) => (
            <tr key={c.id} className="click" style={{ cursor: 'pointer' }} onClick={() => nav(`/hub/${c.id}/about`)}>
              <td><div className="name">{c.display_name} {c.source === 'external' && <Badge tone="info">외부</Badge>} {c.access === 'locked' && <Badge tone="warn">접근 필요</Badge>}</div>
                <div className="xsmall muted ellipsis" style={{ maxWidth: 420 }}>{c.description}</div></td>
              <td className="small">{c.official?.team || c.project_name}</td><td className="small">{c.category}</td>
              <td className="small">{c.rating.score != null ? `★ ${c.rating.score} (${c.rating.votes})` : '—'}</td>
              <td className="small">{c.users.toLocaleString()}명</td><td className="small muted">{c.official?.since ? String(c.official.since).slice(0, 10) : '—'}</td>
            </tr>))}</tbody></table></Card>
      ) : <div className="grid g3">{page.rows.map((c) => <AgentCard key={c.id} c={c} />)}</div>}
      <Pagination page={page.page} size={pg.size} total={page.total} onPage={pg.setPage} onSize={pg.setSize} sizes={[24, 48, 96]} />
      {ext && <ExternalModal onClose={() => setExt(false)} />}
    </div>
  )
}

function ExternalModal({ onClose }: { onClose: () => void }) {
  const who = useWho()
  const qc = useQueryClient()
  const owned = (who.me?.projects || []).filter((p) => p.roles.includes('owners') || who.isAdmin)
  const [f, setF] = useState({ card_url: '', project_key: owned[0]?.key || '', category: '', open_to_all: true })
  const m = useMutation({ mutationFn: () => api<any>('/api/hub/external-agents', { method: 'POST', json: { ...f, project_key: f.project_key || null, category: f.category || null } }),
    onSuccess: (r) => { toast(`"${r.name}" 을 허브에 올렸습니다`); qc.invalidateQueries({ queryKey: ['hub'] }); onClose() } })
  return (
    <Modal title="외부 에이전트 등록 (A2A)" onClose={onClose} footer={<>
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!/^https:\/\//.test(f.card_url) || m.isPending} onClick={() => m.mutate()}>{m.isPending ? '카드 읽는 중…' : '카드 읽고 등록'}</Button></>}>
      <Field label="에이전트 주소" hint="A2A 표준 주소를 넣으면 에이전트 소개 카드를 읽어 옵니다"><input className="input" value={f.card_url} onChange={(e) => setF({ ...f, card_url: e.target.value.trim() })} placeholder="https://에이전트-주소/a2a" /></Field>
      {owned.length > 0 && <Field label="담당 과제"><select className="select" value={f.project_key} onChange={(e) => setF({ ...f, project_key: e.target.value })}>
        {who.isAdmin && <option value="">(플랫폼 공용)</option>}{owned.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>}
      <Field label="분류"><input className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} placeholder="예: 구매 · 물류" /></Field>
      <div className="row small"><input type="checkbox" checked={f.open_to_all} onChange={(e) => setF({ ...f, open_to_all: e.target.checked })} id="ext-open" /><label htmlFor="ext-open">모든 사용자에게 보이기 (끄면 담당 과제 구성원만)</label></div>
      <ErrorState error={m.error} />
    </Modal>
  )
}

export function AccessModal({ c, onClose }: { c: HubCard; onClose: () => void }) {
  const qc = useQueryClient()
  const [reason, setReason] = useState('')
  const [days, setDays] = useState<number | ''>(90)
  const m = useMutation({ mutationFn: () => api<any>(`/api/hub/agents/${c.id}/access-requests`, { method: 'POST', json: { reason, period_days: days || null } }),
    onSuccess: (r) => { toast(r.duplicate ? '이미 보낸 요청이 있습니다' : '접근을 요청했습니다 — 과제 오너 작업함으로 갔습니다'); qc.invalidateQueries({ queryKey: ['hub'] }); qc.invalidateQueries({ queryKey: ['inbox'] }); onClose() } })
  return (
    <Modal title={`"${c.display_name}" 접근 요청`} onClose={onClose} footer={<>
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={reason.trim().length < 2 || m.isPending} onClick={() => m.mutate()}>요청 보내기</Button></>}>
      <div className="small muted mb12">과제 오너({c.owner_email || c.project_name})가 승인하면 과제 사용자 그룹에 들어가 바로 씁니다. 데이터 권한은 따로 받습니다 — 볼 수 없는 표 · 문서는 답에 쓰지 않습니다.</div>
      <Field label="쓰려는 이유"><textarea className="textarea" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="예: 협력사 품질 클레임 대응에 쓰려고 합니다" /></Field>
      <Field label="쓸 기간"><select className="select" value={days} onChange={(e) => setDays(e.target.value ? Number(e.target.value) : '')}>
        <option value={30}>30일</option><option value={90}>90일</option><option value={180}>180일</option><option value="">기간 없음</option></select></Field>
      <ErrorState error={m.error} />
    </Modal>
  )
}

export interface HubCtx { c: HubCard; openAccess: () => void }

export function downText(app?: HubApp | null): string | null {
  if (!app?.down) return null
  return `지금 쓸 수 없음 — ${app.state === 'stopped' ? '앱 중지됨' : '앱 오류'} (담당 팀에 알림이 갔습니다)`
}

export function HubDetail() {
  const { cardId = '' } = useParams()
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['hub', 'card', cardId], queryFn: () => api<HubCard>(`/api/hub/cards/${encodeURIComponent(cardId)}`) })
  const [access, setAccess] = useState(false)
  if (q.isLoading) return <div className="page"><Loading rows={4} /></div>
  if (q.error || !q.data) return <div className="page"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  const c = q.data
  const down = downText(c.app)
  return (
    <div className="page">
      <DetailHead crumb={[['허브', '/hub'], [c.display_name]]}
        avatar={<EntityAvatar kind={c.source === 'external' ? 'external' : 'agent'} seed={c.id} size="lg" label={c.display_name} />}
        title={c.display_name}
        badges={<>{c.scope === 'official' ? <Badge tone="info">공식</Badge> : c.source === 'internal' && <Badge tone="plain">과제 · 팀 공개</Badge>}
          {down && <Badge tone="err" title={down}>일시 중지</Badge>}
          {c.access === 'locked' && <Badge tone="warn" icon="lock">접근 필요</Badge>}{c.access === 'requested' && <Badge tone="info">요청함</Badge>}
          {c.source === 'external' && <Badge tone="info">외부 A2A</Badge>}</>}
        meta={<>
          <span>{c.official ? `담당 ${c.official.team}${c.official.contact ? ` · ${c.official.contact}` : ''}` : c.project_name}</span>
          {c.rating.score != null && <span>· <span className="rating">★ {c.rating.score}</span> ({c.rating.votes})</span>}
          <span>· 누적 사용자 {c.users.toLocaleString()}명</span>
        </>}
        actions={<>
          <PinButton id={c.id} />
          {c.is_builder && <Button onClick={() => nav(`/agents/${c.id}/build`)}>구성 보기</Button>}
          {c.access === 'ok'
            ? <Button variant="primary" disabled={!!down} title={down || undefined} onClick={() => nav(`/hub/${c.id}/chat`)}>대화 시작</Button>
            : c.access === 'requested' ? <Button disabled>승인 기다리는 중</Button>
              : <Button variant="primary" onClick={() => setAccess(true)}>접근 요청</Button>}
        </>} />
      <DetailTabs kind="hub" base={`/hub/${c.id}`} ctx={{ c, openAccess: () => setAccess(true) } satisfies HubCtx} />
      {access && <AccessModal c={c} onClose={() => setAccess(false)} />}
    </div>
  )
}

export function AboutTab({ x }: { x: HubCtx }) {
  const c = x.c
  const nav = useNavigate()
  const u = c.uses
  const rows: [string, string][] = u ? [
    ...u.knowledge.map((k) => [k, '데이터 · 지식'] as [string, string]),
    ...(u.skills.length ? [[u.skills.join(' · '), `스킬 ${u.skills.length}개`] as [string, string]] : []),
    ...(u.tools.length ? [[u.tools.join(' · '), `도구 ${u.tools.length}개`] as [string, string]] : []),
    ...(c.model ? [[c.model.split('.').pop() || c.model, '모델 서비스'] as [string, string]] : []),
  ] : []
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.6fr) minmax(0, 1fr)', alignItems: 'start' }}>
      <div className="stack">
        <Card><h3>무엇을 하나요</h3><div className="small" style={{ lineHeight: 1.7 }}>{c.description || '소개가 아직 없습니다.'}</div></Card>
        {c.example_questions.length > 0 && <><h3 className="mt8" style={{ margin: 0 }}>이렇게 물어보세요</h3>
          <div className="grid g2">{c.example_questions.map((q) => (
            <button key={q} type="button" className="card" style={{ textAlign: 'left', padding: '14px 16px', cursor: c.access === 'ok' ? 'pointer' : 'default' }}
              disabled={c.access !== 'ok'} onClick={() => nav(`/hub/${c.id}/chat?q=${encodeURIComponent(q)}`)}><span className="small">{q}</span></button>))}</div></>}
        {c.source === 'external' && c.card?.skills?.length > 0 && <Card><h3>할 수 있는 일</h3>
          {c.card.skills.map((s: any) => <div key={s.id || s.name} className="small mt8"><b>{s.name}</b> — {s.description}</div>)}</Card>}
      </div>
      <div className="stack">
        {u && <Card><h3>쓰는 데이터 · 스킬</h3>
          {rows.length === 0 && <div className="small muted">데이터 · 스킬을 쓰지 않습니다</div>}
          <div className="stack tight">{rows.map(([n, k]) => <div key={n + k} className="card flat" style={{ padding: '10px 12px' }}><div className="small strong">{n}</div><div className="xsmall muted">{k}</div></div>)}</div>
          <div className="note mt8"><div className="n-body small">내 권한으로 볼 수 있는 데이터만 근거로 씁니다.</div></div></Card>}
        <Card><h3>담당 · 변경</h3>
          <div className="small">{c.official ? `담당 ${c.official.team}${c.official.contact ? ` · ${c.official.contact}` : ''}` : `과제 ${c.project_name}`}</div>
          {c.official?.since && <div className="small mt4">공식 {String(c.official.since).slice(0, 10)} ~ {String(c.official.until || '').slice(0, 10)}</div>}
          {c.recent?.length ? <div className="small mt4">게시본 {c.semver} · {fmtTime(c.recent.find((r) => r.status === 'published')?.created_at || c.recent[0].created_at)}</div> : null}
          <Details rows={[['에이전트 ID', c.id], ['과제', c.project_key || '—'], ['실행', c.app ? `에이전트 앱 ${c.app.name}` : c.runtime]]} /></Card>
      </div>
    </div>
  )
}

export function ChatTab({ x }: { x: HubCtx }) {
  const c = x.c
  const qc = useQueryClient()
  const [sp, setSp] = useSearchParams()
  const ses = useMySessions(c.access === 'ok' && c.source === 'internal' ? c.id : undefined)
  const [session, setSession] = useState<string | null>(sp.get('session'))
  const hist = useQuery({ queryKey: ['hub', 'me', 'session', session], queryFn: () => api<{ items: any[] }>(`/api/hub/me/sessions/${encodeURIComponent(session!)}`), enabled: !!session })
  const start = useMutation({ mutationFn: () => api<any>(`/api/release/agent-apps/${c.id}/start`, { method: 'POST' }),
    onSuccess: () => { toast('앱을 시작했습니다 — 몇 분 뒤 대화할 수 있습니다'); qc.invalidateQueries({ queryKey: ['hub', 'card', c.id] }) } })
  const helperId = useHelperId()
  if (isHelperCard(c.id, helperId)) return <HelperChat /> // 도우미 = 머리글 · 홈과 같은 대화 (목업 T182A)
  if (c.source === 'external') return <Note>외부 에이전트는 "연결 방법" 탭의 A2A 주소로 부르거나, 내 에이전트에 도구로 붙여 씁니다.</Note>
  if (c.access !== 'ok') {
    return (
      <Card><EmptyState icon="lock" title="이 에이전트를 쓸 권한이 없습니다"
        action={c.access === 'requested' ? <Button disabled>승인 기다리는 중</Button> : <Button variant="primary" onClick={x.openAccess}>접근 요청</Button>}>
        과제 오너가 승인하면 바로 대화할 수 있습니다.</EmptyState></Card>
    )
  }
  const down = downText(c.app)
  const pickSession = (sid: string | null) => { setSession(sid); const n = new URLSearchParams(sp); n.delete('q'); if (sid) n.set('session', sid); else n.delete('session'); setSp(n, { replace: true }) }
  const sessions = ses.data?.items || []
  const ready = !session || hist.data
  return (
    <div className="chat-wrap">
      <div className="chat-hist">
        <button type="button" className="btn sm block mb8" onClick={() => pickSession(null)}>새 대화</button>
        {sessions.length === 0 && <div className="small muted" style={{ padding: 8 }}>대화 기록이 없습니다</div>}
        {sessions.map((t) => (
          <div key={t.session_id} className={`h-item ${session === t.session_id ? 'on' : ''}`} role="button" tabIndex={0} onClick={() => pickSession(t.session_id)}>
            <span className="ellipsis" style={{ display: 'block' }}>{t.title || '대화'}</span><small>{fmtAgo(t.last_at)}{t.last_status === 'interrupted' ? ' · 확인 기다림' : ''}</small>
          </div>
        ))}
      </div>
      {!ready ? <div style={{ padding: 20 }}><Loading rows={3} /></div> : (
        <ChatPanel key={session || 'new'} endpoint={`/api/hub/agents/${c.id}/chat`} feedbackAgentId={c.id} initialSession={session}
          history={session && hist.data ? turnsFromHistory(hist.data.items) : undefined} initialText={!session ? sp.get('q') || '' : ''}
          examples={c.example_questions} placeholder={`${c.display_name}에게 물어보세요`}
          onTurnDone={() => qc.invalidateQueries({ queryKey: ['hub', 'me', 'sessions'] })}
          meta={(t) => t.latency != null && !t.resumeOf ? <div className="xsmall muted" style={{ margin: '0 0 4px 2px' }}>{(t.latency / 1000).toFixed(1)}초{t.traceId ? ' · 실행 기록 남음' : ''}</div> : null}
          disabled={!!down} disabledReason={down && <span>{down}{c.is_builder && <> · <button type="button" className="link" disabled={start.isPending} onClick={() => start.mutate()}>앱 시작</button></>}</span>} />
      )}
      <ErrorState error={start.error || hist.error} compact />
    </div>
  )
}

export function ConnectTab({ x }: { x: HubCtx }) {
  const c = x.c
  const host = typeof window !== 'undefined' ? window.location.origin : ''
  const rows: [string, string, string][] = c.source === 'external'
    ? [['A2A 에이전트 카드', c.card_url || '', '다른 에이전트 · 도구에서 이 주소로 부릅니다']]
    : [['허브 대화', `${host}/hub/${c.id}/chat`, '사내 포털 링크로 공유'],
       ['API', `${host}/api/hub/agents/${c.id}/chat`, '내 권한으로 호출하는 대화 API (스트리밍)'],
       ...(c.app?.url ? [['에이전트 앱', `${c.app.url}/api/invocations`, '에이전트 앱 직접 호출 (앱 사용 권한 필요)'] as [string, string, string]] : []),
       ['도구로 붙이기', `hub://${c.id}`, '내 에이전트 구성 › 도구 추가 › 에이전트에서 고릅니다']]
  return (
    <div className="stack">
      <Note>Teams · Slack 연결은 다음 단계에서 엽니다. 지금은 허브 · API · A2A 로 씁니다.</Note>
      {rows.map(([k, v, d]) => (
        <Card key={k}><div className="between"><div><b>{k}</b><div className="small muted">{d}</div></div>
          <Button size="sm" onClick={() => { navigator.clipboard?.writeText(v); toast('복사했습니다') }}>복사</Button></div>
          <div className="mono small mt8" style={{ wordBreak: 'break-all' }}>{v}</div></Card>
      ))}
    </div>
  )
}

export function EvalTab({ x }: { x: HubCtx }) {
  const c = x.c
  return (
    <div className="grid g3">
      <Card><div className="small muted">사용자 의견</div><div className="strong" style={{ fontSize: 24 }}>{c.rating.score ?? '—'}</div>
        <div className="small muted">도움 됨 {c.rating.up} · 아쉬움 {c.rating.down}</div></Card>
      <Card><div className="small muted">누적 사용자</div><div className="strong" style={{ fontSize: 24 }}>{c.users.toLocaleString()}</div></Card>
      <Card><div className="small muted">마지막 게시</div><div className="strong" style={{ fontSize: 16 }}>{fmtTime(c.published_at)}</div></Card>
      <div style={{ gridColumn: '1 / -1' }} className="small muted">정답률 · 안전성 같은 품질 평가는 담당 팀이 품질 탭에서 관리합니다{c.official ? ' — 공식 기준을 통과한 에이전트입니다' : ''}.</div>
    </div>
  )
}

export function ReviewsTab({ x }: { x: HubCtx }) {
  const c = x.c
  return <Card><EmptyState title={c.rating.votes ? `의견 ${c.rating.votes}건 — 도움 됨 ${c.rating.up} · 아쉬움 ${c.rating.down}` : '아직 의견이 없습니다'}>
    대화 답 아래 "도움 됨 · 아쉬움" 이 여기에 모입니다 (같은 실행 기록에 남아 품질 평가에도 쓰입니다).</EmptyState></Card>
}
