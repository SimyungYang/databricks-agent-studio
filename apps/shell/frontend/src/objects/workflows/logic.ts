// 흐름 캔버스 — pure graph helpers (unit-tested in workflows.test.ts). Shape = Agent Spec `spec.workflow`.
import type { IconName } from '../../shared/kit'

export type NodeKind = 'input' | 'output' | 'agent' | 'tool' | 'approval' | 'condition' | 'parallel' | 'join' | 'loop' | 'transform' | 'write_table' | 'llm' | 'code'
export interface Target { source: 'hub' | 'genie' | 'code' | 'a2a'; ref: string; name: string }
export interface Cond { left: string; op: 'eq' | 'ne' | 'gt' | 'ge' | 'lt' | 'le' | 'contains' | 'judge'; right: string; judge_prompt?: string | null }
export interface FlowNode {
  id: string; kind: NodeKind; name?: string; disabled?: boolean; ui?: { x: number; y: number }
  target?: Target | null; tool?: { kind: 'uc_function' | 'mcp_service'; ref: string; tool_name?: string | null } | null
  input?: string; output?: { format: 'text' | 'json'; path?: string | null }
  on_error?: 'fail' | 'continue' | 'retry'; retries?: number; timeout_s?: number; approval?: boolean
  approvers?: string[]; message?: string; task?: 'approve' | 'input' | 'choose'; choices?: string[]
  condition?: Cond | null; join?: { mode: 'all_success' | 'any_success' | 'all_done' } | null
  loop?: { mode: 'for_each' | 'until'; items: string; body: string[]; until?: Cond | null; max_iterations: number; concurrency: number } | null
  template?: string; table?: string; columns?: Record<string, string>
  // 구성원 · 그래프 디자이너 (T190J)
  when?: string; instructions?: string; model?: string | null; tools?: string[]
  lang?: 'set' | 'sql' | 'python'; code?: string; save_as?: string | null
  effort?: Effort; skills?: string[] // T190J2 — 생각 깊이 · 따를 스킬 (모델 호출)
}
export type Effort = 'auto' | 'low' | 'medium' | 'high'
export const EFFORT_LABEL: [Effort, string][] = [['auto', '자동'], ['low', '짧게'], ['medium', '보통'], ['high', '깊게']]
export interface FlowEdge { from: string; to: string; branch?: string | null; label?: string }
export interface StateField { name: string; type: 'text' | 'number' | 'list' | 'json'; reducer: 'replace' | 'append'; description?: string }
export interface RunCfg {
  mode: 'interactive' | 'batch' | 'both'
  schedule?: { cron: string; timezone: string; paused: boolean } | null
  trigger: { kind: string; url?: string | null; tables: string[]; [k: string]: any }
  parameters: { name: string; default: string; description: string }[]
  run_as: { kind: 'owner' | 'service_principal'; application_id?: string | null }
  notifications: { on_start: string[]; on_success: string[]; on_failure: string[]; on_approval: string[]; [k: string]: any }
  limits: { timeout_s: number; max_concurrent_runs: number; budget_policy_id?: string | null; max_node_calls: number }
}
export interface Flow { pattern: string; nodes: FlowNode[]; edges: FlowEdge[]; run: RunCfg; state?: StateField[]; max_steps?: number }
export interface Issue { rule: string; message: string; node?: string | null; level: 'error' | 'warn' }

