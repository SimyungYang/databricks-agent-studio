// 평가 · 품질 — 7단계 고리(추적 → 문제 발견 → 피드백 · 데이터셋 → 스코어러 → 수정 → 수정 평가 → 운영 모니터링).
import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useNavigate, useOutletContext, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, Field, ProblemAlert, Skeleton } from '../../shared/ui'
import { TraceView } from '../observe/ObservePages'
import { compactNum, feedbackIcon, fmtMs, judgeVars, lines, pct, rateTone, secs } from '../observe/util'

const STEPS = [
  { path: 'trace', n: 1, label: '추적' },
  { path: 'issues', n: 2, label: '문제함' },
  { path: 'dataset', n: 3, label: '피드백 · 데이터셋' },
  { path: 'scorers', n: 4, label: '스코어러' },
  { path: 'fix', n: 5, label: '수정' },
  { path: 'evals', n: 6, label: '수정 평가' },
  { path: 'monitor', n: 7, label: '운영 모니터링' },
]

interface Ctx { agent: any; catalog: any }
const useCtx = () => useOutletContext<Ctx>()

function useCatalog() {
  return useQuery({ queryKey: ['quality', 'catalog'], queryFn: () => api<any>('/api/quality/catalog'), staleTime: 3600_000 })
}

export function QualityHome() {
  const q = useQuery({ queryKey: ['quality', 'agents'], queryFn: () => api<any>('/api/quality/agents') })
  return (
    <>
      <div className="crumb">하네스 부품 › 평가 · 품질</div>
      <h1>평가 · 품질</h1>
      <p className="lead">실제 사용 기록에서 문제를 찾아 시험 문제로 만들고, 채점 기준으로 고친 버전을 다시 잰 뒤 운영에서도 계속 채점합니다. 에이전트를 고르세요.</p>
      <div className="steps">{STEPS.map((s) => <div key={s.n} className="step">{s.n} {s.label}</div>)}</div>
      <ProblemAlert error={q.error} />
      {q.isLoading ? <Skeleton /> : q.data && !q.data.items.length ? (
        <EmptyState title="품질을 관리할 에이전트가 없습니다"><p>과제 오너 · 개발자로 속한 과제의 에이전트가 여기에 나옵니다.</p></EmptyState>
      ) : (
        <div className="grid cols-3">{q.data?.items.map((a: any) => (
          <Link key={a.id} to={`/quality/${a.id}`} className="card agent-card">
            <span className="name">{a.display_name}</span>
            <span className="small muted">{a.project_key} · {a.name}</span>
            <div className="row small">
              <span className={`badge ${a.traced ? 'ok' : 'info'}`}>{a.traced ? '추적 중' : '게시 전'}</span>
              <span className={`badge ${a.open_issues ? 'err' : 'info'}`}>문제 {a.open_issues}</span>
              <span className="badge info">시험 문제 {a.dataset_rows ?? 0}</span>
              <span className="badge info">스코어러 {a.scorers.total}</span>
              <span className={`badge ${a.scorers.active ? 'ok' : 'info'}`}>운영 채점 {a.scorers.active}</span>
              {a.last_eval && <span className={`badge ${a.last_eval.status === 'succeeded' ? 'ok' : 'warn'}`}>평가 {a.last_eval.version}</span>}
            </div>
          </Link>
        ))}</div>
      )}
    </>
  )
}

