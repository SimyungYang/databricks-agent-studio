// 디자이너 — 부품 목록 · 캔버스 · 설정 판 · 미리보기(노드 진행 표시) (목업 MfDesigner · 설계 결정 '그래프로 구성').
// 그린 결과 = Agent Spec workflow (자동 저장 PUT /api/workflows/agents/:id), LangGraph 코드로 내보내기 · 가져오기.
// 미리보기는 초안 흐름을 내 권한으로 한 번 돌림: 구성원은 각자 게시본(초안은 미리보기 배치), 모델 호출은 과제 모델(Unity AI Gateway).
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, ErrorState, Field, Icon, Loading, Modal, Note, toast } from '../../shared/kit'
import type { AgentCtx } from '../agents/AgentDetail'
import { flowApi, useFlow, useMembers, type Candidate, type NlEditView } from './api'
import { Canvas, type View } from './Canvas'
import { DesignerStart, ExportModal, ImportModal, StateModal } from './DesignerExtras'
import {
  KIND, addNode, applyPreviewEvent, autoLayout, batchBlocked, bounds, connect, designed, disconnect, duplicateNode, insertGroup, issuesByNode, moveNode,
  needsLayout, normalize, removeNode, toggleNode, updateNode, type Flow, type FlowEdge, type FlowNode, type Issue, type NodeKind, type RunMark, type Target,
} from './logic'
import { MemberPicker } from './MemberPicker'
import { NodeForm } from './NodeForm'

type PState = Record<string, RunMark>

export function Designer({ c, onSaved }: { c: AgentCtx; onSaved?: () => void }) {
  const q = useFlow(c.id)
  const [rev, setRev] = useState(0)
  if (q.isLoading) return <Loading rows={6} />
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  if (!q.data.workflow) return <DesignerStart c={c} onStarted={() => { setRev(rev + 1); onSaved?.() }} />
  return <Graph key={rev} c={c} initial={normalize(q.data.workflow)} serverIssues={q.data.issues} onSaved={onSaved}
    onReload={async () => { await q.refetch(); setRev((r) => r + 1); onSaved?.() }} />
}

type Part = { kind: NodeKind; label: string; seed?: Partial<FlowNode>; sub?: string; group?: GroupPart; lock?: string | null; key: string }
type GroupPart = { id: string; nodes: FlowNode[]; edges: FlowEdge[] }

