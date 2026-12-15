// 에이전트 › 흐름 탭 (impl-workflows 6장 · ui-plan-v2 5.6.2): 캔버스 / 실행 이력 칩, 가운데 캔버스 · 아래 노드 상세 · 오른쪽 흐름 정보.
// 원본 = 에이전트 Spec 초안의 workflow (저장 = PUT /api/workflows/agents/:id). 배치는 Lakeflow Jobs 가 원본.
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { Badge, Button, Card, Chip, Drawer, EmptyState, ErrorState, Icon, Loading, Modal, Note, toast } from '../../shared/kit'
import type { AgentCtx } from '../agents/AgentDetail'
import { flowApi, useCatalog, useFlow } from './api'
import { Canvas, type View } from './Canvas'
import { FlowInfo } from './FlowInfo'
import {
  KIND, PALETTE, RUN_LABEL, addNode, applyPreviewEvent, autoLayout, bounds, connect, disconnect, duplicateNode, emptyFlow,
  issuesByNode, moveNode, needsLayout, normalize, removeNode, toggleNode, updateNode, type Flow, type Issue, type NodeKind, type NodeRunState,
} from './logic'
import { NodeForm } from './NodeForm'
import { RunDetailView, RunsList } from './RunsView'
import './workflows.css'

export function FlowTab({ c }: { c: AgentCtx }) {
  const { '*': rest = '' } = useParams()
  const parts = rest.split('/').slice(1) // after "flow"
  const nav = useNavigate()
  const q = useFlow(c.id)
  const view = parts[0] === 'runs' ? 'runs' : 'canvas'
  if (q.isLoading) return <Loading rows={6} />
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  return (
    <div className="wf-tab">
      <div className="row gap8 wf-switch">
        <Chip on={view === 'canvas'} onClick={() => nav(`/agents/${c.id}/flow`)} icon="flow">캔버스</Chip>
        <Chip on={view === 'runs'} onClick={() => nav(`/agents/${c.id}/flow/runs`)} icon="history">실행 이력</Chip>
      </div>
      {view === 'runs'
        ? (parts[1] ? <RunDetailView agentId={c.id} runId={parts[1]} flow={q.data.workflow ? normalize(q.data.workflow) : null} /> : <RunsList agentId={c.id} />)
        : q.data.workflow ? <Editor c={c} initial={normalize(q.data.workflow)} serverIssues={q.data.issues} /> : <Start c={c} />}
    </div>
  )
}

function Start({ c }: { c: AgentCtx }) {
  const cat = useCatalog()
  const [sp] = useSearchParams()
  const qc = useQueryClient()
  const [busy, setBusy] = useState<string | null>(null)
  const start = async (pattern: string) => {
    setBusy(pattern)
    try {
      const v = pattern === 'custom' ? { workflow: emptyFlow() } : await flowApi.pattern(pattern)
      const wf = normalize(v.workflow)
      if (sp.get('mode') === 'batch' && pattern !== 'supervisor') wf.run = { ...wf.run, mode: 'batch', trigger: { ...wf.run.trigger, kind: sp.get('trigger') || 'none' } }
      await flowApi.save(c.id, wf)
      await qc.invalidateQueries({ queryKey: ['workflows', c.id] })
      qc.invalidateQueries({ queryKey: ['builder', 'agent', c.id] })
    } catch (e: any) {
      toast(e?.message || '흐름을 만들지 못했습니다', 'err')
    } finally { setBusy(null) }
  }
  const auto = sp.get('pattern')
  const fired = useRef(false)
  useEffect(() => { if (auto && !fired.current) { fired.current = true; start(auto) } }, [auto]) // eslint-disable-line
  return (
    <div className="wf-start">
      <EmptyState icon="flow" title="여러 에이전트를 엮어 일을 나눠 맡기세요">
        노드를 놓고 이어서 순서 · 갈래 · 반복 · 사람 승인을 정합니다. 대화 안에서 실시간으로, 또는 예약 작업으로 돌릴 수 있습니다.
      </EmptyState>
      <div className="wf-patterns">
        {(cat.data?.patterns || []).map((p) => (
          <Card key={p.id} className="wf-pat" onClick={() => !busy && start(p.id)}>
            <div className="row between"><b>{p.label}</b>{busy === p.id ? <Icon name="loading" size={14} /> : <Icon name="plus" size={14} />}</div>
            <div className="small muted">{p.summary}</div>
            <div className="wf-vars">{p.modes.map((m) => <Badge key={m} tone="outline">{m === 'interactive' ? '대화형' : '배치 · 예약'}</Badge>)}</div>
          </Card>
        ))}
        <Card className="wf-pat blank" onClick={() => !busy && start('custom')}>
          <div className="row between"><b>빈 캔버스로 시작</b><Icon name="plus" size={14} /></div>
          <div className="small muted">입력과 최종 답만 놓고 직접 노드를 더합니다</div>
        </Card>
      </div>
    </div>
  )
}