export const KIND: Record<NodeKind, { label: string; icon: IconName; group: string }> = {
  input: { label: '시작', icon: 'play', group: '흐름' },
  llm: { label: '모델 호출', icon: 'model', group: '모델' },
  code: { label: '코드 · 상태 쓰기', icon: 'code', group: '코드 (Python · SQL)' },
  output: { label: '끝', icon: 'check', group: '흐름' },
  agent: { label: '맡길 에이전트', icon: 'agent', group: '에이전트' },
  tool: { label: '도구', icon: 'tool', group: '도구' },
  approval: { label: '사람 확인', icon: 'approval', group: '사람 확인' },
  write_table: { label: '표 쓰기', icon: 'table', group: '일하는 노드' },
  condition: { label: '조건 분기', icon: 'route', group: '조건' },
  parallel: { label: '병렬', icon: 'layers', group: '흐름 제어' },
  join: { label: '합치기', icon: 'grid', group: '흐름 제어' },
  loop: { label: '반복', icon: 'refresh', group: '흐름 제어' },
  transform: { label: '입력 · 출력 변환', icon: 'edit', group: '흐름 제어' },
}
/** Node kinds the current Spec accepts (write_table waits for the Spec field). */
export const PALETTE: NodeKind[] = ['llm', 'agent', 'tool', 'condition', 'approval', 'code', 'parallel', 'join', 'loop', 'transform']
export const SOURCE_LABEL: Record<Target['source'], string> = { hub: '허브 에이전트', genie: 'Genie 에이전트', code: '코드 에이전트', a2a: '외부 A2A' }
export const OP_LABEL: Record<Cond['op'], string> = {
  eq: '같음', ne: '다름', gt: '보다 큼', ge: '이상', lt: '보다 작음', le: '이하', contains: '포함', judge: '모델 판정(예/아니오)',
}

export const NODE_W = 196
export const NODE_H = 64

export function defaultRun(): RunCfg {
  return {
    mode: 'interactive', schedule: null, trigger: { kind: 'none', url: null, tables: [] }, parameters: [],
    run_as: { kind: 'owner', application_id: null },
    notifications: { on_start: [], on_success: [], on_failure: [], on_approval: [] },
    limits: { timeout_s: 3600, max_concurrent_runs: 1, budget_policy_id: null, max_node_calls: 30 },
  }
}

export function emptyFlow(): Flow {
  return {
    pattern: 'custom',
    nodes: [{ id: 'start', kind: 'input', name: '입력', ui: { x: 60, y: 200 } }, { id: 'finish', kind: 'output', name: '최종 답', template: '{{input}}', ui: { x: 540, y: 200 } }],
    edges: [{ from: 'start', to: 'finish' }], run: defaultRun(),
  }
}

export function normalize(raw: any): Flow {
  const f = raw || emptyFlow()
  return { pattern: f.pattern || 'custom', nodes: (f.nodes || []).map((n: any) => ({ ...n })), edges: (f.edges || []).map((e: any) => ({ ...e })), run: { ...defaultRun(), ...(f.run || {}) },
    state: (f.state || []).map((x: any) => ({ type: 'text', reducer: 'replace', description: '', ...x })), max_steps: f.max_steps ?? 25 }
}

export function newId(flow: Flow, kind: NodeKind): string {
  const base = kind === 'write_table' ? 'write' : kind
  for (let i = 1; ; i++) { const id = `${base}_${i}`; if (!flow.nodes.some((n) => n.id === id)) return id }
}

function seedNode(kind: NodeKind, id: string, x: number, y: number): FlowNode {
  const n: FlowNode = { id, kind, name: KIND[kind].label, ui: { x, y } }
  if (kind === 'agent') Object.assign(n, { target: { source: 'hub', ref: '', name: '' }, input: '{{input}}', timeout_s: 600, on_error: 'fail' })
  if (kind === 'tool') Object.assign(n, { tool: { kind: 'uc_function', ref: '' }, input: '{}', timeout_s: 300 })
  if (kind === 'approval') Object.assign(n, { message: '{{input}}', task: 'approve', timeout_s: 3600 })
  if (kind === 'condition') n.condition = { left: '{{input}}', op: 'contains', right: '' }
  if (kind === 'join') n.join = { mode: 'all_success' }
  if (kind === 'loop') n.loop = { mode: 'until', items: '', body: [], until: { left: '', op: 'contains', right: '통과' }, max_iterations: 3, concurrency: 1 }
  if (kind === 'transform' || kind === 'output') n.template = '{{input}}'
  if (kind === 'write_table') Object.assign(n, { table: '', columns: {} })
  if (kind === 'llm') Object.assign(n, { input: '{{input}}', instructions: '', tools: [], timeout_s: 600 })
  if (kind === 'code') Object.assign(n, { lang: 'set', template: '', code: '', save_as: null, timeout_s: 300 })
  return n
}

