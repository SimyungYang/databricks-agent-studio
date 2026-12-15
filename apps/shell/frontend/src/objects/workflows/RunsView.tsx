// 실행 이력 — Lakeflow Jobs 실행 그대로: 목록 → 노드별 상태 · 시간 · 출력 · 트레이스 · 실패부터 다시 실행 · 사람 작업 결정.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Badge, Button, Details, EmptyState, ErrorState, Loading, Modal, toast, type Tone } from '../../shared/kit'
import { flowApi, type HumanTask, type RunDetail } from './api'
import { Canvas, type View } from './Canvas'
import { RUN_LABEL, type Flow, type NodeRunState } from './logic'

const TONE: Record<string, Tone> = { succeeded: 'ok', failed: 'err', running: 'info', waiting: 'warn', skipped: 'neutral', canceled: 'neutral' }
const fmt = (ms?: number) => (ms == null ? '—' : ms < 1000 ? `${ms}ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)}초` : `${Math.round(ms / 60_000)}분`)
const when = (t?: number) => (t ? new Date(t).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—')

export function RunsList({ agentId }: { agentId: string }) {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['workflows', agentId, 'runs'], queryFn: () => flowApi.runs(agentId), refetchInterval: 15_000 })
  if (q.isLoading) return <Loading rows={4} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  if (!q.data?.job) return <EmptyState icon="history" title="아직 배치 작업이 없습니다">실행 방식을 "배치 · 예약"으로 두고 저장한 뒤 "배치 작업 만들기"를 누르세요. 대화형 실행 기록은 품질 › 추적에 남습니다.</EmptyState>
  if (!q.data.items.length) return <EmptyState icon="history" title="아직 실행이 없습니다">캔버스에서 "지금 실행"을 누르거나 일정 · 트리거를 기다리세요.</EmptyState>
  return (
    <div className="card">
      <table className="tbl">
        <thead><tr><th>시작</th><th>상태</th><th>걸린 시간</th><th>시작 방식</th><th /></tr></thead>
        <tbody>
          {q.data.items.map((r) => (
            <tr key={r.run_id} className="click" onClick={() => nav(`/agents/${agentId}/flow/runs/${r.run_id}`)}>
              <td>{when(r.start_time)}</td><td><Badge tone={TONE[r.state] || 'plain'}>{RUN_LABEL[r.state] || r.state}</Badge></td>
              <td>{fmt(r.duration_ms)}</td><td className="small muted">{r.trigger === 'ONE_TIME' ? '직접 실행' : r.trigger === 'PERIODIC' ? '일정' : r.trigger || '—'}</td>
              <td>{r.url && <a className="link small" href={r.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>Jobs 에서 보기</a>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Decide({ agentId, t, onDone }: { agentId: string; t: HumanTask; onDone: () => void }) {
  const [value, setValue] = useState(t.choices[0] || '')
  const [comment, setComment] = useState('')
  const m = useMutation({
    mutationFn: (decision: 'approve' | 'reject') => flowApi.decide(agentId, t.run_id, t.task_key, { decision, value, comment }),
    onSuccess: () => { toast('결정을 기록했습니다 — 흐름이 곧 이어집니다'); onDone() }, onError: (e: any) => toast(e?.message || '기록하지 못했습니다', 'err'),
  })
  return (
    <Modal title={`사람 작업 — ${t.name}`} onClose={onDone} footer={<>
      <Button onClick={() => m.mutate('reject')} disabled={m.isPending}>반려</Button>
      <Button variant="primary" onClick={() => m.mutate('approve')} disabled={m.isPending || (t.task === 'input' && !value.trim())}>{t.task === 'approve' ? '승인' : '보내기'}</Button></>}>
      <pre className="wf-pre">{t.message}</pre>
      {t.task === 'choose' && <select className="select mt8" value={value} onChange={(e) => setValue(e.target.value)}>{t.choices.map((c) => <option key={c}>{c}</option>)}</select>}
      {t.task === 'input' && <textarea className="textarea mt8" rows={4} placeholder="답을 적어 주세요" value={value} onChange={(e) => setValue(e.target.value)} />}
      <input className="input mt8" placeholder="의견 (선택)" value={comment} onChange={(e) => setComment(e.target.value)} />
    </Modal>
  )
}

export function RunDetailView({ agentId, runId, flow }: { agentId: string; runId: string; flow: Flow | null }) {
  const qc = useQueryClient()
  const nav = useNavigate()
  const [view, setView] = useState<View>({ s: 0.8, tx: 20, ty: 10 })
  const [sel, setSel] = useState<string | null>(null)
  const [deciding, setDeciding] = useState<HumanTask | null>(null)
  const q = useQuery({ queryKey: ['workflows', agentId, 'run', runId], queryFn: () => flowApi.run(agentId, runId),
    refetchInterval: (qq) => (['running', 'waiting'].includes((qq.state.data as RunDetail | undefined)?.state || '') ? 8000 : false) })
  const ht = useQuery({ queryKey: ['workflows', agentId, 'human'], queryFn: () => flowApi.humanTasks(agentId), refetchInterval: 20_000, retry: 0 })
  const repair = useMutation({ mutationFn: () => flowApi.repair(agentId, Number(runId)), onSuccess: () => { toast('실패한 노드부터 다시 실행합니다'); qc.invalidateQueries({ queryKey: ['workflows', agentId, 'run', runId] }) } })
  const cancel = useMutation({ mutationFn: () => flowApi.cancel(agentId, Number(runId)), onSuccess: () => qc.invalidateQueries({ queryKey: ['workflows', agentId, 'run', runId] }) })
  if (q.isLoading) return <Loading rows={5} />
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const states: Record<string, { state: NodeRunState; round?: number }> = Object.fromEntries(Object.entries(d.nodes).map(([k, v]) => [k, { state: v.state as NodeRunState, round: v.rounds }]))
  const tasks = sel ? d.tasks.filter((t) => t.node === sel) : d.tasks
  const waiting = (ht.data?.items || []).filter((t) => String(t.run_id) === String(runId))
  return (
    <div className="wf-run">
      <div className="row between wf-run-h">
        <div className="row gap8"><Button size="sm" variant="ghost" icon="history" onClick={() => nav(`/agents/${agentId}/flow/runs`)}>실행 목록</Button>
          <Badge tone={TONE[d.state] || 'plain'}>{RUN_LABEL[d.state] || d.state}</Badge><span className="small muted">{when(d.start_time)} · {fmt(d.duration_ms)}</span></div>
        <div className="row gap8">
          {d.state === 'failed' && <Button size="sm" icon="refresh" onClick={() => repair.mutate()} disabled={repair.isPending}>실패한 노드부터 다시 실행</Button>}
          {['running', 'waiting'].includes(d.state) && <Button size="sm" onClick={() => cancel.mutate()}>멈추기</Button>}
          {d.url && <a className="btn sm" href={d.url} target="_blank" rel="noreferrer">Jobs 에서 보기</a>}
        </div>
      </div>
      {waiting.map((t) => <div key={t.task_key} className="note warn"><div className="n-body">사람 작업을 기다립니다 — <b>{t.name}</b></div>
        <div className="n-act">{t.can_decide ? <Button size="sm" variant="primary" onClick={() => setDeciding(t)}>결정하기</Button> : <span className="small">담당 그룹이 결정합니다</span>}</div></div>)}
      {flow && <div className="wf-run-canvas"><Canvas flow={flow} view={view} setView={setView} selected={sel} onSelect={setSel} states={states} issues={{}} readOnly
        onMove={() => {}} onConnect={() => {}} onDisconnect={() => {}} onAddAfter={() => {}} onDuplicate={() => {}} onToggle={() => {}} onDelete={() => {}} /></div>}
      <div className="card">
        <table className="tbl">
          <thead><tr><th>노드</th><th>단계</th><th>상태</th><th>걸린 시간</th><th>결과</th></tr></thead>
          <tbody>
            {tasks.map((t) => (
              <tr key={t.task_key}>
                <td className="name">{flow?.nodes.find((n) => n.id === t.node)?.name || t.node}</td>
                <td className="small muted">{t.round ? `${t.round}회차` : t.role === 'judge' ? '판정' : t.role === 'approval' ? '승인 대기' : t.role === 'check' ? '통과 확인' : t.role === 'each' ? '목록 반복' : ''}</td>
                <td><Badge tone={TONE[t.state] || 'plain'}>{RUN_LABEL[t.state] || t.state}</Badge></td>
                <td>{fmt(t.duration_ms)}</td>
                <td className="wf-out">{t.error ? <span className="err-text">{t.error}</span> : (t.output || '').slice(0, 300)}
                  {t.trace_id && <div className="small"><button type="button" className="link small" onClick={() => nav(`/agents/${agentId}/quality?trace=${t.trace_id}`)}>트레이스 보기</button></div>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Details rows={[['실행 ID', String(d.run_id)], ['태스크', String(d.tasks.length)]]} />
      {deciding && <Decide agentId={agentId} t={deciding} onDone={() => { setDeciding(null); ht.refetch() }} />}
    </div>
  )
}
