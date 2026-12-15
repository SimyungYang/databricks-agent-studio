// 관리 › 비용 · 예산 (T190H) — 쓴 금액 = 트랙 F 비용 뷰(system.billing, 할인 반영 · 목록가), 예산 = 계정 예산(Unity AI Gateway 종류).
// 막기는 Gateway 예산의 BLOCK_USAGE 가 함 — 앱이 막지 않습니다. 예산 계약: docs/impl-v3-h.md 1장.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Kpi, Loading, Modal, Note, Pagination, paginate, toast, usePageParams, type Tone } from '../../shared/kit'
import { AdminPage, Ext, SubChips, usd } from './ui'
import { BudgetRequests } from './Governance'

export const ON_REACH: Record<string, string> = { alert: '알림만', block: '새 호출 막기', approve: '관리자 승인 후 계속', cheaper_model: '낮은 비용 모델로' }
const BSTATE: Record<string, [string, Tone]> = { applied: ['적용됨', 'ok'], requested: ['적용 중', 'info'], pending_account: ['적용 대기', 'warn'], failed: ['실패', 'err'] }
const USE: Record<string, [string, Tone]> = { ok: ['정상', 'ok'], alert: ['알림 기준 넘음', 'warn'], over: ['예산 도달', 'err'], none: ['예산 없음', 'outline'] }