/** Add a node; when `after` is given it is inserted on that node's outgoing edges (Jobs "태스크 추가" behaviour). */
export function addNode(flow: Flow, kind: NodeKind, after?: string | null): { flow: Flow; id: string } {
  const id = newId(flow, kind)
  const src = after ? flow.nodes.find((n) => n.id === after) : null
  const x = (src?.ui?.x ?? 60) + (src ? NODE_W + 44 : 0)
  const y = src?.ui?.y ?? 60 + flow.nodes.length * 20
  const node = seedNode(kind, id, x, y)
  let edges = flow.edges
  if (src) {
    const outs = flow.edges.filter((e) => e.from === src.id)
    edges = flow.edges.filter((e) => e.from !== src.id).concat({ from: src.id, to: id }, ...outs.map((e) => ({ ...e, from: id, branch: null })))
    if (src.kind === 'condition') edges = edges.map((e) => (e.from === src.id && e.to === id ? { ...e, branch: 'true' } : e))
    if (node.kind !== 'input' && node.input === '{{input}}' && src.kind !== 'input' && src.kind !== 'parallel') node.input = `{{nodes.${src.id}.output}}`
  }
  const shifted = src ? flow.nodes.map((n) => (n.ui && n.ui.x >= x && n.id !== src.id && reachable(flow, src.id).has(n.id) ? { ...n, ui: { x: n.ui.x + NODE_W + 44, y: n.ui.y } } : n)) : flow.nodes
  return { flow: { ...flow, pattern: designed(flow.pattern), nodes: [...shifted, node], edges }, id }
}

export function reachable(flow: Flow, from: string): Set<string> {
  const seen = new Set<string>(); const stack = [from]
  while (stack.length) { const c = stack.pop()!; for (const e of flow.edges) if (e.from === c && !seen.has(e.to)) { seen.add(e.to); stack.push(e.to) } }
  return seen
}

/** True when connecting would loop back. Allowed only for 대화형 (반복 한도 걸음 안에서 돕니다). */
export function makesCycle(flow: Flow, from: string, to: string): boolean {
  return from === to || reachable(flow, to).has(from)
}

export function connect(flow: Flow, from: string, to: string, branch?: string | null): Flow {
  if (from === to || flow.edges.some((e) => e.from === from && e.to === to)) return flow
  if (reachable(flow, to).has(from) && flow.run.mode !== 'interactive') return flow // 예약 · 배치는 고리 금지
  const src = flow.nodes.find((n) => n.id === from)
  const br = src?.kind === 'condition' ? (branch || (flow.edges.some((e) => e.from === from && e.branch === 'true') ? 'false' : 'true')) : null
  const label = src?.kind === 'llm' && flow.edges.some((e) => e.from === from) ? `갈래 ${flow.edges.filter((e) => e.from === from).length + 1}` : undefined
  return { ...flow, pattern: designed(flow.pattern), edges: [...flow.edges, { from, to, branch: br, ...(label ? { label } : {}) }] }
}

/** Editing the graph by hand keeps ReAct · custom; a 부르는 방식 graph becomes 'custom' (직접 그린 흐름). */
export function designed(p: string): string {
  // 감독형은 대표 → 구성원(도구) 모양을 지키는 한 그대로 (구성원이 대표의 도구로 접힘)
  return p === 'react' || p === 'supervisor' ? p : 'custom'
}

export function disconnect(flow: Flow, from: string, to: string): Flow {
  return { ...flow, edges: flow.edges.filter((e) => !(e.from === from && e.to === to)) }
}

/** Delete: incoming edges are re-attached to the node's successors so the chain stays connected. */
export function removeNode(flow: Flow, id: string): Flow {
  const ins = flow.edges.filter((e) => e.to === id)
  const outs = flow.edges.filter((e) => e.from === id)
  const keep = flow.edges.filter((e) => e.from !== id && e.to !== id)
  const bridged = ins.flatMap((i) => outs.map((o) => ({ from: i.from, to: o.to, branch: i.branch ?? null })))
  const edges = [...keep]
  for (const b of bridged) if (!edges.some((e) => e.from === b.from && e.to === b.to)) edges.push(b)
  const nodes = flow.nodes.filter((n) => n.id !== id).map((n) => (n.loop ? { ...n, loop: { ...n.loop, body: n.loop.body.filter((b) => b !== id) } } : n))
  return { ...flow, pattern: designed(flow.pattern), nodes, edges }
}

