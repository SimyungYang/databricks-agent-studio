// 관측 — 트레이스 탐색 · 트레이스 상세(스팬 트리) · 세션 · 사용량. Data = MLflow traces of each agent's experiment.
import { Fragment, ReactNode, useMemo, useState } from 'react'
import { Link, NavLink, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, Field, ProblemAlert, Skeleton } from '../../shared/ui'
import { compactNum, feedbackIcon, filterQuery, fmtMs, lines, secs, spanBar, TraceFilters, TraceRow, valueOk } from './util'

export interface ObsAgent { id: string; name: string; display_name: string; project_key: string; experiment_id?: string | null }

/** Selected agent = `?agent=` or the first agent the caller may observe. */
export function useAgentChoice(): { agents: ObsAgent[]; agent?: ObsAgent; setAgent: (id: string) => void; loading: boolean; error: unknown } {
  const [sp, setSp] = useSearchParams()
  const q = useQuery({ queryKey: ['observe', 'agents'], queryFn: () => api<{ items: ObsAgent[] }>('/api/observe/agents') })
  const agents = q.data?.items || []
  const id = sp.get('agent') || agents.find((a) => a.experiment_id)?.id || agents[0]?.id
  return {
    agents, agent: agents.find((a) => a.id === id), loading: q.isLoading, error: q.error,
    setAgent: (v: string) => { const n = new URLSearchParams(sp); n.set('agent', v); setSp(n, { replace: true }) },
  }
}

export function AgentPicker({ agents, value, onChange }: { agents: ObsAgent[]; value?: string; onChange: (id: string) => void }) {
  return (
    <select className="in" value={value || ''} onChange={(e) => onChange(e.target.value)} aria-label="에이전트">
      {agents.map((a) => <option key={a.id} value={a.id}>{a.display_name} · {a.project_key}{a.experiment_id ? '' : ' (게시 전)'}</option>)}
    </select>
  )
}

function ObserveFrame({ title, lead, children, right }: { title: string; lead: string; children: ReactNode; right?: ReactNode }) {
  const c = useAgentChoice()
  const [sp] = useSearchParams()
  const qs = sp.get('agent') ? `?agent=${sp.get('agent')}` : ''
  return (
    <>
      <div className="crumb">하네스 부품 › 관측</div>
      <div className="row between">
        <div><h1>{title}</h1><p className="lead">{lead}</p></div>
        <div className="row">{c.agents.length > 0 && <AgentPicker agents={c.agents} value={c.agent?.id} onChange={c.setAgent} />}{right}</div>
      </div>
      <div className="row" style={{ marginBottom: 14 }}>
        <NavLink className={({ isActive }) => `btn small ${isActive ? 'dark' : ''}`} to={`/observe/traces${qs}`}>트레이스</NavLink>
        <NavLink className={({ isActive }) => `btn small ${isActive ? 'dark' : ''}`} to={`/observe/sessions${qs}`}>세션</NavLink>
        <NavLink className={({ isActive }) => `btn small ${isActive ? 'dark' : ''}`} to={`/observe/usage${qs}`}>사용량</NavLink>
      </div>
      <ProblemAlert error={c.error} />
      {c.loading ? <Skeleton /> : !c.agents.length ? (
        <EmptyState title="볼 수 있는 에이전트가 없습니다"><p>과제 오너 · 개발자로 속한 과제의 에이전트가 여기에 나옵니다.</p></EmptyState>
      ) : children}
    </>
  )
}

const EMPTY: TraceFilters = { since_h: '168' }

