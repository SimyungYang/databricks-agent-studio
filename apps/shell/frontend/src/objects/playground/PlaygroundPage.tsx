// 플레이그라운드 — 모델 · 지시문 · 도구를 바로 바꿔 시험, 모델 나란히 비교, 코드 받기 (ui-plan-v2 5.16).
// Starts empty (no prefilled prompt · tools). Everything runs as the signed-in user (Unity Gateway · MCP).
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { errorText } from '../../api/errors'
import { useProject } from '../../shared/store'
import { useWho } from '../../shared/role'
import { Badge, Button, Details, Drawer, EmptyState, ErrorState, Field, Icon, Loading, Note, PageHead, toast } from '../../shared/kit'
import { pgApi, type Example } from './api'
import { CodeDialog } from './CodeDialog'
import { MakeAgentDialog } from './MakeAgentDialog'
import { api } from '../../api/client'
import { ToolsDialog } from './ToolsDialog'
import {
  addTool, allTools, budgetLine, canSend, type CostSummary, chatBody, EMPTY_SETTINGS, exportBody, fmtSec, history, MAX_COMPARE, nextCompareModel, paneReducer,
  expiryText, fmtSize, mdBlocks, paneSession, paneStats, readable, WS_STATE, removeTool, toolChipLabel, toolShort, type ModelItem, type Pane, type PaneEvent, type Settings, type ToolStep,
} from './logic'
import './playground.css'

const newSession = () => (globalThis.crypto?.randomUUID?.() || `pg-${Date.now()}`)

function sourceOf(path: string): string {
  if (path.startsWith('/ai-gateway/mcp-services/system.ai.')) return 'managed'
  if (path.startsWith('/ai-gateway/mcp-services/')) return 'mcp_service'
  if (path.startsWith('/api/2.0/mcp/functions/')) return 'functions'
  if (path.startsWith('/api/2.0/mcp/vector-search/')) return 'search'
  if (path.startsWith('/api/2.0/mcp/genie/')) return 'genie'
  if (path.startsWith('/api/2.0/mcp/external/')) return 'connection'
  if (path.startsWith('/ai-gateway/skills/')) return 'skills'
  return 'app'
}

