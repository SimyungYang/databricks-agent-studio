// 내 과제 관리 (목업 T187CX #/my-projects) — 내가 과제 오너인 과제를 모아 보는 오너 운영 화면 (T190B3).
// 숫자 원본은 다른 화면과 같은 API · 같은 queryKey: 승인 대기 = 작업함 /api/inbox(과제 오너 몫) · 처리 = /api/inbox/decide,
// 예산 · 비용 = 과제 › 비용 · 예산(/api/projects/<키>/cost), 구성원 = 과제 › 구성원(/members), 게시 = /api/projects/owned-publish.
import { useState } from 'react'
import { Navigate, useNavigate, useParams } from 'react-router-dom'
import { useQueries, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { type InboxItem, useDecide, useInbox } from '../../shell/inboxApi'
import {
  Badge, Button, Card, Chip, Crumb, EmptyState, ErrorState, Field, LinkTabs, Loading, Modal, Note, fmtTime, toast,
} from '../../shared/kit'
import { type MonthCosts, type ProjectView, lifeReqWaiting, monthCostText, pjKeys, statusText, usd, useMonthCosts, useProjects, useWho } from './api'

export const MYPJ_TABS: [string, string][] = [['approvals', '승인 대기'], ['budget', '예산 · 비용'], ['members', '구성원 · 역할'], ['publish', '게시 현황']]

/** 과제 오너로 처리할 작업함 항목 (관리자 몫 · 본인 확인 빼고) — 목업 ownIbxOf. */
export function ownerTodo(items: InboxItem[], keys: string[]): InboxItem[] {
  return items.filter((i) => i.approver !== 'admin' && i.approver !== 'self' && !!i.project && keys.includes(i.project.key))
}
/** 내가 오너인 과제 (삭제 빼고 · 보관 포함). */
export function ownedOf(items: ProjectView[]): ProjectView[] {
  return items.filter((p) => p.roles.includes('owners') && p.life !== 'deleted')
}

interface CostView { state: 'ready' | 'pending'; month_list_usd: number | null; month_effective_usd: number | null; forecast_usd: number | null; used_pct: number | null; note?: string; budget?: any }
interface MembersView { items: any[]; counts: Record<string, number> }

function useCosts(keys: string[], on: boolean) {
  return useQueries({ queries: keys.map((k) => ({ queryKey: pjKeys.cost(k, 30), enabled: on, retry: false, staleTime: 60_000,
    queryFn: () => api<CostView>(`/api/projects/${k}/cost?days=30`) })) })
}
function useMembersOf(keys: string[], on: boolean) {
  return useQueries({ queries: keys.map((k) => ({ queryKey: pjKeys.members(k), enabled: on, retry: false, staleTime: 60_000,
    queryFn: () => api<MembersView>(`/api/projects/${k}/members`) })) })
}
interface PubItem { id: string; name: string; display_name: string; project_key: string; scope: 'private' | 'team' | 'official'; scope_label: string; state: 'draft' | 'waiting' | 'published'; state_label: string; semver?: string | null }
function usePublish(on: boolean) {
  return useQuery({ queryKey: ['projects', 'owned-publish'], enabled: on, staleTime: 60_000,
    queryFn: () => api<{ items: PubItem[]; source: string }>('/api/projects/owned-publish') })
}

export function MyProjects() {
  const { tab } = useParams()
  const nav = useNavigate()
  const q = useProjects()
  const [sel, setSel] = useState('all')
  const inbox = useInbox()
  const head = (
    <>
      <Crumb items={[['과제', '/projects'], ['내 과제 관리']]} />
      <div className="page-head"><div><h1 className="page-title">내 과제 관리</h1></div>
        <div className="actions"><Button onClick={() => nav('/inbox')}>작업함 열기</Button></div></div>
    </>
  )
  if (q.isLoading) return <div className="page">{head}<Loading rows={5} /></div>
  if (q.error) return <div className="page">{head}<ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  const own = ownedOf(q.data?.items || [])
  if (!own.length) {
    return <div className="page mypj-page">{head}<Card className="mypj-empty"><EmptyState title="오너인 과제가 없습니다" action={<Button onClick={() => nav('/projects')}>과제 목록 보기</Button>}>과제 오너는 과제마다 구성원 탭에서 정합니다</EmptyState></Card></div>
  }
  if (!tab) return <Navigate to="/my-projects/overview" replace />
  const t = tab
  if (t !== 'overview' && !MYPJ_TABS.some(([k]) => k === t)) {
    return <div className="page">{head}<Card><EmptyState title="찾을 수 없는 화면입니다" action={<Button onClick={() => nav('/my-projects')}>내 과제 관리로</Button>}>주소가 바뀌었거나 없는 화면입니다</EmptyState></Card></div>
  }
  const P = sel === 'all' ? own : own.filter((p) => p.key === sel)
  const keys = P.map((p) => p.key)
  const todo = ownerTodo(inbox.data?.todo || [], keys)
  return (
    <div className="page mypj-page">
      {head}
      <div className="small muted mb12 mypj-sum">내가 과제 오너인 과제 {own.length}개 — {own.map((p) => p.name).join(' · ')}</div>
      {own.length > 1 && <div className="chips mb12 mypj-chips" role="group" aria-label="과제">
        <Chip size="sm" on={sel === 'all'} onClick={() => setSel('all')}>{`전체 ${own.length}`}</Chip>
        {own.map((p) => <Chip key={p.key} size="sm" on={sel === p.key} onClick={() => setSel(p.key)}>{p.name}</Chip>)}
      </div>}
      <LinkTabs items={[{ id: 'overview', label: '한눈에', to: '/my-projects/overview' },
        ...MYPJ_TABS.map(([id, label]) => ({ id, label, to: `/my-projects/${id}`, count: id === 'approvals' ? todo.length : null, alert: id === 'approvals' && todo.length > 0 }))]} />
      <div role="tabpanel" className="mt12">
        {t === 'overview' && <Overview P={P} todo={todo} />}
        {t === 'approvals' && <Approvals P={P} todo={todo} all={inbox.data?.todo.length ?? 0} mine={inbox.data?.mine || []} loading={inbox.isLoading} />}
        {t === 'budget' && <Budget P={P} />}
        {t === 'members' && <Members P={P} />}
        {t === 'publish' && <Publish P={P} />}
      </div>
    </div>
  )
}

function Overview({ P, todo }: { P: ProjectView[]; todo: InboxItem[] }) {
  const nav = useNavigate()
  const who = useWho()
  const me = (who.me?.email || '').toLowerCase()
  const keys = P.map((p) => p.key)
  const costs = useMonthCosts()  // 과제 목록 카드와 같은 원본(이번 달 · 과제별) — 한 번에 읽음
  const pub = usePublish(true)
  const mem = useMembersOf(keys, !pub.isLoading)  // 한 번에 읽는 것 먼저 — 구성원은 과제마다 읽어 느림
  return (
    <Card pad={false}><table className="tbl mypj-ov"><thead><tr><th>과제</th><th>함께 오너</th><th>승인 대기</th><th>이번 달 사용 · 예산</th><th>구성원</th><th>게시 현황</th><th /></tr></thead>
      <tbody>{P.map((p, i) => {
        const m = mem[i]?.data
        const co = (m?.items || []).filter((r: any) => r.role === 'owners' && r.kind === 'user' && (r.email || '').toLowerCase() !== me).map((r: any) => r.email || r.name)
        const A = (pub.data?.items || []).filter((a) => a.project_key === p.key)
        const n = (s: PubItem['state']) => A.filter((a) => a.state === s).length
        const w = lifeReqWaiting(p.life_request)
        return (
          <tr key={p.key} className="mypj-ov-r" data-pj={p.key}>
            <td><button type="button" className="link name" onClick={() => nav(`/projects/${p.key}/overview`)}>{p.name}</button>
              {(p.life || p.status !== 'active') && <span className="ml6"><Badge tone={statusText(p)[1]}>{statusText(p)[0]}</Badge></span>}
              {w && <div className="xsmall mt4" style={{ color: 'var(--c-warn)' }}>{w}</div>}</td>
            <td className="small">{m ? (co.length ? co.join(' · ') : '나 혼자') : mem[i]?.error ? '읽지 못함' : '…'}</td>
            <td><button type="button" className="link mypj-ov-ap" onClick={() => nav('/my-projects/approvals')}>{todo.filter((x) => x.project?.key === p.key).length}건</button></td>
            <td className="small mypj-ov-bud">{p.status !== 'active' ? '준비 뒤 집계' : monthBudgetText(costs.data, p)}</td>
            <td className="small">{m ? `${m.counts.people}명` : mem[i]?.error ? '읽지 못함' : '…'}{m && inactive(m) > 0 && <span className="ml6"><Badge tone="err">{`비활성 ${inactive(m)}`}</Badge></span>}</td>
            <td className="small">{pub.data ? `게시 ${n('published')} · 승인 대기 ${n('waiting')} · 초안 ${n('draft')}` : '…'}</td>
            <td><button type="button" className="link small" onClick={() => nav(`/projects/${p.key}/overview`)}>과제 열기</button></td>
          </tr>
        )
      })}</tbody></table></Card>
  )
}

function inactive(m: MembersView): number {
  return (m.items || []).filter((r: any) => r.kind === 'user' && r.active === false).length
}

/** 한눈에 — 이번 달 사용(F 비용 계약 by_project, 목록 카드와 같은 값) · 승인된 월 예산 대비 비율(목록가 기준). */
export function monthBudgetText(c: MonthCosts | undefined, p: Pick<ProjectView, 'key' | 'budget_usd' | 'approval_values'>): string {
  const lim = Number(p.approval_values?.budget_usd ?? p.budget_usd) || null
  const used = monthCostText(c, p.key)
  if (!lim) return `${used} · 과제 예산 없음`
  const lst = c?.state === 'ready' ? c.items[p.key]?.list_usd ?? 0 : null
  return lst != null ? `${used} · 월 예산의 ${Math.round((lst * 1000) / lim) / 10}%` : `${used} · 월 예산 ${usd(lim)}`
}

function Approvals({ P, todo, all, mine, loading }: { P: ProjectView[]; todo: InboxItem[]; all: number; mine: InboxItem[]; loading: boolean }) {
  const nav = useNavigate()
  const who = useWho()
  const decide = useDecide()
  const [sel, setSel] = useState<string | null>(null)
  const [rsn, setRsn] = useState<{ it: InboxItem; action: string; label: string } | null>(null)
  const keys = P.map((p) => p.key)
  const myWait = mine.filter((x) => (x.status === 'pending' || x.status === 'waiting') && x.project && keys.includes(x.project.key)).length
  if (loading) return <Loading rows={3} />
  const cur = todo.find((x) => x.id === sel) || todo[0]
  const act = (it: InboxItem, action: string, comment?: string) => decide.mutate({ ids: [it.id], action, comment }, {
    onSuccess: () => { toast(action === 'approved' ? '승인했습니다' : '처리했습니다'); setRsn(null); setSel(null) },
    onError: (e: any) => toast(e?.message || '처리하지 못했습니다', 'err') })
  return (
    <div>
      <div className="between mb12 mypj-ap-sum"><span className="small muted">작업함 처리할 것 {all}건 가운데 과제 오너로 받은 것 {todo.length}건{myWait ? ` · 내가 낸 요청 ${myWait}건은 다른 과제 오너 · 관리자가 승인` : ''}</span>
        <button type="button" className="link small" onClick={() => nav('/inbox')}>작업함에서 보기</button></div>
      {todo.length ? (
        <div className="grid g2" style={{ alignItems: 'start' }}>
          <Card pad={false} className="mypj-ap-list">{todo.map((x) => (
            <div key={x.id} className={`ibx-row mypj-ap-r click${cur && x.id === cur.id ? ' on' : ''}`} style={{ padding: '10px 14px', borderBottom: '1px solid var(--c-line)' }} onClick={() => setSel(x.id)}>
              <div className="xsmall muted">{x.kind_label}{x.project && ` · ${x.project.name}`}</div>
              <div className="small strong">{x.title}</div>{x.sub && <div className="xsmall muted">{x.sub}</div>}
            </div>))}</Card>
          {cur && <Card className="mypj-ap-detail">
            <div className="xsmall muted">{cur.kind_label}{cur.project && ` · ${cur.project.name}`}{cur.at ? ` · ${fmtTime(cur.at)}` : ''}</div>
            <b className="strong">{cur.title}</b>
            {!!cur.rows?.length && <table className="tbl mt8"><tbody>{cur.rows.map(([k, v]) => <tr key={k}><td className="small muted" style={{ width: 120 }}>{k}</td><td className="small">{v}</td></tr>)}</tbody></table>}
            {who.selfReqWhy(cur.by) && <Note tone="info">{who.selfReqWhy(cur.by)}</Note>}
            <div className="row mt12" style={{ gap: 6 }}>
              {(cur.actions || []).map((a) => <Button key={a.id} size="sm" variant={a.id === 'approved' ? 'primary' : 'secondary'} className={`mypj-ap-${a.id}`}
                disabled={decide.isPending || !!who.selfReqWhy(cur.by)} onClick={() => (a.reason ? setRsn({ it: cur, action: a.id, label: a.label }) : act(cur, a.id))}>{a.label}</Button>)}
              <Button size="sm" variant="ghost" onClick={() => nav(cur.to)}>화면에서 보기</Button>
            </div>
          </Card>}
        </div>
      ) : <Card><EmptyState title="과제 오너로 승인할 것이 없습니다">{myWait ? '내가 낸 요청은 작업함 "내 요청"에서 봅니다' : null}</EmptyState></Card>}
      {rsn && <ReasonDialog title={`${rsn.label} 사유`} onClose={() => setRsn(null)} busy={decide.isPending} onOk={(why) => act(rsn.it, rsn.action, why)} />}
    </div>
  )
}

function ReasonDialog({ title, onClose, onOk, busy }: { title: string; onClose: () => void; onOk: (why: string) => void; busy: boolean }) {
  const [why, setWhy] = useState('')
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>닫기</Button><Button variant="primary" disabled={!why.trim() || busy} onClick={() => onOk(why.trim())}>보내기</Button></>}>
      <Field label="사유"><textarea className="textarea" rows={2} value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
    </Modal>
  )
}

