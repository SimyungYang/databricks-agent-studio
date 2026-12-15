// 관리 › 에이전트 앱 (T190H) — 원본 = Databricks Apps (agent-bricks-*). 에이전트마다 전용 앱 1개 + 공용 실행 서버.
// 시작 · 중지 = Apps start · stop API. 공용 실행 서버는 여기서 멈추지 않습니다.
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, Drawer, EmptyState, ErrorState, Field, Kpi, Loading, Modal, Toggle, toast, type Tone } from '../../shared/kit'
import { AdminPage, Ext, SearchBox, usd, when } from './ui'

export const APP_STATUS: Record<string, [string, Tone]> = {
  running: ['실행 중', 'ok'], stopped: ['중지됨', 'neutral'], starting: ['시작 중', 'info'], deploying: ['배포 중', 'info'], error: ['오류', 'err'],
}
const KIND_LABEL: Record<string, string> = { shared_runtime: '공용 실행 서버', agent: '에이전트 앱', test: '시험 앱' }
const FILTERS: [string, string][] = [['all', '전체'], ['running', '실행 중'], ['stopped', '중지됨'], ['error', '오류'], ['deploying', '배포 중']]

export function AdminApps() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const { '*': rest } = useParams()
  const openName = (rest || '').split('/')[0] || null
  const q = useQuery({ queryKey: ['admin', 'apps'], queryFn: () => api<any>('/api/admin/apps'), refetchInterval: 20_000 })
  const cost = useQuery({ queryKey: ['admin', 'apps', 'cost'], retry: 0, staleTime: 600_000, queryFn: () => api<any>('/api/admin/apps/cost?days=30') })
  const pol = useQuery({ queryKey: ['release', 'agent-apps', 'policy'], retry: 0, queryFn: () => api<any>('/api/release/agent-apps/policy') })
  const [polEd, setPolEd] = useState<any>(null)
  const savePol = useMutation({ mutationFn: (v: any) => api<any>('/api/release/agent-apps/policy', { method: 'PUT', json: v }),
    onSuccess: () => { toast('자동 중지 규칙을 바꿨습니다 — 감사에 남겼습니다'); setPolEd(null); qc.invalidateQueries({ queryKey: ['release', 'agent-apps', 'policy'] }) } })
  const [redeploy, setRedeploy] = useState<any>(null)
  const re = useMutation({ mutationFn: (a: any) => api<any>(`/api/release/agents/${a.agent.id}/republish`, { method: 'POST' }),
    onSuccess: (_r, a) => { toast(`"${a.agent.name}" 게시본을 다시 배포합니다 — 게시 Job 이 앱을 새로 올립니다`); setRedeploy(null); qc.invalidateQueries({ queryKey: ['admin', 'apps'] }) } })
  const [f, setF] = useState('all')
  const [find, setFind] = useState('')
  const [ask, setAsk] = useState<{ app: any; action: 'start' | 'stop' } | null>(null)
  const act = useMutation({
    mutationFn: ({ app, action }: { app: any; action: string }) => api<any>(`/api/admin/apps/${app.name}/${action}`, { method: 'POST' }),
    onSuccess: (_r, v) => { toast(v.action === 'start' ? `"${v.app.agent?.name || v.app.name}" 앱을 시작합니다 — 1~3분 걸립니다` : `"${v.app.agent?.name || v.app.name}" 앱을 중지했습니다`); setAsk(null); qc.invalidateQueries({ queryKey: ['admin', 'apps'] }) },
  })
  const items: any[] = q.data?.items || []
  const c = q.data?.counts || {}
  const rows = items.filter((a) => (f === 'all' || a.status === f) && (!find || `${a.name} ${a.agent?.name || ''}`.toLowerCase().includes(find.toLowerCase())))
  return (
    <AdminPage title="에이전트 앱" actions={<Ext cls="btn" href={q.data?.links?.apps}>Databricks 앱 목록</Ext>}>
      <div className="grid g5 mb16" style={{ gridTemplateColumns: 'repeat(5, minmax(0, 1fr))' }}>
        <Kpi k="에이전트 앱" v={`${c.all ?? '—'}개`} d="게시본 있는 에이전트마다 1개" />
        <Kpi k="실행 중" v={`${c.running ?? '—'}개`} />
        <Kpi k="중지됨" v={`${c.stopped ?? '—'}개`} d="부르면 다시 시작" />
        <Kpi k="오류" v={`${c.error ?? '—'}개`} d={c.error ? '행을 누르면 원인' : '없음'} />
        <Kpi k="30일 앱 비용" v={cost.data ? usd(items.reduce((n, a) => n + (cost.data.items?.[a.name]?.list_usd || 0), 0)) : '—'} d={cost.data ? '목록가 · 에이전트 앱만' : cost.error ? '비용 표를 읽지 못함' : ' '} />
      </div>
      {pol.data && <Card className="mb12"><div className="between">
        <div className="small"><b className="strong">자동 중지</b> — {pol.data.idle_stop ? `대화가 ${pol.data.idle_minutes}분 없으면 중지 · 다음 대화가 오면 다시 시작 (약 3분)` : '꺼짐 — 앱은 계속 실행됩니다'}
          {(pol.data.always_on || []).length ? ` · 늘 켜 둠 ${(pol.data.always_on || []).length}개` : ''}</div>
        <Button size="xs" onClick={() => setPolEd({ ...pol.data })}>바꾸기</Button></div></Card>}
      <div className="row mb12" style={{ gap: 8, flexWrap: 'wrap' }}>
        <div className="chips">{FILTERS.map(([k, l]) => <button key={k} type="button" className={`chip ${f === k ? 'on' : ''}`} onClick={() => setF(k)}>{l}</button>)}</div>
        <SearchBox value={find} onChange={setFind} placeholder="에이전트 · 앱 이름으로 찾기" />
      </div>
      {q.isLoading && <Loading rows={5} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !rows.length && <EmptyState icon="server" title="항목이 없습니다" />}
      {!!rows.length && <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>상태</th><th>배포</th><th>크기</th><th>30일 비용</th><th>종류</th><th /></tr></thead>
        <tbody>{rows.map((a) => {
          const [label, tone] = APP_STATUS[a.status] || [a.status, 'plain' as Tone]
          const on = a.status === 'running' || a.status === 'starting'
          return (
            <tr key={a.name} className="click" onClick={() => nav(`/admin/runtime/${a.name}`)}>
              <td><div className="name">{a.agent?.name || (a.kind === 'shared_runtime' ? '공용 실행 서버' : a.name.replace(/^agent-bricks-/, ''))}</div><div className="desc mono">{a.name}</div></td>
              <td><Badge tone={tone} title={a.message || undefined}>{label}</Badge>{a.status === 'error' && a.message && <div className="desc">{a.message.slice(0, 80)}</div>}</td>
              <td className="small">{a.deployment ? <>{a.agent?.semver ? `${a.agent.semver} · ` : ''}{a.deployment.state === 'SUCCEEDED' ? '성공' : a.deployment.state === 'FAILED' ? '실패' : a.deployment.state}<div className="desc">{when(a.deployment.at)}</div></> : '—'}</td>
              <td className="small">{a.compute_size === 'LARGE' ? '크게' : a.compute_size === 'MEDIUM' ? '보통' : a.compute_size || '—'}</td>
              <td className="small">{cost.data?.items?.[a.name] ? usd(cost.data.items[a.name].list_usd) : cost.data ? '—' : ''}</td>
              <td className="small">{KIND_LABEL[a.kind]}</td>
              <td onClick={(e) => e.stopPropagation()}><div className="row nowrap" style={{ gap: 4 }}>
                <Button size="xs" disabled={!!a.toggle_block || act.isPending} title={a.toggle_block || ''} onClick={() => setAsk({ app: a, action: on ? 'stop' : 'start' })}>{on ? '중지' : '시작'}</Button>
                <Ext cls="btn xs ghost" href={a.links?.logs}>로그</Ext>
                {a.agent && <Button size="xs" variant="ghost" disabled={re.isPending} onClick={() => setRedeploy(a)}>다시 배포</Button>}
                {a.agent && <Button size="xs" variant="ghost" onClick={() => nav(`/agents/${a.agent.id}/settings`)}>에이전트 열기</Button>}
              </div></td>
            </tr>)
        })}</tbody></table></Card>}
      <Details rows={[['원본', 'Databricks Apps — 에이전트마다 앱 1개 (agent-bricks-<이름>)'], ['시작 · 중지', 'Apps start · stop API (감사에 남음)'],
        ['자동 중지', '셸이 10분마다 대화 없는 앱을 멈춤 (게시 담당 규칙)'], ['비용', cost.data?.basis || 'system.billing.usage (APPS)'],
        ['읽은 신원', q.data?.read_as === 'app' ? '셸 서비스 주체' : '나 (요청자 권한)']]} />
      {openName && <AppDrawer name={openName} onClose={() => nav('/admin/runtime')} />}
      {redeploy && <Modal title={`${redeploy.agent.name} 다시 배포`} onClose={() => setRedeploy(null)}
        footer={<><Button variant="ghost" onClick={() => setRedeploy(null)}>취소</Button><Button variant="primary" disabled={re.isPending} onClick={() => re.mutate(redeploy)}>다시 배포</Button></>}>
        <div className="kv-row"><span className="k">무엇을</span><span className="v">지금 게시본{redeploy.agent.semver ? ` ${redeploy.agent.semver}` : ''}을 같은 앱에 다시 올립니다 — 새 버전을 만들지 않습니다</span></div>
        <div className="kv-row"><span className="k">언제 쓰나</span><span className="v">앱 오류 · 지침(Prompt Registry) 별칭을 옮긴 뒤 반영</span></div>
        {re.error && <ErrorState error={re.error} compact />}
      </Modal>}
      {polEd && <Modal title="자동 중지" onClose={() => setPolEd(null)}
        footer={<><Button variant="ghost" onClick={() => setPolEd(null)}>취소</Button><Button variant="primary" disabled={savePol.isPending || !(Number(polEd.idle_minutes) >= 15)} onClick={() => savePol.mutate({ ...polEd, idle_minutes: Number(polEd.idle_minutes) })}>저장</Button></>}>
        <Field label="대화 없으면 중지"><span className="row" style={{ gap: 6 }}><Toggle on={!!polEd.idle_stop} label="자동 중지" onChange={(v) => setPolEd({ ...polEd, idle_stop: v })} /><span className="small">{polEd.idle_stop ? '켜짐' : '꺼짐'}</span></span></Field>
        <Field label="기다릴 시간" hint="15분 ~ 7일"><span className="row" style={{ gap: 6 }}><input type="number" className="input" style={{ width: 120 }} min={15} max={10080} aria-label="기다릴 시간" value={polEd.idle_minutes} onChange={(e) => setPolEd({ ...polEd, idle_minutes: e.target.value })} /><span className="small">분</span></span></Field>
        <Field label="늘 켜 둘 앱" hint="한 줄에 하나 — 앱 이름"><textarea className="textarea mono" rows={3} aria-label="늘 켜 둘 앱" value={(polEd.always_on || []).join('\n')} onChange={(e) => setPolEd({ ...polEd, always_on: e.target.value.split('\n').map((x: string) => x.trim()).filter(Boolean) })} /></Field>
        {savePol.error && <ErrorState error={savePol.error} compact />}
      </Modal>}
      {ask && <Modal title={`${ask.app.agent?.name || ask.app.name} ${ask.action === 'start' ? '시작' : '중지'}`} onClose={() => setAsk(null)}
        footer={<><Button variant="ghost" onClick={() => setAsk(null)}>취소</Button><Button variant={ask.action === 'stop' ? 'danger' : 'primary'} disabled={act.isPending} onClick={() => act.mutate(ask)}>{ask.action === 'start' ? '시작' : '중지'}</Button></>}>
        <div className="kv-row"><span className="k">앱</span><span className="v mono">{ask.app.name}</span></div>
        <div className="kv-row"><span className="k">결과</span><span className="v">{ask.action === 'stop' ? '이 앱으로 오는 대화 · 채널 호출이 멈춥니다. 다시 시작하면 1~3분 뒤 이어집니다' : '1~3분 뒤 대화를 받습니다'}</span></div>
        {act.error && <ErrorState error={act.error} compact />}
      </Modal>}
    </AdminPage>
  )
}