export function PlaygroundPage() {
  const who = useWho()
  const stored = useProject()
  const projects = useMemo(() => (who.me?.projects || []).filter((p) => p.status === 'active' && who.builderOf(p.key)), [who])
  const [s, setS] = useState<Settings>(EMPTY_SETTINGS)
  const [panes, setPanes] = useState<Pane[]>([{ model: '', turns: [] }])
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const [codeOpen, setCodeOpen] = useState(false)
  const [makeOpen, setMakeOpen] = useState(false)
  const [uploading, setUploading] = useState(false)
  const session = useRef(newSession())
  const qc = useQueryClient()
  const [wsPane, setWsPane] = useState<number | null>(null)
  const aborts = useRef<AbortController[]>([])

  // project: remembered one if I can build there, else the first
  useEffect(() => {
    if (s.project || !projects.length) return
    const k = projects.find((p) => p.key === stored.key)?.key || projects[0].key
    setS((v) => ({ ...v, project: k }))
  }, [projects, s.project, stored.key])

  const cost = useQuery({ queryKey: ['pg-cost', s.project], enabled: !!s.project, staleTime: 10 * 60_000, retry: false,
    queryFn: () => api<CostSummary>(`/api/console/projects/${encodeURIComponent(s.project!)}/costs?days=30`) })
  const models = useQuery({ queryKey: ['pg-models', s.project], queryFn: () => pgApi.models(s.project!), enabled: !!s.project, staleTime: 10 * 60_000 })
  const examples = useQuery({ queryKey: ['pg-examples'], queryFn: pgApi.examples, staleTime: 60 * 60_000 })
  const items = models.data?.items || []
  const byName = (n?: string | null) => items.find((m) => m.name === n)
  useEffect(() => {
    if (!items.length) return
    const first = items.find((m) => m.default)?.name || items[0].name
    setS((v) => (v.model && byName(v.model) ? v : { ...v, model: first, params: {} }))
    setPanes((ps) => ps.map((p, i) => (p.model && byName(p.model) ? p : { ...p, model: i === 0 ? first : nextCompareModel(items, ps.map((x) => x.model)) || first })))
  }, [models.data]) // eslint-disable-line react-hooks/exhaustive-deps

  const model = byName(s.model)
  const dispatch = (i: number, e: PaneEvent) => setPanes((ps) => ps.map((p, k) => (k === i ? paneReducer(p, e) : p)))
  const compare = panes.length > 1

  function setModel(name: string) {
    setS((v) => ({ ...v, model: name, params: {} }))
    setPanes((ps) => ps.map((p, i) => (i === 0 ? { ...p, model: name } : p)))
  }

  async function send(q: string) {
    const block = canSend(s)
    if (block || !q.trim() || busy) return
    setText('')
    setBusy(true)
    aborts.current = panes.map(() => new AbortController())
    await Promise.all(panes.map(async (p, i) => {
      const m = byName(p.model) || model
      dispatch(i, { t: 'ask', question: q })
      try {
        await pgApi.chat(chatBody({ ...s, model: m?.name || s.model }, m, history(p, q), paneSession(session.current, i)),
          (event, data) => dispatch(i, { t: 'sse', event, data }), aborts.current[i].signal)
      } catch (e) {
        if ((e as any)?.name === 'AbortError') dispatch(i, { t: 'fail', message: '멈췄습니다', code: 'ABORTED' })
        else dispatch(i, { t: 'fail', message: errorText(e) })
      }
    }))
    setBusy(false)
    if (s.workspace) qc.invalidateQueries({ queryKey: ['pg-ws'] })
  }

  function stop() { aborts.current.forEach((a) => a.abort()) }

  function reset() {
    setPanes((ps) => ps.map((p) => ({ ...p, turns: [] })))
    session.current = newSession()
  }

  function toggleCompare() {
    if (compare) return setPanes((ps) => [ps[0]])
    const next = nextCompareModel(items, panes.map((p) => p.model))
    if (!next) return toast('비교할 다른 모델이 없습니다', 'err')
    setPanes((ps) => [...ps, { model: next, turns: [] }])
  }

  function addPane() {
    const next = nextCompareModel(items, panes.map((p) => p.model))
    if (next && panes.length < MAX_COMPARE) setPanes((ps) => [...ps, { model: next, turns: [] }])
  }

  function applyExample(ex: Example) {
    setS((v) => ({ ...v, system: ex.system, functions: [], skills: [], attachments: [],
      tools: ex.tools.map((t) => ({ ...t, source: sourceOf(t.path) })) }))
    reset()
    setText(ex.question)
  }

  async function onFile(f: File | undefined) {
    if (!f || !s.project) return
    setUploading(true)
    try {
      const a = await pgApi.attach(s.project, f)
      setS((v) => ({ ...v, attachments: [...v.attachments.filter((x) => x.name !== a.name), a] }))
      toast(a.parsed ? `문서를 읽었습니다 (${(a.chars || a.text.length).toLocaleString('ko-KR')}자)` : '파일을 붙였습니다')
    } catch (e) {
      toast(errorText(e), 'err')
    } finally {
      setUploading(false)
    }
  }

  const firstQuestion = panes[0].turns[0]?.question || text || undefined
  const exportPayload = useMemo(() => exportBody(s, model, firstQuestion), [s, model, firstQuestion])
  const block = canSend(s)

  if (who.ready && !projects.length) {
    return (
      <div className="page wide">
        <PageHead title="플레이그라운드" sub="모델 · 지시문 · 도구를 바로 바꿔 가며 시험하고, 마음에 들면 에이전트나 코드로 가져갑니다" />
        <EmptyState icon="play" title="시험할 과제가 없습니다">빌더로 참여한 과제가 있어야 모델 · 도구를 쓸 수 있습니다</EmptyState>
      </div>
    )
  }

  return (
    <div className="page wide">
      <PageHead title={<span className="row pg-title">플레이그라운드
          <span className="row pg-pj" title="시험하는 과제 — 모델 서비스 · 비용 · 예산이 이 과제 기준">
            <span className="small muted">과제</span>
            <select className="select sm" value={s.project || ''} aria-label="과제"
              onChange={(e) => { setS((v) => ({ ...EMPTY_SETTINGS, project: e.target.value, system: v.system })); setPanes([{ model: '', turns: [] }]) }}>
              {projects.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
            </select>
            {cost.data && <span className="xsmall muted">{budgetLine(cost.data)}</span>}
          </span></span>}
        sub="모델 · 지시문 · 도구를 바로 바꿔 가며 시험하고, 마음에 들면 에이전트나 코드로 가져갑니다"
        actions={<>
          <select className="select pg-ex" value="" aria-label="예제로 시작" onChange={(e) => {
            const ex = examples.data?.items.find((x) => x.id === e.target.value)
            if (ex) applyExample(ex)
          }}>
            <option value="">예제로 시작</option>
            {(examples.data?.items || []).map((ex) => <option key={ex.id} value={ex.id}>{ex.title}</option>)}
          </select>
          <Button onClick={toggleCompare} disabled={!items.length}>{compare ? '비교 끄기' : '모델 나란히 비교'}</Button>
          <Button disabled={!model} onClick={() => setCodeOpen(true)}>코드 받기</Button>
          <Button variant="primary" disabled={!model} onClick={() => setMakeOpen(true)}>에이전트로 만들기</Button>
        </>} />
      <div className={`pg-ws ${compare ? 'compare' : ''}`}>
        <Settings2 s={s} setS={setS} models={items} modelsQ={models} model={model} setModel={setModel}
          onTools={() => setToolsOpen(true)} onFile={onFile} uploading={uploading} />
        <div className="pg-right">
          <div className="pg-panes" style={{ gridTemplateColumns: `repeat(${panes.length}, minmax(0, 1fr))` }}>
            {panes.map((p, i) => (
              <ChatPane key={i} pane={p} models={items} compare={compare} first={i === 0}
                onModel={(n) => (i === 0 ? setModel(n) : setPanes((ps) => ps.map((x, k) => (k === i ? { model: n, turns: [] } : x))))}
                onClose={i > 0 ? () => setPanes((ps) => ps.filter((_, k) => k !== i)) : undefined}
                examples={i === 0 && !compare ? examples.data?.items : undefined} onExample={applyExample}
                onWorkspace={s.workspace && p.turns.length ? () => setWsPane(i) : undefined} />
            ))}
          </div>
          <div className="pg-composer">
            {compare && panes.length < MAX_COMPARE && <button type="button" className="link small" onClick={addPane}>모델 하나 더</button>}
            {panes.some((p) => p.turns.length) && !busy && <button type="button" className="link small" onClick={reset}>새 대화</button>}
            <div className="composer">
              {block ? <div className="grow small muted">{block}</div> : (
                <textarea value={text} placeholder={compare ? '같은 질문을 모든 모델에 보냅니다' : '메시지를 입력하세요'}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(text) } }} />
              )}
              {busy
                ? <Button onClick={stop}>멈추기</Button>
                : <button type="button" className="send" aria-label="보내기" disabled={!!block || !text.trim()} onClick={() => send(text)}><Icon name="send" size={18} /></button>}
            </div>
          </div>
        </div>
      </div>
      {toolsOpen && s.project && (
        <ToolsDialog project={s.project} tools={s.tools} functions={s.functions} skills={s.skills} onClose={() => setToolsOpen(false)}
          workspace={s.workspace} onToggleWorkspace={() => setS((v) => ({ ...v, workspace: !v.workspace }))}
          onAddTool={(t) => { setS((v) => ({ ...v, tools: addTool(v.tools, t) })); toast(`${t.label} 도구를 붙였습니다`) }}
          onAddFunction={(f) => setS((v) => ({ ...v, functions: [...v.functions, f] }))}
          onToggleSkill={(k) => setS((v) => ({ ...v, skills: v.skills.some((x) => x.ref === k.ref) ? v.skills.filter((x) => x.ref !== k.ref) : [...v.skills, k] }))} />
      )}
      {wsPane != null && s.project && (
        <WorkspaceDrawer project={s.project} session={paneSession(session.current, wsPane)}
          title={compare ? `작업 공간 · ${byName(panes[wsPane]?.model)?.label || ''}` : '작업 공간'} onClose={() => setWsPane(null)} />
      )}
      {codeOpen && <CodeDialog body={exportPayload} onClose={() => setCodeOpen(false)} />}
      {makeOpen && <MakeAgentDialog s={s} panes={panes} models={items} question={firstQuestion} onClose={() => setMakeOpen(false)}
        projectName={projects.find((p) => p.key === s.project)?.name || s.project || ''} />}
    </div>
  )
}