function Graph({ c, initial, serverIssues, onSaved, onReload }: { c: AgentCtx; initial: Flow; serverIssues: Issue[]; onSaved?: () => void; onReload: () => void }) {
  const qc = useQueryClient()
  const mem = useMembers(c.id)
  const pk = c.data.agent.project_key
  const [flow, setFlowRaw] = useState<Flow>(() => (needsLayout(initial) ? autoLayout(initial) : initial))
  const [dirty, setDirty] = useState(false)
  const [issues, setIssues] = useState<Issue[]>(serverIssues)
  const [savedAt, setSavedAt] = useState<Date | null>(null)
  const [sel, setSel] = useState<string | null>(null)
  const [view, setView] = useState<View>({ s: 1, tx: 20, ty: 0 })
  const [pq, setPq] = useState('')
  const [modal, setModal] = useState<'state' | 'export' | 'import' | 'agent' | 'part' | null>(null)
  const [prop, setProp] = useState<NlEditView | null>(null)
  const history = useRef<Flow[]>([])
  const box = useRef<HTMLDivElement>(null)
  const dragged = useRef<Part | null>(null)
  const setFlow = (f: Flow) => { history.current = [...history.current.slice(-30), flow]; setFlowRaw(f); setDirty(true) }
  const undo = () => { const p = history.current.pop(); if (p) { setFlowRaw(p); setDirty(true) } }

  const latest = useRef(flow)
  latest.current = flow
  const save = useMutation({
    mutationFn: (f: Flow) => flowApi.save(c.id, f),
    onSuccess: (v, f) => {
      // 저장하는 동안 또 고쳤으면 그 그림을 이어서 저장 (저장 요청이 겹쳐 앞 그림이 나중에 덮지 않게 한 번에 하나만)
      setIssues(v.issues); setDirty(latest.current !== f); setSavedAt(new Date())
      qc.setQueryData(['workflows', c.id], (old: any) => ({ ...(old || {}), ...v }))
      qc.invalidateQueries({ queryKey: ['builder', 'agent', c.id] })
      onSaved?.()
    },
    onError: (e: any) => toast(e?.message || '저장하지 못했습니다', 'err'),
  })
  // 자동 저장 — 고친 뒤 1.2초 조용하면 저장 (Spec 초안이 원본). 말로 고치기 제안을 보는 동안은 멈춤
  useEffect(() => {
    if (!dirty || prop || save.isPending) return
    const t = setTimeout(() => save.mutate(flow), 1200)
    return () => clearTimeout(t)
  }, [flow, dirty, prop, save.isPending]) // eslint-disable-line

  const shown = prop?.workflow ? normalize(prop.workflow) : flow
  const shownFlow = prop?.workflow && needsLayout(shown) ? autoLayout(shown) : shown
  const fit = () => {
    const el = box.current
    if (!el) return
    const b = bounds(shownFlow), W = el.clientWidth, H = el.clientHeight
    const s = Math.min(1.2, Math.max(0.3, Math.min(W / b.w, H / b.h)))
    setView({ s, tx: (W - b.w * s) / 2 - b.x * s, ty: (H - b.h * s) / 2 - b.y * s })
  }
  useEffect(() => { const t = setTimeout(fit, 30); return () => clearTimeout(t) }, [prop]) // eslint-disable-line
  const zoom = (k: number) => setView({ ...view, s: Math.min(2, Math.max(0.3, view.s * k)) })

  const byNode = useMemo(() => issuesByNode(prop?.issues || issues), [issues, prop])
  const errs = (prop?.issues || issues).filter((i) => i.level === 'error').length
  const node = sel && !prop ? flow.nodes.find((n) => n.id === sel) : null
  const [pstate, setPstate] = useState<PState>({})
  const batch = flow.run.mode !== 'interactive'

  const add = (p: Part, at?: { x: number; y: number }, over?: string | null) => {
    if (p.lock) { toast(p.lock, 'err'); return }
    // 고른 노드(끌어 놓은 노드) 뒤에, 없으면 끝 바로 앞에 이어 붙임 (흐름에서 떨어진 노드가 생기지 않게)
    const selN = over ? flow.nodes.find((n) => n.id === over) : sel ? flow.nodes.find((n) => n.id === sel) : null
    const end = flow.nodes.find((n) => n.kind === 'output')
    const beforeEnd = end ? flow.edges.find((e) => e.to === end.id)?.from ?? null : null
    const after = selN && selN.kind !== 'output' ? selN.id : at && !over ? null : beforeEnd
    if (p.group) {
      const r = insertGroup(flow, p.group, after ?? beforeEnd, at)
      setFlow(r.flow); setSel(r.ids[0] || null)
      toast(`"${p.label}" 부품 — 노드 ${r.ids.length}개를 더했습니다`)
      return
    }
    const r = addNode(flow, p.kind, after)
    let f = p.seed ? updateNode(r.flow, r.id, { ...p.seed, name: p.seed.name || p.label }) : updateNode(r.flow, r.id, { name: p.label })
    if (at && !after) f = moveNode(f, r.id, at.x, at.y) // 빈 곳에 놓으면 그 자리 — 잇기는 오른쪽 점을 끌어서
    else if (at && over) f = moveNode(f, r.id, Math.max(at.x, (selN?.ui?.x ?? 0) + 240), at.y)
    setFlow(f); setSel(r.id)
  }
  const addAgent = (x: Candidate) => {
    setModal(null)
    add({ key: x.ref, kind: 'agent', label: x.name, seed: { target: { source: x.source, ref: x.ref, name: x.name }, name: x.name }, lock: batch ? batchBlocked(x) : null })
  }

  const skillsQ = useQuery({ queryKey: ['pick', 'skills', pk], queryFn: () => flowApi.pickSkills(pk), staleTime: 300_000, retry: 0 })
  const dataQ = useQuery({ queryKey: ['pick', 'knowledge', pk], queryFn: () => flowApi.pickKnowledge(pk), staleTime: 300_000, retry: 0 })
  const httpQ = useQuery({ queryKey: ['pick', 'tools', pk, 'http'], queryFn: () => flowApi.pickTools(pk, 'http'), staleTime: 300_000, retry: 0 })
  const partsQ = useQuery({ queryKey: ['workflows', 'parts', pk], queryFn: () => flowApi.parts(pk), staleTime: 60_000, retry: 0 })
  const attachedFns = ((c.data.agent.draft_spec?.spec?.tools || []) as any[]).filter((t) => t.kind === 'uc_function' && t.function)
  const parts = useMemo(() => {
    const ms = mem.data?.members || []
    const lockOf = (t?: Target | null) => (batch ? batchBlocked(t) : null)
    const groups: [string, Part[], string?][] = [
      ['모델', [{ key: 'llm', kind: 'llm', label: '모델 호출', sub: '지침 · 과제 모델 · 생각 깊이' }]],
      ['도구', [...attachedFns.map((t) => ({ key: `fn:${t.function}`, kind: 'tool' as NodeKind, label: String(t.description || t.function.split('.').pop()).slice(0, 40), sub: t.function.split('.').pop(),
        seed: { tool: { kind: 'uc_function' as const, ref: t.function }, input: '{}' } })), { key: 'tool', kind: 'tool', label: 'UC 함수 도구', sub: '이름을 직접 적기' }],
        attachedFns.length ? undefined : '구성 탭에서 붙인 함수 도구가 여기 보입니다'],
      ['에이전트', ms.map((m) => ({ key: `ag:${m.ref}`, kind: 'agent' as NodeKind, label: m.name, sub: m.kind_label, lock: lockOf({ source: m.source, ref: m.ref, name: m.name }),
        seed: { target: { source: m.source, ref: m.ref, name: m.name }, when: m.when } }))],
      ['스킬', (skillsQ.data?.items || []).slice(0, 8).map((k) => ({ key: `sk:${k.ref}`, kind: 'llm' as NodeKind, label: k.title || k.name, sub: k.kind === 'standard' ? '표준 스킬 · 모델 호출' : '과제 스킬 · 모델 호출',
        seed: { name: k.title || k.name, skills: [k.ref], instructions: '', input: '{{input}}' } })), skillsQ.isLoading ? '불러오는 중…' : skillsQ.isError ? '스킬 목록을 읽지 못했습니다' : skillsQ.data && !skillsQ.data.items.length ? '쓸 수 있는 스킬이 없습니다' : undefined],
      ['데이터', (dataQ.data?.items || []).filter((d) => (d.kind === 'genie' || d.kind === 'search') && d.ref && d.status !== 'locked').slice(0, 8).map((d) => d.kind === 'genie'
        ? { key: `dg:${d.ref}`, kind: 'agent' as NodeKind, label: d.name, sub: '데이터 질문 (Genie)', seed: { target: { source: 'genie' as const, ref: `genie://${d.ref}`, name: d.name }, name: d.name } }
        : { key: `ds:${d.ref}`, kind: 'code' as NodeKind, label: d.name, sub: '문서 검색 (Vector Search · SQL)',
            seed: { name: `${d.name} 찾기`, lang: 'sql' as const, input: '{{input}}', code: `SELECT * FROM vector_search(index => '${d.ref}', query_text => :input, num_results => 5)` } }),
        dataQ.isLoading ? '불러오는 중…' : dataQ.isError ? '데이터 목록을 읽지 못했습니다' : dataQ.data && !dataQ.data.items.length ? '준비된 데이터가 없습니다 — 데이터 메뉴에서 연결합니다' : undefined],
      ['조건', [{ key: 'cond', kind: 'condition', label: '조건 분기' }]],
      ['사람 확인', [{ key: 'human', kind: 'approval', label: '사람 확인' }]],
      ['코드 (Python · SQL)', [{ key: 'set', kind: 'code', label: '상태 쓰기', seed: { lang: 'set' } }, { key: 'sql', kind: 'code', label: 'SQL', seed: { lang: 'sql', code: 'SELECT 1' } },
        { key: 'py', kind: 'code', label: 'Python', seed: { lang: 'python', code: 'result = state["input"]' } }]],
      ['알림', (httpQ.data?.items || []).flatMap((h) => (h.functions || []).map((fn) => ({ key: `nt:${fn}`, kind: 'tool' as NodeKind, label: h.name, sub: `HTTP 연결 · ${fn.split('.').pop()}`,
        seed: { name: `${h.name} 부르기`, tool: { kind: 'uc_function' as const, ref: fn }, input: '{"text": "{{input}}"}' } }))).slice(0, 8),
        httpQ.isLoading ? '불러오는 중…' : httpQ.isError ? '연결 목록을 읽지 못했습니다' : '메일 · Teams 같은 알림은 연결 › HTTP 연결을 함수 도구로 감싸면 여기 보입니다. 예약 · 배치의 시작 · 성공 · 실패 알림은 흐름 정보에서'],
      ['흐름', [{ key: 'par', kind: 'parallel', label: '병렬' }, { key: 'join', kind: 'join', label: '합치기' }, { key: 'loop', kind: 'loop', label: '반복' }, { key: 'tf', kind: 'transform', label: '입력 · 출력 변환' }]],
      ['내 부품', (partsQ.data?.items || []).map((g) => ({ key: `my:${g.id}`, kind: 'transform' as NodeKind, label: g.name, sub: `노드 ${g.nodes.length}개${g.by ? ` · ${g.by.split('@')[0]}` : ''}`,
        group: { id: g.id, nodes: g.nodes, edges: g.edges }, lock: batch ? g.nodes.map((n) => (n.kind === 'agent' ? batchBlocked(n.target) : null)).find(Boolean) || null : null })),
        partsQ.isLoading ? '불러오는 중…' : partsQ.isError ? '내 부품을 읽지 못했습니다 — 과제 볼륨 권한을 확인하세요' : '자주 쓰는 노드 묶음을 부품으로 둡니다 — 과제 안에서 함께 씀'],
    ]
    return groups.map(([g, ps, note]) => [g, ps.filter((p) => !pq || p.label.includes(pq) || (p.sub || '').includes(pq)), note] as [string, Part[], string | undefined])
  }, [mem.data, pq, skillsQ.data, skillsQ.isError, dataQ.data, dataQ.isError, httpQ.data, httpQ.isError, partsQ.data, partsQ.isError, batch, attachedFns.length]) // eslint-disable-line

  const marks = useMemo(() => {
    if (!prop?.diff) return undefined
    const m: Record<string, 'added' | 'changed'> = {}
    prop.diff.added_nodes.forEach((n) => { m[n.id] = 'added' })
    prop.diff.changed_nodes.forEach((n) => { m[n.id] = 'changed' })
    return m
  }, [prop])

  return (
    <div className="mf-des">
      <div className="mf-des-grid">
        <Card className="mf-parts" pad={false}>
          <input className="input" placeholder="부품 찾기" value={pq} onChange={(e) => setPq(e.target.value)} aria-label="부품 찾기" />
          {parts.map(([g, ps, note]) => (pq && !ps.length ? null : (
            <div key={g}>
              <div className="mf-cat-h">{g}</div>
              {ps.map((p) => (
                <div key={p.key} className="row" style={{ gap: 4 }}>
                  <button type="button" className={`mf-part k-${p.kind} ${p.kind === 'agent' ? 'agent' : ''} ${p.lock ? 'mf-part-lock' : ''}`} draggable={!p.lock && !prop}
                    style={p.lock ? { opacity: 0.45, cursor: 'not-allowed' } : undefined}
                    title={p.lock || `${p.sub ? `${p.sub} — ` : ''}끌어 놓거나 누르면 더합니다`} aria-disabled={!!p.lock}
                    onDragStart={(e) => { dragged.current = p; e.dataTransfer.setData('text/x-flow-part', p.key); e.dataTransfer.effectAllowed = 'copy' }}
                    onDragEnd={() => { dragged.current = null }}
                    onClick={() => !prop && add(p)}>{p.label}</button>
                  {p.group && <button type="button" className="pg-x" aria-label={`${p.label} 부품 지우기`} title="부품 지우기"
                    onClick={async () => { if (!window.confirm(`"${p.label}" 부품을 지울까요? 과제 안의 모두에게서 사라집니다`)) return
                      try { await flowApi.deletePart(pk, p.group!.id); qc.invalidateQueries({ queryKey: ['workflows', 'parts', pk] }); toast('부품을 지웠습니다') } catch (e: any) { toast(e?.message || '지우지 못했습니다', 'err') } }}><Icon name="close" size={12} /></button>}
                </div>
              ))}
              {note && !pq && <div className="small muted">{note}</div>}
              {g === '에이전트' && <button type="button" className="mf-part" onClick={() => setModal('agent')}>+ 다른 에이전트 고르기</button>}
              {g === '내 부품' && <a className="tp-link small mf-mine" onClick={() => !prop && setModal('part')}>+ 내 부품 만들기</a>}
            </div>
          )))}
        </Card>
        <div style={{ minWidth: 0 }}>
          <div className="mf-tb">
            <Button size="sm" onClick={() => zoom(1.15)} aria-label="확대">＋</Button>
            <Button size="sm" onClick={() => zoom(0.87)} aria-label="축소">－</Button>
            <Button size="sm" onClick={fit}>맞춤</Button>
            <Button size="sm" disabled={!!prop} onClick={() => setFlow(autoLayout(flow))}>정렬</Button>
            <Button size="sm" disabled={!history.current.length || !!prop} onClick={undo}>되돌리기</Button>
            <Badge tone={errs ? 'err' : 'ok'}>{errs ? `검증 오류 ${errs}` : '검증 통과'}</Badge>
            <span className="small muted">{prop ? '제안 미리 보기 — 적용하기 전에는 저장하지 않습니다' : save.isPending ? '저장 중…' : dirty ? '고침 — 곧 저장' : savedAt ? `자동 저장됨 ${savedAt.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}` : '저장됨'}</span>
            <span style={{ marginLeft: 'auto' }} />
            <Button size="sm" disabled={!!prop} onClick={() => setModal('state')} title="상태 모양 · 반복 한도">상태 · 한도 {flow.max_steps ?? 25}</Button>
            <Button size="sm" onClick={() => setModal('export')} title="LangGraph 코드 내보내기">내보내기</Button>
            <Button size="sm" disabled={!!prop} onClick={() => setModal('import')} title="LangGraph 코드 가져오기">가져오기</Button>
          </div>
          <div ref={box} className="mf-cv">
            <Canvas flow={shownFlow} view={view} setView={setView} selected={prop ? null : sel} onSelect={(id) => !prop && setSel(id)} issues={byNode} marks={marks} readOnly={!!prop}
              states={!prop && Object.keys(pstate).length ? pstate : undefined}
              onDropPart={(x, y, over) => { const p = dragged.current; dragged.current = null; if (p) add(p, { x, y }, over) }}
              onMove={(id, x, y) => setFlow(moveNode(flow, id, x, y))} onConnect={(a, b) => setFlow({ ...connect(flow, a, b), pattern: designed(flow.pattern) })} onDisconnect={(a, b) => setFlow(disconnect(flow, a, b))}
              onAddAfter={(id) => setSel(id)} onDuplicate={(id) => { const r = duplicateNode(flow, id); setFlow(r.flow); setSel(r.id) }}
              onToggle={(id) => setFlow(toggleNode(flow, id))} onDelete={(id) => { setFlow(removeNode(flow, id)); setSel(null) }} />
            <div className="wf-hint small muted">부품을 끌어 놓거나 눌러 더합니다 · 노드 오른쪽 점을 끌어 잇습니다 · 되돌아가는 연결은 반복 한도 안에서 돕니다</div>
          </div>
          <NlEdit c={c} flow={flow} prop={prop} setProp={setProp} onApply={(f) => { setFlow(f); setProp(null); toast('제안을 적용했습니다 — 곧 저장됩니다') }} />
        </div>
        <div className="mf-side">
          {node
            ? <Card>
                <div className="row between mb8"><b>{KIND[node.kind].label}</b><button type="button" className="pg-x" aria-label="닫기" onClick={() => setSel(null)}><Icon name="close" size={14} /></button></div>
                <NodeForm key={node.id} compact flow={flow} node={node} agentId={c.id} issues={byNode[node.id] || []} mode={flow.run.mode}
                  onChange={(p) => setFlow(updateNode(flow, node.id, p))}
                  onFlow={(f) => setFlow(f)} />
                {node.kind !== 'input' && node.kind !== 'output' && <Button size="sm" variant="danger" className="mt8" onClick={() => { setFlow(removeNode(flow, node.id)); setSel(null) }}>노드 지우기</Button>}
              </Card>
            : <Card>
                <h3 style={{ margin: 0 }}>설정</h3>
                <div className="small muted mt8">{prop ? '제안을 적용하거나 취소한 뒤 노드를 고칩니다' : '노드를 누르면 여기서 설정합니다'}</div>
                <div className="small mt8">노드 {shownFlow.nodes.filter((n) => n.kind !== 'input' && n.kind !== 'output').length}개 · 연결 {shownFlow.edges.length}개 · 상태 칸 {(shownFlow.state || []).length}개 · 반복 한도 {shownFlow.max_steps ?? 25}걸음</div>
                {(prop?.issues || issues).length > 0 && <div className="mt8">{(prop?.issues || issues).slice(0, 6).map((i, k) => <Note key={`${k}${i.node}${i.message}`} tone={i.level === 'error' ? 'err' : 'warn'}>{i.message}</Note>)}</div>}
              </Card>}
        </div>
      </div>
      <Preview c={c} flow={flow} dirty={dirty || save.isPending} pstate={pstate} setPstate={setPstate} />
      {modal === 'state' && <StateModal flow={flow} onClose={() => setModal(null)} onSave={(f) => { setFlow(f); setModal(null) }} />}
      {modal === 'export' && <ExportModal agentId={c.id} dirty={dirty} onClose={() => setModal(null)} />}
      {modal === 'import' && <ImportModal agentId={c.id} onClose={() => setModal(null)} onApplied={() => { setModal(null); onReload() }} />}
      {modal === 'agent' && <MemberPicker agentId={c.id} exclude={[]} single onClose={() => setModal(null)} onAdd={(xs) => xs[0] && addAgent(xs[0])} />}
      {modal === 'part' && <PartModal c={c} flow={flow} initial={sel} onClose={() => setModal(null)} onSaved={(g) => { setModal(null); qc.invalidateQueries({ queryKey: ['workflows', 'parts', pk] }); toast(`"${g.name}" 부품을 만들었습니다 — 과제 안에서 함께 씁니다`) }} />}
    </div>
  )
}

