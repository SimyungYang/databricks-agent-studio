// 새 에이전트 (T190C) — 화면 없이 시험하는 규칙: 구성 초안 · 넘겨받기(플레이그라운드 · 스킬로 시작) · 절 펼치기 ·
// 모델 서비스 이름(과제 × 모델) · 도구 · 지식 → Agent Spec 조각 · 만들기 요청 몸통.

export interface TemplateLite {
  id: string; name: string; category?: string; description?: string; default_prompt?: string; default_skills?: string[]
  example_questions?: string[]; authoring_mode?: string | null; parts?: string | null; tools?: string[]; kind?: string
  data_slots?: { kind: string; label: string; required?: boolean; hint?: string }[] | null; source?: string; scope?: string
  certified?: boolean; harness_profile?: string | null
}

/** 도구 하나 — ``spec`` = 고르기 API(트랙 E `/api/pick/tools`)가 준 Agent Spec 조각 그대로(있으면 그것을 씀). */
export interface ToolPick {
  id: string; kind: string; label: string; target?: string; risk: string; include_tools?: string[]; spec?: Record<string, any> | null
}
/** 데이터 · 지식 하나 — ``attach`` = 지식 고르기 API(트랙 G `/api/pick/knowledge`)의 Spec 조각. */
export interface DataPick {
  id: string; kind: string; label: string; ref: string; retrieval?: any
  attach?: { tools?: any[]; knowledge?: any[]; genie_sources?: string[] } | null
}

/** 구성 화면 한 장의 상태 — 저장 전에는 브라우저에만 있음. */
export interface NewDraft {
  start: 'template' | 'skill' | 'blank' | 'playground'
  template_id?: string
  project_key?: string
  display_name: string
  instructions: string
  /** 고른 모델(system.ai.*) — 비면 과제 기본 모델 */
  model?: string | null
  skills: { ref: string; name: string }[]
  auto_discover?: boolean
  tools: ToolPick[]
  data: DataPick[]
  questions: string[]
  /** 답 언어 — Agent Spec metadata.language (multi = 질문 언어 따름) */
  language?: 'ko' | 'en' | 'multi'
  /** 소개 — 허브 카드 · 목록에 보이는 한두 문장 (metadata.description) */
  description?: string
}

export const LANGS: ['multi' | 'ko' | 'en', string][] = [['multi', '질문 언어 따름'], ['ko', '한국어'], ['en', '영어']]

export const SECTIONS: [string, string][] = [
  ['instructions', '지침'], ['model', '모델'], ['skills', '스킬'], ['data', '데이터'], ['tools', '도구'], ['questions', '시험 질문'],
  ['run', '실행 방식'],
]

/** 템플릿에 맞게 펼칠 절 — 지침 · 모델은 늘, 나머지는 템플릿이 쓰는 것만. 나머지는 '더 추가하기'. */
export function sectionsFor(t: TemplateLite | null | undefined, start: NewDraft['start']): string[] {
  const out = ['instructions', 'model']
  if (start === 'skill' || (t?.default_skills || []).length || t?.authoring_mode === 'skill') out.push('skills')
  if ((t?.data_slots || []).some((s) => s.kind === 'genie' || s.kind === 'search')) out.push('data')
  if ((t?.tools || []).length || t?.harness_profile === 'action@1') out.push('tools')
  if ((t?.example_questions || []).length) out.push('questions')
  return out
}

export function leafOf(ref: string): string {
  return ref.split('.').pop() || ref
}

export function draftFromTemplate(t: TemplateLite, project?: string): NewDraft {
  return {
    start: 'template', template_id: t.id, project_key: project, display_name: '', instructions: t.default_prompt || '',
    model: null, skills: (t.default_skills || []).map((r) => ({ ref: r, name: leafOf(r) })), tools: [], data: [],
    questions: (t.example_questions || []).slice(0, 5),
  }
}

export function blankDraft(project?: string): NewDraft {
  return { start: 'blank', project_key: project, display_name: '', instructions: '', model: null, skills: [], tools: [], data: [], questions: [] }
}

// ── 넘겨받기 — 플레이그라운드 '에이전트로 만들기' · 스킬로 시작 → /new/build?from=<key> ──────────────────
export const HANDOFF_KEY = 'agent-studio:new-draft'

export interface Handoff {
  from: 'playground' | 'describe' | 'skill' | 'hub-copy'
  project_key?: string; template_id?: string; display_name?: string; instructions?: string; model?: string | null
  skills?: { ref: string; name?: string }[]; tools?: ToolPick[]; questions?: string[]
}

