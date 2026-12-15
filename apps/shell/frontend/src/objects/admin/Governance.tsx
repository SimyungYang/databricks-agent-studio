// 관리 콘솔 2차 (T190H2) — 승인 규칙 › 승인 내역 · 서비스 주체 · API · 예산 변경 요청.
// 원본: 승인 내역 = 앱 감사 표의 결정 기록(작업함 · 각 화면의 승인 · 반려), 서비스 주체 = 작업 공간 SCIM + OAuth 비밀(Databricks 발급),
// 예산 변경 = 과제 오너 요청 → 작업함(budget_change) → 관리자 승인 → 계정 예산 적용 요청(프로비저너 Job).
import { Fragment, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Kpi, Loading, Modal, Note, Pagination, toast, usePageParams, type Tone } from '../../shared/kit'
import { ConfigMenu } from './Config'
import { AdminPage, Ext, SubChips, usd, when } from './ui'

// ── 승인 규칙 · 승인 내역 ────────────────────────────────────────────────────────────
export function ApprovalsRoot({ base }: { base: string }) {
  const { '*': rest } = useParams()
  const log = (rest || '').startsWith('log')
  const tabs: [string, string][] = [[base, '규칙'], [`${base}/log`, '승인 내역']]
  return (
    <AdminPage title="승인 규칙">
      <SubChips cur={log ? `${base}/log` : base} items={tabs} />
      {!log && !rest && <SelfApproveCard />}
      {log ? <ApprovalLog /> : <ConfigMenu kind="approval_rule" base={base} rest={rest} bare />}
    </AdminPage>
  )
}

export const DECISION: Record<string, [string, Tone]> = { approved: ['승인', 'ok'], rejected: ['반려', 'err'], canceled: ['취소', 'plain'], done: ['완료', 'ok'] }
const DAYS: [string, string][] = [['7', '7일'], ['30', '30일'], ['90', '90일']]