/** 말로 흐름 고치기 — 문장 → 과제 모델이 그래프 변경을 제안 → 캔버스에 더함 · 바뀜 표시 + 차이 목록 → 적용 · 취소. */
function NlEdit({ c, flow, prop, setProp, onApply }: { c: AgentCtx; flow: Flow; prop: NlEditView | null; setProp: (p: NlEditView | null) => void; onApply: (f: Flow) => void }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [miss, setMiss] = useState<string | null>(null)
  const ask = async () => {
    if (!text.trim() || busy) return
    setBusy(true); setMiss(null)
    try {
      const r = await flowApi.nlEdit(c.id, text.trim(), flow)
      if (r.ok && r.workflow) setProp(r)
      else setMiss([r.message, r.summary, ...(r.errors || [])].filter(Boolean).join(' — '))
    } catch (e: any) { setMiss(e?.message || '제안을 받지 못했습니다') } finally { setBusy(false) }
  }
  const d = prop?.diff
  return (
    <>
      <div className="mf-nl">
        <input className="input" value={text} disabled={!!prop} onChange={(e) => { setText(e.target.value); setMiss(null) }} onKeyDown={(e) => e.key === 'Enter' && ask()}
          placeholder="말로 흐름 고치기 — 예) 환불 문의는 환불 에이전트에게 넘겨 줘" aria-label="말로 흐름 고치기" />
        <Button size="sm" variant="primary" disabled={!text.trim() || busy || !!prop} onClick={ask}>{busy ? '제안 만드는 중…' : '제안 받기'}</Button>
      </div>
      {miss && <div className="mt8"><Note tone="warn">{miss}</Note></div>}
      {prop && d && (
        <Card className="mt8 mf-prop" aria-label="변경 제안">
          <div className="small"><b>제안</b> — {prop.summary || '흐름을 이렇게 바꿉니다'}{prop.how === 'rule' && <span className="muted"> · 문장 모양으로 읽음</span>}</div>
          <ul className="small">
            {d.added_nodes.map((n) => <li key={`a${n.id}`}>노드 더하기 · {n.name} ({KIND[n.kind as NodeKind]?.label || n.kind})</li>)}
            {d.changed_nodes.map((n) => <li key={`c${n.id}`}>노드 바꾸기 · {n.name} — {n.fields.map((f) => FIELD_LABEL[f] || f).join(' · ')}</li>)}
            {d.removed_nodes.map((n) => <li key={`r${n.id}`}>노드 빼기 · {n.name}</li>)}
            {d.added_edges.map((e) => <li key={`ae${e.from}${e.to}`}>잇기 · {e.from_name} → {e.to_name}{e.label ? ` (${e.label})` : ''}</li>)}
            {d.removed_edges.map((e) => <li key={`re${e.from}${e.to}`}>연결 끊기 · {e.from_name} → {e.to_name}</li>)}
          </ul>
          {[...(prop.notes || []), ...(prop.note ? [prop.note] : [])].map((n) => <div key={n} className="small muted">{n}</div>)}
          {(prop.issues || []).filter((i) => i.level === 'error').length > 0 && <div className="small" style={{ color: 'var(--c-err)' }}>적용하면 고칠 곳 {(prop.issues || []).filter((i) => i.level === 'error').length}개가 남습니다 — 캔버스의 ! 표시</div>}
          <div className="row gap8 mt8"><Button size="sm" variant="primary" className="mf-apply" onClick={() => { onApply(normalize(prop.workflow)); setText('') }}>적용</Button><Button size="sm" onClick={() => setProp(null)}>취소</Button></div>
        </Card>
      )}
    </>
  )
}
const FIELD_LABEL: Record<string, string> = { name: '이름', when: '언제 맡기나', instructions: '지침', input: '넘길 입력', template: '틀', message: '보여 줄 내용', effort: '생각 깊이', model: '모델', code: '코드', lang: '코드 종류', target: '맡길 에이전트' }