export function draftFromHandoff(h: Handoff, t?: TemplateLite | null): NewDraft {
  const base = t ? draftFromTemplate(t, h.project_key) : blankDraft(h.project_key)
  return {
    ...base, start: h.from === 'skill' ? 'skill' : h.from === 'playground' || h.from === 'describe' ? 'playground' : base.start,
    template_id: h.template_id || base.template_id, project_key: h.project_key || base.project_key,
    display_name: h.display_name || '', instructions: h.instructions ?? base.instructions, model: h.model ?? null,
    skills: h.skills ? h.skills.map((s) => ({ ref: s.ref, name: s.name || leafOf(s.ref) })) : base.skills,
    tools: h.tools || [], questions: h.questions?.length ? h.questions.slice(0, 5) : base.questions,
  }
}

export function saveHandoff(h: Handoff, store: Pick<Storage, 'setItem'> = sessionStorage) {
  store.setItem(HANDOFF_KEY, JSON.stringify(h))
}

/** 읽기만 (화면이 두 번 그려져도 같은 값) — 저장에 성공하면 clearHandoff. */
export function peekHandoff(store: Pick<Storage, 'getItem'> = sessionStorage): Handoff | null {
  try {
    const raw = store.getItem(HANDOFF_KEY)
    const h = raw ? JSON.parse(raw) : null
    return h && typeof h === 'object' ? h : null
  } catch { return null }
}

export function clearHandoff(store: Pick<Storage, 'removeItem'> = sessionStorage) {
  store.removeItem(HANDOFF_KEY)
}

export function takeHandoff(store: Pick<Storage, 'getItem' | 'removeItem'> = sessionStorage): Handoff | null {
  const h = peekHandoff(store)
  clearHandoff(store)
  return h
}

// ── 이름 ─────────────────────────────────────────────────────────────────────────
export function slugOf(display: string, rnd: () => string = () => Math.random().toString(36).slice(2, 8)): string {
  const s = display.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
  return /^[a-z][a-z0-9-]{1,46}[a-z0-9]$/.test(s) ? s : `agent-${rnd()}`
}

// ── 모델 서비스 (과제 × 모델) — 기본 = agt_<과제>.llm, 다른 모델 = agt_<과제>.<모델 키> ────────────────────
export function modelKey(model: string): string {
  return (model.split('.').pop() || model).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
}

export type SvcState = 'base' | 'have' | 'new'
export const SVC_LABEL: Record<SvcState, string> = { base: '과제 기본', have: '과제 서비스', new: '저장할 때 새로 만듦' }

/** 고른 모델 → 쓸 모델 서비스 이름 · 상태 (목업 mdlSvcSt). */
export function serviceOf(schema: string, model: string | null | undefined, baseModel: string, existing: string[]): { fq: string; state: SvcState } {
  if (!model || model === baseModel) return { fq: `${schema}.llm`, state: 'base' }
  const fq = `${schema}.${modelKey(model)}`
  return { fq, state: existing.includes(fq) ? 'have' : 'new' }
}

/** 저장된 Spec 의 모델 → 화면 값 (fixed + endpoint 면 그 서비스, 아니면 과제 기본). */
export function specModelService(spec: any): string | null {
  const m = spec?.spec?.model || {}
  return m.mode === 'fixed' && m.endpoint ? m.endpoint : m.service || null
}

export function withModelService(spec: any, service: string): any {
  const next = JSON.parse(JSON.stringify(spec))
  const m = next.spec.model || (next.spec.model = {})
  if (!service || service === m.service) { delete m.endpoint; m.mode = 'project_default' } else { m.mode = 'fixed'; m.endpoint = service }
  return next
}

// ── 도구 · 지식 → Agent Spec ───────────────────────────────────────────────────────
export function toolId(label: string, taken: string[]): string {
  let b = label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 30)
  if (!b) b = 'tool'
  else if (!/^[a-z]/.test(b)) b = `tool_${b}`.slice(0, 30)
  if (b.length < 2) b = `${b}_tool`
  let id = b, n = 2
  while (taken.includes(id)) id = `${b}_${n++}`
  return id
}

/** 같은 id 가 이미 있으면 뒤에 _2, _3 … */
export function uniqueId(base: string, taken: string[]): string {
  let id = base, n = 2
  while (taken.includes(id)) id = `${base}_${n++}`
  return id
}

