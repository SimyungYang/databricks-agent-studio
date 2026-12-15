// 플레이그라운드 — pure state · request builders (unit-tested in playground.test.ts). No React here.

export interface ModelParam {
  id: 'temperature' | 'max_tokens' | 'reasoning_effort'
  label: string
  kind: 'number' | 'choice'
  min?: number; max?: number; step?: number
  choices?: [string, string][]
  default: number | string
}
export interface ModelItem {
  name: string; label: string; kind: 'project' | 'custom' | 'foundation' | 'allowed'; default: boolean; locked?: boolean; lock_reason?: string | null
  capabilities: Record<string, boolean>; params: ModelParam[]; routed_model?: string | null
  speed: string; cost: string; price_in: number; price_out: number
}
export interface ToolPick { path: string; label: string; tools: string[]; source: string }
export interface FunctionDef { name: string; description: string; parameters: Record<string, unknown> }
export interface SkillPick { ref: string; name: string; description?: string }
export interface Attachment { name: string; text: string; parsed: boolean; chars?: number }

export interface Settings {
  project: string | null
  model: string | null
  params: Record<string, number | string>
  system: string
  tools: ToolPick[]
  functions: FunctionDef[]
  skills: SkillPick[]
  attachments: Attachment[]
  /** 세션 작업 공간 — Databricks Sandbox + 과제 볼륨의 세션 폴더 */
  workspace: boolean
}

export const EMPTY_SETTINGS: Settings = {
  project: null, model: null, params: {}, system: '', tools: [], functions: [], skills: [], attachments: [], workspace: false,
}

/** One workspace (sandbox + folder) per compare pane — panes never share files. */
export function paneSession(base: string, pane: number): string {
  return `${base}-p${pane}`.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 80)
}

// ── conversation (one pane = one model) ───────────────────────────────────────────
export interface ToolStep { id: string; name: string; label?: string; source?: string; args: unknown; ok?: boolean; pending?: boolean; text?: string; ms?: number; truncated?: boolean }
export interface Turn {
  question: string
  answer: string
  status: 'streaming' | 'done' | 'error'
  tools: ToolStep[]
  error?: { code: string; message: string; detail?: string }
  stats?: { latency_ms: number; first_token_ms?: number | null; usage?: Record<string, number>; cost?: number | null; tool_calls?: number }
  trace?: { trace_id: string; url: string }
}
export interface Pane { model: string; turns: Turn[] }

export type PaneEvent =
  | { t: 'ask'; question: string }
  | { t: 'sse'; event: string; data: any }
  | { t: 'fail'; message: string; code?: string }
  | { t: 'reset' }

export function paneReducer(p: Pane, e: PaneEvent): Pane {
  if (e.t === 'reset') return { ...p, turns: [] }
  if (e.t === 'ask') return { ...p, turns: [...p.turns, { question: e.question, answer: '', status: 'streaming', tools: [] }] }
  const turns = p.turns.slice()
  const i = turns.length - 1
  if (i < 0) return p
  const cur = { ...turns[i], tools: turns[i].tools.slice() }
  if (e.t === 'fail') {
    cur.status = 'error'
    cur.error = { code: e.code || 'CLIENT', message: e.message }
  } else {
    const d = e.data || {}
    switch (e.event) {
      case 'delta': cur.answer += d.content || ''; break
      case 'tool_call': cur.tools.push({ id: d.id, name: d.name, label: d.label, source: d.source, args: d.arguments }); break
      case 'tool_result': {
        const k = cur.tools.findIndex((s) => s.id === d.id)
        if (k >= 0) cur.tools[k] = { ...cur.tools[k], ok: d.ok, pending: d.pending, text: d.text, ms: d.ms, truncated: d.truncated }
        break
      }
      case 'done': cur.status = cur.status === 'error' ? 'error' : 'done'; cur.stats = d; break
      case 'error': cur.status = 'error'; cur.error = { code: d.code, message: d.message, detail: d.detail }; break
      case 'trace': cur.trace = { trace_id: d.trace_id, url: d.url }; break
    }
  }
  turns[i] = cur
  return { ...p, turns }
}