function ApprovalLog() {
  const nav = useNavigate()
  const [days, setDays] = useState('30')
  const [target, setTarget] = useState('')
  const [decision, setDecision] = useState('')
  const pg = usePageParams(50, 'l')
  const q = useQuery({ queryKey: ['admin', 'approvals-log', days, target, decision, pg.page, pg.size],
    queryFn: () => api<any>(`/api/admin/approvals/log?days=${days}&target=${target}&decision=${decision}&page=${pg.page}&size=${pg.size}`) })
  const d = q.data
  const items: any[] = d?.items || []
  const reset = (f: () => void) => { f(); pg.setPage(1) }
  return <>
    <div className="grid g4 mb16">
      <Kpi k="처리한 승인" v={`${d?.counts?.all ?? '—'}건`} d={`최근 ${days}일`} />
      <Kpi k="승인" v={`${d?.counts?.approved ?? '—'}건`} />
      <Kpi k="반려" v={`${d?.counts?.rejected ?? '—'}건`} />
      <Kpi k="가장 많은 대상" v={d ? (Object.entries(d.by_target || {}).sort((a: any, b: any) => b[1] - a[1])[0]?.[0] ? d.targets[Object.entries(d.by_target).sort((a: any, b: any) => b[1] - a[1])[0][0]] || '기타' : '—') : '—'} />
    </div>
    <div className="row mb12" style={{ gap: 8, flexWrap: 'wrap' }}>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="기간" value={days} onChange={(e) => reset(() => setDays(e.target.value))}>{DAYS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="대상" value={target} onChange={(e) => reset(() => setTarget(e.target.value))}>
        <option value="">전체 대상</option>{Object.entries(d?.targets || {}).map(([k, l]) => <option key={k} value={k}>{String(l)}{d?.by_target?.[k] ? ` ${d.by_target[k]}` : ''}</option>)}</select>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="결정" value={decision} onChange={(e) => reset(() => setDecision(e.target.value))}>
        <option value="">승인 · 반려</option><option value="approved">승인</option><option value="rejected">반려</option></select>
    </div>
    {q.isLoading && <Loading rows={5} />}
    {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
    {d && <Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>대상</th><th>무엇</th><th>과제</th><th>처리한 사람</th><th>결정</th><th>메모</th></tr></thead>
      <tbody>
        {items.map((i) => { const [l, t] = DECISION[i.decision] || [i.decision, 'plain' as Tone]
          return <tr key={i.id}><td className="small muted" style={{ whiteSpace: 'nowrap' }}>{when(i.at)}</td><td className="small">{i.target_label}</td>
            <td className="small mono">{i.subject}</td>
            <td className="small">{i.project_key ? <a className="tp-link" onClick={() => nav(`/projects/${i.project_key}`)}>{i.project_name || i.project_key}</a> : '—'}</td>
            <td className="small">{i.by}</td><td><Badge tone={t}>{l}</Badge></td><td className="small" style={{ maxWidth: 260 }}>{i.comment || '—'}</td></tr> })}
        {!items.length && <tr><td colSpan={7}><EmptyState title="이 기간에 처리한 승인이 없습니다">기간 · 대상을 넓혀 보세요.</EmptyState></td></tr>}
      </tbody></table></Card>}
    {!!items.length && <Pagination page={pg.page} size={pg.size} total={d?.total || 0} onPage={pg.setPage} onSize={pg.setSize} />}
    <Details rows={[['원본', d?.source || '앱 감사 표의 결정 기록'], ['규칙', '대상 낱말은 승인 규칙 대상과 같습니다 — 만료 · 승인자는 규칙 탭에서 정합니다']]} />
  </>
}

/** 관리자가 한 명뿐일 때 자기 승인 허용 — 원본 = 관리 › 기본값의 single_admin_self_approve (게시 · 버전 · 감사).
 *  켜도 플랫폼 관리자가 실제 1명일 때만, 처리할 때 사유를 남기고 감사에 "자기 승인"으로 보입니다 (판정은 셸 공용 함수). */
function SelfApproveCard() {
  const qc = useQueryClient()
  const d = useQuery({ queryKey: ['policy', 'defaults'], queryFn: () => api<any>('/api/policy/defaults') })
  const [ask, setAsk] = useState<{ on: boolean; memo: string } | null>(null)
  const save = useMutation({
    mutationFn: async (v: { on: boolean; memo: string }) => {
      await api('/api/admin/items/defaults/defaults', { method: 'PUT', json: { single_admin_self_approve: v.on } })
      return api<any>('/api/admin/items/defaults/defaults/publish', { method: 'POST', json: { memo: v.memo } })
    },
    onSuccess: (r, v) => { toast(`${v.on ? '켰습니다' : '껐습니다'} — 기본값 v${r.version} 로 게시 · 감사에 남겼습니다`); setAsk(null); qc.invalidateQueries({ queryKey: ['policy', 'defaults'] }); qc.invalidateQueries({ queryKey: ['admin', 'item', 'defaults'] }) },
  })
  if (!d.data) return null
  const on = !!d.data.single_admin_self_approve
  return <Card className="mb12"><div className="between">
    <div className="small"><b className="strong">관리자가 한 명뿐일 때 자기 승인 허용</b> — {on ? '켜짐' : '꺼짐'}
      <div className="xsmall muted">켜도 플랫폼 관리자가 실제로 1명일 때만 적용 · 처리할 때 사유 필수 · 감사에 "자기 승인"으로 남습니다</div></div>
    <Button size="xs" onClick={() => setAsk({ on: !on, memo: '' })}>{on ? '끄기' : '켜기'}</Button></div>
    {ask && <Modal title={`자기 승인 허용 ${ask.on ? '켜기' : '끄기'}`} onClose={() => setAsk(null)}
      footer={<><Button variant="ghost" onClick={() => setAsk(null)}>취소</Button><Button variant="primary" disabled={!ask.memo.trim() || save.isPending} onClick={() => save.mutate(ask)}>{ask.on ? '켜기' : '끄기'}</Button></>}>
      <Field label="바꾸는 이유" hint="기본값 버전 메모 · 감사에 남습니다"><input className="input" autoFocus aria-label="바꾸는 이유" value={ask.memo} onChange={(e) => setAsk({ ...ask, memo: e.target.value })} /></Field>
      {save.error && <ErrorState error={save.error} compact />}
    </Modal>}
  </Card>
}

// ── 서비스 주체 · API ─────────────────────────────────────────────────────────────────
const SP_KIND_TONE: Record<string, Tone> = { sp: 'outline', api: 'info', other: 'plain' }
const LIFE: [number, string][] = [[30, '30일'], [90, '90일'], [365, '1년']]

export function AdminServicePrincipals() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'sps'], queryFn: () => api<any>('/api/admin/service-principals') })
  const [issue, setIssue] = useState<{ key: string; name: string; life: number } | null>(null)
  const [shown, setShown] = useState<any>(null)
  const make = useMutation({
    mutationFn: (v: { key: string; name: string; life: number }) => api<any>(`/api/console/projects/${v.key}/api-keys`, { method: 'POST', json: { name: v.name, lifetime_days: v.life } }),
    onSuccess: (r) => { setIssue(null); setShown(r); qc.invalidateQueries({ queryKey: ['admin', 'sps'] }) },
  })
  const revoke = useMutation({
    mutationFn: (v: { key: string; id: string }) => api(`/api/console/projects/${v.key}/api-keys/${v.id}`, { method: 'DELETE' }),
    onSuccess: () => { toast('비밀을 회수했습니다 — 이 비밀로는 새 토큰을 받을 수 없습니다 · 감사에 남겼습니다'); qc.invalidateQueries({ queryKey: ['admin', 'sps'] }) },
  })
  const items: any[] = q.data?.items || []
  const [open, setOpen] = useState<string | null>(null)
  return (
    <AdminPage title="서비스 주체 · API" actions={<Ext cls="btn" href={q.data?.links?.sps}>작업 공간 서비스 주체</Ext>}>
      <Note tone="info">에이전트 앱은 OAuth 토큰만 받습니다 — 바깥 시스템은 과제 API 서비스 주체(agt-과제-api)의 OAuth 비밀로 토큰을 받아 부릅니다. 비밀 값은 발급할 때 한 번만 보이고 앱은 저장하지 않습니다.</Note>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !items.length && <EmptyState icon="key" title="과제 서비스 주체가 없습니다">과제를 승인하면 과제 실행 신원(agt-과제-sp)이 만들어집니다.</EmptyState>}
      {!!items.length && <Card pad={false}><table className="tbl"><thead><tr><th>서비스 주체</th><th>과제</th><th>쓰임</th><th>OAuth 비밀</th><th>상태</th><th /></tr></thead>
        <tbody>{items.map((s) => {
          const live = s.live_secrets
          return <Fragment key={s.id}>
            <tr className="click" onClick={() => setOpen(open === s.id ? null : s.id)}>
              <td><div className="name mono">{s.name}</div><div className="desc mono">{s.application_id}</div></td>
              <td className="small">{s.project_key ? <a className="tp-link" onClick={(e) => { e.stopPropagation(); nav(`/projects/${s.project_key}`) }}>{s.project_name || s.project_key}</a> : '—'}</td>
              <td><Badge tone={SP_KIND_TONE[s.kind] || 'plain'}>{s.kind === 'api' ? '바깥 호출' : s.kind === 'sp' ? '과제 실행' : '기타'}</Badge><div className="desc">{s.kind_label}</div></td>
              <td className="small">{live == null ? <span className="muted" title={s.secrets_error}>볼 권한 없음</span> : live ? <>{live}개{s.soonest_days != null && <Badge tone={s.soonest_days <= 7 ? 'err' : s.soonest_days <= 14 ? 'warn' : 'outline'}>{s.soonest_days}일 남음</Badge>}</> : '없음'}</td>
              <td><Badge tone={s.active ? 'ok' : 'warn'}>{s.active ? '사용 중' : '꺼짐'}</Badge></td>
              <td>{s.kind === 'api' && s.project_key && <Button size="xs" onClick={(e) => { e.stopPropagation(); setIssue({ key: s.project_key, name: '', life: 90 }) }}>비밀 발급</Button>}</td>
            </tr>
            {open === s.id && <tr><td colSpan={6} style={{ background: 'var(--c-surface-2)' }}>
              <div className="kv-row small"><span className="k">그룹</span><span className="v">{(s.groups || []).join(' · ') || '—'}</span></div>
              {s.secrets == null ? <div className="small muted">비밀 목록을 볼 권한이 없습니다 ({s.secrets_error}) — 서비스 주체 관리자 권한이 필요합니다</div>
                : !s.secrets.length ? <div className="small muted">발급한 비밀이 없습니다</div>
                : <table className="tbl mt8"><thead><tr><th>비밀</th><th>만든 때</th><th>만료</th><th>상태</th><th /></tr></thead><tbody>
                  {s.secrets.map((z: any) => <tr key={z.id}><td className="small mono">{z.id}</td><td className="small muted">{when(z.created_at)}</td>
                    <td className="small">{z.expires_at ? `${when(z.expires_at)}${z.days_left != null ? ` · ${z.days_left}일 남음` : ''}` : '없음'}</td><td className="small">{z.status}</td>
                    <td>{s.kind === 'api' && s.project_key && (z.status || '').toUpperCase() === 'ACTIVE' && <Button size="xs" variant="ghost" disabled={revoke.isPending} onClick={() => revoke.mutate({ key: s.project_key, id: z.id })}>회수</Button>}</td></tr>)}
                </tbody></table>}
            </td></tr>}
          </Fragment>
        })}</tbody></table></Card>}
      {!!q.data?.api_missing?.length && <div className="small muted mt8">바깥 호출 서비스 주체가 없는 과제 {q.data.api_missing.length}개 — {q.data.api_missing.slice(0, 6).join(' · ')}{q.data.api_missing.length > 6 ? ' 등' : ''}. 만들기는 플랫폼 관리자 작업(서비스 주체 생성 · 앱에 관리 권한)입니다.</div>}
      <Details rows={[['원본', q.data?.source || '작업 공간 서비스 주체'], ['과제 실행 신원', 'agt-<과제>-sp — 과제 준비 Job 이 만듦'], ['바깥 호출 신원', 'agt-<과제>-api — OAuth M2M 토큰(/oidc/v1/token)'],
        ['읽은 신원', q.data?.read_as === 'app' ? '셸 서비스 주체' : '나 (요청자 권한)']]} />
      {issue && <Modal title={`${issue.key} — OAuth 비밀 발급`} onClose={() => setIssue(null)}
        footer={<><Button variant="ghost" onClick={() => setIssue(null)}>취소</Button><Button variant="primary" disabled={issue.name.trim().length < 2 || make.isPending} onClick={() => make.mutate(issue)}>발급</Button></>}>
        <Field label="이름" hint="어떤 시스템이 쓰는지 — 감사에 남습니다"><input className="input" autoFocus aria-label="비밀 이름" value={issue.name} placeholder="예) 그룹웨어 결재 알림 봇" onChange={(e) => setIssue({ ...issue, name: e.target.value })} /></Field>
        <Field label="수명"><div className="chips">{LIFE.map(([d, l]) => <button key={d} type="button" className={`chip sm ${issue.life === d ? 'on' : ''}`} onClick={() => setIssue({ ...issue, life: d })}>{l}</button>)}</div></Field>
        {make.error && <ErrorState error={make.error} compact />}
      </Modal>}
      {shown && <Modal title="발급한 비밀 — 지금 한 번만 보입니다" onClose={() => setShown(null)} footer={<Button variant="primary" onClick={() => setShown(null)}>복사했습니다</Button>}>
        <div className="kv-row"><span className="k">클라이언트 ID</span><span className="v mono">{shown.client_id}</span></div>
        <div className="kv-row"><span className="k">비밀</span><span className="v mono" style={{ wordBreak: 'break-all' }}>{shown.secret}</span></div>
        <div className="kv-row"><span className="k">만료</span><span className="v">{when(shown.expires_at)}</span></div>
      </Modal>}
      {revoke.error && <ErrorState error={revoke.error} compact />}
    </AdminPage>
  )
}

