// 시험 센터 — 같은 시험 문제로 에이전트 · 버전을 나란히, 가상 사용자 다회 대화, 지침 자동 개선, A/B.
// 원본은 MLflow(평가 실행 · 트레이스 · Prompt Registry). 화면은 고르고 · 시작하고 · 결과를 보여 주기만 합니다.
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { errorText } from '../../api/errors'
import { Badge, Button, Card, EmptyState, ErrorState, Field, Loading, Note, PageHead, toast } from '../../shared/kit'
import { qcApi, type QAgent } from './api'
import { cellText, delta, JOB_STATE, parseGoals, pct, sortRows } from './logic'

type Tab = 'compare' | 'simulate' | 'optimize' | 'ab'
const TABS: [Tab, string][] = [['compare', '나란히 비교'], ['simulate', '가상 사용자 시험'], ['optimize', '지침 자동 개선'], ['ab', 'A/B 비교']]

function AgentSelect({ agents, value, onChange }: { agents: QAgent[]; value: string; onChange: (v: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">에이전트 고르기</option>
      {agents.map((a) => <option key={a.id} value={a.id}>{a.display_name || a.name}{a.project_key ? ` · ${a.project_key}` : ''}</option>)}
    </select>
  )
}

function JobStatus({ id }: { id: string }) {
  const q = useQuery({ queryKey: ['qc-job', id], queryFn: () => qcApi.job(id),
    refetchInterval: (s) => (['succeeded', 'failed', 'canceled'].includes(s.state.data?.state || '') ? false : 5000) })
  if (q.isLoading) return <Loading />
  if (q.error) return <ErrorState error={q.error} />
  const j = q.data!
  return (
    <Card>
      <div className="row"><Badge tone={j.state === 'succeeded' ? 'ok' : j.state === 'failed' ? 'err' : 'info'}>{JOB_STATE[j.state] || j.state}</Badge>
        {j.run_url && <a href={j.run_url} target="_blank" rel="noreferrer">Databricks 에서 열기</a>}</div>
      {j.error && <Note tone="warn">{j.error}</Note>}
      {j.kind === 'quality_optimize' && j.result?.candidate_version != null &&
        <p className="small">개선안 = 버전 {j.result.candidate_version} (별칭 candidate) · 점수 {pct(j.result.initial_score)} → {pct(j.result.final_score)}</p>}
      {j.kind === 'quality_simulate' && j.result?.metrics &&
        <ul className="small">{Object.entries(j.result.metrics).map(([k, v]) => <li key={k}>{k}: {String(v)}</li>)}</ul>}
    </Card>
  )
}

function Compare({ agents }: { agents: QAgent[] }) {
  const [picked, setPicked] = useState<string[]>([])
  const [agentIds, setAgentIds] = useState<string[]>([])
  const lists = useQuery({ queryKey: ['qc-evals', agentIds], enabled: agentIds.length > 0,
    queryFn: async () => (await Promise.all(agentIds.map(async (a) => ({ a, items: (await qcApi.evals(a)).items })))) })
  const cmp = useQuery({ queryKey: ['qc-cmp', picked], enabled: picked.length >= 2, queryFn: () => qcApi.compare(picked) })
  const name = (id: string) => agents.find((x) => x.id === id)?.display_name || id
  return (
    <div className="stack">
      <Field label="비교할 에이전트 (여러 개)">
        <select multiple value={agentIds} onChange={(e) => setAgentIds([...e.target.selectedOptions].map((o) => o.value))}>
          {agents.map((a) => <option key={a.id} value={a.id}>{a.display_name || a.name}</option>)}
        </select>
      </Field>
      {lists.data?.map(({ a, items }) => (
        <Card key={a}><b>{name(a)}</b>
          {items.filter((e) => e.status === 'succeeded').map((e) => (
            <label key={e.id} className="row small">
              <input type="checkbox" checked={picked.includes(e.id)}
                onChange={(ev) => setPicked((p) => ev.target.checked ? [...p, e.id].slice(-8) : p.filter((x) => x !== e.id))} />
              {e.version_label} · {new Date(e.created_at).toLocaleString()}
            </label>))}
          {!items.length && <span className="small">끝난 평가가 없습니다 — 품질 › 수정 평가에서 먼저 실행하세요</span>}
        </Card>))}
      {picked.length < 2 && <EmptyState title="평가 실행을 두 개 이상 고르세요" />}
      {cmp.error && <ErrorState error={cmp.error} />}
      {cmp.data && (
        <Card>
          {!cmp.data.same_dataset && <Note tone="warn">서로 다른 시험 문제로 평가한 실행입니다 — 질문이 같은 행만 나란히 봅니다</Note>}
          <table className="table">
            <thead><tr><th>질문</th>{cmp.data.runs.map((r) => <th key={r.eval_id}>{r.agent} {r.version}<br />
              <span className="small">{pct(r.overall)}</span>{r.run_url && <> · <a href={r.run_url} target="_blank" rel="noreferrer">열기</a></>}</th>)}</tr></thead>
            <tbody>{sortRows(cmp.data.rows).map((row) => (
              <tr key={row.question}><td>{row.question}</td>{cmp.data!.runs.map((r) => <td key={r.eval_id}>{cellText(row.cells[r.eval_id])}</td>)}</tr>))}
            </tbody>
          </table>
        </Card>)}
    </div>
  )
}

function Simulate({ agents }: { agents: QAgent[] }) {
  const [agent, setAgent] = useState('')
  const [goals, setGoals] = useState('')
  const [turns, setTurns] = useState(5)
  const [job, setJob] = useState<string | null>(null)
  const cases = useMemo(() => parseGoals(goals), [goals])
  const run = useMutation({ mutationFn: () => qcApi.simulate(agent, cases, turns),
    onSuccess: (r) => { setJob(r.job_run); if (r.notice) toast(r.notice) }, onError: (e) => toast(errorText(e)) })
  return (
    <div className="stack">
      <Note>가상 사용자가 목표를 이루려고 여러 번 묻고, 대화마다 MLflow 스코어러로 채점합니다(MLflow ConversationSimulator).</Note>
      <Field label="에이전트"><AgentSelect agents={agents} value={agent} onChange={setAgent} /></Field>
      <Field label="사용자 목표 (한 줄에 하나, '목표 | 사용자 모습')" hint={`${cases.length}개 · 최대 20개`}>
        <textarea rows={6} value={goals} onChange={(e) => setGoals(e.target.value)} placeholder="연차 이월 규정을 확인하고 싶다 | 입사 1년 차" />
      </Field>
      <Field label="최대 대화 수"><input type="number" min={2} max={8} value={turns} onChange={(e) => setTurns(Number(e.target.value))} /></Field>
      <Button variant="primary" disabled={!agent || !cases.length || run.isPending} onClick={() => run.mutate()}>시험 시작</Button>
      {job && <JobStatus id={job} />}
    </div>
  )
}

function Optimize({ agents }: { agents: QAgent[] }) {
  const [agent, setAgent] = useState('')
  const [from, setFrom] = useState('')
  const [job, setJob] = useState<string | null>(null)
  const run = useMutation({ mutationFn: () => qcApi.optimize(agent, from),
    onSuccess: (r) => { setJob(r.job_run); if (r.notice) toast(r.notice) }, onError: (e) => toast(errorText(e)) })
  return (
    <div className="stack">
      <Note>평가 데이터셋으로 지침을 고쳐 보고, 더 나은 안을 Prompt Registry 새 버전(별칭 candidate)으로 제안합니다(MLflow GEPA, Beta).
        지금 쓰는 지침은 바뀌지 않습니다.</Note>
      <Field label="에이전트"><AgentSelect agents={agents} value={agent} onChange={setAgent} /></Field>
      <Field label="시작할 지침 버전 (비우면 production)"><input value={from} onChange={(e) => setFrom(e.target.value)} placeholder="production" /></Field>
      <Button variant="primary" disabled={!agent || run.isPending} onClick={() => run.mutate()}>개선 시작</Button>
      {job && <JobStatus id={job} />}
    </div>
  )
}

function Ab({ agents }: { agents: QAgent[] }) {
  const [agent, setAgent] = useState('')
  const [a, setA] = useState('')
  const [b, setB] = useState('')
  const [days, setDays] = useState(7)
  const q = useQuery({ queryKey: ['qc-ab', agent, a, b, days], enabled: !!(agent && a && b), queryFn: () => qcApi.ab(agent, a, b, days) })
  return (
    <div className="stack">
      <Note>두 버전의 운영 대화를 트레이스 버전 태그로 나눠 좋아요 비율 · 스코어러 통과율 · 응답 시간을 비교합니다. 트래픽 나누기는 게시 설정에서 합니다.</Note>
      <Field label="에이전트"><AgentSelect agents={agents} value={agent} onChange={setAgent} /></Field>
      <div className="row">
        <Field label="A 버전"><input value={a} onChange={(e) => setA(e.target.value)} placeholder="0.1.0" /></Field>
        <Field label="B 버전"><input value={b} onChange={(e) => setB(e.target.value)} placeholder="0.2.0" /></Field>
        <Field label="기간(일)"><input type="number" min={1} max={60} value={days} onChange={(e) => setDays(Number(e.target.value))} /></Field>
      </div>
      {q.error && <ErrorState error={q.error} />}
      {q.data && (
        <Card>
          <table className="table">
            <thead><tr><th /><th>A {q.data.a.version}</th><th>B {q.data.b.version}</th><th>차이</th></tr></thead>
            <tbody>
              <tr><td>대화 수</td><td>{q.data.a.traces}</td><td>{q.data.b.traces}</td><td /></tr>
              <tr><td>좋아요 비율</td><td>{pct(q.data.a.thumbs_up_rate)}</td><td>{pct(q.data.b.thumbs_up_rate)}</td>
                <td>{delta(q.data.a.thumbs_up_rate, q.data.b.thumbs_up_rate)}</td></tr>
              {[...new Set([...Object.keys(q.data.a.scorers), ...Object.keys(q.data.b.scorers)])].map((n) => (
                <tr key={n}><td>{n}</td><td>{pct(q.data!.a.scorers[n])}</td><td>{pct(q.data!.b.scorers[n])}</td>
                  <td>{delta(q.data!.a.scorers[n], q.data!.b.scorers[n])}</td></tr>))}
            </tbody>
          </table>
          {q.data.links.traces && <a href={q.data.links.traces} target="_blank" rel="noreferrer">트레이스 열기</a>}
        </Card>)}
    </div>
  )
}

export function QualityCenterPage() {
  const [tab, setTab] = useState<Tab>('compare')
  const agents = useQuery({ queryKey: ['qc-agents'], queryFn: qcApi.agents })
  useEffect(() => { document.title = '시험 센터' }, [])
  return (
    <div className="page">
      <PageHead title="시험 센터" sub="같은 시험 문제로 에이전트 · 버전을 비교하고, 가상 사용자로 시험하고, 지침을 개선합니다" />
      <div className="row" role="tablist">
        {TABS.map(([id, label]) => (
          <Button key={id} variant={tab === id ? 'primary' : 'secondary'} onClick={() => setTab(id)}>{label}</Button>))}
      </div>
      {agents.isLoading && <Loading />}
      {agents.error && <ErrorState error={agents.error} />}
      {agents.data && (agents.data.items.length === 0 ? <EmptyState title="게시된 에이전트가 없습니다" /> : (
        tab === 'compare' ? <Compare agents={agents.data.items} /> : tab === 'simulate' ? <Simulate agents={agents.data.items} />
          : tab === 'optimize' ? <Optimize agents={agents.data.items} /> : <Ab agents={agents.data.items} />))}
    </div>
  )
}