function Settings2({ s, setS, models, modelsQ, model, setModel, onTools, onFile, uploading }: {
  s: Settings; setS: (f: (v: Settings) => Settings) => void
  models: ModelItem[]; modelsQ: { isLoading: boolean; error: unknown; refetch: () => void }; model?: ModelItem
  setModel: (n: string) => void; onTools: () => void; onFile: (f?: File) => void; uploading: boolean
}) {
  const fileRef = useRef<HTMLInputElement>(null)
  const chips = allTools(s).length + s.functions.length
  return (
    <div className="panel pg-settings">
      <div className="panel-head">설정</div>
      <div className="panel-body stack">
        <Field label="모델" hint={model ? <span className="row"><Badge tone="outline">속도 {model.speed}</Badge><Badge tone="outline">비용 {model.cost}</Badge></span> : undefined}>
          {modelsQ.isLoading ? <Loading rows={1} /> : modelsQ.error ? <ErrorState error={modelsQ.error} onRetry={modelsQ.refetch} compact /> : (
            <select className="select" value={s.model || ''} onChange={(e) => setModel(e.target.value)}>
              {models.map((m) => <option key={m.name} value={m.name} disabled={!!m.locked} title={m.lock_reason || m.name}>{m.label}{m.locked ? ' (정책 밖)' : ''}</option>)}
            </select>
          )}
        </Field>
        {model && <div>
          <div className="label">매개변수</div>
          {model.params.map((p) => (
            <div key={p.id} className="pg-param">
              <span className="small muted">{p.label}</span>
              {p.kind === 'choice'
                ? <select className="select sm" value={String(s.params[p.id] ?? p.default)} onChange={(e) => setS((v) => ({ ...v, params: { ...v.params, [p.id]: e.target.value } }))}>
                    {(p.choices || []).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                : <input className="input sm pg-num" type="number" min={p.min} max={p.max} step={p.step} value={Number(s.params[p.id] ?? p.default)}
                    onChange={(e) => setS((v) => ({ ...v, params: { ...v.params, [p.id]: Number(e.target.value) } }))} />}
            </div>
          ))}
          {!model.params.some((p) => p.id === 'temperature') && <div className="xsmall faint mt8">이 모델은 온도 조절을 받지 않습니다</div>}
        </div>}
        <Field label="시스템 프롬프트">
          <textarea className="textarea" rows={5} value={s.system} placeholder="예: 근거를 함께 들어 3문장 이내로 답합니다"
            onChange={(e) => setS((v) => ({ ...v, system: e.target.value }))} />
        </Field>
        <div>
          <div className="row between"><span className="label">도구 · 스킬</span><Button size="sm" onClick={onTools} disabled={!s.project}>도구 추가</Button></div>
          {!chips && !s.skills.length && <div className="xsmall faint">아직 붙인 도구가 없습니다</div>}
          <div className="chips mt8">
            {s.tools.filter((t) => t.source === 'genie' || t.source === 'search').map((t) => (
              <span key={t.path} className="pg-chip" title={t.path}>{t.label}
                <button type="button" aria-label="빼기" onClick={() => setS((v) => ({ ...v, tools: removeTool(v.tools, t.path) }))}><Icon name="close" size={12} /></button></span>
            ))}
            {s.tools.filter((t) => t.source !== 'genie' && t.source !== 'search').flatMap((t) => t.tools.map((n) => (
              <span key={t.path + n} className="pg-chip" title={t.path}>{toolChipLabel(t.source, t.label, n)}
                <button type="button" aria-label="빼기" onClick={() => setS((v) => ({ ...v, tools: removeTool(v.tools, t.path, n) }))}><Icon name="close" size={12} /></button></span>
            )))}
            {s.workspace && (
              <span className="pg-chip">작업 공간
                <button type="button" aria-label="빼기" onClick={() => setS((v) => ({ ...v, workspace: false }))}><Icon name="close" size={12} /></button></span>
            )}
            {s.functions.map((f) => (
              <span key={f.name} className="pg-chip">함수 정의 · {f.name}
                <button type="button" aria-label="빼기" onClick={() => setS((v) => ({ ...v, functions: v.functions.filter((x) => x.name !== f.name) }))}><Icon name="close" size={12} /></button></span>
            ))}
            {s.skills.map((k) => (
              <span key={k.ref} className="pg-chip skill">스킬 · {k.name}
                <button type="button" aria-label="빼기" onClick={() => setS((v) => ({ ...v, skills: v.skills.filter((x) => x.ref !== k.ref) }))}><Icon name="close" size={12} /></button></span>
            ))}
          </div>
        </div>
        <div>
          <div className="label">파일 첨부</div>
          <input ref={fileRef} type="file" hidden accept=".pdf,.docx,.doc,.pptx,.ppt,.png,.jpg,.jpeg,.txt,.md,.csv,.json"
            onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = '' }} />
          <button type="button" className="pg-drop" disabled={uploading || !s.project} onClick={() => fileRef.current?.click()}>
            {uploading ? '문서를 읽는 중' : '파일 올리기 (PDF · 이미지 · 문서 · 표)'}
          </button>
          {s.attachments.map((a) => (
            <div key={a.name} className="att"><span className="an grow ellipsis">{a.name}</span><span className="ad">{(a.chars || a.text.length).toLocaleString('ko-KR')}자</span>
              <button type="button" className="pg-x" aria-label="빼기" onClick={() => setS((v) => ({ ...v, attachments: v.attachments.filter((x) => x.name !== a.name) }))}><Icon name="close" size={12} /></button></div>
          ))}
        </div>
        <Details rows={[
          ['모델 서비스', model?.name], ['연결 모델', model?.routed_model || '—'],
          ['호출 주소', '/ai-gateway/mlflow/v1/chat/completions (Unity AI Gateway)'], ['실행 기록', '사용자별 플레이그라운드 실험에 턴마다 남김'],
          ['기능', model ? Object.entries(model.capabilities).filter(([, v]) => v).map(([k]) => k).join(' · ') || '—' : '—'],
          ['도구 서버', allTools(s).map((t) => t.path).join('\n') || '—'],
        ]} />
      </div>
    </div>
  )
}

