import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { errorText } from '../../api/errors'
import { ProblemAlert, Skeleton } from '../../shared/ui'
import { ConnStatus, ProjectPicker, useProjectKey } from './common'
import { KIND_LABEL, type Connection, mergeFragment, toSlug } from './util'

type Row = { name: string; expr: string; comment?: string }

function RowsEditor({ rows, onChange, placeholder }: { rows: Row[]; onChange: (r: Row[]) => void; placeholder: [string, string] }) {
  return (
    <div className="stack">
      {rows.map((r, i) => (
        <div key={i} className="row">
          <input placeholder={placeholder[0]} value={r.name} onChange={(e) => onChange(rows.map((x, j) => j === i ? { ...x, name: e.target.value } : x))} />
          <input style={{ flex: 1 }} className="mono" placeholder={placeholder[1]} value={r.expr} onChange={(e) => onChange(rows.map((x, j) => j === i ? { ...x, expr: e.target.value } : x))} />
          <button className="btn ghost small" onClick={() => onChange(rows.filter((_, j) => j !== i))}>빼기</button>
        </div>
      ))}
      <button className="btn small" onClick={() => onChange([...rows, { name: '', expr: '' }])}>추가</button>
    </div>
  )
}

// ═══ DC-04 지표 정의 ═══════════════════════════════════════════════════════════════
export function MetricViewForm() {
  const [project, setProject] = useProjectKey()
  const [display, setDisplay] = useState('')
  const [source, setSource] = useState('samples.wanderbricks.bookings')
  const [comment, setComment] = useState('')
  const [dims, setDims] = useState<Row[]>([{ name: '예약 상태', expr: 'status' }, { name: '체크인 월', expr: "DATE_TRUNC('MONTH', check_in)" }])
  const [meas, setMeas] = useState<Row[]>([{ name: '예약 수', expr: 'COUNT(1)' }, { name: '매출', expr: 'SUM(total_amount)' }])
  const [out, setOut] = useState<any>(null)
  const [err, setErr] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  async function go(preview_only: boolean) {
    setBusy(true)
    setErr(null)
    try {
      setOut(await api('/api/data/metric-views', { method: 'POST', json: { project, name: toSlug(display), display_name: display, source, comment,
        dimensions: dims.filter((d) => d.name && d.expr), measures: meas.filter((m) => m.name && m.expr), preview_only } }))
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › 지표 정의</div>
      <h1>지표 정의</h1>
      <p className="lead">"매출", "예약 수" 같은 지표의 계산식을 한곳에 정해 둡니다. 정형 데이터 블록이 이 정의를 쓰면 누가 물어도 같은 식으로 계산합니다.</p>
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      <div className="grid cols-2">
        <div className="card stack">
          <ProjectPicker value={project} onChange={setProject} />
          <label className="f">이름<input value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예약 지표" /></label>
          <span className="small muted">영문 이름: <span className="mono">{toSlug(display) || '—'}</span> → 과제 스키마에 만들어집니다</span>
          <label className="f">원천 표<input className="mono" value={source} onChange={(e) => setSource(e.target.value)} /></label>
          <label className="f">설명<input value={comment} onChange={(e) => setComment(e.target.value)} /></label>
          <b>지표 (이름 · 계산식)</b><RowsEditor rows={meas} onChange={setMeas} placeholder={['매출', 'SUM(total_amount)']} />
          <b>차원 (나눠 볼 기준)</b><RowsEditor rows={dims} onChange={setDims} placeholder={['도시', 'city']} />
          <div className="row">
            <button className="btn" disabled={busy || !project || toSlug(display).length < 3} onClick={() => go(true)}>정의 미리 보기</button>
            <button className="btn primary" disabled={busy || !project || toSlug(display).length < 3} onClick={() => go(false)}>만들기 · 결과 확인</button>
          </div>
        </div>
        <div className="card stack">
          {out?.yaml && <><b>정의</b><pre className="mono small">{out.yaml}</pre></>}
          {out?.preview && (
            <><b>미리 계산 결과</b>
              <table className="t"><tbody>{out.preview.slice(0, 15).map((r: any[], i: number) => <tr key={i}>{r.map((v, j) => <td key={j} className="small">{v}</td>)}</tr>)}</tbody></table>
              <div className="row"><Link className="btn" to={`/data/${out.connection.id}`}>블록 보기</Link><a className="btn ghost" href={out.link} target="_blank" rel="noreferrer">카탈로그에서 보기</a></div></>
          )}
        </div>
      </div>
    </>
  )
}

// ═══ DC-05 업무 용어 · 온톨로지 ═════════════════════════════════════════════════════
type Term = { term: string; description: string; synonyms: string; table: string; column: string; related: string }

export function TermsForm() {
  const [project, setProject] = useProjectKey()
  const existing = useQuery({ queryKey: ['data', 'connections', 'terms', project], enabled: !!project,
    queryFn: () => api<any>(`/api/data/connections?project=${project}&kind=terms`) })
  const [rows, setRows] = useState<Term[]>([{ term: '객단가', description: '예약 1건당 평균 결제 금액 (취소 제외)', synonyms: '평균 결제액', table: '', column: '', related: '매출, 예약 수' }])
  const [out, setOut] = useState<any>(null)
  const [err, setErr] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const set = (i: number, k: keyof Term, v: string) => setRows(rows.map((r, j) => j === i ? { ...r, [k]: v } : r))
  const loaded = existing.data?.items?.[0]
  async function save(apply: boolean) {
    setBusy(true)
    setErr(null)
    try {
      setOut(await api('/api/data/terms', { method: 'POST', json: { project, apply, items: rows.filter((r) => r.term.trim()).map((r) => ({
        term: r.term, description: r.description, table: r.table || null, column: r.column || null,
        synonyms: r.synonyms.split(',').map((s) => s.trim()).filter(Boolean), related: r.related.split(',').map((s) => s.trim()).filter(Boolean) })) } }))
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › 업무 용어</div>
      <h1>업무 용어 · 관계</h1>
      <p className="lead">사내에서 쓰는 말과 그 뜻, 같은 말, 관련 용어를 적어 둡니다. 표 · 컬럼을 함께 적으면 그 컬럼의 설명과 태그로 들어가서,
        데이터 질문 에이전트가 "객단가" 같은 말을 알아듣습니다. 회사 전체 용어 · 관계 지도는 온톨로지 화면에서 관리합니다.</p>
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      <div className="row"><ProjectPicker value={project} onChange={setProject} />
        {loaded && <button className="btn ghost small" onClick={() => setRows((loaded.config?.items || []).map((t: any) => ({ term: t.term, description: t.description,
          synonyms: (t.synonyms || []).join(', '), table: t.table || '', column: t.column || '', related: (t.related || []).join(', ') })))}>저장된 용어 불러오기</button>}
        {out?.ontology_link && <a className="btn ghost small" href={out.ontology_link} target="_blank" rel="noreferrer">온톨로지 열기</a>}</div>
      <table className="t">
        <thead><tr><th>용어</th><th>뜻</th><th>같은 말 (쉼표)</th><th>표 (전체 이름)</th><th>컬럼</th><th>관련 용어</th><th /></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>
            {(['term', 'description', 'synonyms', 'table', 'column', 'related'] as const).map((k) => (
              <td key={k}><input className={k === 'table' || k === 'column' ? 'mono' : ''} value={r[k]} onChange={(e) => set(i, k, e.target.value)} /></td>
            ))}
            <td><button className="btn ghost small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>빼기</button></td>
          </tr>
        ))}</tbody>
      </table>
      <div className="row">
        <button className="btn small" onClick={() => setRows([...rows, { term: '', description: '', synonyms: '', table: '', column: '', related: '' }])}>용어 추가</button>
        <button className="btn" disabled={busy || !project} onClick={() => save(false)}>용어집만 저장</button>
        <button className="btn primary" disabled={busy || !project} onClick={() => save(true)}>저장하고 표 설명 · 태그에 반영</button>
      </div>
      {out?.applied && (
        <div className="card stack small">
          <b>반영 결과</b>
          {out.applied.length === 0 && <span className="muted">표 · 컬럼을 적은 용어가 없어 용어집만 저장했습니다.</span>}
          {out.applied.map((a: any, i: number) => <span key={i}>{a.ok ? '반영' : '실패'} · {a.term} {a.error ? `— ${a.error}` : ''}</span>)}
        </div>
      )}
    </>
  )
}