function Budget({ P }: { P: ProjectView[] }) {
  const nav = useNavigate()
  const active = P.filter((p) => p.status === 'active')
  const costs = useCosts(active.map((p) => p.key), true)
  return (
    <Card pad={false}><table className="tbl mypj-bud"><thead><tr><th>과제</th><th>월 예산</th><th>이번 달 사용</th><th>남은 금액</th><th>월말 예상</th><th>예산을 넘으면</th><th /></tr></thead>
      <tbody>{P.map((p) => {
        const i = active.findIndex((x) => x.key === p.key)
        const q = i >= 0 ? costs[i] : undefined
        const c = q?.data
        const b = c?.budget
        const link = <td><button type="button" className="link small mypj-bud-go" onClick={() => nav(`/projects/${p.key}/cost`)}>비용 · 예산 탭</button></td>
        if (i < 0) return <tr key={p.key} data-pj={p.key}><td className="name">{p.name}</td><td colSpan={5} className="small muted">준비가 끝나면 집계합니다</td>{link}</tr>
        if (!c) return <tr key={p.key} data-pj={p.key}><td className="name">{p.name}</td><td colSpan={5} className="small muted">{q?.error ? '읽지 못했습니다' : '읽는 중…'}</td>{link}</tr>
        const lim = b?.monthly_usd as number | undefined
        const used = c.state === 'ready' ? c.month_effective_usd : null
        const blocks = !!(b?.blocks || b?.on_reach === 'block')
        return (
          <tr key={p.key} className="mypj-bud-r" data-pj={p.key}>
            <td className="name">{p.name}</td>
            <td>{lim ? <b>{usd(lim)}</b> : <span className="small muted">과제 예산 없음</span>}</td>
            <td>{c.state === 'ready' ? <><b>{usd(used, 2)}</b>{c.used_pct != null && <div className="xsmall muted">예산의 {c.used_pct}%</div>}</> : <span className="small muted">집계 준비 중</span>}</td>
            <td className="small">{lim && used != null ? usd(Math.max(0, lim - used), 2) : '—'}</td>
            <td className="small">{c.forecast_usd != null ? `${usd(c.forecast_usd, 0)} (추정)` : '—'}</td>
            <td className="small">{lim ? <Badge tone={blocks ? 'err' : 'outline'}>{blocks ? '새 호출 막기' : '알림만'}</Badge> : '—'}</td>
            {link}
          </tr>
        )
      })}</tbody></table>
      <div className="xsmall muted" style={{ padding: '8px 14px' }}>할인 반영 금액(USD) · 예산 비율은 목록가 기준 — 과제 › 비용 · 예산과 같은 값</div>
    </Card>
  )
}