// ── 예산 변경 요청 (관리 › 비용 · 예산 위) ─────────────────────────────────────────────────
export function BudgetRequests() {
  const qc = useQueryClient()
  const [status, setStatus] = useState('pending')
  const q = useQuery({ queryKey: ['admin', 'budget-requests', status], queryFn: () => api<any>(`/api/admin/budget-requests?status=${status}`) })
  const [rej, setRej] = useState<{ id: string; comment: string } | null>(null)
  const decide = useMutation({
    mutationFn: (v: { id: string; decision: string; comment?: string }) => api<any>(`/api/admin/budget-requests/${v.id}/decide`, { method: 'POST', json: { decision: v.decision, comment: v.comment || null } }),
    onSuccess: (_r, v) => { toast(v.decision === 'approved' ? '승인했습니다 — 과제 준비 Job 이 계정 예산에 반영합니다' : '반려했습니다'); setRej(null); qc.invalidateQueries({ queryKey: ['admin', 'budget-requests'] }); qc.invalidateQueries({ queryKey: ['admin', 'budgets'] }) },
  })
  const items: any[] = q.data?.items || []
  if (status === 'pending' && q.data && !items.length) return <div className="row small muted mb12" style={{ gap: 8 }}>예산 변경 요청 — 대기 없음 <a className="tp-link" onClick={() => setStatus('all')}>지난 요청</a></div>
  return (
    <Card className="mb16">
      <div className="between"><b className="strong">예산 변경 요청 {status === 'pending' ? `${items.length}건` : ''}</b>
        <div className="chips">{[['pending', '대기'], ['all', '전체']].map(([k, l]) => <button key={k} type="button" className={`chip sm ${status === k ? 'on' : ''}`} onClick={() => setStatus(k)}>{l}</button>)}</div></div>
      {q.error && <ErrorState error={q.error} compact />}
      {!!items.length && <table className="tbl mt8"><thead><tr><th>과제</th><th>지금 → 바꿀 예산</th><th>이유</th><th>요청</th><th /></tr></thead><tbody>
        {items.map((i) => <tr key={i.id}>
          <td className="name">{i.project_name}<div className="desc mono">{i.project_key}</div></td>
          <td className="small">{usd(i.current_usd)} → <b>{usd(i.monthly_usd)}</b></td>
          <td className="small" style={{ maxWidth: 280 }}>{i.reason}</td>
          <td className="small">{i.requested_by}<div className="desc">{when(i.requested_at)}</div></td>
          <td>{i.status === 'pending' ? <div className="row nowrap" style={{ gap: 4 }}>
            <Button size="xs" variant="primary" disabled={decide.isPending} onClick={() => decide.mutate({ id: i.id, decision: 'approved' })}>승인</Button>
            <Button size="xs" variant="ghost" disabled={decide.isPending} onClick={() => setRej({ id: i.id, comment: '' })}>반려</Button></div>
            : <><Badge tone={(DECISION[i.status] || [])[1] || 'plain'}>{i.status_label}</Badge>{i.decided_by && <div className="desc">{i.decided_by}</div>}</>}</td>
        </tr>)}</tbody></table>}
      {decide.error && <ErrorState error={decide.error} compact />}
      <div className="xsmall muted mt8">과제 오너가 과제 › 비용 · 예산에서 요청하면 작업함에도 같은 건이 보입니다. 승인하면 계정 예산(Unity AI Gateway)에 새 금액을 적용합니다.</div>
      {rej && <Modal title="예산 변경 반려" onClose={() => setRej(null)}
        footer={<><Button variant="ghost" onClick={() => setRej(null)}>취소</Button><Button variant="danger" disabled={!rej.comment.trim() || decide.isPending} onClick={() => decide.mutate({ id: rej.id, decision: 'rejected', comment: rej.comment })}>반려</Button></>}>
        <Field label="반려 사유" hint="요청한 과제 오너에게 보입니다"><textarea className="textarea" rows={3} aria-label="반려 사유" value={rej.comment} onChange={(e) => setRej({ ...rej, comment: e.target.value })} /></Field>
      </Modal>}
    </Card>
  )
}