// ═══ DC-09 외부 원천 ═════════════════════════════════════════════════════════════
export function ExternalPage() {
  const [project, setProject] = useProjectKey()
  const q = useQuery({ queryKey: ['data', 'external'], queryFn: () => api<any>('/api/data/external') })
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<unknown>(null)
  async function register(kind: string, ref: string, display: string) {
    setErr(null)
    try {
      await api('/api/data/external', { method: 'POST', json: { project, kind, ref, name: toSlug(display).slice(0, 40) || `ext_${Date.now() % 10000}`, display_name: display } })
      setMsg(`${display} 를 연결 카탈로그에 등록했습니다`)
    } catch (e) {
      setErr(e)
    }
  }
  const d = q.data
  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › 외부 원천</div>
      <h1>외부 원천</h1>
      <p className="lead">사내 다른 시스템의 데이터를 잇습니다. SharePoint · Confluence 같은 시스템은 MCP 커넥터로 질문한 사람 본인 자격으로 읽고(도구로 붙임),
        외부 DB 는 페더레이션 표로 정형 데이터 연결에 쓰며, 이미 만든 검색 색인은 문서 블록으로 가져옵니다.</p>
      <div className="row"><ProjectPicker value={project} onChange={setProject} />
        {d?.links && <><a className="btn ghost small" href={d.links.connections} target="_blank" rel="noreferrer">연결 관리 화면</a>
          <a className="btn ghost small" href={d.links.marketplace_mcp} target="_blank" rel="noreferrer">MCP 커넥터 찾기</a></>}</div>
      {msg && <div className="alert ok">{msg}</div>}
      <ProblemAlert error={q.error || err} />
      {q.isLoading && <Skeleton />}
      {d && (
        <div className="grid cols-3">
          <div className="card stack"><b>연결 (MCP 커넥터 · 외부 DB)</b>
            {Array.isArray(d.connections) ? d.connections.map((c: any) => (
              <div key={c.name} className="row between small"><span>{c.name} <span className="muted">{c.type}</span></span>
                <button className="btn ghost small" disabled={!project} onClick={() => register(c.type === 'HTTP' ? 'mcp' : 'federated', c.name, c.name)}>등록</button></div>
            )) : <span className="small muted">{d.connections?.error}</span>}
            <span className="small muted">MCP 커넥터는 "도구" 메뉴에서 에이전트에 붙입니다.</span>
          </div>
          <div className="card stack"><b>카탈로그 (페더레이션 포함)</b>
            {Array.isArray(d.catalogs) ? d.catalogs.slice(0, 30).map((c: any) => <span key={c.name} className="small mono">{c.name}</span>) : <span className="small muted">{d.catalogs?.error}</span>}
            <Link className="small" to="/data/new/genie">이 카탈로그의 표로 정형 데이터 연결 만들기</Link>
          </div>
          <div className="card stack"><b>기존 검색 색인</b>
            {Array.isArray(d.indexes) ? d.indexes.map((i: any) => (
              <div key={i.name} className="row between small"><span className="mono">{i.name}</span>
                <button className="btn ghost small" disabled={!project} onClick={() => register('index', i.name, i.name.split('.').pop())}>문서 블록으로</button></div>
            )) : <span className="small muted">{d.indexes?.error}</span>}
          </div>
        </div>
      )}
    </>
  )
}