export function Traces() {
  const { agent } = useAgentChoice()
  const nav = useNavigate()
  const [draft, setDraft] = useState<TraceFilters>(EMPTY)
  const [f, setF] = useState<TraceFilters>(EMPTY)
  const q = useQuery({
    queryKey: ['observe', 'traces', agent?.id, f], enabled: !!agent?.experiment_id,
    queryFn: () => api<any>(`/api/observe/agents/${agent!.id}/traces${filterQuery(f)}`),
  })
  const set = (k: keyof TraceFilters) => (e: any) => setDraft({ ...draft, [k]: e.target.value })
  return (
    <ObserveFrame title="트레이스" lead="에이전트가 답할 때마다 남는 실행 기록입니다. 상태 · 지연 · 토큰 · 사용자 · 세션 · 피드백 · 태그로 걸러 봅니다."
      right={q.data?.experiment_url && <a className="btn" href={q.data.experiment_url} target="_blank" rel="noreferrer">실험 화면 열기</a>}>
      {!agent?.experiment_id ? <EmptyState title="아직 기록이 없습니다"><p>에이전트를 게시하면 추적이 자동으로 켜집니다.</p></EmptyState> : (
        <>
          <form className="card" onSubmit={(e) => { e.preventDefault(); setF(draft) }}>
            <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))' }}>
              <Field label="기간"><select className="in" value={draft.since_h} onChange={set('since_h')}>
                <option value="24">최근 1일</option><option value="168">최근 7일</option><option value="720">최근 30일</option></select></Field>
              <Field label="상태"><select className="in" value={draft.status || ''} onChange={set('status')}>
                <option value="">전체</option><option value="OK">정상</option><option value="ERROR">오류</option></select></Field>
              <Field label="피드백"><select className="in" value={draft.feedback || ''} onChange={set('feedback')}>
                <option value="">전체</option><option value="down">👎 싫어요</option><option value="up">👍 좋아요</option><option value="none">없음</option></select></Field>
              <Field label="최소 지연(ms)"><input value={draft.min_ms || ''} onChange={set('min_ms')} placeholder="예: 60000" /></Field>
              <Field label="최소 토큰"><input value={draft.min_tokens || ''} onChange={set('min_tokens')} placeholder="예: 100000" /></Field>
              <Field label="사용자"><input value={draft.user || ''} onChange={set('user')} placeholder="메일" /></Field>
              <Field label="세션"><input value={draft.session || ''} onChange={set('session')} /></Field>
              <Field label="태그" hint="이름=값"><input value={draft.tag || ''} onChange={set('tag')} placeholder="reason=기준" /></Field>
              <Field label="채널"><select className="in" value={draft.channel || ''} onChange={set('channel')}>
                <option value="">운영 전체</option><option value="hub-chat">허브 대화</option><option value="eval">평가 재생</option></select></Field>
              <Field label="버전"><input value={draft.version || ''} onChange={set('version')} placeholder="0.1.0" /></Field>
              <Field label="질문 · 답 검색"><input value={draft.q || ''} onChange={set('q')} /></Field>
            </div>
            <div className="row" style={{ marginTop: 10 }}>
              <button className="btn primary" type="submit">찾기</button>
              <button className="btn ghost" type="button" onClick={() => { setDraft(EMPTY); setF(EMPTY) }}>초기화</button>
              {q.data && <span className="small muted">{q.data.items.length}건</span>}
            </div>
          </form>
          <ProblemAlert error={q.error} />
          {q.isLoading ? <Skeleton /> : q.data && !q.data.items.length ? <EmptyState title="조건에 맞는 기록이 없습니다" /> : q.data && (
            <table className="t" style={{ marginTop: 12 }}>
              <thead><tr><th>시각</th><th>질문</th><th>상태</th><th>지연</th><th>토큰</th><th>사용자</th><th>피드백</th><th>판정</th></tr></thead>
              <tbody>{q.data.items.map((t: TraceRow) => (
                <tr key={t.trace_id} style={{ cursor: 'pointer' }} onClick={() => nav(`/observe/traces/${encodeURIComponent(t.trace_id)}?agent=${agent.id}`)}>
                  <td className="small">{fmtMs(t.time_ms)}</td>
                  <td className="small" style={{ maxWidth: 380 }}>{t.question}{t.channel === 'eval' && <span className="badge info" style={{ marginLeft: 6 }}>평가</span>}</td>
                  <td><span className={`badge ${t.state === 'ERROR' ? 'err' : 'ok'}`}>{t.state === 'ERROR' ? '오류' : '정상'}</span></td>
                  <td className="small">{secs(t.ms)}</td><td className="small">{compactNum(t.tokens?.total_tokens)}</td>
                  <td className="small">{t.user || '—'}</td>
                  <td>{feedbackIcon(t.feedback?.value)}{t.feedback?.comment && <span className="small muted"> {t.feedback.comment}</span>}</td>
                  <td className="small">{Object.entries(t.scores || {}).filter(([k]) => k !== 'issue_cause').map(([k, v]) => (
                    <span key={k} className={`badge ${valueOk(v) === false ? 'err' : valueOk(v) ? 'ok' : 'info'}`} style={{ marginRight: 4 }}>{k}</span>))}</td>
                </tr>
              ))}</tbody>
            </table>
          )}
        </>
      )}
    </ObserveFrame>
  )
}