function Members({ P }: { P: ProjectView[] }) {
  const nav = useNavigate()
  const mem = useMembersOf(P.map((p) => p.key), true)
  return (
    <Card pad={false}><table className="tbl mypj-mem"><thead><tr><th>과제</th><th>구성원</th><th>과제 오너</th><th>만드는 사람</th><th>쓰는 사람</th><th>그룹 · 서비스 주체</th><th>비활성 계정</th><th /></tr></thead>
      <tbody>{P.map((p, i) => {
        const q = mem[i]
        const m = q?.data
        const link = <td><button type="button" className="link small mypj-mem-go" onClick={() => nav(`/projects/${p.key}/members`)}>구성원 탭에서 역할 바꾸기</button></td>
        if (!m) return <tr key={p.key} data-pj={p.key}><td className="name">{p.name}</td><td colSpan={6} className="small muted">{q?.error ? '구성원을 읽지 못했습니다' : '읽는 중…'}</td>{link}</tr>
        const off = (m.items || []).filter((r: any) => r.kind === 'user' && r.active === false)
        return (
          <tr key={p.key} className="mypj-mem-r" data-pj={p.key}>
            <td className="name">{p.name}</td><td><b>{m.counts.people}명</b></td>
            <td className="small">{m.counts.owners}</td><td className="small">{m.counts.developers}</td><td className="small">{m.counts.users}</td>
            <td className="small">{m.counts.group} · {m.counts.sp}</td>
            <td className="small">{off.length ? <span style={{ color: 'var(--c-err)' }}>{off.map((r: any) => `${r.email || r.name} (${r.role_label})`).join(' · ')}</span> : <span className="muted">없음</span>}</td>
            {link}
          </tr>
        )
      })}</tbody></table></Card>
  )
}

