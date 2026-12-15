import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { errorText } from '../../api/errors'
import { JobProgress, ProblemAlert } from '../../shared/ui'
import { ProjectPicker, Steps, useProjectKey } from './common'
import { CHUNKING_LABEL, type Connection, parseFolderGroups, toSlug } from './util'

const MAX_SOURCES = 50

// ═══ DC-03 정형 데이터 → Genie Agent ═══════════════════════════════════════════════
export function GenieWizard() {
  const [project, setProject] = useProjectKey()
  const [step, setStep] = useState(0)
  const [catalog, setCatalog] = useState('samples')
  const [schema, setSchema] = useState('wanderbricks')
  const [picked, setPicked] = useState<string[]>([])
  const [typed, setTyped] = useState('')
  const [draft, setDraft] = useState<any>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const [display, setDisplay] = useState('')
  const [created, setCreated] = useState<{ id: string; job_run: string } | null>(null)
  const nav = useNavigate()
  const tables = useQuery({ queryKey: ['data', 'tables', catalog, schema], enabled: !!catalog && !!schema,
    queryFn: () => api<any>(`/api/data/sources/tables?catalog=${encodeURIComponent(catalog)}&schema=${encodeURIComponent(schema)}`) })
  const terms = useQuery({ queryKey: ['data', 'connections', 'terms', project], enabled: !!project,
    queryFn: () => api<any>(`/api/data/connections?project=${project}&kind=terms`) })
  const all = Array.from(new Set([...picked, ...typed.split(/[\s,]+/).filter((t) => t.split('.').length === 3)]))
  const termsBlock = terms.data?.items?.[0]?.id

  async function makeDraft() {
    setBusy(true)
    setErr(null)
    try {
      const r = await api<any>('/api/data/genie/draft', { method: 'POST', json: { project, tables: all, terms_block: termsBlock } })
      setDraft(r.draft)
      setStep(2)
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  async function create() {
    setBusy(true)
    setErr(null)
    try {
      const tbl = all.filter((t) => !(tables.data?.items || []).some((x: any) => x.name === t && x.is_metric_view))
      const mvs = all.filter((t) => (tables.data?.items || []).some((x: any) => x.name === t && x.is_metric_view))
      const r = await api<any>('/api/data/genie', { method: 'POST', json: {
        project, name: toSlug(display) || `genie_${Date.now() % 100000}`, display_name: display, description: draft.instructions.slice(0, 200),
        tables: tbl, metric_views: mvs, ...draft, terms_block: termsBlock } })
      setCreated({ id: r.connection.id, job_run: r.job_run })
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  const setEx = (i: number, k: string, v: string) => setDraft({ ...draft, examples: draft.examples.map((e: any, j: number) => j === i ? { ...e, [k]: v } : e) })

  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › 정형 데이터</div>
      <h1>정형 데이터 연결</h1>
      <p className="lead">고른 표로 데이터 질문에 답하는 블록을 만듭니다. 지시문과 예제 SQL 은 AI 가 초안을 쓰고, 사람이 고친 뒤 등록하면
        데이터 질문 에이전트가 만들어지고 과제 그룹에 권한이 걸립니다. 질문한 사람에게 권한이 없는 표는 답에 쓰이지 않습니다.</p>
      <Steps labels={['과제 · 표', '확인', '지시문 · 예제', '등록 · 시험']} at={step} onPick={(i) => i < step && setStep(i)} />
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      {step === 0 && (
        <div className="card stack">
          <div className="row"><ProjectPicker value={project} onChange={setProject} />
            <input value={catalog} onChange={(e) => setCatalog(e.target.value)} placeholder="카탈로그" />
            <input value={schema} onChange={(e) => setSchema(e.target.value)} placeholder="스키마" /></div>
          <ProblemAlert error={tables.error} />
          <div className="grid cols-3">
            {(tables.data?.items || []).map((t: any) => (
              <label key={t.name} className="row small">
                <input type="checkbox" checked={picked.includes(t.name)} disabled={!picked.includes(t.name) && all.length >= MAX_SOURCES}
                  onChange={(e) => setPicked(e.target.checked ? [...picked, t.name] : picked.filter((x) => x !== t.name))} />
                <span className="mono">{t.name.split('.').pop()}</span>{t.is_metric_view && <span className="badge info">지표</span>}
              </label>
            ))}
          </div>
          <label className="f">다른 스키마의 표 (전체 이름, 쉼표로)<input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="카탈로그.스키마.표" /></label>
          <span className="small">{all.length} / {MAX_SOURCES}개 선택</span>
          <button className="btn primary" disabled={!project || !all.length} onClick={() => setStep(1)}>다음</button>
        </div>
      )}
      {step === 1 && (
        <div className="card stack">
          <b>선택한 표 {all.length}개</b>
          <span className="mono small">{all.join(', ')}</span>
          {termsBlock ? <span className="small">업무 용어 블록의 뜻 · 같은 말을 초안과 컬럼 설명에 함께 씁니다.</span>
            : <span className="small muted">업무 용어가 있으면 <Link to="/data/new/terms">업무 용어</Link>를 먼저 등록하세요 (선택).</span>}
          <span className="small">다음 단계에서 과제 모델이 표 구조를 읽고 지시문 · 예제 SQL · 예시 질문 · 벤치마크 초안을 씁니다 (내 권한으로 표 구조 조회).</span>
          <button className="btn primary" disabled={busy} onClick={makeDraft}>{busy ? '초안 쓰는 중… (20~60초)' : 'AI 초안 만들기'}</button>
          <button className="btn ghost small" onClick={() => { setDraft({ instructions: '', examples: [], sample_questions: [], benchmarks: [], column_descriptions: {} }); setStep(2) }}>초안 없이 직접 쓰기</button>
        </div>
      )}
      {step === 2 && draft && (
        <div className="stack">
          <label className="f">지시문<textarea rows={7} value={draft.instructions} onChange={(e) => setDraft({ ...draft, instructions: e.target.value })} /></label>
          <b>예제 SQL (등록할 때 웨어하우스에서 실행 가능 여부를 점검하고, 안 되는 것은 뺍니다)</b>
          {draft.examples.map((e: any, i: number) => (
            <div key={i} className="card stack">
              <div className="row"><input style={{ flex: 1 }} value={e.question} onChange={(ev) => setEx(i, 'question', ev.target.value)} />
                <button className="btn ghost small" onClick={() => setDraft({ ...draft, examples: draft.examples.filter((_: any, j: number) => j !== i) })}>빼기</button></div>
              <textarea rows={3} className="mono small" value={e.sql} onChange={(ev) => setEx(i, 'sql', ev.target.value)} />
            </div>
          ))}
          <button className="btn small" onClick={() => setDraft({ ...draft, examples: [...draft.examples, { question: '', sql: '' }] })}>예제 추가</button>
          <label className="f">예시 질문 (한 줄에 하나)<textarea rows={3} value={draft.sample_questions.join('\n')} onChange={(e) => setDraft({ ...draft, sample_questions: e.target.value.split('\n').filter(Boolean) })} /></label>
          <span className="small muted">벤치마크 {draft.benchmarks.length}개 · 컬럼 설명 {Object.keys(draft.column_descriptions || {}).length}개 표</span>
          <button className="btn primary" onClick={() => setStep(3)}>다음</button>
        </div>
      )}
      {step === 3 && draft && (
        <div className="card stack">
          <label className="f">블록 이름 (화면 표시)<input value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="숙박 예약 데이터" /></label>
          <span className="small muted">영문 이름: <span className="mono">{toSlug(display) || '—'}</span> (영문으로 쓰면 그대로 씁니다)</span>
          <span className="small">권한: 과제 사용자 그룹 = 질문 가능, 개발자 그룹 = 편집 가능</span>
          {!created && <button className="btn primary" disabled={busy || toSlug(display).length < 3} onClick={create}>블록으로 등록 (데이터 질문 에이전트 만들기)</button>}
          {created && <JobProgress jobRunId={created.job_run} label="데이터 질문 에이전트 만들기 · 권한 · 시험 질문" onDone={() => nav(`/data/${created.id}`)} />}
        </div>
      )}
    </>
  )
}

// ═══ DC-06 문서 연결 마법사 ═════════════════════════════════════════════════════════
const DOC_STEPS = ['원천', '파싱', '청킹', '메타', '색인', '갱신', '권한', '평가셋']

export function DocsWizard() {
  const [project, setProject] = useProjectKey()
  const [step, setStep] = useState(0)
  const [path, setPath] = useState('')
  const [source, setSource] = useState('')
  const [figures, setFigures] = useState(true)
  const [pages, setPages] = useState(false)
  const [chunking, setChunking] = useState('semantic')
  const [meta, setMeta] = useState('department=주관 부서\neffective_date=시행일 (YYYY-MM-DD)')
  const [cron, setCron] = useState('0 0 3 * * ?')
  const [groups, setGroups] = useState('')
  const [extra, setExtra] = useState('')
  const [evalN, setEvalN] = useState(30)
  const [display, setDisplay] = useState('')
  const [err, setErr] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState<{ id: string; job_run: string } | null>(null)
  const [upFolder, setUpFolder] = useState('uploads')
  const nav = useNavigate()
  const browse = useQuery({ queryKey: ['data', 'vol', project, path], enabled: !!project,
    queryFn: () => api<any>(`/api/data/sources/volumes?project=${project}${path ? `&path=${encodeURIComponent(path)}` : ''}`) })
  const items = browse.data?.items || []
  const folders = items.filter((i: any) => i.is_dir)
  const files = items.filter((i: any) => !i.is_dir)

  async function upload(fl: FileList | null) {
    if (!fl?.length) return
    setBusy(true)
    setErr(null)
    try {
      const fd = new FormData()
      fd.set('project', project)
      fd.set('folder', upFolder)
      Array.from(fl).forEach((f) => fd.append('files', f))
      const r = await fetch('/api/data/sources/upload', { method: 'POST', body: fd, credentials: 'same-origin' })
      const body = await r.json()
      if (!r.ok) throw new Error(body.detail || body.title)
      setSource(body.folder)
      setPath(body.folder)
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  async function create() {
    setBusy(true)
    setErr(null)
    try {
      const meta_fields = meta.split('\n').filter((l) => l.includes('=')).map((l) => {
        const [n, ...d] = l.split('=')
        return { name: n.trim(), description: d.join('=').trim() }
      })
      const r = await api<any>('/api/data/documents', { method: 'POST', json: {
        project, name: toSlug(display), display_name: display, source, parse_figures: figures, page_images: pages, chunking,
        meta_fields, schedule: cron || null, folder_groups: parseFolderGroups(groups),
        extra_groups: extra.split(',').map((s) => s.trim()).filter(Boolean), evalset_n: evalN } })
      setCreated({ id: r.connection.id, job_run: r.job_run })
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  const subfolders = source ? folders.filter(() => path === source).map((f: any) => f.name) : []

  return (
    <>
      <div className="crumb"><Link to="/data">데이터 연결</Link> › 문서</div>
      <h1>문서 연결</h1>
      <p className="lead">문서 폴더를 검색할 수 있는 블록으로 만듭니다. 문서를 읽어 조각으로 나누고, 뜻과 낱말로 함께 찾는 색인(하이브리드 검색)을 만든 뒤,
        문서마다 볼 수 있는 그룹을 붙입니다. 첫 색인은 약 25분 걸립니다.</p>
      <Steps labels={DOC_STEPS} at={step} onPick={(i) => i < step && setStep(i)} />
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      <div className="grid cols-2">
        <div className="card stack">
          {step === 0 && (
            <>
              <b>어떤 문서를 연결할까요?</b>
              <ProjectPicker value={project} onChange={(k) => { setProject(k); setPath(''); setSource('') }} />
              <ProblemAlert error={browse.error} />
              <div className="row small"><button className="btn ghost small" onClick={() => setPath(path.split('/').slice(0, -1).join('/').length > 9 ? path.split('/').slice(0, -1).join('/') : '')}>위로</button>
                <span className="mono">{path || '과제 볼륨'}</span></div>
              {folders.map((f: any) => <button key={f.path} className="btn ghost small" style={{ justifyContent: 'flex-start' }} onClick={() => setPath(f.path)}>폴더 · {f.name}</button>)}
              {files.slice(0, 20).map((f: any) => <span key={f.path} className="small muted">{f.name} · {Math.round(f.size / 1024)}KB</span>)}
              {path && path.split('/').length >= 5 && <button className="btn" onClick={() => setSource(path)}>이 폴더 사용</button>}
              <div className="row small"><span>또는 파일 올리기 → knowledge/</span><input style={{ width: 120 }} value={upFolder} onChange={(e) => setUpFolder(e.target.value)} />
                <input type="file" multiple accept=".pdf,.doc,.docx,.ppt,.pptx,.png,.jpg,.jpeg" onChange={(e) => upload(e.target.files)} disabled={!project || busy} /></div>
            </>
          )}
          {step === 1 && (
            <>
              <b>문서 읽기 (파싱)</b>
              <label className="row"><input type="checkbox" checked={figures} onChange={(e) => setFigures(e.target.checked)} /> 그림 · 표 설명 만들기 — 그림 속 내용도 검색되게 (비용 늘어남)</label>
              <label className="row"><input type="checkbox" checked={pages} onChange={(e) => setPages(e.target.checked)} /> 페이지 이미지 저장 — 답에 원본 페이지를 함께 보여 줄 때</label>
              <span className="small muted">PDF · 워드 · 파워포인트 · 이미지, 문서당 500쪽 · 100MB 까지. 한글 문서(HWP)는 PDF 로 바꿔 올리세요.</span>
            </>
          )}
          {step === 2 && (
            <>
              <b>조각 나누기 (청킹)</b>
              {Object.entries(CHUNKING_LABEL).map(([k, v]) => <label key={k} className="row"><input type="radio" checked={chunking === k} onChange={() => setChunking(k)} /> {v}</label>)}
              <span className="small muted">의미 단위는 제목 · 절 · 표를 경계로 나누고 문서 제목 · 절 이름을 조각에 덧붙입니다. 고정 크기는 비교 실험용입니다.</span>
            </>
          )}
          {step === 3 && (
            <>
              <b>조각마다 뽑을 정보 (메타데이터)</b>
              <label className="f">한 줄에 하나: 영문이름=설명<textarea rows={5} className="mono" value={meta} onChange={(e) => setMeta(e.target.value)} /></label>
              <span className="small muted">문서 코드(HR-WK-010 같은 모양)와 문서 제목은 항상 뽑습니다. 여기 적은 정보는 검색 필터로 쓸 수 있습니다.</span>
            </>
          )}
          {step === 4 && (
            <>
              <b>색인</b>
              <span className="small">임베딩: 다국어 모델(Qwen3-Embedding, 한국어 지원) · 색인: 하이브리드(뜻 + 낱말)</span>
              <span className="small">색인 서버는 플랫폼 공용 서버를 씁니다.</span>
            </>
          )}
          {step === 5 && (
            <>
              <b>갱신 일정</b>
              <label className="row"><input type="radio" checked={cron === '0 0 3 * * ?'} onChange={() => setCron('0 0 3 * * ?')} /> 매일 새벽 3시 (바뀐 파일만)</label>
              <label className="row"><input type="radio" checked={cron === '0 0 * * * ?'} onChange={() => setCron('0 0 * * * ?')} /> 매시 정각</label>
              <label className="row"><input type="radio" checked={!cron} onChange={() => setCron('')} /> 수동으로만</label>
            </>
          )}
          {step === 6 && (
            <>
              <b>누가 어떤 문서를 볼 수 있게 할까요?</b>
              <div className="alert info small">허용 그룹 필터 — 문서마다 볼 수 있는 그룹을 저장하고, 질문한 사람의 그룹으로 걸러 검색합니다. 끌 수 없고, 에이전트가 바꿀 수 없습니다.</div>
              <span className="small">모든 문서 기본: 과제 사용자 그룹 <span className="mono">agt-{project}-users</span></span>
              <label className="f">기본에 더할 그룹 (쉼표로)<input value={extra} onChange={(e) => setExtra(e.target.value)} /></label>
              <label className="f">폴더별 그룹 (한 줄에 하나: 폴더=그룹,그룹 — 적은 폴더는 기본 대신 이 그룹만)
                <textarea rows={4} className="mono" value={groups} onChange={(e) => setGroups(e.target.value)} placeholder={subfolders.map((f: string) => `${f}=`).join('\n') || 'hr=agt-…-developers'} /></label>
            </>
          )}
          {step === 7 && (
            <>
              <b>평가셋</b>
              <label className="f">문서로 시험 질문 자동 만들기<input type="number" min={0} max={100} value={evalN} onChange={(e) => setEvalN(+e.target.value)} /></label>
              <span className="small muted">만든 질문은 블록 화면의 "평가셋"에서 사람이 확인합니다. 검색 옵션 비교에 씁니다.</span>
              <label className="f">블록 이름 (화면 표시)<input value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="사내 규정" /></label>
              <span className="small muted">영문 이름: <span className="mono">{toSlug(display) || '—'}</span></span>
              {!created && <button className="btn primary" disabled={busy || !source || toSlug(display).length < 3} onClick={create}>수집 시작</button>}
              {created && <JobProgress jobRunId={created.job_run} label="문서 수집 (파싱 · 청킹 · 권한 · 색인 · 평가셋)" onDone={() => nav(`/data/${created.id}`)} />}
            </>
          )}
          <div className="row">
            {step > 0 && <button className="btn" onClick={() => setStep(step - 1)}>이전</button>}
            {step < 7 && <button className="btn primary" disabled={step === 0 && !source} onClick={() => setStep(step + 1)}>다음: {DOC_STEPS[step + 1]}</button>}
          </div>
        </div>
        <div className="card stack small">
          <b>요약</b>
          <span>원천: <span className="mono">{source || '—'}</span></span>
          <span>파싱: 그림 설명 {figures ? '켬' : '끔'} · 페이지 이미지 {pages ? '켬' : '끔'}</span>
          <span>청킹: {CHUNKING_LABEL[chunking]}</span>
          <span>메타: {meta.split('\n').filter((l) => l.includes('=')).map((l) => l.split('=')[0]).join(', ') || '없음'}</span>
          <span>검색: 하이브리드 · 코드 정확 일치 · 리랭커 끔 (비교 후 바꿀 수 있음)</span>
          <span>갱신: {cron || '수동'}</span>
          <span>권한: 기본 agt-{project || '…'}-users{groups.trim() ? ` · 폴더별 ${Object.keys(parseFolderGroups(groups)).length}개` : ''}</span>
          <span>평가셋: {evalN}문항</span>
          <span className="muted">첫 수집 · 색인은 약 25분 걸립니다 (문서 수에 따라 다름).</span>
        </div>
      </div>
    </>
  )
}

export type { Connection }