function ChatPane({ pane, models, compare, first, onModel, onClose, examples, onExample, onWorkspace }: {
  pane: Pane; models: ModelItem[]; compare: boolean; first: boolean; onModel: (n: string) => void; onClose?: () => void
  onWorkspace?: () => void
  examples?: Example[]; onExample: (e: Example) => void
}) {
  const scroller = useRef<HTMLDivElement>(null)
  useEffect(() => { scroller.current?.scrollTo({ top: scroller.current.scrollHeight }) }, [pane])
  const m = models.find((x) => x.name === pane.model)
  const stats = paneStats(pane)
  return (
    <div className="panel pg-pane">
      <div className="panel-head">
        {compare
          ? <select className="select sm pg-pane-model" value={pane.model} aria-label="모델" disabled={first} onChange={(e) => onModel(e.target.value)}>
              {models.map((x) => <option key={x.name} value={x.name} disabled={!!x.locked} title={x.lock_reason || x.name}>{x.label}{x.locked ? ' (정책 밖)' : ''}</option>)}
            </select>
          : <span>{m?.label || '모델'}</span>}
        <span className="r">
          {stats && <span className="xsmall faint">{stats}</span>}
          {onWorkspace && <button type="button" className="link xsmall" onClick={onWorkspace}>작업 공간</button>}
          {onClose && <button type="button" className="pg-x" aria-label="비교에서 빼기" onClick={onClose}><Icon name="close" size={14} /></button>}
        </span>
      </div>
      <div className="chat-scroll" ref={scroller}>
        {!pane.turns.length && (examples?.length ? (
          <div className="pg-empty">
            <div className="strong">무엇을 시험할지 고르거나 바로 물어보세요</div>
            <div className="pg-ex-grid mt12">
              {examples.slice(0, 4).map((ex) => (
                <button key={ex.id} type="button" className="card click pg-ex-card" onClick={() => onExample(ex)}>
                  <div className="strong small">{ex.title}</div>
                  <div className="xsmall muted">{ex.question.split('\n')[0]}</div>
                </button>
              ))}
            </div>
          </div>
        ) : <div className="chat-empty small">같은 질문의 답 · 시간 · 비용을 나란히 봅니다</div>)}
        {pane.turns.map((t, i) => (
          <div key={i} className="stack">
            <div className="msg me"><div className="bubble">{t.question}</div></div>
            <div className="msg bot">
              {t.tools.length > 0 && <div className="stack tight">{t.tools.map((st) => <ToolStepView key={st.id} st={st} />)}</div>}
              <div className="bubble pre">
                {t.answer ? <Answer text={t.answer} /> : (t.status === 'streaming' ? <span className="typing"><i /><i /><i /></span> : null)}
                {t.error && <div className="note err mt8"><div className="n-body">{t.error.message}
                  {t.error.detail && <Details rows={[['오류', `${t.error.code} ${t.error.detail}`]]} />}</div></div>}
              </div>
              {t.status === 'done' && t.stats && (
                <div className="fb">
                  <span className="faint xsmall">{fmtSec(t.stats.latency_ms)}{t.stats.usage ? ` · ${t.stats.usage.total_tokens ?? ''} 토큰` : ''}</span>
                  {t.trace && <a className="link xsmall" href={t.trace.url} target="_blank" rel="noreferrer">실행 기록 보기</a>}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

/** Bold · inline code only (answers stay plain text otherwise — no HTML injection). */
function mdInline(text: string) {
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g).map((part, i) =>
    part.startsWith('**') && part.endsWith('**') && part.length > 4 ? <b key={i}>{part.slice(2, -2)}</b>
      : part.startsWith('`') && part.endsWith('`') && part.length > 2 ? <code key={i}>{part.slice(1, -1)}</code> : part)
}

function Answer({ text }: { text: string }) {
  return <>{mdBlocks(text).map((b, i) => b.kind === 'table' ? (
    <table key={i} className="tbl pg-md-tbl"><thead><tr>{b.head.map((h, k) => <th key={k}>{mdInline(h)}</th>)}</tr></thead>
      <tbody>{b.rows.map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j}>{mdInline(c)}</td>)}</tr>)}</tbody></table>
  ) : b.kind === 'heading' ? <div key={i} className="strong">{mdInline(b.text)}</div> : <span key={i}>{mdInline(b.text.replace(/^\n+|\n+$/g, ''))}</span>)}</>
}

function WorkspaceDrawer({ project, session, title, onClose }: { project: string; session: string; title: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['pg-ws', project, session], queryFn: () => pgApi.workspace(project, session), refetchInterval: 15_000 })
  const [ending, setEnding] = useState(false)
  async function end() {
    setEnding(true)
    try { await pgApi.workspaceEnd(project, session); toast('실행 환경을 끝냈습니다 — 파일은 남아 있습니다'); q.refetch() }
    catch (e) { toast(errorText(e), 'err') } finally { setEnding(false) }
  }
  const d = q.data
  return (
    <Drawer title={title} onClose={onClose}>
      {q.isLoading ? <Loading rows={4} /> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : d && (
        <div className="stack">
          <div className="row">
            <Badge tone={d.state === 'running' ? 'ok' : d.state === 'expired' || d.state === 'ended' ? 'plain' : 'neutral'}>{WS_STATE[d.state]}</Badge>
            {expiryText(d.expires_at) && <span className="xsmall muted">{expiryText(d.expires_at)}</span>}
            <span className="xsmall faint">실행 {d.runs}회</span>
          </div>
          {!d.files.length ? <EmptyState icon="folder" title="아직 파일이 없습니다">에이전트가 작업 공간에 만든 파일이 여기에 보입니다</EmptyState> : (
            <table className="tbl"><thead><tr><th>파일</th><th style={{ textAlign: 'right' }}>크기</th><th /></tr></thead>
              <tbody>{d.files.filter((f) => !f.dir).map((f) => (
                <tr key={f.path}><td className="mono">{f.path}</td><td style={{ textAlign: 'right' }} className="xsmall">{fmtSize(f.size)}</td>
                  <td style={{ textAlign: 'right' }}><a className="link small" href={pgApi.workspaceFileUrl(project, session, f.path)} download>내려받기</a></td></tr>
              ))}</tbody></table>
          )}
          <div className="row">
            <Button onClick={() => q.refetch()}>새로 고침</Button>
            {(d.state === 'running' || d.state === 'ready') && <Button variant="ghost" disabled={ending} onClick={end}>실행 환경 끝내기</Button>}
          </div>
          <Details rows={[['실행', 'Databricks Sandbox · system.ai.sandbox'], ['대화', session]]}>
            {d.volume_url && <a className="link small" href={d.volume_url} target="_blank" rel="noreferrer">Databricks 에서 폴더 열기 ↗</a>}
          </Details>
        </div>
      )}
    </Drawer>
  )
}

function ToolStepView({ st }: { st: ToolStep }) {
  const state = st.ok === undefined ? '실행 중' : st.pending ? '호출 제안' : st.ok ? fmtSec(st.ms) : '실패'
  return (
    <details className={`pg-step ${st.ok === false ? 'bad' : ''}`}>
      <summary><span className="step-pill">도구 · {st.label || st.source} · {toolShort(st.name)}</span><span className="xsmall faint">{state}</span></summary>
      <div className="pg-step-b">
        <div className="xsmall muted">보낸 값</div>
        <pre className="pg-code sm">{readable(st.args ?? {})}</pre>
        {st.pending ? <Note tone="info">함수 정의만 있어 실행하지 않았습니다</Note> : st.text != null && <>
          <div className="xsmall muted">받은 결과{st.truncated ? ' (앞부분)' : ''}</div>
          <pre className="pg-code sm">{readable(st.text)}</pre>
        </>}
      </div>
    </details>
  )
}