/** Earlier finished turns → chat history for the next request (failed turns are left out). */
export function history(p: Pane, next: string): { role: 'user' | 'assistant'; content: string }[] {
  const out: { role: 'user' | 'assistant'; content: string }[] = []
  for (const t of p.turns) {
    if (t.status !== 'done') continue
    out.push({ role: 'user', content: t.question }, { role: 'assistant', content: t.answer || '(도구만 썼습니다)' })
  }
  out.push({ role: 'user', content: next })
  return out.slice(-40)
}

/** Skills MCP needs the model to know which skill names exist → a short list after the user's prompt. */
export function systemWithSkills(system: string, skills: SkillPick[]): string {
  if (!skills.length) return system
  const list = skills.map((s) => `- ${s.ref}${s.description ? ` — ${s.description.slice(0, 120)}` : ''}`).join('\n')
  return `${system ? system + '\n\n' : ''}필요하면 아래 스킬을 load_skill(full_name=전체 이름)로 불러와 그 절차를 따릅니다.\n${list}`
}

/** Skills chosen in the picker → one Skills MCP server per schema (load_skill · get_skill_files only). */
export function skillTools(skills: SkillPick[]): ToolPick[] {
  const schemas = Array.from(new Set(skills.map((s) => s.ref.split('.').slice(0, 2).join('.'))))
  return schemas.map((sc) => ({ path: `/ai-gateway/skills/?schema=${sc}`, label: '스킬', tools: ['load_skill', 'get_skill_files'], source: 'skills' }))
}

export function allTools(s: Settings): ToolPick[] {
  const own = s.tools.filter((t) => t.source !== 'skills')
  return [...own, ...skillTools(s.skills)]
}

function numOrNull(v: unknown): number | null { return typeof v === 'number' && Number.isFinite(v) ? v : null }

/** Settings + pane → POST /api/playground/chat body. Only params the model supports are sent. */
export function chatBody(s: Settings, model: ModelItem | undefined, messages: { role: string; content: string }[], sessionId: string) {
  const supported = new Set((model?.params || []).map((p) => p.id))
  const pv = (id: string) => (supported.has(id as any) ? s.params[id] ?? model?.params.find((p) => p.id === id)?.default : undefined)
  return {
    project_key: s.project, model: model?.name || s.model,
    system: systemWithSkills(s.system, s.skills) || null,
    messages,
    temperature: numOrNull(pv('temperature')),
    max_tokens: numOrNull(pv('max_tokens')) ?? 1024,
    reasoning_effort: (pv('reasoning_effort') as string | undefined) || null,
    tools: allTools(s).map(({ path, label, tools }) => ({ path, label, tools })),
    functions: s.functions,
    attachments: s.attachments.map(({ name, text }) => ({ name, text })),
    workspace: s.workspace,
    session_id: sessionId,
  }
}

/** Same setup for "코드 받기" (first question of the first pane as the example). */
export function exportBody(s: Settings, model: ModelItem | undefined, question?: string) {
  const b = chatBody(s, model, [], '')
  return {
    project_key: b.project_key, model: b.model, system: b.system, question: question || null,
    temperature: b.temperature, max_tokens: b.max_tokens, reasoning_effort: b.reasoning_effort,
    tools: b.tools, functions: b.functions, skills: s.skills.map((k) => k.ref), workspace: s.workspace,
  }
}

export function canSend(s: Settings): string | null {
  if (!s.project) return '과제를 고르세요'
  if (!s.model) return '모델을 고르세요'
  return null
}

// ── tool picks ─────────────────────────────────────────────────────────────────
export function addTool(list: ToolPick[], pick: ToolPick): ToolPick[] {
  const i = list.findIndex((t) => t.path === pick.path)
  if (i < 0) return pick.tools.length ? [...list, pick] : list
  const merged = { ...list[i], tools: Array.from(new Set([...list[i].tools, ...pick.tools])) }
  return list.map((t, k) => (k === i ? merged : t))
}