type PState = Record<string, { state: NodeRunState; output?: string; error?: string; ms?: number; trace_id?: string; round?: number }>

export function Editor({ c, initial, serverIssues }: { c: AgentCtx; initial: Flow; serverIssues: Issue[] }) {
  const qc = useQueryClient()
  const nav = useNavigate()
  const [flow, setFlowRaw] = useState<Flow>(() => (needsLayout(initial) ? autoLayout(initial) : initial))
  const [dirty, setDirty] = useState(false)
  const [issues, setIssues] = useState<Issue[]>(serverIssues)
  const [sel, setSel] = useState<string | null>(null)
  const [view, setView] = useState<View>({ s: 1, tx: 20, ty: 0 })
  const [palette, setPalette] = useState<{ after: string | null } | null>(null)
  const [preview, setPreview] = useState(false)
  const [runOpen, setRunOpen] = useState(false)
  const history = useRef<Flow[]>([])
  const canvasBox = useRef<HTMLDivElement>(null)
  const setFlow = (f: Flow) => { history.current = [...history.current.slice(-30), flow]; setFlowRaw(f); setDirty(true) }
  const undo = () => { const prev = history.current.pop(); if (prev) { setFlowRaw(prev); setDirty(true) } }
  const job = useQuery({ queryKey: ['workflows', c.id, 'job'], queryFn: () => flowApi.job(c.id), enabled: flow.run.mode !== 'interactive', retry: 0 })

  const save = useMutation({
    mutationFn: () => flowApi.save(c.id, flow),
    onSuccess: (v) => {
      setIssues(v.issues); setDirty(false)
      qc.setQueryData(['workflows', c.id], v)
      qc.invalidateQueries({ queryKey: ['builder', 'agent', c.id] })
      toast(v.ok ? '흐름을 저장했습니다' : '저장했습니다 — 고칠 곳이 남아 있어 게시는 막힙니다', v.ok ? 'ok' : 'err')
    },
    onError: (e: any) => toast(e?.message || '저장하지 못했습니다', 'err'),
  })
  const mkJob = useMutation({
    mutationFn: async () => { if (dirty) await save.mutateAsync(); return flowApi.upsertJob(c.id) },
    onSuccess: (r) => { toast(r.created ? `배치 작업을 만들었습니다 (태스크 ${r.tasks}개)` : `배치 작업을 고쳤습니다 (태스크 ${r.tasks}개)`); job.refetch() },
    onError: (e: any) => toast(e?.message || '배치 작업을 만들지 못했습니다', 'err'),
  })
  // Ctrl/⌘+S save · Ctrl/⌘+Z undo · Delete removes the selected node
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      if ((e.metaKey || e.ctrlKey) && e.key === 's') { e.preventDefault(); save.mutate() }
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if ((e.metaKey || e.ctrlKey) && e.key === 'z') { e.preventDefault(); undo() }
      if ((e.key === 'Delete' || e.key === 'Backspace') && sel) { const n = flow.nodes.find((x) => x.id === sel); if (n && n.kind !== 'input' && n.kind !== 'output') { setFlow(removeNode(flow, sel)); setSel(null) } }
    }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }) // eslint-disable-line

  const fit = () => {
    const el = canvasBox.current
    if (!el) return
    const b = bounds(flow), W = el.clientWidth, H = el.clientHeight
    const s = Math.min(1.4, Math.max(0.3, Math.min(W / b.w, H / b.h)))
    setView({ s, tx: (W - b.w * s) / 2 - b.x * s, ty: (H - b.h * s) / 2 - b.y * s })
  }
  useEffect(() => { const t = setTimeout(fit, 30); return () => clearTimeout(t) }, []) // eslint-disable-line
  const zoom = (k: number) => setView({ ...view, s: Math.min(2, Math.max(0.3, view.s * k)) })

  const byNode = useMemo(() => issuesByNode(issues), [issues])
  const node = sel ? flow.nodes.find((n) => n.id === sel) : null
  const [pstate, setPstate] = useState<PState>({})
  const add = (kind: NodeKind, after: string | null) => { const r = addNode(flow, kind, after); setFlow(r.flow); setSel(r.id); setPalette(null) }

  return (
    <div className="wf-editor">
      <div className="wf-bar">
        <div className="row gap8">
          <Badge tone="outline">{patternLabel(flow.pattern)}</Badge>
          <span className="small muted">{dirty ? '저장 안 됨' : '저장됨'}</span>
          {issues.some((i) => i.level === 'error') && <Badge tone="err">고칠 곳 {issues.filter((i) => i.level === 'error').length}</Badge>}
        </div>
        <div className="row gap8">
          <Button size="sm" icon="plus" onClick={() => setPalette({ after: sel })}>노드 더하기</Button>
          <div className="wf-zoom">
            <button type="button" onClick={() => zoom(0.85)} aria-label="축소"><Icon name="minus" size={14} /></button>
            <span>{Math.round(view.s * 100)}%</span>
            <button type="button" onClick={() => zoom(1.15)} aria-label="확대"><Icon name="plus" size={14} /></button>
            <button type="button" onClick={fit} aria-label="화면에 맞추기"><Icon name="target" size={14} /></button>
            <button type="button" onClick={() => setFlow(autoLayout(flow))} aria-label="자동 정렬" title="자동 정렬"><Icon name="grid" size={14} /></button>
          </div>
          <Button size="sm" icon="refresh" onClick={undo} disabled={!history.current.length}>되돌리기</Button>
          <Button size="sm" icon="play" onClick={() => setPreview(true)}>미리보기</Button>
          {flow.run.mode !== 'interactive' && <>
            <Button size="sm" icon="calendar" onClick={() => mkJob.mutate()} disabled={mkJob.isPending}>{job.data?.exists ? '배치 작업 고치기' : '배치 작업 만들기'}</Button>
            <Button size="sm" icon="play" onClick={() => setRunOpen(true)} disabled={!job.data?.exists}>지금 실행</Button>
          </>}
          <Button size="sm" variant="primary" onClick={() => save.mutate()} disabled={save.isPending || !dirty}>저장</Button>
        </div>
      </div>
      <div className="wf-body">
        <div className="wf-main">
          <div ref={canvasBox} className="wf-canvas-wrap">
            <Canvas flow={flow} view={view} setView={setView} selected={sel} onSelect={setSel} issues={byNode} states={preview ? pstate : undefined}
              onMove={(id, x, y) => setFlow(moveNode(flow, id, x, y))} onConnect={(a, b) => setFlow(connect(flow, a, b))} onDisconnect={(a, b) => setFlow(disconnect(flow, a, b))}
              onAddAfter={(id) => setPalette({ after: id })} onDuplicate={(id) => { const r = duplicateNode(flow, id); setFlow(r.flow); setSel(r.id) }}
              onToggle={(id) => setFlow(toggleNode(flow, id))} onDelete={(id) => { setFlow(removeNode(flow, id)); setSel(null) }} />
            <div className="wf-hint small muted">점을 끌어 잇기 · 배경을 끌어 이동 · Ctrl/⌘ + 휠 확대 · Delete 로 지우기</div>
          </div>
          <div className="wf-detail">
            {node
              ? <NodeForm key={node.id} flow={flow} node={node} agentId={c.id} issues={byNode[node.id] || []} mode={flow.run.mode}
                  onChange={(p) => setFlow({ ...updateNode(flow, node.id, p), pattern: p.ui ? flow.pattern : flow.pattern })} />
              : <div className="wf-detail-empty small muted">노드를 누르면 여기서 이름 · 맡길 에이전트 · 넘길 입력 · 실패 시 동작을 고칩니다</div>}
          </div>
        </div>
        <aside className="wf-side"><FlowInfo flow={flow} issues={issues} job={job.data} pattern={flow.pattern} onRun={(r) => setFlow({ ...flow, run: r })} /></aside>
      </div>
      {palette && (
        <Modal title="노드 더하기" onClose={() => setPalette(null)}>
          {palette.after && <div className="small muted mb8">"{flow.nodes.find((n) => n.id === palette.after)?.name}" 다음에 이어 붙입니다</div>}
          <div className="wf-palette">
            {PALETTE.map((k) => (
              <button key={k} type="button" className="wf-pal" onClick={() => add(k, palette.after)}>
                <Icon name={KIND[k].icon} size={18} /><b>{KIND[k].label}</b><span className="small muted">{KIND[k].group}</span>
              </button>
            ))}
          </div>
        </Modal>
      )}
      {preview && <Preview c={c} flow={flow} onClose={() => { setPreview(false); setPstate({}) }} pstate={pstate} setPstate={setPstate} />}
      {runOpen && <RunNow c={c} flow={flow} onClose={() => setRunOpen(false)} onStarted={(rid) => { setRunOpen(false); nav(`/agents/${c.id}/flow/runs/${rid}`) }} />}
    </div>
  )
}