/** 앱 하나 — 오류 원인(앱 · 계산 · 배포 메시지) · 지금 · 대기 배포 */
function AppDrawer({ name, onClose }: { name: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['admin', 'app', name], queryFn: () => api<any>(`/api/admin/apps/${name}`) })
  const a = q.data
  const dep = (d: any, label: string) => d && <div className="mt12"><b className="strong">{label}</b>
    <div className="kv-row small"><span className="k">상태</span><span className="v">{d.state}</span></div>
    {d.message && <div className="kv-row small"><span className="k">메시지</span><span className="v">{d.message}</span></div>}
    <div className="kv-row small"><span className="k">언제 · 누가</span><span className="v">{when(d.at)} · {d.by || '—'}</span></div></div>
  return (
    <Drawer title={a?.agent?.name || name} onClose={onClose} wide>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} />}
      {a && <>
        <div className="kv-row"><span className="k">앱</span><span className="v mono">{a.name}</span></div>
        <div className="kv-row"><span className="k">앱 상태</span><span className="v">{a.app_state || '—'}{a.app_message ? ` — ${a.app_message}` : ''}</span></div>
        <div className="kv-row"><span className="k">계산 자원</span><span className="v">{a.compute_state || '—'}{a.compute_message ? ` — ${a.compute_message}` : ''}</span></div>
        {dep(a.active, '지금 배포')}
        {dep(a.pending, '진행 중 배포')}
        <div className="row mt16" style={{ gap: 6 }}><Ext cls="btn" href={a.links?.logs}>로그 보기</Ext><Ext cls="btn ghost" href={a.links?.app}>Databricks 에서 열기</Ext></div>
        <div className="small muted mt8">자세한 원인은 로그에 있습니다 — 앱 시작 실패는 대개 의존성 설치 · 환경 값 · 권한입니다.</div>
      </>}
    </Drawer>
  )
}