const SCOPES: [PubItem['scope'], string][] = [['private', '나만'], ['team', '과제 · 팀'], ['official', '공식']]

function Publish({ P }: { P: ProjectView[] }) {
  const nav = useNavigate()
  const q = usePublish(true)
  const [sc, setSc] = useState<'all' | PubItem['scope']>('all')
  if (q.isLoading) return <Loading rows={3} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const keys = P.map((p) => p.key)
  const A = (q.data?.items || []).filter((a) => keys.includes(a.project_key))
  const L = A.filter((a) => sc === 'all' || a.scope === sc)
  const n = (s: PubItem['state']) => L.filter((a) => a.state === s).length
  const name = (k: string) => P.find((p) => p.key === k)?.name || k
  return (
    <div>
      <div className="chips mb12 mypj-pub-sc" role="group" aria-label="공개 범위">
        <Chip size="sm" on={sc === 'all'} onClick={() => setSc('all')}>{`전체 ${A.length}`}</Chip>
        {SCOPES.map(([k, l]) => <Chip key={k} size="sm" on={sc === k} onClick={() => setSc(k)}>{`${l} ${A.filter((a) => a.scope === k).length}`}</Chip>)}
      </div>
      <div className="small muted mb12 mypj-pub-st">초안 {n('draft')} · 승인 대기 {n('waiting')} · 게시됨 {n('published')}</div>
      <Card pad={false}><table className="tbl mypj-pub"><thead><tr><th>에이전트</th><th>과제</th><th>공개 범위</th><th>상태</th><th>게시본</th><th /></tr></thead>
        <tbody>{L.map((a) => (
          <tr key={a.id} className="mypj-pub-r" data-ag={a.id}>
            <td><button type="button" className="link name" onClick={() => nav(`/agents/${a.id}`)}>{a.display_name || a.name}</button></td>
            <td className="small">{name(a.project_key)}</td>
            <td><Badge tone={a.scope === 'official' ? 'brand' : 'outline'}>{a.scope_label}</Badge></td>
            <td><Badge tone={a.state === 'published' ? 'ok' : a.state === 'waiting' ? 'warn' : 'plain'}>{a.state_label}</Badge></td>
            <td className="small mono">{a.semver || '—'}</td>
            <td><button type="button" className="link small" onClick={() => nav(`/agents/${a.id}/publish`)}>게시 탭</button></td>
          </tr>))}
          {!L.length && <tr><td colSpan={6}><EmptyState title="항목이 없습니다" /></td></tr>}</tbody></table></Card>
    </div>
  )
}