/** 내 부품 만들기 — 노드를 골라 묶음으로 과제 볼륨에 저장 (과제 안에서 함께 씀). */
function PartModal({ c, flow, initial, onClose, onSaved }: { c: AgentCtx; flow: Flow; initial: string | null; onClose: () => void; onSaved: (p: Part2) => void }) {
  const cands = flow.nodes.filter((n) => n.kind !== 'input' && n.kind !== 'output')
  const [pick, setPick] = useState<string[]>(initial && cands.some((n) => n.id === initial) ? [initial] : [])
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [busy, setBusy] = useState(false)
  const saveIt = async () => {
    setBusy(true)
    try { onSaved(await flowApi.savePart(c.id, { name: name.trim(), description: desc.trim(), workflow: flow, nodes: pick })) }
    catch (e: any) { toast(e?.message || '저장하지 못했습니다', 'err') } finally { setBusy(false) }
  }
  return (
    <Modal title="내 부품 만들기" onClose={onClose}
      footer={<><Button onClick={onClose}>취소</Button><Button variant="primary" disabled={!name.trim() || !pick.length || busy} onClick={saveIt}>{busy ? '저장 중…' : '만들기'}</Button></>}>
      <div className="small muted mb8">자주 쓰는 노드 묶음을 부품으로 둡니다 — 과제 안에서 함께 쓰고, 넣을 때 고른 노드 뒤에 이어집니다</div>
      <Field label="부품 이름"><input className="input" autoFocus value={name} maxLength={60} placeholder="예) 요약 후 승인" onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="설명 (선택)"><input className="input" value={desc} maxLength={300} onChange={(e) => setDesc(e.target.value)} /></Field>
      <Field label={`묶을 노드 ${pick.length}개`} hint="고른 노드 사이의 연결도 함께 저장합니다">
        <div>
          {cands.map((n) => (
            <label key={n.id} className="row gap8 small"><input type="checkbox" checked={pick.includes(n.id)} onChange={(e) => setPick(e.target.checked ? [...pick, n.id] : pick.filter((x) => x !== n.id))} />
              <span>{n.name || n.id}</span><span className="small muted">{KIND[n.kind].label}</span></label>
          ))}
        </div>
      </Field>
    </Modal>
  )
}
type Part2 = { name: string }

