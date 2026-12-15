import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { errorText } from '../../api/errors'
import { EmptyState, JobProgress, ProblemAlert, Skeleton, fmtTime } from '../../shared/ui'
import { ConnStatus, StepList, useProjectKey, ProjectPicker } from './common'
import { SearchPanel } from './SearchPanel'
import { KIND_LABEL, type Connection, toSlug } from './util'

const NEW_LINKS = [
  { to: '/data/new/genie', label: '정형 데이터', hint: '표 · 뷰 · 지표로 데이터 질문에 답하는 블록' },
  { to: '/data/new/documents', label: '문서', hint: '볼륨 폴더 · 올린 파일을 검색 블록으로' },
  { to: '/data/new/metric-view', label: '지표 정의', hint: '지표 이름 · 계산식 · 차원을 한곳에' },
  { to: '/data/new/terms', label: '업무 용어', hint: '사내 용어 · 뜻 · 관계를 표 설명에 반영' },
  { to: '/data/external', label: '외부 원천', hint: 'MCP 커넥터 · 페더레이션 표 · 기존 색인' },
  { to: '/data/combine', label: '정형 + 문서 결합', hint: '두 블록을 한 에이전트에 붙이기' },
]

export function DataHome() {
  const [project, setProject] = useProjectKey()
  const [kind, setKind] = useState('')
  const params = new URLSearchParams()
  if (project) params.set('project', project)
  if (kind) params.set('kind', kind)
  const list = useQuery({ queryKey: ['data', 'connections', params.toString()], queryFn: () => api<any>(`/api/data/connections?${params}`),
    refetchInterval: (q) => ((q.state.data as any)?.items || []).some((c: Connection) => ['building', 'indexing'].includes(c.status)) ? 10000 : false })
  const items: Connection[] = list.data?.items || []
  return (
    <>
      <div className="crumb">하네스 부품 › 데이터 연결</div>
      <h1>데이터 연결</h1>
      <p className="lead">에이전트가 답할 때 근거로 쓰는 데이터를 블록으로 만들어 두는 곳입니다. 표는 데이터 질문에, 문서는 규정 · 절차 질문에 답하고,
        만든 블록은 빌더에서 에이전트에 붙입니다. 누가 무엇을 볼 수 있는지는 질문한 사람의 권한을 그대로 따릅니다.</p>
      <div className="grid cols-3" style={{ marginBottom: 18 }}>
        {NEW_LINKS.map((l) => (
          <Link key={l.to} to={l.to} className="card stack" style={{ textDecoration: 'none' }}>
            <b>{l.label}</b><span className="small muted">{l.hint}</span>
          </Link>
        ))}
      </div>
      <div className="row between">
        <h2>연결 카탈로그</h2>
        <div className="row">
          <ProjectPicker value={project} onChange={setProject} builderOnly={false} />
          <select className="in" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">모든 종류</option>
            {Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
      </div>
      <ProblemAlert error={list.error} />
      {list.isLoading && <Skeleton />}
      {list.data && !items.length && <EmptyState title="아직 연결이 없습니다"><p className="small">위에서 종류를 골라 첫 블록을 만드세요.</p></EmptyState>}
      {!!items.length && (
        <table className="t">
          <thead><tr><th>이름</th><th>종류</th><th>과제</th><th>상태</th><th>쓰는 에이전트</th><th>바뀐 때</th></tr></thead>
          <tbody>{items.map((c) => (
            <tr key={c.id}>
              <td><Link to={`/data/${c.id}`}>{c.display_name}</Link> <span className="small muted mono">{c.name}</span></td>
              <td>{KIND_LABEL[c.kind] || c.kind}</td><td>{c.project_key}</td><td><ConnStatus value={c.status} /></td>
              <td>{c.used_by || 0}</td><td className="small">{fmtTime(c.updated_at)}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}

export function ConnectionDetail() {
  const { id } = useParams()
  const qc = useQueryClient()
  const nav = useNavigate()
  const d = useQuery({ queryKey: ['data', 'connection', id], queryFn: () => api<any>(`/api/data/connections/${id}`),
    refetchInterval: (q) => ['building', 'indexing'].includes((q.state.data as any)?.connection?.status) ? 8000 : false })
  const [err, setErr] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [jobRun, setJobRun] = useState<string | null>(null)
  const c: Connection | undefined = d.data?.connection
  const refresh = () => qc.invalidateQueries({ queryKey: ['data', 'connection', id] })
  const running = (d.data?.runs || []).find((r: any) => ['queued', 'running'].includes(r.status))

  async function act(fn: () => Promise<any>) {
    setBusy(true)
    setErr(null)
    try {
      const r = await fn()
      if (r?.job_run) setJobRun(r.job_run)
      refresh()
      return r
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }

  async function publishAlone() {
    const name = prompt('새 에이전트 이름 (영문 소문자 · 숫자 · 하이픈)', (c?.name || '').replace(/_/g, '-'))
    if (!name || !c) return
    await act(async () => {
      const { spec } = await api<any>(`/api/data/presets/genie-agent/${c.id}`, { method: 'POST' })
      const created = await api<any>('/api/builder/agents', { method: 'POST', json: {
        project_key: d.data.project_key, name, display_name: c.display_name, template_id: 'business-data-assistant', skills: [] } })
      const agentId = created.agent.id
      spec.metadata = { ...created.agent.draft_spec?.metadata, ...spec.metadata, name, project: d.data.project_key }
      await api(`/api/builder/agents/${agentId}/draft`, { method: 'PUT', json: { spec } })
      nav(`/build/agents/${agentId}/spec`)
    })
  }

  if (d.isLoading) return <Skeleton />
  if (d.error) return <ProblemAlert error={d.error} />
  if (!c) return null
  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › {KIND_LABEL[c.kind]} › {c.display_name}</div>
      <div className="row between">
        <h1>{c.display_name} <ConnStatus value={c.status} /></h1>
        <div className="row">
          {d.data.links?.genie && <a className="btn" href={d.data.links.genie} target="_blank" rel="noreferrer">데이터 질문 화면 열기</a>}
          {d.data.links?.index && <a className="btn" href={d.data.links.index} target="_blank" rel="noreferrer">색인 화면 열기</a>}
          {d.data.can_edit && c.kind === 'genie' && c.resource_ref && <button className="btn primary" disabled={busy} onClick={publishAlone}>단독 에이전트로 게시</button>}
          {d.data.can_edit && <Link className="btn" to={`/data/combine?ids=${c.id}`}>에이전트에 붙이기</Link>}
        </div>
      </div>
      <p className="lead">{c.description || KIND_LABEL[c.kind]} · 과제 {d.data.project_key} · 이름 <span className="mono">{c.name}</span></p>
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      {c.config?.last_error && <div className="alert warn">마지막 작업 오류: {c.config.last_error}</div>}
      {c.status === 'indexing' && <div className="alert info">색인을 만들고 있습니다. 첫 색인은 약 25분 걸리고, 끝나면 이 화면이 저절로 바뀝니다.</div>}
      {jobRun && <JobProgress jobRunId={jobRun} label="작업 진행" onDone={() => refresh()} />}

      {c.kind === 'genie' && <GeniePanel c={c} canEdit={d.data.can_edit} busy={busy || !!running} act={act} />}
      {c.kind === 'search' && <SearchPanel c={c} detail={d.data} canEdit={d.data.can_edit} act={act} busy={busy || !!running} />}
      {c.kind === 'metric_view' && (
        <div className="card stack"><b>지표 정의</b><pre className="small mono">{c.config?.yaml}</pre>
          <span className="small">정형 데이터 블록을 만들 때 이 지표 정의를 고르면 데이터 질문 에이전트가 같은 계산식으로 답합니다.</span></div>
      )}
      {c.kind === 'terms' && (
        <table className="t"><thead><tr><th>용어</th><th>뜻</th><th>표 · 컬럼</th><th>관련</th></tr></thead>
          <tbody>{(c.config?.items || []).map((t: any, i: number) => (
            <tr key={i}><td><b>{t.term}</b>{t.synonyms?.length ? <span className="small muted"> ({t.synonyms.join(', ')})</span> : null}</td>
              <td className="small">{t.description}</td><td className="small mono">{[t.table, t.column].filter(Boolean).join(' · ')}</td>
              <td className="small">{(t.related || []).join(', ')}</td></tr>))}</tbody></table>
      )}
      {c.kind === 'external' && <div className="card"><span className="mono">{c.resource_ref}</span> — {c.description}</div>}

      <h2>작업 이력</h2>
      {!(d.data.runs || []).length && <p className="small muted">아직 실행한 작업이 없습니다.</p>}
      {(d.data.runs || []).map((r: any) => (
        <details key={r.id} className="card" open={r === d.data.runs[0]}>
          <summary className="row between"><span>{({ genie_build: '데이터 질문 에이전트 만들기', rag_ingest: '문서 수집', rag_refresh: '문서 갱신' } as any)[r.kind] || r.kind} · {fmtTime(r.started_at)}</span><ConnStatus value={r.status === 'succeeded' ? 'ready' : r.status === 'failed' ? 'failed' : 'building'} /></summary>
          <StepList steps={r.steps} />
          {r.result?.error && <div className="alert err small">{r.result.error}</div>}
        </details>
      ))}
      <h2>쓰는 에이전트</h2>
      {(d.data.used_by || []).length ? (
        <ul>{d.data.used_by.map((a: any) => <li key={a.id}><Link to={`/build/agents/${a.id}/spec`}>{a.display_name}</Link></li>)}</ul>
      ) : <p className="small muted">아직 이 블록을 붙인 에이전트가 없습니다.</p>}
      {d.data.can_edit && (
        <button className="btn ghost small" onClick={() => confirm('카탈로그에서 보관할까요? (데이터 질문 에이전트 · 색인은 남습니다)')
          && act(() => api(`/api/data/connections/${c.id}`, { method: 'DELETE' })).then(() => nav('/data'))}>보관</button>
      )}
    </>
  )
}

function GeniePanel({ c, canEdit, busy, act }: { c: Connection; canEdit: boolean; busy: boolean; act: (fn: () => Promise<any>) => Promise<any> }) {
  const g = c.config?.genie || {}
  const [q, setQ] = useState('')
  const [conv, setConv] = useState<string | null>(null)
  const [answers, setAnswers] = useState<any[]>([])
  const [asking, setAsking] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const [ins, setIns] = useState<string>(g.instructions || '')

  async function ask() {
    setAsking(true)
    setErr(null)
    try {
      const r = await api<any>(`/api/data/genie/${c.id}/ask`, { method: 'POST', json: { question: q, conversation_id: conv } })
      setConv(r.conversation_id)
      setAnswers([{ q, ...r }, ...answers])
      setQ('')
    } catch (e) {
      setErr(e)
    } finally {
      setAsking(false)
    }
  }
  return (
    <div className="grid cols-2">
      <div className="card stack">
        <b>시험 질문 (내 권한으로 조회)</b>
        <div className="row">
          <input style={{ flex: 1 }} value={q} placeholder={(g.sample_questions || [])[0] || '예약 건수가 가장 많은 여행지 3곳은?'} onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && q.trim() && !asking && ask()} />
          <button className="btn primary" disabled={!q.trim() || asking || !c.resource_ref} onClick={ask}>{asking ? '묻는 중…' : '묻기'}</button>
        </div>
        {conv && <button className="btn ghost small" onClick={() => setConv(null)}>새 대화로</button>}
        <ProblemAlert error={err} />
        {answers.map((a, i) => (
          <div key={i} className="msg bot small stack">
            <b>{a.q}</b>
            {a.text && <span>{a.text}</span>}
            {a.sql && <pre className="mono small">{a.sql}</pre>}
            {a.rows?.length ? (
              <table className="t"><thead><tr>{(a.columns || []).map((h: string) => <th key={h}>{h}</th>)}</tr></thead>
                <tbody>{a.rows.slice(0, 8).map((r: any[], j: number) => <tr key={j}>{r.map((v, k) => <td key={k}>{v}</td>)}</tr>)}</tbody></table>
            ) : null}
            <span className="muted">{a.status} · {a.seconds}초</span>
          </div>
        ))}
        {!!(c.config?.tests || []).length && (
          <>
            <b className="small">만들 때 돌린 시험</b>
            {c.config.tests.map((t: any, i: number) => <div key={i} className="small">{t.question} — {t.status} · {t.seconds}초</div>)}
          </>
        )}
      </div>
      <div className="card stack">
        <b>구성</b>
        <span className="small">표 · 지표 {(g.tables || []).length + (g.metric_views || []).length}개: <span className="mono">{[...(g.tables || []), ...(g.metric_views || [])].join(', ')}</span></span>
        <span className="small">예제 SQL {(g.examples || []).length}개 · 예시 질문 {(g.sample_questions || []).length}개 · 벤치마크 {(g.benchmarks || []).length}개</span>
        {!!(c.config?.dropped || []).length && <div className="alert warn small">실행되지 않아 뺀 예제: {c.config.dropped.map((x: any) => x.question).join(', ')}</div>}
        <label className="f">지시문<textarea rows={8} value={ins} disabled={!canEdit} onChange={(e) => setIns(e.target.value)} /></label>
        {canEdit && <button className="btn" disabled={busy} onClick={() => act(() => api(`/api/data/genie/${c.id}/rebuild`, { method: 'POST', json: { instructions: ins } }))}>지시문 반영 (같은 데이터 질문 에이전트 갱신)</button>}
      </div>
    </div>
  )
}

export function slugFrom(display: string, fallback: string) {
  return toSlug(display) || fallback
}