export function duplicateNode(flow: Flow, id: string): { flow: Flow; id: string } {
  const src = flow.nodes.find((n) => n.id === id)
  if (!src || src.kind === 'input' || src.kind === 'output') return { flow, id }
  const nid = newId(flow, src.kind)
  const copy: FlowNode = JSON.parse(JSON.stringify(src))
  copy.id = nid
  copy.name = `${src.name || KIND[src.kind].label} 사본`
  copy.ui = { x: (src.ui?.x ?? 0) + 24, y: (src.ui?.y ?? 0) + NODE_H + 28 }
  const edges = [...flow.edges, ...flow.edges.filter((e) => e.to === id).map((e) => ({ ...e, to: nid })), ...flow.edges.filter((e) => e.from === id).map((e) => ({ ...e, from: nid }))]
  return { flow: { ...flow, pattern: designed(flow.pattern), nodes: [...flow.nodes, copy], edges }, id: nid }
}

export function toggleNode(flow: Flow, id: string): Flow {
  return { ...flow, nodes: flow.nodes.map((n) => (n.id === id && n.kind !== 'input' && n.kind !== 'output' ? { ...n, disabled: !n.disabled } : n)) }
}

export function updateNode(flow: Flow, id: string, patch: Partial<FlowNode>): Flow {
  return { ...flow, nodes: flow.nodes.map((n) => (n.id === id ? { ...n, ...patch } : n)) }
}

export function moveNode(flow: Flow, id: string, x: number, y: number): Flow {
  return updateNode(flow, id, { ui: { x: Math.round(x / 4) * 4, y: Math.round(y / 4) * 4 } })
}

/** Left-to-right layered layout (longest path from the entry) — used when nodes have no positions. */
export function autoLayout(flow: Flow): Flow {
  const level: Record<string, number> = {}
  const ids = flow.nodes.map((n) => n.id)
  const indeg: Record<string, number> = Object.fromEntries(ids.map((i) => [i, 0]))
  flow.edges.forEach((e) => { if (e.to in indeg) indeg[e.to]++ })
  const queue = ids.filter((i) => indeg[i] === 0)
  queue.forEach((i) => { level[i] = 0 })
  while (queue.length) {
    const c = queue.shift()!
    for (const e of flow.edges.filter((x) => x.from === c)) {
      level[e.to] = Math.max(level[e.to] ?? 0, level[c] + 1)
      if (--indeg[e.to] === 0) queue.push(e.to)
    }
  }
  const body = new Set(flow.nodes.flatMap((n) => n.loop?.body || []))
  flow.nodes.forEach((n) => {
    if (level[n.id] === undefined) {
      const owner = flow.nodes.find((o) => o.loop?.body.includes(n.id))
      level[n.id] = owner ? (level[owner.id] ?? 0) + 1 + owner.loop!.body.indexOf(n.id) : 0
    }
  })
  const cols: Record<number, string[]> = {}
  ids.forEach((i) => { (cols[level[i]] ||= []).push(i) })
  const pos: Record<string, { x: number; y: number }> = {}
  Object.entries(cols).forEach(([lv, list]) => list.forEach((id, k) => {
    pos[id] = { x: 60 + Number(lv) * (NODE_W + 56), y: 200 + (k - (list.length - 1) / 2) * (NODE_H + 40) + (body.has(id) ? 0 : 0) }
  }))
  return { ...flow, nodes: flow.nodes.map((n) => ({ ...n, ui: pos[n.id] })) }
}

export function needsLayout(flow: Flow): boolean {
  return flow.nodes.some((n) => !n.ui) || new Set(flow.nodes.map((n) => `${n.ui?.x},${n.ui?.y}`)).size < flow.nodes.length
}

