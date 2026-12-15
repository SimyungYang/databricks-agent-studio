import { Fragment, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, idemKey } from '../../api/client'
import { errorCode } from '../../api/errors'
import { useMe } from '../../shared/me'
import { EmptyState, Field, JobProgress, ProblemAlert, Skeleton, StatusBadge, fmtTime } from '../../shared/ui'

export function Projects() {
  const q = useQuery({ queryKey: ['console', 'projects'], queryFn: () => api<any>('/api/console/projects') })
  return (
    <>
      <div className="crumb">콘솔 › 과제</div>
      <div className="row between">
        <div><h1>과제</h1><p className="lead">과제를 등록하고 관리자가 승인하면 그룹 · 스키마 · 볼륨 · 권한 · 모델 서비스가 자동으로 만들어집니다.</p></div>
        <Link className="btn primary" to="/console/projects/new">과제 등록</Link>
      </div>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="등록한 과제가 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>과제</th><th>오너</th><th>데이터 등급</th><th>상태</th><th>내 역할</th><th>등록</th></tr></thead>
          <tbody>
            {q.data.items.map((p: any) => (
              <tr key={p.id}>
                <td><Link to={`/console/projects/${p.key}`}><b>{p.name}</b></Link> <span className="mono muted">{p.key}</span></td>
                <td>{p.owner_email}</td><td>{p.data_class}</td><td><StatusBadge value={p.status} /></td>
                <td className="small">{p.roles.join(', ')}</td><td>{fmtTime(p.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

export function ProjectNew() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [f, setF] = useState({ key: '', name: '', purpose: '', data_class: 'internal' })
  const m = useMutation({
    mutationFn: () => api<any>('/api/console/projects', { method: 'POST', json: f }),
    onSuccess: (p) => { qc.invalidateQueries({ queryKey: ['console'] }); qc.invalidateQueries({ queryKey: ['me'] }); nav(`/console/projects/${p.key}`) },
  })
  const keyErr = errorCode(m.error) === 'INVALID_KEY' || errorCode(m.error) === 'PROJECT_EXISTS'
  return (
    <>
      <div className="crumb"><Link to="/console/projects">콘솔 › 과제</Link> › 등록</div>
      <h1>과제 등록</h1>
      <p className="lead">등록하면 관리자 승인함으로 갑니다. 승인 즉시 프로비저너 Job 이 과제 환경을 만듭니다.</p>
      <div className="card stack" style={{ maxWidth: 720 }}>
        <div className="grid cols-2">
          <Field label="과제 키" hint="소문자로 시작, 소문자 · 숫자 · 하이픈 3~32자 — 그룹 · 스키마 이름에 쓰입니다">
            <input value={f.key} style={keyErr ? { borderColor: 'var(--err)' } : undefined} onChange={(e) => setF({ ...f, key: e.target.value.toLowerCase() })} placeholder="hr-onboarding" />
          </Field>
          <Field label="과제 이름"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="인사 온보딩 비서" /></Field>
        </div>
        <Field label="목적"><textarea style={{ minHeight: 80 }} value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></Field>
        <Field label="데이터 등급" hint="confidential 이상은 지식 블록에 권한 필터가 필수입니다">
          <select className="in" value={f.data_class} onChange={(e) => setF({ ...f, data_class: e.target.value })}>
            <option value="public">public — 공개</option><option value="internal">internal — 사내</option>
            <option value="confidential">confidential — 대외비</option><option value="restricted">restricted — 극비</option>
          </select>
        </Field>
        <div className="small muted">만들어지는 것: 그룹 <code>agt-{f.key || '<키>'}-owners · developers · users</code>, 스키마 <code>agt_{(f.key || '<키>').replace(/-/g, '_')}</code>, 볼륨 knowledge · artifacts, 모델 서비스 <code>…llm</code></div>
        <ProblemAlert error={m.error} />
        <div className="row"><button className="btn primary" disabled={!f.key || !f.name || !f.purpose || m.isPending} onClick={() => m.mutate()}>등록하고 승인 요청</button></div>
      </div>
    </>
  )
}

export function ProjectDetail() {
  const { projectKey = '' } = useParams()
  const qc = useQueryClient()
  const me = useMe()
  const q = useQuery({ queryKey: ['console', 'project', projectKey], queryFn: () => api<any>(`/api/console/projects/${projectKey}`),
    refetchInterval: (query) => (['pending_approval', 'provisioning'].includes((query.state.data as any)?.project?.status) ? 5000 : false) })
  const approve = useApprove(projectKey)
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data
  const p = d.project
  return (
    <>
      <div className="crumb"><Link to="/console/projects">콘솔 › 과제</Link> › {p.key}</div>
      <div className="row between">
        <div><h1>{p.name}</h1><div className="row small muted"><span className="mono">{p.key}</span><span>· 오너 {p.owner_email}</span><span>· {p.data_class}</span><StatusBadge value={p.status} /></div></div>
        {p.status === 'active' && <Link className="btn primary" to="/build/new">이 과제에서 에이전트 만들기</Link>}
      </div>
      <p className="lead" style={{ marginTop: 10 }}>{p.purpose}</p>
      <div className="steps">
        {[['등록', true], ['승인', !!d.approval?.decision], ['프로비저닝', p.status === 'active'], ['사용 가능', p.status === 'active']].map(([l, ok], i) => (
          <div key={i} className={`step ${ok ? 'done' : ''}`}>{l as string}</div>
        ))}
      </div>
      {p.status === 'pending_approval' && (
        <div className="card row between">
          <span>관리자 승인을 기다리는 중입니다.</span>
          {me.data?.is_admin && d.approval && (
            <button className="btn primary" disabled={approve.isPending} onClick={() => approve.mutate(d.approval.id, { onSuccess: () => qc.invalidateQueries({ queryKey: ['console', 'project', projectKey] }) })}>1클릭 승인</button>
          )}
        </div>
      )}
      <ProblemAlert error={approve.error} />
      {d.job && <JobProgress jobRunId={d.job.id} label="프로비저너 Job" onDone={() => { qc.invalidateQueries({ queryKey: ['console', 'project', projectKey] }); qc.invalidateQueries({ queryKey: ['me'] }) }} />}
      <h2>만들어진 자원</h2>
      {!d.resources.length ? <EmptyState title="아직 만들어진 자원이 없습니다" /> : (
        <table className="t">
          <thead><tr><th>종류</th><th>이름</th><th>ID</th><th>상태</th><th>갱신</th></tr></thead>
          <tbody>{d.resources.map((r: any) => (
            <tr key={r.kind + r.natural_key}><td>{r.kind}</td><td className="mono small">{r.natural_key}</td><td className="mono small">{r.databricks_id || '—'}</td><td><StatusBadge value={r.state} /></td><td>{fmtTime(r.updated_at)}</td></tr>
          ))}</tbody>
        </table>
      )}
      <h2>에이전트</h2>
      {!d.agents.length ? <EmptyState title="에이전트가 없습니다" /> : (
        <table className="t">
          <thead><tr><th>이름</th><th>허브</th><th>실험</th><th /></tr></thead>
          <tbody>{d.agents.map((a: any) => (
            <tr key={a.id}><td><b>{a.display_name}</b> <span className="mono muted">{a.name}</span></td><td><StatusBadge value={a.hub_status} /></td>
              <td className="mono small">{a.experiment_id || '—'}</td>
              <td className="row"><Link to={`/build/agents/${a.id}/spec`}>빌더</Link><Link to={`/console/agents/${a.id}/turns`}>대화 · 피드백</Link></td></tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}

function useApprove(key: string) {
  return useMutation({
    mutationFn: (approvalId: string) => api<any>(`/api/core/approvals/${approvalId}/decide`, { method: 'POST', json: { decision: 'approved' },
      headers: { 'Idempotency-Key': idemKey('approve', approvalId) } }),
    meta: { key },
  })
}

export function Approvals() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['console', 'approvals'], queryFn: () => api<any>('/api/console/approvals') })
  const [last, setLast] = useState<{ key: string; job: string } | null>(null)
  const m = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string; key: string }) => api<any>(`/api/core/approvals/${id}/decide`, { method: 'POST', json: { decision }, headers: { 'Idempotency-Key': idemKey(decision, id) } }),
    onSuccess: (r, v) => { if (r.job_run) setLast({ key: v.key, job: r.job_run }); qc.invalidateQueries({ queryKey: ['console'] }) },
  })
  return (
    <>
      <div className="crumb">콘솔 › 승인함</div>
      <h1>승인 대기</h1>
      <p className="lead">승인하면 곧바로 프로비저너 Job 이 제출됩니다. 1차는 관리자 1단계 승인입니다.</p>
      <ProblemAlert error={q.error || m.error} />
      {last && <><div className="alert ok">과제 {last.key} 승인 — 프로비저닝을 시작했습니다. <Link to={`/console/projects/${last.key}`}>진행 보기</Link></div><JobProgress jobRunId={last.job} label={`프로비저너 Job · ${last.key}`} /></>}
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="승인할 과제가 없습니다" />}
      <div className="stack">
        {q.data?.items.map((a: any) => (
          <div key={a.id} className="card row between">
            <div className="stack" style={{ gap: 4 }}>
              <b>{a.name} <span className="mono muted">{a.key}</span></b>
              <span className="small muted">오너 {a.owner_email} · {a.data_class} · {a.purpose}</span>
            </div>
            <div className="row">
              <button className="btn" disabled={m.isPending} onClick={() => m.mutate({ id: a.id, decision: 'rejected', key: a.key })}>반려</button>
              <button className="btn primary" disabled={m.isPending} onClick={() => m.mutate({ id: a.id, decision: 'approved', key: a.key })}>1클릭 승인</button>
            </div>
          </div>
        ))}
      </div>
    </>
  )
}

export function Turns() {
  const { agentId = '' } = useParams()
  const q = useQuery({ queryKey: ['console', 'turns', agentId], queryFn: () => api<any>(`/api/console/agents/${agentId}/turns`), refetchInterval: 15000 })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data
  return (
    <>
      <div className="crumb">콘솔 › 품질 › 대화 기록</div>
      <div className="row between">
        <div><h1>{d.agent.display_name} — 대화 · 피드백</h1><span className="small muted">과제 {d.agent.project_key} · 실험 {d.agent.experiment_id || '—'}</span></div>
        {d.experiment_url && <a className="btn" href={d.experiment_url} target="_blank" rel="noreferrer">실험 열기</a>}
      </div>
      <div className="row" style={{ margin: '14px 0' }}>
        <span className="badge info">대화 {d.stats.turns}</span><span className="badge ok">👍 {d.stats.thumbs_up}</span><span className="badge err">👎 {d.stats.thumbs_down}</span>
      </div>
      {!d.items.length ? <EmptyState title="아직 대화가 없습니다" /> : (
        <table className="t">
          <thead><tr><th>시각</th><th>사용자</th><th>질문</th><th>상태</th><th>피드백</th><th>지연</th><th>트레이스</th></tr></thead>
          <tbody>{d.items.map((t: any) => (
            <tr key={t.id}>
              <td>{fmtTime(t.created_at)}</td><td className="small">{t.user_email}</td>
              <td className="small" style={{ maxWidth: 380 }}>{t.question_preview}</td><td><StatusBadge value={t.status} /></td>
              <td>{t.feedback_value === true ? '👍' : t.feedback_value === false ? '👎' : '—'}{t.feedback_comment ? <span className="small muted"> {t.feedback_comment}</span> : null}</td>
              <td className="small">{t.latency_ms ? `${(t.latency_ms / 1000).toFixed(1)}초` : '—'}</td>
              <td>{t.trace_id ? <Link className="mono small" to={`/observe/traces/${encodeURIComponent(t.trace_id)}?agent=${encodeURIComponent(d.agent.id)}`}>{t.trace_id.slice(0, 14)}…</Link> : '—'}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}

export function TraceDetail() {
  const { traceId = '' } = useParams()
  const q = useQuery({
    queryKey: ['trace', traceId], queryFn: () => api<any>(`/api/console/traces/${encodeURIComponent(traceId)}`),
    retry: (n, e: any) => e?.code === 'TRACE_NOT_READY' && n < 5, retryDelay: 2000,
  })
  if (q.isLoading) return <><Skeleton /><span className="small muted">기록 중일 수 있습니다 (보통 수 초)</span></>
  if (q.error) return <ProblemAlert error={q.error} />
  const t = q.data
  return (
    <>
      <div className="crumb">콘솔 › 트레이스</div>
      <h1 className="mono" style={{ fontSize: 16 }}>{t.trace_id}</h1>
      <div className="row small muted" style={{ marginBottom: 14 }}>
        <span>사용자 {t.user}</span><span>· 세션 {String(t.session || '').slice(0, 24)}</span><span>· {t.execution_ms ? `${(t.execution_ms / 1000).toFixed(1)}초` : ''}</span><StatusBadge value={t.state?.replace('TraceState.', '').toLowerCase() === 'ok' ? 'completed' : t.state} />
      </div>
      <div className="grid cols-2">
        <div className="card">
          <h3>평가 · 피드백 (같은 트레이스)</h3>
          {!t.assessments.length ? <span className="small muted">아직 평가가 없습니다</span> : t.assessments.map((a: any, i: number) => (
            <div key={i} className="row small" style={{ padding: '6px 0', borderBottom: '1px solid var(--line)' }}>
              <b>{a.name}</b><span>{String(a.value) === 'true' ? '👍' : String(a.value) === 'false' ? '👎' : String(a.value)}</span>
              <span className="muted">{a.source_type?.replace('AssessmentSourceType.', '')} · {a.source_id}</span>{a.rationale && <span>“{a.rationale}”</span>}
            </div>
          ))}
        </div>
        <div className="card">
          <h3>태그</h3>
          <dl className="kv">{Object.entries(t.tags).map(([k, v]) => <Fragment key={k}><dt>{k.replace('agent_studio.', '')}</dt><dd className="mono small">{String(v)}</dd></Fragment>)}</dl>
        </div>
      </div>
      <h2>스팬 ({t.spans.length})</h2>
      <div className="card" style={{ padding: 0 }}>
        <div className="trace-span" style={{ fontWeight: 600, background: 'var(--oat)' }}><span>이름</span><span>유형</span><span>ms</span></div>
        {t.spans.map((s: any, i: number) => (
          <div key={i} className="trace-span"><span style={{ paddingLeft: s.parent ? 14 : 0 }}>{s.name}</span><span className="small muted">{s.type}</span><span className="mono">{s.ms ?? '—'}</span></div>
        ))}
      </div>
      {t.turn && <p className="small muted">질문: {t.turn.question_preview}</p>}
    </>
  )
}