function patternLabel(p: string) {
  return ({ supervisor: '감독형', sequential: '순차 파이프라인', parallel: '병렬 후 합치기', handoff: '넘겨주기', review_loop: '검토 후 재작성', custom: '직접 구성' } as Record<string, string>)[p] || p
}

function Preview({ c, flow, onClose, pstate, setPstate }: { c: AgentCtx; flow: Flow; onClose: () => void; pstate: PState; setPstate: (f: (s: PState) => PState) => void }) {
  const [input, setInput] = useState('')
  const [running, setRunning] = useState(false)
  const [done, setDone] = useState<any>(null)
  const [log, setLog] = useState<{ node: string; e: string }[]>([])
  const ctl = useRef<AbortController | null>(null)
  const run = async () => {
    setRunning(true); setDone(null); setLog([]); setPstate(() => ({}))
    ctl.current = new AbortController()
    try {
      await flowApi.preview(c.id, { input, workflow: flow }, (e, d) => {
        if (e === 'done') setDone(d)
        else if (d?.node) { setPstate((s) => applyPreviewEvent(s, e, d)); if (e !== 'node_start') setLog((l) => [...l, { node: d.node, e }]) }
      }, ctl.current.signal)
    } catch (e: any) {
      setDone({ ok: false, error: e?.title || e?.message || '미리보기에 실패했습니다', issues: e?.extra?.issues })
    } finally { setRunning(false) }
  }
  const name = (id: string) => flow.nodes.find((n) => n.id === id)?.name || id
  return (
    <Drawer title="흐름 미리보기" wide onClose={() => { ctl.current?.abort(); onClose() }}>
      <div className="small muted mb8">초안 흐름을 내 권한으로 한 번 돌립니다. 하위 에이전트는 각자 게시본(이 에이전트는 미리보기 배치)으로 부르고, 사람 승인은 승인한 것으로 봅니다.</div>
      <textarea className="textarea" rows={3} placeholder="흐름에 넣을 질문 · 입력" value={input} onChange={(e) => setInput(e.target.value)} />
      <div className="row gap8 mt8">
        <Button variant="primary" icon="play" onClick={run} disabled={running}>{running ? '도는 중…' : '돌려 보기'}</Button>
        {running && <Button onClick={() => ctl.current?.abort()}>멈추기</Button>}
      </div>
      <div className="wf-plog">
        {log.map((l, i) => {
          const s = pstate[l.node]
          return (
            <div key={i} className={`wf-plog-row st-${s?.state}`}>
              <div className="row between"><b>{name(l.node)}{s?.round ? ` · ${s.round}회차` : ''}</b><span className="small muted">{RUN_LABEL[s?.state || 'waiting']}{s?.ms != null ? ` · ${s.ms}ms` : ''}</span></div>
              {s?.error && <div className="err-text small">{s.error}</div>}
              {s?.output && <pre className="wf-pre">{s.output}</pre>}
            </div>
          )
        })}
      </div>
      {done && (done.ok
        ? <Note tone="ok"><b>최종 답</b><pre className="wf-pre">{done.answer}</pre><div className="small muted">부른 횟수 {done.calls} · {done.ms}ms</div></Note>
        : <Note tone="err">{done.error}{(done.issues || []).map((i: Issue) => <div key={i.message} className="small">{i.message}</div>)}</Note>)}
    </Drawer>
  )
}