export function AdminCost() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const u = useQuery({ queryKey: ['admin', 'budgets', 'usage'], queryFn: () => api<any>('/api/admin/budgets/usage') })
  const dash = useQuery({ queryKey: ['dash', 'cost', 'days=31'], retry: 0, queryFn: () => api<any>('/api/ops/dash/cost?days=31') })
  const [edit, setEdit] = useState<any>(null)
  const save = useMutation({
    mutationFn: (v: any) => api<any>(`/api/policy/projects/${v.project_key}/budget`, { method: 'PUT', json: { monthly_usd: Number(v.monthly_usd), alert_pct: Number(v.alert_pct), on_reach: v.on_reach } }),
    onSuccess: () => { toast('예산 적용을 요청했습니다 — 과제 준비 Job 이 계정 예산에 반영합니다'); setEdit(null); qc.invalidateQueries({ queryKey: ['admin', 'budgets'] }) },
  })
  const items: any[] = u.data?.items || []
  const pg = usePageParams(20, 'c')
  const order = { over: 0, alert: 1, ok: 2, none: 3 } as Record<string, number>
  const { rows: page } = paginate([...items].sort((a, b) => (order[a.state] ?? 9) - (order[b.state] ?? 9)), pg.page, pg.size)
  const withB = items.filter((i) => i.budget)
  const m = dash.data?.month
  return (
    <AdminPage title="비용 · 예산" actions={<Ext cls="btn" href={u.data?.links?.budgets}>계정 예산 열기</Ext>}>
      <SubChips cur="/admin/cost" items={[['/admin/cost', '과제별 예산'], ['/dashboard/cost', '비용 내역 (현황 대시보드)']]} />
      <div className="grid g4 mb16">
        <Kpi k="이번 달 비용" v={m ? usd(m.effective_usd) : '—'} d={m ? `목록가 ${usd(m.list_usd)} · 예상 ${usd(m.forecast_usd)} (추정)` : dash.error ? '비용 뷰 준비 중' : ' '} />
        <Kpi k="예산 건 과제" v={`${withB.length}개`} d={`사용 중 과제 ${items.length}개`} />
        <Kpi k="알림 기준 넘음" v={`${items.filter((i) => i.state === 'alert').length}개`} />
        <Kpi k="예산 도달" v={`${items.filter((i) => i.state === 'over').length}개`} d={`막힘 ${items.filter((i) => i.blocked).length}개`} />
      </div>
      <BudgetRequests />
      {u.data && !u.data.account_linked && <Note tone="warn">Databricks 계정 예산 연결 대기 — 셸에 계정 자격 증명이 연결되기 전에는 예산이 "적용 대기"로 보이고 막기가 걸리지 않습니다.</Note>}
      {u.data?.cost_error && <div className="small muted mb8">쓴 금액: {u.data.cost_error}</div>}
      {u.isLoading && <Loading rows={5} />}
      {u.error && <ErrorState error={u.error} onRetry={() => u.refetch()} />}
      {u.data && !items.length && <EmptyState icon="cost" title="사용 중인 과제가 없습니다" />}
      {!!items.length && <Card pad={false}><table className="tbl"><thead><tr><th>과제</th><th>월 예산</th><th>알림 기준</th><th>넘으면</th><th>이번 달 (목록가)</th><th>쓴 비율</th><th>적용</th><th /></tr></thead>
        <tbody>{page.map((i) => {
          const b = i.budget
          const [ul, ut] = USE[i.state] || [i.state, 'plain' as Tone]
          const [bl, bt] = b ? (BSTATE[b.state] || [b.state, 'plain' as Tone]) : ['—', 'plain' as Tone]
          return <tr key={i.project_key}>
            <td><a className="name tp-link" onClick={() => nav(`/projects/${i.project_key}/cost`)}>{i.project_name}</a><div className="desc mono">{i.project_key}</div></td>
            <td className="small">{b ? usd(b.monthly_usd) : '없음'}</td>
            <td className="small">{b?.alert_pct ? `${b.alert_pct}% · 100%` : '—'}</td>
            <td className="small">{b ? ON_REACH[b.on_reach] || b.on_reach : '—'}{b?.degraded && <div className="desc">미리 보기 꺼짐 — 알림만으로 적용</div>}</td>
            <td className="small">{usd(i.list_usd)}{i.effective_usd != null && <div className="desc">할인 반영 {usd(i.effective_usd)}</div>}</td>
            <td><Badge tone={ut}>{i.used_pct != null ? `${i.used_pct}% · ` : ''}{ul}</Badge>{i.blocked && <div className="desc">새 호출 막힘</div>}</td>
            <td><Badge tone={bt} title={b?.reason || undefined}>{bl}</Badge></td>
            <td><Button size="xs" onClick={() => setEdit({ project_key: i.project_key, project_name: i.project_name, monthly_usd: b?.monthly_usd ?? '', alert_pct: b?.alert_pct ?? 80, on_reach: b?.on_reach || 'alert' })}>{b ? '고치기' : '예산 만들기'}</Button></td>
          </tr>
        })}</tbody></table></Card>}
      {items.length > pg.size && <Pagination page={pg.page} size={pg.size} total={items.length} onPage={pg.setPage} onSize={pg.setSize} />}
      <Details rows={[['예산 원본', '계정 예산 "agent-studio · <과제>" — Unity AI Gateway 종류, 서비스 태그 agent_studio_project'], ['막기', '예산 100% 에서 Gateway 가 새 호출을 막음 (BLOCK_USAGE)'],
        ['금액 기준', u.data?.basis || '예산 = 목록가'], ['쓴 금액 원본', 'system.billing.usage · system.billing.cost (현황 대시보드와 같은 뷰)']]} />
      {edit && <Modal title={`${edit.project_name} 월 예산`} onClose={() => setEdit(null)}
        footer={<><Button variant="ghost" onClick={() => setEdit(null)}>취소</Button><Button variant="primary" disabled={!(Number(edit.monthly_usd) > 0) || save.isPending} onClick={() => save.mutate(edit)}>적용 요청</Button></>}>
        <Field label="월 예산" hint="목록가 USD — Gateway 예산 기준"><span className="row" style={{ gap: 6 }}><span className="small">US$</span><input type="number" className="input" style={{ width: 160 }} aria-label="월 예산" min={1} value={edit.monthly_usd} onChange={(e) => setEdit({ ...edit, monthly_usd: e.target.value })} /></span></Field>
        <Field label="알림 기준" hint="이 비율과 100% 에서 과제 오너에게 메일"><span className="row" style={{ gap: 6 }}><input type="number" className="input" style={{ width: 100 }} aria-label="알림 기준" min={1} max={99} value={edit.alert_pct} onChange={(e) => setEdit({ ...edit, alert_pct: e.target.value })} /><span className="small">%</span></span></Field>
        <Field label="예산에 닿으면">
          <div className="stack tight">{Object.entries(ON_REACH).map(([k, l]) => <label key={k} className="row small" style={{ gap: 6 }}><input type="radio" name="on_reach" checked={edit.on_reach === k} onChange={() => setEdit({ ...edit, on_reach: k })} />{l}
            {k === 'approve' && <span className="muted">— 막고, 관리자가 예산을 올리면 풀림</span>}{k === 'cheaper_model' && <span className="muted">— 미리 보기 승인 필요 · 꺼져 있으면 알림만</span>}</label>)}</div>
        </Field>
        {save.error && <ErrorState error={save.error} compact />}
      </Modal>}
    </AdminPage>
  )
}