export function QualityAgent() {
  const { agentId = '' } = useParams()
  const cat = useCatalog()
  const q = useQuery({ queryKey: ['quality', 'overview', agentId], queryFn: () => api<any>(`/api/quality/agents/${agentId}/overview`) })
  if (q.isLoading || cat.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const a = q.data.agent
  const st = q.data.steps
  const done: Record<string, boolean> = {
    trace: st.trace, issues: Object.keys(st.issues || {}).length > 0, dataset: (st.dataset_rows || 0) > 0,
    scorers: st.scorers > 0, fix: false, evals: (st.evals || []).some((e: any) => e.status === 'succeeded'), monitor: st.monitored > 0,
  }
  return (
    <>
      <div className="crumb"><Link to="/quality">평가 · 품질</Link> › {a.display_name}</div>
      <div className="row between"><div><h1>{a.display_name}</h1><span className="small muted">{a.project_key} · {a.name}</span></div>
        <Link className="btn" to={`/observe/traces?agent=${a.id}`}>관측에서 보기</Link></div>
      <div className="steps">{STEPS.map((s) => (
        <NavLink key={s.path} to={s.path} className={({ isActive }) => `step ${isActive ? 'on' : done[s.path] ? 'done' : ''}`} style={{ textDecoration: 'none' }}>
          {s.n} {s.label}
        </NavLink>
      ))}</div>
      <Outlet context={{ agent: a, catalog: cat.data } satisfies Ctx} />
    </>
  )
}

// ── 1 추적 ─────────────────────────────────────────────────────────────────────
export function StepTrace() {
  const { agent } = useCtx()
  const q = useQuery({ queryKey: ['quality', 'tracing', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/tracing`) })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const t = q.data
  if (!t.traced) return <EmptyState title="아직 추적이 켜지지 않았습니다"><p>{t.reason}</p></EmptyState>
  return (
    <div className="stack">
      <p className="lead">에이전트가 답할 때마다 실행 기록(트레이스)이 자동으로 남습니다. 끌 수 없고, 모든 다음 단계의 증거가 됩니다.</p>
      <div className="grid cols-3">
        <div className="card"><span className="small muted">최근 7일 기록</span><div style={{ fontSize: 22, fontWeight: 700 }}>{t.traces_7d}</div>
          <span className="small muted">평가 재생 {t.eval_traces_7d}건 별도</span></div>
        <div className="card"><span className="small muted">마지막 기록</span><div style={{ fontSize: 18, fontWeight: 700 }}>{fmtMs(t.last_trace_ms)}</div></div>
        <div className="card"><span className="small muted">버전 · 채널</span><div className="small">{(t.versions || []).join(', ') || '—'} · {(t.channels || []).join(', ') || '—'}</div></div>
      </div>
      <div className="card">
        <h3>점검</h3>
        {t.checks.map((c: any) => <div key={c.check} className="row small"><span className={`badge ${c.ok ? 'ok' : 'warn'}`}>{c.ok ? '정상' : '확인 필요'}</span>{c.check}</div>)}
        <dl className="kv" style={{ marginTop: 10 }}>
          <dt>기록 위치</dt><dd className="mono small">{t.experiment_name}</dd>
          <dt>UC 위치</dt><dd className="mono small">{t.uc_location || '—'}</dd>
        </dl>
      </div>
      <div className="row"><Link className="btn primary" to={`/observe/traces?agent=${agent.id}`}>트레이스 보기</Link>
        <a className="btn" href={t.experiment_url} target="_blank" rel="noreferrer">실험 화면 열기</a></div>
    </div>
  )
}

// ── 2 문제함 ────────────────────────────────────────────────────────────────────
export function StepIssues() {
  const { agent, catalog } = useCtx()
  const qc = useQueryClient()
  const [status, setStatus] = useState('open,labeled')
  const [sel, setSel] = useState<any>(null)
  const q = useQuery({ queryKey: ['quality', 'issues', agent.id, status], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/issues${status ? `?status=${status}` : ''}`),
    refetchInterval: (qq) => (['running', 'queued'].includes((qq.state.data as any)?.last_scan?.status) ? 10_000 : false) })
  const scan = useMutation({ mutationFn: () => api<any>(`/api/quality/agents/${agent.id}/issues/scan`, { method: 'POST', json: { since_h: 168 } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['quality', 'issues', agent.id] }) })
  const setSt = useMutation({ mutationFn: (v: { id: string; status: string }) => api(`/api/quality/issues/${v.id}`, { method: 'PUT', json: { status: v.status } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['quality', 'issues', agent.id] }) })
  const kinds = catalog.issue_kinds, causes = catalog.cause_labels
  const scanning = ['running', 'queued'].includes(q.data?.last_scan?.status)
  return (
    <div className="stack">
      <p className="lead">오류 · 느린 응답 · 토큰 급증 · 싫어요 · 운영 채점 실패를 자동으로 모으고, 원인을 판정 모델로 분류합니다.</p>
      <div className="row">
        <button className="btn primary" disabled={scan.isPending || scanning} onClick={() => scan.mutate()}>{scanning ? '찾는 중…' : '지금 찾기'}</button>
        <select className="in" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="open,labeled">처리할 것</option><option value="in_dataset,fixing">진행 중</option><option value="fixed,dismissed">끝난 것</option><option value="">전체</option></select>
        {q.data?.last_scan && <span className="small muted">마지막 찾기 {fmtMs(Date.parse(q.data.last_scan.created_at))} · {q.data.last_scan.status === 'applied' ? `${q.data.last_scan.summary?.issues ?? 0}건` : q.data.last_scan.status}</span>}
        {Object.entries(q.data?.open_by_kind || {}).map(([k, n]) => <span key={k} className="badge err">{kinds[k]} {String(n)}</span>)}
      </div>
      <ProblemAlert error={q.error || scan.error || setSt.error} />
      {q.isLoading ? <Skeleton /> : q.data && !q.data.items.length ? <EmptyState title="문제가 없습니다"><p>"지금 찾기"로 최근 7일 기록을 다시 살펴볼 수 있습니다.</p></EmptyState> : (
        <div className="grid" style={{ gridTemplateColumns: sel ? '420px 1fr' : '1fr' }}>
          <table className="t">
            <thead><tr><th>시각</th><th>종류</th><th>원인</th><th>상태</th><th /></tr></thead>
            <tbody>{q.data?.items.map((i: any) => (
              <tr key={i.id} style={{ background: sel?.id === i.id ? 'var(--lava-soft)' : undefined, cursor: 'pointer' }} onClick={() => setSel(i)}>
                <td className="small">{i.trace_time ? fmtMs(Date.parse(i.trace_time)) : '—'}</td>
                <td><span className="badge err">{kinds[i.kind]}</span><div className="small muted">{i.detail?.comment || i.detail?.scorer || (i.detail?.ms ? secs(i.detail.ms) : i.detail?.tokens ? compactNum(i.detail.tokens) : '')}</div></td>
                <td className="small">{i.cause_label ? <span className="badge lava">{causes[i.cause_label] || i.cause_label}</span> : '—'}</td>
                <td className="small">{({ open: '새로', labeled: '정답 있음', in_dataset: '시험 문제', fixing: '고치는 중', fixed: '해결', dismissed: '제외' } as any)[i.status]}</td>
                <td><button className="btn small ghost" onClick={(e) => { e.stopPropagation(); setSt.mutate({ id: i.id, status: 'dismissed' }) }}>제외</button></td>
              </tr>
            ))}</tbody>
          </table>
          {sel && (
            <div className="stack">
              {sel.cause_rationale && <div className="alert info"><b>원인 판정 — {causes[sel.cause_label] || sel.cause_label}</b><div className="small">{sel.cause_rationale}</div></div>}
              <TraceView traceId={sel.trace_id} agentId={agent.id} />
            </div>
          )}
        </div>
      )}
    </div>
  )
}

// ── 3 피드백 · 데이터셋 ──────────────────────────────────────────────────────────
export function StepDataset() {
  const { agent, catalog } = useCtx()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'dataset', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/dataset`) })
  const down = useQuery({ queryKey: ['observe', 'traces', agent.id, 'down'], queryFn: () => api<any>(`/api/observe/agents/${agent.id}/traces?feedback=down&since_h=720`) })
  const review = useQuery({ queryKey: ['quality', 'review', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/review`) })
  const [row, setRow] = useState({ question: '', facts: '', resp: '' })
  const [docs, setDocs] = useState('')
  const [cands, setCands] = useState<any[]>([])
  const inv = () => qc.invalidateQueries({ queryKey: ['quality'] })
  const add = useMutation({ mutationFn: (records: any[]) => api<any>(`/api/quality/agents/${agent.id}/dataset/records`, { method: 'POST', json: { records } }),
    onSuccess: () => { setRow({ question: '', facts: '', resp: '' }); setCands([]); inv() } })
  const del = useMutation({ mutationFn: (ids: string[]) => api(`/api/quality/agents/${agent.id}/dataset/delete`, { method: 'POST', json: { ids } }), onSuccess: inv })
  const fromTr = useMutation({ mutationFn: (ids: string[]) => api(`/api/quality/agents/${agent.id}/dataset/from-traces`, { method: 'POST', json: { trace_ids: ids } }), onSuccess: inv })
  const synth = useMutation({ mutationFn: () => api<any>(`/api/quality/agents/${agent.id}/dataset/synthesize`, { method: 'POST', json: { documents: docs.split('\n---\n').filter((d) => d.trim()), num_evals: 5 } }),
    onSuccess: (d) => setCands(d.candidates) })
  const rows = q.data?.rows || []
  const inDs = new Set(rows.map((r: any) => r.trace_id).filter(Boolean))
  return (
    <div className="stack">
      <p className="lead">싫어요를 받은 기록에 정답을 달고 시험 문제로 모읍니다. 시험 문제(평가 데이터셋)는 수정할 때마다 같은 기준으로 다시 재는 데 씁니다.</p>
      <ProblemAlert error={q.error || add.error || del.error || fromTr.error || synth.error} />
      <div className="card">
        <h3>싫어요 받은 기록 ({down.data?.items.length ?? '…'})</h3>
        {(down.data?.items || []).map((t: any) => (
          <div key={t.trace_id} className="row between small" style={{ padding: '6px 0', borderBottom: '1px solid var(--line)' }}>
            <span>{feedbackIcon(false)} {t.question} <span className="muted">— {t.feedback?.comment}</span></span>
            <span className="row">
              <Link className="btn small" to={`/observe/traces/${encodeURIComponent(t.trace_id)}?agent=${agent.id}`}>정답 달기</Link>
              <button className="btn small" disabled={inDs.has(t.trace_id) || fromTr.isPending} onClick={() => fromTr.mutate([t.trace_id])}>{inDs.has(t.trace_id) ? '데이터셋에 있음' : '시험 문제로'}</button>
            </span>
          </div>
        ))}
      </div>
      <div className="card stack">
        <div className="row between"><h3>평가 데이터셋 — {rows.length} / {catalog.max_dataset_rows}행</h3>
          <span className="small mono muted">{q.data?.uc_name}</span></div>
        <div className="progress" style={{ height: 6 }}><div style={{ animation: 'none', width: `${Math.min(100, (rows.length / catalog.max_dataset_rows) * 100)}%` }} /></div>
        {q.isLoading ? <Skeleton /> : !rows.length ? <span className="small muted">아직 시험 문제가 없습니다</span> : (
          <table className="t">
            <thead><tr><th>질문</th><th>정답 · 기대 사실</th><th>출처</th><th /></tr></thead>
            <tbody>{rows.map((r: any) => (
              <tr key={r.id}>
                <td className="small" style={{ maxWidth: 360 }}>{r.inputs.question || JSON.stringify(r.inputs)}</td>
                <td className="small">{r.expectations.expected_response && <div>모범 답: {String(r.expectations.expected_response).slice(0, 200)}</div>}
                  {(r.expectations.expected_facts || []).map((f: string) => <div key={f}>· {f}</div>)}
                  {(r.expectations.guidelines || []).map((g: string) => <div key={g} className="muted">규칙: {g}</div>)}
                  {!Object.keys(r.expectations).length && <span className="muted">정답 없음</span>}</td>
                <td><span className="badge info">{({ trace: '기록', human: '직접', document: '문서' } as any)[r.source] || r.source}</span></td>
                <td><button className="btn small ghost" onClick={() => del.mutate([r.id])}>삭제</button></td>
              </tr>
            ))}</tbody>
          </table>
        )}
        <div className="grid cols-3">
          <Field label="질문"><input value={row.question} onChange={(e) => setRow({ ...row, question: e.target.value })} /></Field>
          <Field label="기대 사실" hint="한 줄에 하나"><textarea style={{ minHeight: 60 }} value={row.facts} onChange={(e) => setRow({ ...row, facts: e.target.value })} /></Field>
          <Field label="모범 답 (선택)"><textarea style={{ minHeight: 60 }} value={row.resp} onChange={(e) => setRow({ ...row, resp: e.target.value })} /></Field>
        </div>
        <div className="row"><button className="btn" disabled={!row.question.trim() || add.isPending}
          onClick={() => add.mutate([{ question: row.question, expected_facts: lines(row.facts), expected_response: row.resp || null }])}>행 추가</button></div>
      </div>
      <div className="card stack">
        <h3>문서로 시험지 만들기</h3>
        <span className="small muted">업무 문서를 붙여 넣으면 질문 · 기대 사실 후보를 만듭니다. 사람이 고른 것만 데이터셋에 넣습니다. 문서가 여러 개면 줄에 --- 로 나눕니다.</span>
        <textarea value={docs} onChange={(e) => setDocs(e.target.value)} />
        <div className="row"><button className="btn" disabled={!docs.trim() || synth.isPending} onClick={() => synth.mutate()}>{synth.isPending ? '만드는 중…' : '후보 만들기'}</button></div>
        {cands.length > 0 && (
          <>
            {cands.map((c, i) => <div key={i} className="small" style={{ borderBottom: '1px solid var(--line)', padding: '4px 0' }}><b>{c.question}</b> {(c.expected_facts || []).map((f: string) => <span key={f} className="muted"> · {f}</span>)}</div>)}
            <div className="row"><button className="btn primary small" onClick={() => add.mutate(cands.map((c) => ({ question: c.question, expected_facts: c.expected_facts, expected_response: c.expected_response, source: 'document' })))}>모두 데이터셋에 넣기</button>
              <button className="btn small ghost" onClick={() => setCands([])}>버리기</button></div>
          </>
        )}
      </div>
      <div className="card row between">
        <div><h3>전문가 검토</h3><span className="small muted">도메인 전문가에게 기록 검토를 맡기고 정답 · 판정을 받습니다.</span></div>
        <a className="btn" href={review.data?.link} target="_blank" rel="noreferrer">검토 화면 열기</a>
      </div>
    </div>
  )
}