function RunNow({ c, flow, onClose, onStarted }: { c: AgentCtx; flow: Flow; onClose: () => void; onStarted: (runId: number) => void }) {
  const [input, setInput] = useState('')
  const [params, setParams] = useState<Record<string, string>>(Object.fromEntries(flow.run.parameters.map((p) => [p.name, p.default])))
  const m = useMutation({ mutationFn: () => flowApi.runNow(c.id, input, params), onSuccess: (r) => onStarted(r.run_id), onError: (e: any) => toast(e?.message || '실행하지 못했습니다', 'err') })
  return (
    <Modal title="지금 실행" onClose={onClose} footer={<Button variant="primary" onClick={() => m.mutate()} disabled={m.isPending}>실행</Button>}>
      <div className="small muted mb8">저장된 배치 작업을 Lakeflow Jobs 로 한 번 돌립니다. 실행 신원의 권한으로 돕니다.</div>
      <textarea className="textarea" rows={3} placeholder="입력 (선택)" value={input} onChange={(e) => setInput(e.target.value)} />
      {flow.run.parameters.map((p) => (
        <div key={p.name} className="wf-param mt8"><span className="mono small">{p.name}</span>
          <input className="input" value={params[p.name] ?? ''} onChange={(e) => setParams({ ...params, [p.name]: e.target.value })} /></div>
      ))}
    </Modal>
  )
}