/** 고르기 API 의 Spec 조각 → 구성 화면 도구 (id 겹치지 않게). */
export function pickFromSpec(spec: Record<string, any>, label: string, taken: string[]): ToolPick {
  const id = uniqueId(String(spec.id || toolId(label, taken)), taken)
  return { id, kind: String(spec.kind), label, risk: String(spec.risk || 'read'), include_tools: spec.include_tools,
    target: spec.function || spec.service || spec.space_id || spec.agent || spec.card_url, spec: { ...spec, id } }
}

export function toolSpec(t: ToolPick): any {
  if (t.spec) return { ...t.spec, id: t.id, description: t.spec.description || t.label }
  const risk = t.risk === 'write' || t.risk === 'external' ? t.risk : 'read'
  const common = { id: t.id, auth: 'user', risk, approval: risk === 'read' ? 'none' : 'ask', description: t.label }
  return t.kind === 'uc_function' ? { ...common, kind: 'uc_function', function: t.target }
    : { ...common, kind: 'mcp_service', service: t.target, include_tools: t.include_tools || [] }
}

/** 데이터 연결 → 문서 검색이면 지식 블록, 데이터 질문(Genie)이면 도구. */
export function dataSpec(d: DataPick, taken: string[]): { knowledge?: any; tool?: any } {
  if (d.attach) {  // 트랙 G 조각 그대로 — 데이터 질문 = 도구 1개, 문서 검색 = 지식 블록 1개 (지표는 Spec 에 직접 넣지 않음)
    const t = d.attach.tools?.[0]
    if (t) return { tool: { ...t, id: uniqueId(String(t.id || toolId(`data_${d.label}`, taken)), taken), description: t.description || d.label } }
    const k = d.attach.knowledge?.[0]
    if (k) return { knowledge: k }
    return {}
  }
  if (d.kind === 'genie') return { tool: { kind: 'genie_agent', id: toolId(`data_${d.label}`, taken), space_id: d.ref, auth: 'user', risk: 'read', approval: 'none', description: d.label } }
  return { knowledge: { block: d.ref } }
}

export function specParts(d: NewDraft): { tools: any[]; knowledge: any[] } {
  const tools: any[] = d.tools.map(toolSpec)
  const knowledge: any[] = []
  for (const x of d.data) {
    const s = dataSpec(x, tools.map((t) => t.id))
    if (s.tool) tools.push(s.tool)
    if (s.knowledge) knowledge.push(s.knowledge)
  }
  return { tools, knowledge }
}

/** 빠진 칸 — 저장 단추 옆 이유. */
export function missing(d: NewDraft): string[] {
  const out: string[] = []
  if (!d.project_key) out.push('과제')
  if (!d.display_name.trim()) out.push('이름')
  if (!d.instructions.trim()) out.push('지침')
  return out
}

export function createBody(d: NewDraft, modelService: string | null): any {
  const { tools, knowledge } = specParts(d)
  return {
    project_key: d.project_key, template_id: d.template_id || 'business-data-assistant', name: slugOf(d.display_name),
    display_name: d.display_name.trim(), prompt: d.instructions.trim(), skills: d.skills.map((s) => s.ref),
    authoring_mode: d.start === 'skill' ? 'skill' : 'nocode', model_service: modelService,
    tools, knowledge, example_questions: d.questions.filter((q) => q.trim()),
    ...(d.language ? { language: d.language } : {}), ...(d.description?.trim() ? { description: d.description.trim() } : {}),
    ...(d.auto_discover ? { skills_auto_discover: { enabled: true, scope: ['project', 'standard'], certified_only: true, risk_max: 'read', max_loads: 3 } } : {}),
  }
}

// ── 목록 칩 (나와의 관계 · 공개 범위) ─────────────────────────────────────────────
export interface ListRow {
  visibility?: string; mine?: boolean; role?: string; hub_status?: string; official?: boolean; shared?: boolean
  state?: string; problem?: { code: string; text: string; go?: string } | null; pending?: { kind: string; status: string } | null
}
export const REL_CHIPS: [string, string][] = [['', '전체'], ['mine', '내가 만든 것'], ['project', '내 과제'], ['shared', '공유 받은 것']]
export const SCOPE_CHIPS: [string, string][] = [['me', '나만'], ['project', '과제'], ['official', '공식']]