/** Trace detail — reused by the quality screens (issue inbox · fix). */
export function TraceView({ traceId, agentId, actions = true }: { traceId: string; agentId?: string; actions?: boolean }) {
  const qc = useQueryClient()
  const q = useQuery({
    queryKey: ['observe', 'trace', traceId], queryFn: () => api<any>(`/api/observe/traces/${encodeURIComponent(traceId)}${agentId ? `?agent_id=${agentId}` : ''}`),
    retry: (n, e: any) => e?.code === 'TRACE_NOT_READY' && n < 5, retryDelay: 3000,
  })
  const [open, setOpen] = useState<string | null>(null)
  const [label, setLabel] = useState({ key: '', value: '' })
  const tag = useMutation({
    mutationFn: () => api(`/api/observe/traces/${encodeURIComponent(traceId)}/labels`, { method: 'PUT', json: label }),
    onSuccess: () => { setLabel({ key: '', value: '' }); qc.invalidateQueries({ queryKey: ['observe', 'trace', traceId] }) },
  })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const t = q.data
  const total = t.spans[0]?.ms || t.ms || 0
  const span = t.spans.find((s: any) => s.id === open)
  return (
    <div className="stack">
      <div className="row small muted">
        <span className="mono">{t.trace_id}</span><span>· {fmtMs(t.time_ms)}</span><span>· {t.user}</span><span>· {secs(t.ms)}</span>
        <span>· 토큰 {compactNum(t.tokens?.total_tokens)}</span><span>· 버전 {t.version || '—'}</span>
        <span className={`badge ${t.state === 'ERROR' ? 'err' : 'ok'}`}>{t.state === 'ERROR' ? '오류' : '정상'}</span>
        {t.experiment_url && <a href={t.experiment_url} target="_blank" rel="noreferrer">실험 화면 열기</a>}
      </div>
      <div className="grid cols-2">
        <div className="card"><h3>질문</h3><div className="msg" style={{ whiteSpace: 'pre-wrap' }}>{t.question}</div></div>
        <div className="card"><h3>답</h3><div className="msg" style={{ whiteSpace: 'pre-wrap', maxHeight: 260, overflow: 'auto' }}>{t.answer}</div></div>
      </div>
      {actions && <QualityActions trace={t} />}
      <div className="grid cols-2">
        <div className="card">
          <h3>피드백 · 판정 · 정답</h3>
          {!t.assessments.length ? <span className="small muted">아직 없습니다</span> : t.assessments.map((a: any, i: number) => (
            <div key={a.id || i} className="small" style={{ padding: '6px 0', borderBottom: '1px solid var(--line)' }}>
              <div className="row"><b>{a.name}</b>
                <span className={`badge ${a.kind === 'expectation' ? 'lava' : valueOk(a.value) === false ? 'err' : valueOk(a.value) ? 'ok' : 'info'}`}>
                  {a.kind === 'expectation' ? '정답' : a.name === 'user_feedback' ? feedbackIcon(a.value) : String(a.value)}</span>
                <span className="muted">{a.source_type} · {a.source_id}</span></div>
              {a.kind === 'expectation' && <div className="mono">{Array.isArray(a.value) ? a.value.join(' / ') : String(a.value)}</div>}
              {a.rationale && <div className="muted">“{String(a.rationale).slice(0, 400)}”</div>}
            </div>
          ))}
        </div>
        <div className="card">
          <h3>태그</h3>
          <dl className="kv">{Object.entries(t.tags).map(([k, v]) => <Fragment key={k}><dt>{k.replace('agent_studio.', '')}</dt><dd className="mono small">{String(v)}</dd></Fragment>)}</dl>
          <div className="row" style={{ marginTop: 10 }}>
            <input placeholder="태그 이름 (영문)" value={label.key} onChange={(e) => setLabel({ ...label, key: e.target.value })} style={{ width: 140 }} />
            <input placeholder="값" value={label.value} onChange={(e) => setLabel({ ...label, value: e.target.value })} style={{ width: 140 }} />
            <button className="btn small" disabled={!label.key || tag.isPending} onClick={() => tag.mutate()}>태그 달기</button>
          </div>
          <ProblemAlert error={tag.error} />
        </div>
      </div>
      {t.documents?.length > 0 && (
        <div className="card"><h3>근거 문서 ({t.documents.length})</h3>
          {t.documents.map((d: any, i: number) => <div key={i} className="small" style={{ padding: '4px 0' }}><b>{d.uri || d.id || `문서 ${i + 1}`}</b> <span className="muted">{d.text}</span></div>)}
        </div>
      )}
      <h2>실행 단계 ({t.spans.length})</h2>
      <div className="grid" style={{ gridTemplateColumns: span ? '1fr 380px' : '1fr' }}>
        <div className="card" style={{ padding: 0, maxHeight: 520, overflow: 'auto' }}>
          {t.spans.map((s: any) => {
            const b = spanBar(s, total)
            return (
              <div key={s.id} className="trace-span" style={{ gridTemplateColumns: '1fr 110px 200px 70px', cursor: 'pointer', background: open === s.id ? 'var(--lava-soft)' : undefined }}
                onClick={() => setOpen(open === s.id ? null : s.id)}>
                <span style={{ paddingLeft: s.depth * 12 }}>{s.name}{s.status === 'ERROR' && <span className="badge err" style={{ marginLeft: 4 }}>오류</span>}</span>
                <span className="small muted">{s.type}</span>
                <span style={{ position: 'relative', background: 'var(--oat-2)', borderRadius: 4, height: 8, alignSelf: 'center' }}>
                  <span style={{ position: 'absolute', left: `${b.left}%`, width: `${b.width}%`, top: 0, bottom: 0, background: s.type === 'CHAT_MODEL' ? 'var(--lava)' : s.type === 'TOOL' ? 'var(--navy)' : 'var(--muted)', borderRadius: 4 }} />
                </span>
                <span className="mono">{s.ms ?? '—'}</span>
              </div>
            )
          })}
        </div>
        {span && (
          <div className="card stack" style={{ maxHeight: 520, overflow: 'auto' }}>
            <div className="row between"><b>{span.name}</b><button className="btn small ghost" onClick={() => setOpen(null)}>닫기</button></div>
            <span className="small muted">{span.type} · {span.ms}ms · 시작 +{span.start_ms}ms</span>
            {span.tokens && <span className="small">토큰 입력 {span.tokens.input_tokens} · 출력 {span.tokens.output_tokens}</span>}
            <b className="small">입력</b><pre className="mono small" style={{ whiteSpace: 'pre-wrap' }}>{span.inputs || '—'}</pre>
            <b className="small">출력</b><pre className="mono small" style={{ whiteSpace: 'pre-wrap' }}>{span.outputs || '—'}</pre>
          </div>
        )}
      </div>
    </div>
  )
}