function Preview({ c, flow, dirty, pstate, setPstate }: { c: AgentCtx; flow: Flow; dirty: boolean; pstate: PState; setPstate: (f: (s: PState) => PState) => void }) {
  const [input, setInput] = useState('')
  const [running, setRunning] = useState<'' | 'sync' | 'run'>('')
  const [done, setDone] = useState<any>(null)
  const [log, setLog] = useState<{ node: string; e: string; d: any }[]>([])
  const [traced, setTraced] = useState<{ trace_id: string; members: Record<string, { calls: number; ms: number; errors: number; status: string }> } | null | 'wait' | 'none'>(null)
  const ctl = useRef<AbortController | null>(null)
  // 감독형 — 미리보기가 끝나면 대표 트레이스의 스팬에서 부른 구성원 · 걸린 시간을 다시 읽어 캔버스에 확정 표시
  const confirmFromTrace = async (traceId: string) => {
    setTraced('wait')
    for (let i = 0; i < 4; i++) {
      await new Promise((r) => setTimeout(r, i ? 4000 : 2500))
      try {
        const t = await flowApi.previewTrace(c.id, traceId)
        setTraced(t)
        setPstate((s0) => {
          const s1 = { ...s0 }
          for (const [nid, m] of Object.entries(t.members)) s1[nid] = { ...(s1[nid] || {}), state: m.status === 'failed' ? 'failed' : 'succeeded', ms: m.ms, round: m.calls > 1 ? m.calls : undefined, trace_id: traceId }
          return s1
        })
        return
      } catch (e: any) { if (e?.status && e.status !== 404 && e.status !== 502) break }
    }
    setTraced('none')
  }
  const needsSelf = flow.nodes.some((n) => n.kind === 'agent' && n.target?.ref === 'self' && !n.disabled)
  const syncSelf = async (): Promise<boolean> => {
    // 대표(이 에이전트)를 부르는 흐름 — 미리보기 배치가 지금 초안(구성원 = 도구)이어야 함
    let st = await flowApi.previewStatus(c.id)
    if (!st.valid) { setDone({ ok: false, error: `초안에 고칠 곳이 있어 대표를 부를 수 없습니다 — ${(st.errors || []).map((e) => e.message).join(' · ')}` }); return false }
    if (st.state === 'ready') return true
    setRunning('sync')
    if (st.state !== 'running' && st.state !== 'queued') await flowApi.previewSync(c.id)
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => setTimeout(r, 4000))
      if (ctl.current?.signal.aborted) return false
      st = await flowApi.previewStatus(c.id)
      if (st.state === 'ready') return true
      if (st.state === 'failed') { setDone({ ok: false, error: '초안 반영에 실패했습니다 — 구성 탭 미리보기에서 원인을 확인하세요' }); return false }
    }
    setDone({ ok: false, error: '초안 반영이 오래 걸립니다 — 잠시 뒤 다시 실행하세요' })
    return false
  }
  const run = async () => {
    setDone(null); setLog([]); setPstate(() => ({})); setTraced(null)
    ctl.current = new AbortController()
    try {
      if (needsSelf && !(await syncSelf())) return
      setRunning('run')
      let leadTrace: string | null = null
      let viaMembers = false
      await flowApi.preview(c.id, { input, workflow: flow }, (e, d) => {
        if (e === 'done') setDone(d)
        else if (e === 'start') viaMembers = !!(d?.members || []).length
        else if (d?.node) {
          if (e === 'node_done' && d.trace_id && isSelf(d.node)) leadTrace = d.trace_id
          setPstate((s) => applyPreviewEvent(s, e, d)); setLog((l) => (e === 'node_start' || e === 'member_start' ? l : [...l, { node: d.node, e, d }]))
        }
      }, ctl.current.signal)
      if (viaMembers && leadTrace) confirmFromTrace(leadTrace)
    } catch (e: any) {
      setDone({ ok: false, error: e?.title || e?.message || '미리보기에 실패했습니다', issues: e?.extra?.issues })
    } finally { setRunning('') }
  }
  const name = (id: string) => flow.nodes.find((n) => n.id === id)?.name || id
  const nowRunning = Object.entries(pstate).find(([, v]) => v.state === 'running')?.[0]
  const isSelf = (id: string) => flow.nodes.find((n) => n.id === id)?.target?.ref === 'self'
  const who = [...new Set(log.filter((l) => (l.e === 'node_done' || l.e === 'member_done') && flow.nodes.find((n) => n.id === l.node)?.kind === 'agent' && !isSelf(l.node)).map((l) => name(l.node)))]
  const viaLead = flow.pattern === 'supervisor' && log.some((l) => l.e === 'node_done' && isSelf(l.node))
  const tm = traced && typeof traced === 'object' ? Object.entries(traced.members) : []
  return (
    <Card className="mf-pv mt12">
      <div className="row gap8">
        <b>미리보기</b>
        <input className="input" style={{ flex: 1 }} value={input} placeholder="이 에이전트에게 물어볼 질문" onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && input.trim() && !running && run()} aria-label="미리보기 질문" />
        <Button variant="primary" icon="play" disabled={!input.trim() || !!running} onClick={run}>{running === 'sync' ? '초안 반영 중…' : running ? '도는 중…' : '실행'}</Button>
        {running && <Button onClick={() => ctl.current?.abort()}>멈추기</Button>}
      </div>
      <div className="small muted">{dirty ? '저장 전 그림 그대로 돌립니다. ' : ''}내 권한으로 한 번 돌립니다 — 구성원은 각자 게시본, 게시 전 초안은 미리보기로 부르고 사람 확인은 승인한 것으로 봅니다</div>
      {log.length > 0
        ? <div className="mf-steps">
            {log.map((l, i) => (
              <div key={i} className={`mf-step ${l.node === nowRunning ? 'now' : ''} ${l.e === 'node_error' ? 'failed' : ''}`}>
                <div className="row between"><b>{i + 1}. {l.d.via ? '↳ ' : ''}{name(l.node)}{l.d.round ? ` · ${l.d.round}번째` : ''}{l.d.via ? ` — ${name(l.d.via)} 가 부름` : ''}</b>
                  <span className="small muted">{KIND[flow.nodes.find((n) => n.id === l.node)?.kind || 'transform']?.label}{l.d.ms != null ? ` · ${l.d.ms}ms` : ''}{l.d.branch ? ` · 갈래 ${l.d.branch === 'true' ? '맞음' : l.d.branch === 'false' ? '아님' : l.d.branch}` : ''}</span></div>
                {l.e === 'node_skip' && <div className="small muted">건너뜀{l.d.reason ? ` — ${l.d.reason}` : ''}</div>}
                {l.d.note && <div className="small muted">{l.d.note}</div>}
                {l.d.error && <div className="small" style={{ color: 'var(--c-err)' }}>{l.d.error}</div>}
                {l.d.output && <pre>{l.d.output}</pre>}
              </div>
            ))}
          </div>
        : !done && <div className="small muted">실행하면 지나는 노드가 캔버스에서 차례로 표시됩니다</div>}
      {done && (done.ok
        ? <Note tone="ok"><b>최종 답</b> — {who.length ? `답한 곳 ${who.join(' · ')}` : viaLead ? '대표가 혼자 답했습니다 — 구성원을 부르지 않음' : '대표가 답했습니다'} · 부른 횟수 {done.calls} · {done.ms}ms{done.steps ? ` · ${done.steps}걸음` : ''}
            {traced === 'wait' && <div className="small muted">트레이스에서 부른 구성원을 확인하는 중…</div>}
            {tm.length > 0 && <div className="small">트레이스로 확인 — {tm.map(([nid, m]) => `${name(nid)} ${m.calls}회 · ${(m.ms / 1000).toFixed(1)}초${m.errors ? ` · 실패 ${m.errors}` : ''}`).join(' · ')}</div>}
            {traced === 'none' && viaLead && <div className="small muted">트레이스가 아직 읽히지 않아 진행 표시는 대화 중 받은 이벤트 기준입니다</div>}
            <pre className="wf-pre">{done.answer}</pre></Note>
        : <Note tone="err">{done.error}{(done.issues || []).map((i: Issue) => <div key={i.message} className="small">{i.message}</div>)}</Note>)}
    </Card>
  )
}