// ═══ 결합 프리셋 (정형 + 문서) ═══════════════════════════════════════════════════════
export function CombinePage() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const [project, setProject] = useProjectKey()
  const conns = useQuery({ queryKey: ['data', 'connections', 'combine', project], enabled: !!project,
    queryFn: () => api<any>(`/api/data/connections?project=${project}`) })
  const agents = useQuery({ queryKey: ['builder', 'agents', project], enabled: !!project, queryFn: () => api<any>(`/api/builder/agents?project=${project}`) })
  const [ids, setIds] = useState<string[]>((sp.get('ids') || '').split(',').filter(Boolean))
  const [frag, setFrag] = useState<any>(null)
  const [agent, setAgent] = useState('')
  const [err, setErr] = useState<unknown>(null)
  const usable: Connection[] = (conns.data?.items || []).filter((c: Connection) => ['genie', 'search'].includes(c.kind) && ['ready', 'indexing'].includes(c.status))
  async function build() {
    setErr(null)
    try {
      setFrag(await api('/api/data/presets/combined', { method: 'POST', json: { connections: ids } }))
    } catch (e) {
      setErr(e)
    }
  }
  async function apply() {
    setErr(null)
    try {
      const a = await api<any>(`/api/builder/agents/${agent}`)
      const spec = mergeFragment(a.agent.draft_spec, frag)
      const r = await api<any>(`/api/builder/agents/${agent}/draft`, { method: 'PUT', json: { spec } })
      if (r.validation && !r.validation.ok) throw new Error(r.validation.errors.map((e: any) => e.message).join(' / '))
      nav(`/build/agents/${agent}/spec`)
    } catch (e) {
      setErr(e)
    }
  }
  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › 정형 + 문서 결합</div>
      <h1>정형 + 문서 결합</h1>
      <p className="lead">표 데이터 블록과 문서 블록을 한 에이전트에 함께 붙입니다. 에이전트는 숫자 질문은 표에서, 규정 질문은 문서에서 근거를 찾고,
        섞인 질문은 둘 다 써서 답합니다. 붙인 뒤 빌더에서 지시문을 다듬고 게시하세요.</p>
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      <div className="row"><ProjectPicker value={project} onChange={setProject} /></div>
      <div className="card stack">
        <b>붙일 블록</b>
        {usable.map((c) => (
          <label key={c.id} className="row small"><input type="checkbox" checked={ids.includes(c.id)} onChange={(e) => setIds(e.target.checked ? [...ids, c.id] : ids.filter((x) => x !== c.id))} />
            {KIND_LABEL[c.kind]} · {c.display_name} <ConnStatus value={c.status} /></label>
        ))}
        {!usable.length && <span className="small muted">사용 가능한 정형 · 문서 블록이 없습니다.</span>}
        <button className="btn" disabled={!ids.length} onClick={build}>에이전트 설정 조각 만들기</button>
      </div>
      {frag && (
        <div className="grid cols-2">
          <div className="card stack"><b>붙는 내용</b>
            <span className="small">도구: {frag.tools.map((t: any) => t.id).join(', ') || '없음'}</span>
            <span className="small">문서 검색: {frag.knowledge.map((k: any) => k.block.split('.').pop()).join(', ') || '없음'}</span>
            <b className="small">지시문에 더해지는 규칙</b><pre className="small">{frag.instructions_hint}</pre>
          </div>
          <div className="card stack"><b>어느 에이전트에 붙일까요?</b>
            <select className="in" value={agent} onChange={(e) => setAgent(e.target.value)}>
              <option value="">에이전트 선택</option>
              {(agents.data?.items || []).map((a: any) => <option key={a.id} value={a.id}>{a.display_name} ({a.name})</option>)}
            </select>
            <button className="btn primary" disabled={!agent} onClick={apply}>초안에 붙이고 빌더로</button>
            <Link className="small" to="/build">새 에이전트를 먼저 만들기</Link>
          </div>
        </div>
      )}
    </>
  )
}