export function removeTool(list: ToolPick[], path: string, name?: string): ToolPick[] {
  if (!name) return list.filter((t) => t.path !== path)
  return list.map((t) => (t.path === path ? { ...t, tools: t.tools.filter((n) => n !== name) } : t)).filter((t) => t.tools.length)
}

/** Readable chip text for one tool (MCP names like c__s__fn → fn). */
export function toolChipLabel(source: string, label: string, name: string): string {
  const leaf = name.includes('__') ? name.split('__').pop()! : name
  if (source === 'genie' || source === 'search') return label
  return leaf === label ? leaf : `${label} · ${leaf.replace(/_/g, ' ')}`
}

export function validateFunction(name: string, description: string, schemaText: string): { fn?: FunctionDef; error?: string } {
  if (!/^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$/.test(name)) return { error: '함수 이름은 영문 · 숫자 · 밑줄 64자 이내로 적습니다' }
  let parameters: any
  try {
    parameters = schemaText.trim() ? JSON.parse(schemaText) : { type: 'object', properties: {} }
  } catch {
    return { error: '매개변수 형식(JSON)이 올바르지 않습니다' }
  }
  if (!parameters || parameters.type !== 'object') return { error: '매개변수는 type 이 object 인 JSON 스키마여야 합니다' }
  return { fn: { name, description, parameters } }
}