/** Cubic edge path from the right side of `a` to the left side of `b`. */
export function edgePath(a: { x: number; y: number }, b: { x: number; y: number }): string {
  const x1 = a.x + NODE_W, y1 = a.y + NODE_H / 2, x2 = b.x, y2 = b.y + NODE_H / 2
  if (x2 < x1 - 8) { // 되돌아가는 연결 — 노드 아래로 돌아 들어감
    const low = Math.max(y1, y2) + NODE_H + 30
    return `M${x1},${y1} C${x1 + 70},${y1} ${x1 + 70},${low} ${(x1 + x2) / 2},${low} S${x2 - 70},${y2} ${x2},${y2}`
  }
  const dx = Math.max(40, Math.abs(x2 - x1) / 2)
  return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`
}

export function bounds(flow: Flow): { x: number; y: number; w: number; h: number } {
  if (!flow.nodes.length) return { x: 0, y: 0, w: 800, h: 400 }
  const xs = flow.nodes.map((n) => n.ui?.x ?? 0), ys = flow.nodes.map((n) => n.ui?.y ?? 0)
  const x = Math.min(...xs) - 40, y = Math.min(...ys) - 40
  return { x, y, w: Math.max(...xs) + NODE_W + 40 - x, h: Math.max(...ys) + NODE_H + 40 - y }
}

/** One-line description under the node title. */
export function subtitle(n: FlowNode): string {
  switch (n.kind) {
    case 'agent': return n.target?.ref ? `${SOURCE_LABEL[n.target.source]} · ${n.target.name || n.target.ref}` : '맡길 에이전트를 고르세요'
    case 'tool': return n.tool?.ref ? n.tool.ref.split('.').pop() || n.tool.ref : '부를 도구를 고르세요'
    case 'approval': return n.task === 'input' ? '답 입력' : n.task === 'choose' ? `고르기 ${n.choices?.length || 0}개` : '승인 · 반려'
    case 'condition': return n.condition ? `${short(n.condition.left)} ${OP_LABEL[n.condition.op]} ${short(n.condition.right)}`.trim() : ''
    case 'join': return { all_success: '모두 성공하면', any_success: '하나라도 성공하면', all_done: '모두 끝나면' }[n.join?.mode || 'all_success']
    case 'loop': return n.loop?.mode === 'for_each' ? `목록마다 · 동시 ${n.loop.concurrency}` : `통과할 때까지 · 최대 ${n.loop?.max_iterations ?? 3}회`
    case 'write_table': return n.table || '쓸 표를 고르세요'
    case 'input': return '질문 · 매개변수'
    case 'output': return '흐름의 답'
    case 'llm': {
      const bits = [n.skills?.length ? `스킬 ${n.skills.map((x) => x.split('.').pop()).join(' · ')}` : '', n.tools?.length ? `도구 ${n.tools.length}개` : '',
        n.effort && n.effort !== 'auto' ? `생각 ${EFFORT_LABEL.find(([k]) => k === n.effort)?.[1]}` : ''].filter(Boolean)
      return bits.length ? bits.join(' · ') : short(n.instructions || '') || '지침과 과제 모델'
    }
    case 'code': return n.lang === 'sql' ? 'SQL' : n.lang === 'python' ? 'Python' : n.save_as ? `상태 ${n.save_as} 에 쓰기` : '상태 쓰기'
    default: return short(n.template || '')
  }
}

function short(t: string): string {
  return (t || '').replace(/\{\{\s*nodes\.([a-z0-9_]+)\.output\s*\}\}/g, '[$1]').replace(/\{\{\s*state\.([a-z0-9_]+)\s*\}\}/g, '[$1]').replace(/\{\{\s*input\s*\}\}/g, '[입력]').slice(0, 26)
}

export function issuesByNode(issues: Issue[]): Record<string, Issue[]> {
  const out: Record<string, Issue[]> = {}
  for (const i of issues) if (i.node) (out[i.node] ||= []).push(i)
  return out
}

/** Template variables offered in the node form ("넘길 입력" helper chips). */
export function variablesFor(flow: Flow, id: string): { label: string; value: string }[] {
  const ups = new Set<string>(); const stack = flow.edges.filter((e) => e.to === id).map((e) => e.from)
  while (stack.length) { const c = stack.pop()!; if (ups.has(c)) continue; ups.add(c); flow.edges.filter((e) => e.to === c).forEach((e) => stack.push(e.from)) }
  const owner = flow.nodes.find((n) => n.loop?.body.includes(id))
  const vars = [{ label: '흐름 입력', value: '{{input}}' }]
  if (owner?.loop?.mode === 'for_each') vars.push({ label: '반복 항목', value: '{{item}}' })
  if (owner) owner.loop!.body.filter((b) => b !== id).forEach((b) => ups.add(b))
  flow.run.parameters.forEach((p) => vars.push({ label: `매개변수 ${p.name}`, value: `{{params.${p.name}}}` }))
  ;(flow.state || []).forEach((f) => vars.push({ label: `상태 ${f.name}`, value: `{{state.${f.name}}}` }))
  flow.nodes.filter((n) => ups.has(n.id) && !['input', 'parallel'].includes(n.kind)).forEach((n) => vars.push({ label: n.name || n.id, value: `{{nodes.${n.id}.output}}` }))
  return vars
}

export type NodeRunState = 'waiting' | 'running' | 'succeeded' | 'failed' | 'skipped' | 'canceled'
export const RUN_LABEL: Record<string, string> = { waiting: '대기', running: '진행 중', succeeded: '완료', failed: '실패', skipped: '건너뜀', canceled: '취소' }
export type RunMark = { state: NodeRunState; output?: string; error?: string; ms?: number; trace_id?: string; round?: number; via?: string; calls?: number }

/** Preview SSE events → node states (start → running, done → succeeded, error → failed, skip → skipped).
 *  감독형: member_start · member_done = 대표가 도구로 부른 구성원 (런타임 도구 이벤트, 같은 번호 부르기는 회차로 셈). */
export function applyPreviewEvent(st: Record<string, RunMark>, e: string, d: any) {
  const n = d?.node
  if (!n) return st
  if (e === 'member_start') return { ...st, [n]: { ...(st[n] || {}), state: 'running' as NodeRunState, via: d.via, calls: (st[n]?.calls || 0) + 1 } }
  if (e === 'member_done') return { ...st, [n]: { ...(st[n] || {}), state: 'succeeded' as NodeRunState, output: d.output, ms: d.ms, via: d.via, round: (st[n]?.calls || 0) > 1 ? st[n]?.calls : undefined } }
  if (e === 'member_error') return { ...st, [n]: { ...(st[n] || {}), state: 'failed' as NodeRunState, error: d.error || d.output, ms: d.ms, via: d.via } }
  if (e === 'node_start') return { ...st, [n]: { ...(st[n] || {}), state: 'running' as NodeRunState } }
  if (e === 'node_done') return { ...st, [n]: { state: 'succeeded' as NodeRunState, output: d.output, ms: d.ms, trace_id: d.trace_id, round: d.round ?? d.rounds } }
  if (e === 'node_error') return { ...st, [n]: { state: 'failed' as NodeRunState, error: d.error, ms: d.ms } }
  if (e === 'node_skip') return { ...st, [n]: { state: 'skipped' as NodeRunState, error: d.reason } }
  return st
}

export function cronHuman(cron?: string | null): string {
  if (!cron) return '일정 없음'
  const p = cron.trim().split(/\s+/)
  if (p.length >= 6 && /^\d+$/.test(p[1]) && /^\d+$/.test(p[2])) {
    const hhmm = `${p[2].padStart(2, '0')}:${p[1].padStart(2, '0')}`
    if (p[5] === 'MON-FRI') return `평일 ${hhmm}`
    if (p[3] === '*' || p[3] === '?') return p[5] === '*' || p[5] === '?' ? `매일 ${hhmm}` : `매주 ${p[5]} ${hhmm}`
  }
  return cron
}

export const CRON_PRESETS: [string, string][] = [['매일 07:00', '0 0 7 * * ?'], ['평일 09:00', '0 0 9 ? * MON-FRI'], ['매시 정각', '0 0 * * * ?'], ['매주 월 08:00', '0 0 8 ? * MON']]

/** 예약 · 배치에서 못 부르는 맡길 에이전트 — 리드 결정(실행 SP 없음): Genie 만 됨. null = 됨. (Spec W09 와 같은 글) */
export const BATCH_AGENT_RULE = '예약 · 배치 실행은 실행한 사람의 권한을 대신 쓸 수 없어 사내 게시 에이전트를 부르지 못합니다 — 지금은 Genie · UC 함수 · 모델 호출 · 코드 노드만 돕니다'
export function batchBlocked(t?: Target | null): string | null {
  if (!t) return null
  if (t.source === 'genie') return null
  if (t.ref === 'self') return '대표(이 에이전트)는 예약 · 배치에서 부를 수 없습니다 — 지금은 Genie · UC 함수 · 모델 호출 · 코드 노드만 돕니다'
  if (t.source === 'a2a') return '외부 A2A 에이전트는 예약 · 배치에서 아직 부를 수 없습니다 — 지금은 Genie · UC 함수 · 모델 호출 · 코드 노드만 돕니다'
  return BATCH_AGENT_RULE
}

/** 내 부품(저장한 노드 묶음)을 흐름에 넣기 — 이름표를 새로 매기고, 묶음의 첫 노드(들어오는 연결 없음)를 `after` 뒤에,
 *  마지막 노드(나가는 연결 없음)를 `after` 의 원래 다음 노드에 이음. 위치 = after 오른쪽(또는 x, y). */
export function insertGroup(flow: Flow, part: { nodes: FlowNode[]; edges: FlowEdge[] }, after?: string | null, at?: { x: number; y: number }): { flow: Flow; ids: string[] } {
  if (!part.nodes.length) return { flow, ids: [] }
  const map: Record<string, string> = {}
  let f = flow
  const nodes: FlowNode[] = []
  for (const n of part.nodes) {
    const id = newId({ ...f, nodes: [...f.nodes, ...nodes] }, n.kind)
    map[n.id] = id
    nodes.push({ ...JSON.parse(JSON.stringify(n)), id })
  }
  const src = after ? flow.nodes.find((n) => n.id === after) : null
  const ox = at?.x ?? ((src?.ui?.x ?? 60) + NODE_W + 44), oy = at?.y ?? (src?.ui?.y ?? 200)
  for (const n of nodes) {
    n.ui = { x: ox + (n.ui?.x ?? 0), y: oy + (n.ui?.y ?? 0) }
    if (n.loop) n.loop = { ...n.loop, body: n.loop.body.map((b) => map[b]).filter(Boolean) }
    for (const k of ['input', 'template', 'instructions', 'message', 'code'] as const) {
      const v = n[k]
      if (typeof v === 'string') (n as any)[k] = v.replace(/\{\{\s*nodes\.([a-z0-9_]+)\.output\s*\}\}/g, (m0, id) => (map[id] ? `{{nodes.${map[id]}.output}}` : m0))
    }
  }
  const inner = part.edges.filter((e) => map[e.from] && map[e.to]).map((e) => ({ ...e, from: map[e.from], to: map[e.to] }))
  const ids = nodes.map((n) => n.id)
  const heads = ids.filter((i) => !inner.some((e) => e.to === i))
  const tails = ids.filter((i) => !inner.some((e) => e.from === i))
  let edges = [...flow.edges, ...inner]
  if (src) {
    const outs = flow.edges.filter((e) => e.from === src.id)
    edges = edges.filter((e) => e.from !== src.id || !outs.includes(e))
    heads.forEach((h0) => edges.push({ from: src.id, to: h0 }))
    tails.forEach((t) => outs.forEach((o) => edges.push({ from: t, to: o.to })))
  }
  f = { ...flow, pattern: designed(flow.pattern), nodes: [...flow.nodes, ...nodes], edges }
  return { flow: f, ids }
}