export function relOf(r: ListRow): 'mine' | 'project' | 'shared' {
  return r.shared ? 'shared' : r.mine ? 'mine' : 'project'
}
export function scopeOf(r: ListRow): 'me' | 'project' | 'official' {
  return r.official ? 'official' : r.visibility === 'project' ? 'project' : 'me'
}
export function filterRows<T extends ListRow>(rows: T[], rel: string, scope: string): T[] {
  return rows.filter((r) => r.hub_status !== 'retired' && (!rel || relOf(r) === rel) && (!scope || scopeOf(r) === scope))
}
export function chipCounts<T extends ListRow>(rows: T[]): Record<string, number> {
  const live = rows.filter((r) => r.hub_status !== 'retired')
  const c: Record<string, number> = { '': live.length }
  for (const r of live) { c[relOf(r)] = (c[relOf(r)] || 0) + 1; c[`s:${scopeOf(r)}`] = (c[`s:${scopeOf(r)}`] || 0) + 1 }
  return c
}

// ── 목록 상태 칩 (전체 · 문제 있음 · 게시 승인 대기 · 초안 · 게시됨 · 보관) ─────────────────────────────────
export const STATE_CHIPS: [string, string][] = [['', '전체'], ['problem', '문제 있음'], ['pending', '승인 대기'], ['draft', '초안'], ['published', '게시됨'], ['retired', '보관']]

/** 보관은 '보관' 칩을 고를 때만 보임 — 나머지 칩은 보관 제외. */
export function stateMatch(r: ListRow, st: string): boolean {
  if (st === 'retired') return r.state === 'retired' || r.hub_status === 'retired'
  if (r.state === 'retired' || r.hub_status === 'retired') return false
  if (!st) return true
  if (st === 'problem') return !!r.problem
  if (st === 'pending') return !!r.pending
  if (st === 'published') return r.state === 'published' || r.state === 'publishing'
  return r.state === st
}
export function stateCounts<T extends ListRow>(rows: T[]): Record<string, number> {
  return Object.fromEntries(STATE_CHIPS.map(([k]) => [k, rows.filter((r) => stateMatch(r, k)).length]))
}

/** 과제별 묶어 보기 — 과제 키 차례 그대로, 묶음 안은 받은 차례. */
export function groupByProject<T extends { project_key: string }>(rows: T[]): [string, T[]][] {
  const m = new Map<string, T[]>()
  for (const r of rows) { const g = m.get(r.project_key) || []; g.push(r); m.set(r.project_key, g) }
  return [...m.entries()]
}

// ── 새 서브에이전트 (트랙 J 규약: /new?project=…&parent=<대표 id>&return=<주소> → return?added=<새 id>) ───────────
export const RETURN_KEY = 'agent-studio:new-return'
export interface ReturnTo { parent: string; to: string; project?: string }

/** 안에서만 돌아감 — 앱 안 주소(/로 시작, // 아님)만 받는다. */
export function safeReturn(to: string | null | undefined): string | null {
  if (!to || !to.startsWith('/') || to.startsWith('//') || to.includes('://')) return null
  return to
}
export function returnUrl(r: ReturnTo, newId: string): string {
  const [path, hash = ''] = r.to.split('#')
  return `${path}${path.includes('?') ? '&' : '?'}added=${encodeURIComponent(newId)}${hash ? `#${hash}` : ''}`
}
export function readReturn(params: URLSearchParams, store: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> = sessionStorage, entry = false): ReturnTo | null {
  const to = safeReturn(params.get('return'))
  const parent = params.get('parent')
  if (to && parent) {
    const r = { parent, to, project: params.get('project') || undefined }
    store.setItem(RETURN_KEY, JSON.stringify(r))
    return r
  }
  if (entry) { store.removeItem(RETURN_KEY); return null }  // /new 에 그냥 들어오면 이전 약속은 지움
  try { const v = JSON.parse(store.getItem(RETURN_KEY) || 'null'); return v && safeReturn(v.to) && v.parent ? v : null } catch { return null }
}

// ── 과제 고르기 (결함 L-10) — 내가 만드는 사람 이상인 과제만, 관리자는 그 밖 과제를 따로 묶어서 ─────────────────────
export interface PjLite { key: string; name: string; status?: string }
export function splitProjects<T extends PjLite>(projects: T[], roleOf: (k: string) => string | null, isAdmin: boolean): { mine: T[]; others: T[] } {
  const live = projects.filter((p) => p.status === 'active')
  const mine = live.filter((p) => ['owner', 'builder'].includes(roleOf(p.key) || ''))
  return { mine, others: isAdmin ? live.filter((p) => !mine.includes(p)) : [] }
}