// ── numbers ──────────────────────────────────────────────────────────────────────
export function fmtSec(ms?: number | null): string {
  if (ms == null) return '—'
  return `${(ms / 1000).toFixed(1)}초`
}
export function fmtCost(usd?: number | null): string {
  if (usd == null) return '—'
  if (usd === 0) return '$0'
  return usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(3)}`
}
export function fmtTokens(u?: Record<string, number>): string {
  if (!u) return '—'
  const t = u.total_tokens ?? (u.prompt_tokens || 0) + (u.completion_tokens || 0)
  return `${t.toLocaleString('ko-KR')} 토큰`
}

/** Pane head summary — last finished turn: "2.4초 · 312 토큰 · $0.0012". */
export function paneStats(p: Pane): string | null {
  const last = [...p.turns].reverse().find((t) => t.stats)
  if (!last?.stats) return null
  return `${fmtSec(last.stats.latency_ms)} · ${fmtTokens(last.stats.usage)} · ${fmtCost(last.stats.cost)}`
}

export const MAX_COMPARE = 3

/** Next compare pane: an unused allowed model that is not the same model the project service routes to. */
export function nextCompareModel(models: ModelItem[], used: string[]): string | null {
  const same = new Set(used.flatMap((u) => {
    const m = models.find((x) => x.name === u)
    const routed = m?.routed_model ? `system.ai.${m.routed_model.split('.').pop()!.replace(/^databricks-/, '')}` : null
    return routed ? [u, routed] : [u]
  }))
  // 과제 모델 서비스(agt_<과제>.<모델 키>) 먼저, 그다음 허용된 기반 모델. 잠긴(정책 등급 밖) 모델은 고르지 않음.
  const free = models.filter((m) => !same.has(m.name) && !m.locked)
  const pool = [...free.filter((m) => m.kind === 'custom'), ...free.filter((m) => m.kind === 'allowed' || m.kind === 'foundation')]
  return (pool[0] || models.find((m) => !used.includes(m.name) && !m.locked))?.name || null
}

/** Tool arguments · results for people: pretty JSON with real line breaks inside strings. */
export function readable(v: unknown): string {
  let x = v
  if (typeof v === 'string') {
    try { x = JSON.parse(v) } catch { return v }
  }
  return JSON.stringify(x, null, 2).replace(/\\n/g, '\n')
}

/** Short tool name for people: c__s__fn → fn, query_space_<32 hex> → query_space. */
export function toolShort(name: string): string {
  return (name.split('__').pop() || name).replace(/_[0-9a-f]{32}$/, '').replace(/_/g, ' ')
}

export type Block = { kind: 'text'; text: string } | { kind: 'table'; head: string[]; rows: string[][] } | { kind: 'heading'; text: string }

/** Answer text → paragraphs · markdown tables · headings (rendered as React, never as HTML). */
export function mdBlocks(text: string): Block[] {
  const out: Block[] = []
  const lines = text.split('\n')
  let buf: string[] = []
  const flush = () => { if (buf.length) { out.push({ kind: 'text', text: buf.join('\n') }); buf = [] } }
  const cells = (l: string) => l.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i]
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      flush()
      const head = cells(l)
      const rows: string[][] = []
      i += 2
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]))
      i--
      out.push({ kind: 'table', head, rows })
    } else if (/^#{1,4}\s+/.test(l)) {
      flush()
      out.push({ kind: 'heading', text: l.replace(/^#{1,4}\s+/, '') })
    } else buf.push(l)
  }
  flush()
  return out
}

export interface WsFile { path: string; size?: number | null; modified?: number | null; dir: boolean }
export interface WsStatus { state: 'none' | 'ready' | 'running' | 'ended' | 'expired'; expires_at?: number | null; runs: number; files: WsFile[]; volume_url?: string }

export const WS_STATE: Record<WsStatus['state'], string> = {
  none: '아직 없음', ready: '준비됨', running: '실행 환경 켜짐', ended: '끝냄', expired: '만료',
}

/** "약 23시간 뒤 만료" · "만료됨". */
export function expiryText(expiresAt?: number | null, now = Date.now() / 1000): string | null {
  if (!expiresAt) return null
  const left = expiresAt - now
  if (left <= 0) return '만료됨'
  const h = Math.floor(left / 3600)
  return h >= 1 ? `약 ${h}시간 뒤 만료` : `약 ${Math.max(1, Math.round(left / 60))}분 뒤 만료`
}

export function fmtSize(n?: number | null): string {
  if (n == null) return ''
  if (n < 1024) return `${n}B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)}KB`
  return `${(n / 1024 / 1024).toFixed(1)}MB`
}

// ── 에이전트로 만들기 (MakeAgentDialog) ─────────────────────────────────────────────
export interface Carry { system: boolean; model: boolean; tools: boolean; skills: boolean }
type ExportB = ReturnType<typeof exportBody>
const isSkillPath = (p: string) => p.startsWith('/ai-gateway/skills/')
/** 옮겨 갈 것만 남긴 export 본문. 모델을 빼면 과제 기본 모델(fallback) · 매개변수도 기본, 도구를 빼면 작업 공간도 뺌. */
export function makeBody(b: ExportB, c: Carry, fallbackModel: string): ExportB {
  const tools = b.tools.filter((t) => (isSkillPath(t.path) ? c.skills : c.tools))
  return {
    ...b,
    system: c.system ? b.system : '',
    model: c.model ? b.model : fallbackModel,
    temperature: c.model ? b.temperature : null,
    reasoning_effort: c.model ? b.reasoning_effort : null,
    tools,
    workspace: c.tools ? b.workspace : false,
    skills: c.skills ? b.skills : [],
  }
}

// ── 머리 과제 예산 한 줄 (/api/console/projects/{key}/costs) ───────────────────────────
export interface CostSummary { month_to_date_usd?: number; budget?: { monthly_usd?: number | null; used_pct?: number | null } | null }
export function budgetLine(c?: CostSummary): string {
  if (!c) return ''
  const used = `이번 달 US$${(c.month_to_date_usd || 0).toFixed(2)}`
  const lim = c.budget?.monthly_usd
  if (!lim) return `${used} · 과제 예산 없음`
  const pct = c.budget?.used_pct ?? Math.round(((c.month_to_date_usd || 0) * 1000) / lim) / 10
  return `${used} · 예산 US$${lim.toFixed(0)}의 ${pct}% 사용`
}