/** 정답 달기 · 시험 문제로 · 고치러 가기 — quality step 3 · 5 actions on a single trace. */
function QualityActions({ trace }: { trace: any }) {
  const qc = useQueryClient()
  const [mode, setMode] = useState<'none' | 'exp'>('none')
  const [facts, setFacts] = useState('')
  const [resp, setResp] = useState('')
  const [guides, setGuides] = useState('')
  const [toDs, setToDs] = useState(true)
  const aid = trace.agent.id
  const exp = useMutation({
    mutationFn: () => api<any>(`/api/quality/traces/${encodeURIComponent(trace.trace_id)}/expectations`, {
      method: 'POST', json: { agent_id: aid, expected_facts: lines(facts), expected_response: resp || null, guidelines: lines(guides), add_to_dataset: toDs },
    }),
    onSuccess: () => { setMode('none'); qc.invalidateQueries({ queryKey: ['observe', 'trace', trace.trace_id] }); qc.invalidateQueries({ queryKey: ['quality'] }) },
  })
  const ds = useMutation({
    mutationFn: () => api<any>(`/api/quality/agents/${aid}/dataset/from-traces`, { method: 'POST', json: { trace_ids: [trace.trace_id] } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['quality'] }),
  })
  return (
    <div className="card stack">
      <div className="row">
        <b>품질</b>
        <button className="btn small" onClick={() => setMode(mode === 'exp' ? 'none' : 'exp')}>정답 달기</button>
        <button className="btn small" disabled={ds.isPending} onClick={() => ds.mutate()}>시험 문제로</button>
        <Link className="btn small" to={`/quality/${aid}/fix?trace=${encodeURIComponent(trace.trace_id)}`}>고치러 가기</Link>
        {ds.data && <span className="small muted">데이터셋 {ds.data.rows}행 ({ds.data.uc_name})</span>}
        {exp.data && <span className="small muted">정답을 기록했습니다{exp.data.dataset ? ` · 데이터셋 ${exp.data.dataset.rows}행` : ''}</span>}
      </div>
      {mode === 'exp' && (
        <div className="grid cols-3">
          <Field label="기대 사실" hint="한 줄에 하나 — 답에 꼭 들어가야 할 사실"><textarea value={facts} onChange={(e) => setFacts(e.target.value)} /></Field>
          <Field label="모범 답 (선택)"><textarea value={resp} onChange={(e) => setResp(e.target.value)} /></Field>
          <Field label="이 질문의 규칙 (선택)" hint="한 줄에 하나"><textarea value={guides} onChange={(e) => setGuides(e.target.value)} /></Field>
          <label className="row small"><input type="checkbox" checked={toDs} onChange={(e) => setToDs(e.target.checked)} /> 평가 데이터셋에도 넣기</label>
          <div className="row"><button className="btn primary small" disabled={exp.isPending || !(lines(facts).length || resp || lines(guides).length)} onClick={() => exp.mutate()}>저장</button></div>
        </div>
      )}
      <ProblemAlert error={exp.error || ds.error} />
    </div>
  )
}