// ── 4 스코어러 ──────────────────────────────────────────────────────────────────
export function StepScorers() {
  const { agent, catalog } = useCtx()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'scorers', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/scorers`) })
  const inv = () => qc.invalidateQueries({ queryKey: ['quality'] })
  const [picked, setPicked] = useState<string[]>([])
  const [rule, setRule] = useState({ name: '', text: '' })
  const [judge, setJudge] = useState({ name: '', instructions: '{{ inputs }} 질문에 대한 {{ outputs }} 답이 근거 테이블과 조건을 밝혔나요?', value_type: 'bool', trace: false })
  const [code, setCode] = useState({ name: '', template: 'response_length', param: '' })
  const add = useMutation({ mutationFn: (b: any) => api(`/api/quality/agents/${agent.id}/scorers`, { method: 'POST', json: b }), onSuccess: inv })
  const std = useMutation({ mutationFn: (names: string[]) => api<any>(`/api/quality/agents/${agent.id}/scorers/standard-set`, { method: 'POST', json: { names } }),
    onSuccess: () => { setPicked([]); inv() } })
  const del = useMutation({ mutationFn: (n: string) => api(`/api/quality/agents/${agent.id}/scorers/${n}`, { method: 'DELETE' }), onSuccess: inv })
  const patch = useMutation({ mutationFn: (v: { name: string; body: any }) => api(`/api/quality/agents/${agent.id}/scorers/${v.name}`, { method: 'PATCH', json: v.body }), onSuccess: inv })
  const have = new Set((q.data?.items || []).map((s: any) => s.config?.builtin).filter(Boolean))
  const jv = judgeVars(judge.instructions)
  const tpl = catalog.code_templates.find((t: any) => t.id === code.template)
  return (
    <div className="stack">
      <p className="lead">무엇을 "좋은 답"으로 볼지 정합니다. 같은 채점 기준을 수정 평가와 운영 모니터링에 그대로 씁니다.</p>
      <ProblemAlert error={q.error || add.error || std.error || del.error || patch.error} />
      <div className="card stack">
        <h3>이 에이전트의 채점 기준 ({q.data?.items.length ?? 0})</h3>
        {(q.data?.items || []).map((s: any) => (
          <div key={s.id} className="row between small" style={{ borderBottom: '1px solid var(--line)', padding: '6px 0' }}>
            <span className="row"><b className="mono">{s.name}</b><span className="badge info">{({ builtin: '내장 판정', guidelines: '자연어 규칙', judge: '맞춤 판정', code: '코드 검사' } as any)[s.kind]}</span>
              <span className="muted">{s.config.builtin ? catalog.builtins.find((b: any) => b.id === s.config.builtin)?.label : (s.config.guidelines || [s.config.instructions || s.config.template]).join(' / ').slice(0, 90)}</span>
              {s.monitor_state === 'active' && <span className="badge ok">운영 채점 중</span>}</span>
            <span className="row">
              <label className="row small"><input type="checkbox" checked={s.required} onChange={(e) => patch.mutate({ name: s.name, body: { required: e.target.checked } })} /> 게시 필수</label>
              <span>기준</span><input style={{ width: 60 }} defaultValue={Math.round(s.threshold * 100)} onBlur={(e) => patch.mutate({ name: s.name, body: { threshold: Number(e.target.value) / 100 } })} /><span>%</span>
              <button className="btn small ghost" onClick={() => del.mutate(s.name)}>삭제</button>
            </span>
          </div>
        ))}
      </div>
      <div className="card stack">
        <h3>내장 판정</h3>
        <div className="row small">{Object.entries(catalog.standard_sets).map(([k, names]: any) => (
          <button key={k} className="btn small" onClick={() => setPicked(names.filter((n: string) => !have.has(n)))}>{({ data: '데이터 조회형', knowledge: '지식 Q&A', tool: '도구형', chat: '대화형' } as any)[k]} 표준 세트</button>))}</div>
        <div className="grid cols-3">{catalog.builtins.map((b: any) => (
          <label key={b.id} className="row small" style={{ alignItems: 'flex-start' }}>
            <input type="checkbox" disabled={have.has(b.id)} checked={have.has(b.id) || picked.includes(b.id)}
              onChange={(e) => setPicked(e.target.checked ? [...picked, b.id] : picked.filter((x) => x !== b.id))} />
            <span><b>{b.label}</b> {b.needs.includes('expectations') && <span className="badge warn">정답 필요</span>}
              {b.needs.includes('retrieval') && <span className="badge info">검색 단계 필요</span>}<div className="muted">{b.help}</div></span>
          </label>))}</div>
        <div className="row"><button className="btn primary small" disabled={!picked.length || std.isPending} onClick={() => std.mutate(picked)}>선택한 판정 추가</button></div>
      </div>
      <div className="grid cols-2">
        <div className="card stack">
          <h3>자연어 규칙</h3>
          <Field label="이름" hint="영문 소문자 · 밑줄"><input value={rule.name} onChange={(e) => setRule({ ...rule, name: e.target.value })} placeholder="confirmed_only" /></Field>
          <Field label="규칙" hint="한 줄에 하나 — 답이 지켜야 할 것"><textarea value={rule.text} onChange={(e) => setRule({ ...rule, text: e.target.value })} /></Field>
          <div className="row"><button className="btn small" disabled={!rule.name || !rule.text.trim()} onClick={() => add.mutate({ name: rule.name, kind: 'guidelines', guidelines: lines(rule.text) })}>규칙 추가</button></div>
        </div>
        <div className="card stack">
          <h3>맞춤 판정</h3>
          <Field label="이름"><input value={judge.name} onChange={(e) => setJudge({ ...judge, name: e.target.value })} placeholder="cites_tables" /></Field>
          <label className="row small"><input type="checkbox" checked={judge.trace} onChange={(e) => setJudge({ ...judge, trace: e.target.checked, instructions: e.target.checked ? '{{ trace }} 실행 과정에서 도구를 알맞게 골랐나요?' : judge.instructions })} /> 과정까지 채점 (실행 기록 전체를 봅니다)</label>
          <Field label="채점 기준" hint={`쓸 수 있는 변수: ${catalog.judge_vars.map((v: string) => `{{ ${v} }}`).join(' ')} · 지금 쓴 변수: ${jv.join(', ') || '없음'}`}>
            <textarea value={judge.instructions} onChange={(e) => setJudge({ ...judge, instructions: e.target.value })} /></Field>
          <Field label="결과 형식"><select className="in" value={judge.value_type} onChange={(e) => setJudge({ ...judge, value_type: e.target.value })}>
            <option value="bool">예 / 아니요</option><option value="float">점수 (0~1)</option></select></Field>
          <div className="row"><button className="btn small" disabled={!judge.name || !jv.length} onClick={() => add.mutate({ name: judge.name, kind: 'judge', instructions: judge.instructions, value_type: judge.value_type })}>판정 추가</button></div>
        </div>
        <div className="card stack">
          <h3>코드 검사</h3>
          <Field label="이름"><input value={code.name} onChange={(e) => setCode({ ...code, name: e.target.value })} placeholder="short_answer" /></Field>
          <Field label="검사" hint={tpl?.help}><select className="in" value={code.template} onChange={(e) => setCode({ ...code, template: e.target.value, param: '' })}>
            {catalog.code_templates.map((t: any) => <option key={t.id} value={t.id}>{t.label}</option>)}</select></Field>
          {Object.keys(tpl?.params || {}).map((k) => (
            <Field key={k} label={k} hint={`기본 ${tpl.params[k]}`}><input value={code.param} onChange={(e) => setCode({ ...code, param: e.target.value })} /></Field>))}
          <div className="row"><button className="btn small" disabled={!code.name} onClick={() => {
            const k = Object.keys(tpl?.params || {})[0]
            const v = code.param || (k ? tpl.params[k] : undefined)
            add.mutate({ name: code.name, kind: 'code', template: code.template, params: k ? { [k]: typeof tpl.params[k] === 'number' ? Number(v) : v } : {} })
          }}>검사 추가</button></div>
        </div>
      </div>
    </div>
  )
}

// ── 5 수정 ──────────────────────────────────────────────────────────────────────
export function StepFix() {
  const { agent } = useCtx()
  const [sp] = useSearchParams()
  const trace = sp.get('trace') || ''
  const q = useQuery({ queryKey: ['quality', 'fix', agent.id, trace], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/fix${trace ? `?trace_id=${encodeURIComponent(trace)}` : ''}`) })
  const issues = useQuery({ queryKey: ['quality', 'issues', agent.id, 'fixable'], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/issues?status=open,labeled,in_dataset`) })
  const [text, setText] = useState<string | null>(null)
  const [msg, setMsg] = useState('품질 개선')
  const nav = useNavigate()
  const save = useMutation({ mutationFn: () => api<any>(`/api/quality/agents/${agent.id}/prompt-versions`, { method: 'POST', json: { text, commit_message: msg, alias: 'staging' } }) })
  useEffect(() => { if (q.data && text === null) setText(q.data.text || '') }, [q.data]) // eslint-disable-line react-hooks/exhaustive-deps
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data
  const focus = ({ instructions: '지침', tools: '도구', data: '데이터 연결' } as any)[d.focus]
  return (
    <div className="stack">
      <p className="lead">문제 기록과 원인 판정을 옆에 두고 지침 · 도구 · 데이터 연결을 고칩니다. 고친 지침은 시험용(staging)으로만 먼저 등록하고, 수정 평가를 통과한 뒤 운영에 반영합니다.</p>
      <div className="row">
        <select className="in" value={trace} onChange={(e) => nav(`?trace=${encodeURIComponent(e.target.value)}`)}>
          <option value="">문제 기록 고르기</option>
          {(issues.data?.items || []).map((i: any) => <option key={i.id} value={i.trace_id}>{i.kind} · {i.detail?.comment || i.trace_id.slice(0, 14)}</option>)}
        </select>
        <Link className="btn dark" to={d.builder_url}>빌더에서 고치기{focus ? ` — ${focus}` : ''}</Link>
      </div>
      <div className="grid cols-2" style={{ alignItems: 'start' }}>
        <div className="stack">
          {d.issues?.find((i: any) => i.cause_rationale) && <div className="alert info"><b>원인 판정</b><div className="small">{d.issues.find((i: any) => i.cause_rationale).cause_rationale}</div></div>}
          {trace ? <TraceView traceId={trace} agentId={agent.id} actions={false} /> : <EmptyState title="문제 기록을 고르면 여기에 나란히 보입니다" />}
        </div>
        <div className="card stack">
          <h3>지침 새 버전</h3>
          <span className="small muted">현재 {d.prompt?.name ? `${d.prompt.name} v${d.prompt.version}` : '게시 시점 지침'} · 에이전트 {d.version}</span>
          <textarea style={{ minHeight: 280 }} value={text || ''} onChange={(e) => setText(e.target.value)} />
          <Field label="바꾼 내용"><input value={msg} onChange={(e) => setMsg(e.target.value)} /></Field>
          <div className="row"><button className="btn primary" disabled={!text?.trim() || save.isPending} onClick={() => save.mutate()}>시험용 버전 등록</button>
            {save.data && <span className="small">v{save.data.version} 등록 (staging) — 빌더에서 게시하고 수정 평가로 잽니다</span>}</div>
          <ProblemAlert error={save.error} />
        </div>
      </div>
    </div>
  )
}

// ── 6 수정 평가 ─────────────────────────────────────────────────────────────────
export function StepEvals() {
  const { agent } = useCtx()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'evals', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/evals`),
    refetchInterval: (qq) => ((qq.state.data as any)?.items?.some((e: any) => ['queued', 'running'].includes(e.status)) ? 10_000 : false) })
  const sc = useQuery({ queryKey: ['quality', 'scorers', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/scorers`) })
  const gate = useQuery({ queryKey: ['quality', 'gate', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/gate`) })
  const [label, setLabel] = useState('')
  const [pick, setPick] = useState<string[] | null>(null)
  const [ab, setAb] = useState<string[]>([])
  const run = useMutation({ mutationFn: () => api<any>(`/api/quality/agents/${agent.id}/evals`, { method: 'POST', json: { version_label: label || null, scorer_names: pick } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['quality', 'evals', agent.id] }) })
  const nav = useNavigate()
  const names = (sc.data?.items || []).map((s: any) => s.name)
  return (
    <div className="stack">
      <p className="lead">시험 문제를 게시된 에이전트에게 실제로 다시 묻고(요청한 사람의 권한), 채점 기준으로 잽니다. 버전끼리 비교해 이전에 맞던 문제가 틀리면 강조합니다.</p>
      <div className="card stack">
        <h3>평가 실행</h3>
        <div className="row small">{names.map((n: string) => (
          <label key={n} className="row small"><input type="checkbox" checked={pick ? pick.includes(n) : true}
            onChange={(e) => { const cur = pick || names; setPick(e.target.checked ? [...cur, n] : cur.filter((x: string) => x !== n)) }} /> {n}</label>))}</div>
        <div className="row"><input placeholder="버전 이름 (비우면 게시 버전)" value={label} onChange={(e) => setLabel(e.target.value)} />
          <button className="btn primary" disabled={run.isPending || !names.length} onClick={() => run.mutate()}>평가 실행</button>
          <span className="small muted">한 번에 최대 50문제 · 한 문제에 1~2분 · 내 권한으로 답변을 만든 뒤 채점 작업이 이어집니다 (창을 닫아도 계속)</span></div>
        {run.data?.notice && <div className="alert info">{run.data.notice}</div>}
        <ProblemAlert error={run.error || q.error} />
      </div>
      {gate.data && (
        <div className={`alert ${gate.data.passed ? 'ok' : 'warn'}`}>
          <b>품질 게이트 — {gate.data.evaluated ? (gate.data.passed ? '통과' : '미달') : gate.data.reason}</b>
          {(gate.data.checks || []).map((c: any) => <div key={c.check} className="small">{c.ok ? '✓' : '✗'} {c.check.replace('scorer:', '')} — {typeof c.value === 'number' && c.value <= 1 && c.check !== 'regressions' ? pct(c.value) : String(c.value)} (기준 {typeof c.limit === 'number' && c.limit <= 1 && c.check !== 'regressions' ? pct(c.limit) : String(c.limit)})</div>)}
        </div>
      )}
      {q.isLoading ? <Skeleton /> : (
        <table className="t">
          <thead><tr><th>비교</th><th>시각</th><th>버전</th><th>상태</th>{names.map((n: string) => <th key={n}>{n}</th>)}<th>게이트</th></tr></thead>
          <tbody>{(q.data?.items || []).map((e: any) => (
            <tr key={e.id}>
              <td><input type="checkbox" checked={ab.includes(e.id)} disabled={e.status !== 'succeeded'}
                onChange={(ev) => setAb(ev.target.checked ? [...ab.slice(-1), e.id] : ab.filter((x) => x !== e.id))} /></td>
              <td className="small"><Link to={`/quality/${agent.id}/evals/${e.id}`}>{fmtMs(Date.parse(e.created_at))}</Link></td>
              <td className="mono small">{e.version_label}</td>
              <td><span className={`badge ${e.status === 'succeeded' ? 'ok' : e.status === 'failed' ? 'err' : 'warn'}`}>
                {({ queued: '채점 대기', running: e.metrics?.stage === 'replay' ? `답변 만드는 중${e.metrics?.total ? ` ${e.metrics.done || 0}/${e.metrics.total}` : ''}` : '채점 중', succeeded: '완료', failed: '실패' } as any)[e.status]}</span></td>
              {names.map((n: string) => { const r = e.pass_rates?.[n]; return <td key={n}><span className={`badge ${rateTone(r?.rate)}`}>{pct(r?.rate)}</span></td> })}
              <td>{e.gate ? <span className={`badge ${e.gate.passed ? 'ok' : 'err'}`}>{e.gate.passed ? '통과' : '미달'}</span> : '—'}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      <div className="row"><button className="btn" disabled={ab.length !== 2} onClick={() => {
        const items = (q.data?.items || []).filter((e: any) => ab.includes(e.id)).sort((x: any, y: any) => Date.parse(x.created_at) - Date.parse(y.created_at))
        nav(`/quality/${agent.id}/compare?a=${items[0].id}&b=${items[1].id}`)
      }}>두 실행 비교</button>{q.data?.experiment_url && <a className="btn ghost" href={q.data.experiment_url} target="_blank" rel="noreferrer">실험 화면 열기</a>}</div>
    </div>
  )
}

export function EvalDetail() {
  const { agent } = useCtx()
  const { evalId = '' } = useParams()
  const q = useQuery({ queryKey: ['quality', 'eval', evalId], queryFn: () => api<any>(`/api/quality/evals/${evalId}`),
    refetchInterval: (qq) => (['queued', 'running'].includes((qq.state.data as any)?.status) ? 10_000 : false) })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const e = q.data
  return (
    <div className="stack">
      <div className="row between"><h2>평가 {e.version_label} — {({ queued: '채점 대기', running: '진행 중', succeeded: '완료', failed: '실패' } as any)[e.status]}</h2>
        {e.run_url && <a className="btn" href={e.run_url} target="_blank" rel="noreferrer">평가 실행 기록 열기</a>}</div>
      {e.error && <div className="alert err">{e.error}</div>}
      <div className="row">{Object.entries(e.pass_rates || {}).map(([n, r]: any) => <span key={n} className={`badge ${rateTone(r.rate)}`}>{n} {pct(r.rate)} ({r.pass}/{r.n})</span>)}</div>
      {(e.rows || []).map((r: any) => (
        <div key={r.i} className="card stack">
          <div className="row between"><b>{r.question}</b>{r.trace_id && <Link className="small" to={`/observe/traces/${encodeURIComponent(r.trace_id)}?agent=${agent.id}`}>실행 기록</Link>}</div>
          <div className="small" style={{ whiteSpace: 'pre-wrap', maxHeight: 160, overflow: 'auto' }}>{r.answer || r.error}</div>
          {r.expectations?.expected_facts && <div className="small muted">기대 사실: {r.expectations.expected_facts.join(' / ')}</div>}
          {Object.entries(r.scores).map(([n, s]: any) => (
            <div key={n} className="small"><span className={`badge ${s.ok === false ? 'err' : s.ok ? 'ok' : 'info'}`}>{n} {String(s.value ?? '—')}</span> <span className="muted">{s.rationale}</span></div>
          ))}
        </div>
      ))}
    </div>
  )
}

export function Compare() {
  const { agent } = useCtx()
  const [sp] = useSearchParams()
  const q = useQuery({ queryKey: ['quality', 'compare', sp.get('a'), sp.get('b')], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/compare?a=${sp.get('a')}&b=${sp.get('b')}`) })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const c = q.data
  return (
    <div className="stack">
      <h2>버전 비교 — {c.a.version_label} → {c.b.version_label}</h2>
      <div className="row"><span className={`badge ${c.regressions ? 'err' : 'ok'}`}>회귀 {c.regressions}</span><span className="badge ok">개선 {c.fixes}</span></div>
      <table className="t">
        <thead><tr><th>스코어러</th><th>{c.a.version_label}</th><th>{c.b.version_label}</th><th>차이</th></tr></thead>
        <tbody>{c.scorers.map((s: any) => (
          <tr key={s.name}><td className="mono">{s.name}</td><td>{pct(s.before)}</td><td>{pct(s.after)}</td>
            <td><span className={`badge ${s.delta === null ? 'info' : s.delta < 0 ? 'err' : s.delta > 0 ? 'ok' : 'info'}`}>{s.delta === null ? '—' : `${s.delta > 0 ? '+' : ''}${Math.round(s.delta * 100)}%p`}</span></td></tr>
        ))}</tbody>
      </table>
      <table className="t">
        <thead><tr><th>질문</th>{c.scorers.map((s: any) => <th key={s.name}>{s.name}</th>)}<th>답 (이전 → 이후)</th></tr></thead>
        <tbody>{c.rows.map((r: any, i: number) => (
          <tr key={i} style={{ background: r.regression ? 'var(--err-soft)' : undefined }}>
            <td className="small" style={{ maxWidth: 300 }}>{r.regression && <span className="badge err">회귀</span>} {r.question}</td>
            {c.scorers.map((s: any) => { const x = r.cells[s.name]; return <td key={s.name} className="small">{x.before === null ? '—' : x.before ? '✓' : '✗'} → {x.after === null ? '—' : x.after ? '✓' : '✗'}</td> })}
            <td className="small" style={{ maxWidth: 420 }}><div className="muted">{(r.answer_before || '—').slice(0, 160)}</div><div>{(r.answer_after || '—').slice(0, 160)}</div></td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  )
}

// ── 7 운영 모니터링 ──────────────────────────────────────────────────────────────
export function StepMonitor() {
  const { agent, catalog } = useCtx()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'monitor', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/monitor`),
    refetchInterval: (qq) => ((qq.state.data as any)?.items?.some((s: any) => s.monitor_state === 'pending') ? 10_000 : false) })
  const trend = useQuery({ queryKey: ['quality', 'trend', agent.id], queryFn: () => api<any>(`/api/quality/agents/${agent.id}/trend?days=14`) })
  const [rates, setRates] = useState<Record<string, number>>({})
  const act = useMutation({ mutationFn: (actions: any[]) => api(`/api/quality/agents/${agent.id}/monitor`, { method: 'POST', json: { actions } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['quality'] }) })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const m = q.data
  const active = m.items.filter((s: any) => ['active', 'pending'].includes(s.monitor_state)).length
  const prod = trend.data?.production
  return (
    <div className="stack">
      <p className="lead">개발 때 쓴 채점 기준을 운영 대화의 일부에 그대로 적용합니다. 등록 후 첫 결과까지 {m.first_result_minutes}분 걸립니다. 실패한 기록은 문제함으로 다시 들어옵니다.</p>
      <ProblemAlert error={act.error} />
      <div className="card stack">
        <div className="row between"><h3>운영 채점 — {active} / {catalog.max_monitored}</h3>{m.experiment_url && <a className="btn small ghost" href={m.experiment_url} target="_blank" rel="noreferrer">실험 화면 열기</a>}</div>
        <table className="t">
          <thead><tr><th>스코어러</th><th>상태</th><th>표본률</th><th>동작</th></tr></thead>
          <tbody>{m.items.map((s: any) => {
            const rate = rates[s.name] ?? s.sample_rate ?? s.default_rate ?? 0.3
            return (
              <tr key={s.id}>
                <td className="mono small">{s.name}{!s.monitorable && <div className="muted" style={{ fontFamily: 'var(--font)' }}>{s.monitor_block}</div>}</td>
                <td><span className={`badge ${({ active: 'ok', pending: 'warn', failed: 'err', stopped: 'info', off: 'info' } as any)[s.monitor_state]}`}>
                  {({ active: '채점 중', pending: '적용 중', failed: '실패', stopped: '멈춤', off: '꺼짐' } as any)[s.monitor_state]}</span>
                  {s.monitor_result?.error && <div className="small" style={{ color: 'var(--err)' }}>{String(s.monitor_result.error).slice(0, 200)}</div>}
                  {s.monitor_result?.action?.backfill_job_id && <div className="small muted">과거 기록 채점 작업 {s.monitor_result.action.backfill_job_id}</div>}</td>
                <td><div className="slider" style={{ gridTemplateColumns: '1fr 50px' }}>
                  <input type="range" min={0.05} max={1} step={0.05} value={rate} disabled={!s.monitorable} onChange={(e) => setRates({ ...rates, [s.name]: Number(e.target.value) })} />
                  <span className="mono">{Math.round(rate * 100)}%</span></div></td>
                <td className="row">
                  {s.monitor_state !== 'active' && <button className="btn small primary" disabled={!s.monitorable || act.isPending || s.monitor_state === 'pending'} onClick={() => act.mutate([{ name: s.name, op: 'start', sample_rate: rate }])}>운영에서 채점</button>}
                  {s.monitor_state === 'active' && <>
                    <button className="btn small" disabled={act.isPending} onClick={() => act.mutate([{ name: s.name, op: 'update', sample_rate: rate }])}>표본률 저장</button>
                    <button className="btn small" disabled={act.isPending} onClick={() => act.mutate([{ name: s.name, op: 'backfill', days: 7 }])}>지난 7일에도 적용</button>
                    <button className="btn small" disabled={act.isPending} onClick={() => act.mutate([{ name: s.name, op: 'stop' }])}>멈춤</button></>}
                  {['active', 'stopped', 'failed'].includes(s.monitor_state) && <button className="btn small ghost" disabled={act.isPending} onClick={() => act.mutate([{ name: s.name, op: 'delete' }])}>운영에서 삭제</button>}
                </td>
              </tr>
            )
          })}</tbody>
        </table>
      </div>
      <div className="grid cols-2">
        <div className="card"><h3>진단</h3>{m.diagnosis.map((d: any) => (
          <div key={d.check} className="row small"><span className={`badge ${d.ok ? 'ok' : 'warn'}`}>{d.ok ? '정상' : '확인'}</span>{d.check}{d.value !== undefined && ` (${d.value}/${d.limit})`}{!d.ok && d.hint && <span className="muted"> — {d.hint}</span>}</div>))}</div>
        <div className="card"><h3>품질 추이 (운영, 일별 통과율)</h3>
          {!prod?.days?.length ? <span className="small muted">아직 운영 채점 결과가 없습니다</span> : (
            <table className="t"><thead><tr><th>날짜</th>{prod.scorers.map((n: string) => <th key={n}>{n === 'user_feedback' ? '사용자 👍' : n}</th>)}</tr></thead>
              <tbody>{prod.days.map((d: any) => <tr key={d.day}><td className="mono small">{d.day}</td>{prod.scorers.map((n: string) => <td key={n}><span className={`badge ${rateTone(d[n])}`}>{pct(d[n])}</span> <span className="small muted">{d.n[n] || ''}</span></td>)}</tr>)}</tbody></table>
          )}
          {trend.data?.evaluations?.length > 0 && <div className="small muted" style={{ marginTop: 8 }}>수정 평가 {trend.data.evaluations.length}회 — 마지막 {trend.data.evaluations[trend.data.evaluations.length - 1].version_label}</div>}
        </div>
      </div>
      {m.live?.length > 0 && <div className="small muted">등록된 운영 스코어러: {m.live.map((s: any) => `${s.name} (${s.status || '—'} · ${Math.round((s.sample_rate || 0) * 100)}%)`).join(', ')}</div>}
    </div>
  )
}