export function TracePage() {
  const { traceId = '' } = useParams()
  const [sp] = useSearchParams()
  return (
    <>
      <div className="crumb"><Link to={`/observe/traces${sp.get('agent') ? `?agent=${sp.get('agent')}` : ''}`}>관측 › 트레이스</Link></div>
      <h1>실행 기록</h1>
      <TraceView traceId={traceId} agentId={sp.get('agent') || undefined} />
    </>
  )
}

export function Sessions() {
  const { agent } = useAgentChoice()
  const q = useQuery({ queryKey: ['observe', 'sessions', agent?.id], enabled: !!agent?.experiment_id,
    queryFn: () => api<any>(`/api/observe/agents/${agent!.id}/sessions`) })
  return (
    <ObserveFrame title="세션" lead="같은 대화에 속한 질문들을 묶어 봅니다. 여러 번 오간 대화에서 어디서 어긋났는지 찾을 때 씁니다.">
      <ProblemAlert error={q.error} />
      {q.isLoading ? <Skeleton /> : q.data && !q.data.items.length ? <EmptyState title="세션이 없습니다" /> : q.data && (
        <table className="t">
          <thead><tr><th>마지막 시각</th><th>첫 질문</th><th>사용자</th><th>질문 수</th><th>👎</th><th>오류</th><th>총 시간</th></tr></thead>
          <tbody>{q.data.items.map((s: any) => (
            <tr key={s.session}>
              <td className="small">{fmtMs(s.last_ms)}</td>
              <td className="small"><Link to={`/observe/sessions/${encodeURIComponent(s.session)}?agent=${agent!.id}`}>{s.first_question}</Link></td>
              <td className="small">{s.user}</td><td>{s.turns}</td><td>{s.thumbs_down || '—'}</td><td>{s.errors || '—'}</td><td className="small">{secs(s.total_ms)}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </ObserveFrame>
  )
}

export function SessionPage() {
  const { sessionId = '' } = useParams()
  const [sp] = useSearchParams()
  const aid = sp.get('agent') || ''
  const q = useQuery({ queryKey: ['observe', 'session', aid, sessionId], enabled: !!aid,
    queryFn: () => api<any>(`/api/observe/agents/${aid}/sessions/${encodeURIComponent(sessionId)}`) })
  return (
    <>
      <div className="crumb"><Link to={`/observe/sessions?agent=${aid}`}>관측 › 세션</Link></div>
      <h1>대화 흐름</h1>
      <p className="lead mono small">{sessionId}</p>
      <ProblemAlert error={q.error} />
      {q.isLoading ? <Skeleton /> : q.data && (
        <div className="stack">
          {q.data.turns.map((t: TraceRow, i: number) => (
            <div key={t.trace_id} className="card stack">
              <div className="row between"><b>{i + 1}. {t.question}</b>
                <span className="row small muted">{fmtMs(t.time_ms)} · {secs(t.ms)} · {feedbackIcon(t.feedback?.value)}
                  <Link to={`/observe/traces/${encodeURIComponent(t.trace_id)}?agent=${aid}`}>실행 기록</Link></span></div>
              <div className="small" style={{ whiteSpace: 'pre-wrap' }}>{t.answer}</div>
              {t.feedback?.comment && <span className="small muted">의견: {t.feedback.comment}</span>}
            </div>
          ))}
        </div>
      )}
    </>
  )
}

export function Usage() {
  const { agent } = useAgentChoice()
  const [days, setDays] = useState(7)
  const q = useQuery({ queryKey: ['observe', 'usage', agent?.id, days], enabled: !!agent?.experiment_id,
    queryFn: () => api<any>(`/api/observe/agents/${agent!.id}/usage?days=${days}`) })
  const max = useMemo(() => Math.max(1, ...((q.data?.by_day || []).map((d: any) => d.traces))), [q.data])
  return (
    <ObserveFrame title="사용량" lead="기간 동안의 질문 수 · 오류 · 지연 · 토큰 · 피드백을 요약합니다."
      right={<select className="in" value={days} onChange={(e) => setDays(Number(e.target.value))}>
        <option value={1}>1일</option><option value={7}>7일</option><option value={30}>30일</option></select>}>
      <ProblemAlert error={q.error} />
      {q.isLoading ? <Skeleton /> : q.data && (
        <div className="stack">
          <div className="grid cols-3">
            {[['질문', q.data.traces], ['세션', q.data.sessions], ['사용자', q.data.users], ['오류율', `${Math.round(q.data.error_rate * 100)}%`],
              ['평균 지연', secs(q.data.avg_ms)], ['상위 10% 지연', secs(q.data.p90_ms)], ['토큰 합계', compactNum(q.data.tokens)],
              ['👍 · 👎', `${q.data.thumbs_up} · ${q.data.thumbs_down}`]].map(([k, v]) => (
              <div key={String(k)} className="card"><span className="small muted">{k}</span><div style={{ fontSize: 22, fontWeight: 700 }}>{v}</div></div>
            ))}
          </div>
          <div className="card"><h3>일별 질문 수</h3>
            {q.data.by_day.map((d: any) => (
              <div key={d.day} className="row small" style={{ gap: 8 }}>
                <span className="mono" style={{ width: 90 }}>{d.day}</span>
                <span style={{ background: 'var(--lava)', height: 10, borderRadius: 4, width: `${(d.traces / max) * 60}%` }} />
                <span>{d.traces}건 · 오류 {d.errors} · 👎 {d.down} · 토큰 {compactNum(d.tokens)}</span>
              </div>
            ))}
          </div>
          {q.data.top_users.length > 0 && <div className="card"><h3>많이 쓴 사용자</h3>{q.data.top_users.map((u: any) => <div key={u.user} className="small">{u.user} — {u.traces}건</div>)}</div>}
        </div>
      )}
    </ObserveFrame>
  )
}
