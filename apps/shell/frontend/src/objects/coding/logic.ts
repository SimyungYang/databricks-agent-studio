// 과제별 코딩 에이전트 · 코드 옮기기 — 화면 없이 시험하는 규칙 (T190K). 백엔드 원본 = /api/coding/*.

export type AgentId = 'claude' | 'codex' | 'copilot'
export type RoleId = 'owners' | 'developers' | 'users'
export type AccessState = 'ok' | 'missing' | 'no_group' | 'no_target' | 'unknown'

export const AGENT_LABEL: Record<AgentId, string> = { claude: 'Claude Code', codex: 'Codex', copilot: 'GitHub Copilot' }
export const ROLE_LABEL: Record<RoleId, string> = { owners: '과제 오너', developers: '만드는 사람', users: '쓰는 사람' }
export const AGENT_IDS: AgentId[] = ['claude', 'codex', 'copilot']
export const ROLE_IDS: RoleId[] = ['owners', 'developers', 'users']

export const ACCESS: Record<AccessState, [string, 'ok' | 'err' | 'warn' | 'neutral']> = {
  ok: ['열림', 'ok'], missing: ['권한 없음', 'err'], no_group: ['그룹 없음', 'warn'], no_target: ['대상 없음', 'warn'],
  unknown: ['확인 못 함', 'neutral'],
}
export const KIND_LABEL: Record<string, string> = {
  catalog: '카탈로그', schema: '과제 저장 공간', model: '모델 서비스', mcp: 'MCP 서비스', skill: '스킬',
}
export const PRIV_TEXT: Record<string, string> = { USE_CATALOG: '카탈로그 쓰기', USE_SCHEMA: '저장 공간 쓰기', EXECUTE: '실행', READ_VOLUME: '읽기' }

export interface Settings { agents: AgentId[]; roles: RoleId[]; default_model: string | null; skills_via: 'download' | 'mcp'; enabled?: boolean }
export interface Command { id: string; title: string; cmd: string; note?: string; agent?: AgentId; check?: string[] }

/** 칩 하나 켜고 끄기 — 마지막 하나는 끌 수 없음(최소 1개), 순서는 원래 목록 순서. */
export function toggleIn<T extends string>(list: T[], id: T, order: T[]): T[] {
  const on = list.includes(id)
  if (on && list.length === 1) return list
  const next = on ? list.filter((x) => x !== id) : [...list, id]
  return order.filter((x) => next.includes(x))
}

/** 저장 전 바뀐 칸이 있나 */
export function dirty(a: Settings, b: Settings): boolean {
  return a.agents.join() !== b.agents.join() || a.roles.join() !== b.roles.join()
    || (a.default_model || '') !== (b.default_model || '') || a.skills_via !== b.skills_via
}

/** 명령 모두 복사 — 고른 에이전트의 열기 명령만, 줄마다 앞에 단계 제목 주석. */
export function allCommands(cmds: Command[]): string {
  return cmds.map((c) => `# ${c.title}\n${c.cmd}`).join('\n\n') + '\n'
}

/** 권한 점검 요약 문장 */
export function accessText(s?: { ok: boolean; missing: number; unknown: number } | null): string {
  if (!s) return '점검 전'
  if (s.ok) return '모두 열려 있습니다'
  const parts = []
  if (s.missing) parts.push(`권한 없음 ${s.missing}곳`)
  if (s.unknown) parts.push(`확인 못 함 ${s.unknown}곳`)
  return parts.join(' · ')
}

export function fmtNum(n?: number | null): string {
  if (n == null) return '—'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 10_000) return `${Math.round(n / 1000)}K`
  return n.toLocaleString()
}

/** zip 파일 → base64 (data: 접두어 없이) */
export function stripDataUrl(s: string): string {
  const i = s.indexOf('base64,')
  return i >= 0 ? s.slice(i + 7) : s
}

/** 옮기기 진행 요약 */
export function taskText(items: { state: string }[]): string {
  const n = (s: string) => items.filter((i) => i.state === s).length
  const done = n('done'), failed = n('failed'), left = items.length - done - failed
  return [`끝남 ${done}`, failed ? `실패 ${failed}` : '', left ? `남음 ${left}` : ''].filter(Boolean).join(' · ')
}

// ── 기존 코드 옮기기 2 (T190K2) — 도구 교체 · 진행 · 남은 일 ─────────────────────────────────────
export type ToolAction = 'keep' | 'replace' | 'later'
export interface ToolOption { kind: 'fn' | 'mcp'; key: string; name: string; kind_label?: string; source_label?: string; risk_label?: string; spec: any; fit?: boolean }
export interface ToolSlot { slot: string; category: string; label: string; kind: 'vendor' | 'function'; file: string; line: number; desc?: string; options: ToolOption[]; suggested: string | null; choice: Choice }
export interface Choice { action: ToolAction; kind?: 'fn' | 'mcp'; key?: string; name?: string }

/** select 값 ↔ 고른 것: 'keep' · 'later' · '<kind>:<key>' */
export function choiceValue(c: Choice): string {
  return c.action === 'replace' && c.kind && c.key ? `${c.kind}:${c.key}` : c.action
}
export function choiceOf(v: string, s: ToolSlot): Choice {
  if (v === 'keep' || v === 'later') return { action: v }
  const o = s.options.find((x) => `${x.kind}:${x.key}` === v)
  return o ? { action: 'replace', kind: o.kind, key: o.key, name: o.name } : { action: s.kind === 'function' ? 'keep' : 'later' }
}

/** 계획 화면의 고른 값 → POST /migrate/convert 의 tools (바꾸기면 고르기 API 의 spec 조각을 함께) */
export function toolsBody(slots: Record<string, ToolSlot[]>, picked: Record<string, Record<string, Choice>>, ids: string[]) {
  const out: Record<string, any[]> = {}
  for (const id of ids) {
    out[id] = (slots[id] || []).map((s) => {
      const c = picked[id]?.[s.slot] || s.choice
      const o = c.action === 'replace' ? s.options.find((x) => x.kind === c.kind && x.key === c.key) : undefined
      return o ? { slot: s.slot, action: 'replace', kind: o.kind, key: o.key, name: o.name, spec: o.spec }
        : { slot: s.slot, action: c.action === 'replace' ? (s.kind === 'function' ? 'keep' : 'later') : c.action }
    })
  }
  return out
}

/** 도구 교체 요약 — 바꿈 · 그대로 · 나중에 */
export function planCounts(slots: ToolSlot[], picked: Record<string, Choice> = {}) {
  const n = { replace: 0, keep: 0, later: 0 }
  for (const s of slots) n[(picked[s.slot] || s.choice).action] += 1
  return n
}

export const MIGRATE_STEPS = ['계획', '코드 바꾸기', '파일 만들기', '점검']

/** 에이전트 한 줄의 단계 배지 — 지난 단계 ok · 지금 단계 warn · 남은 단계 outline (실패면 멈춘 단계 err) */
export function stepTones(it: { state: string; step?: number }): ('ok' | 'warn' | 'err' | 'outline')[] {
  const k = it.state === 'done' ? 4 : it.step || 0
  return MIGRATE_STEPS.map((_, i) => (i < k - (it.state === 'done' ? 0 : 1) ? 'ok'
    : i === k - 1 ? (it.state === 'failed' ? 'err' : it.state === 'running' ? 'warn' : 'outline') : 'outline'))
}

export const TEST_LABEL: Record<string, [string, 'ok' | 'warn' | 'err' | 'neutral']> = {
  running: ['실행 중', 'warn'], passed: ['통과', 'ok'], failed: ['실패', 'err'], blocked: ['여기서 실행 못 함', 'neutral'],
}

/** 남은 수동 작업 — [제목, 끝남, 설명] */
export function checklist(items: any[], laterN: number, rtLater = 0): [string, boolean, string][] {
  const done = items.filter((i) => i.state === 'done')
  const saved = done.filter((i) => i.saved).length
  const reviewed = done.filter((i) => i.reviewed).length
  const passed = done.filter((i) => i.test?.state === 'passed').length
  const drafts = done.filter((i) => i.draft).length
  const evN = done.reduce((n, i) => n + (i.eval_count || 0), 0)
  const evSaved = done.filter((i) => i.draft?.eval?.state === 'saved').length
  const syntax = done.filter((i) => i.syntax_ok === false).length
  return [
    ['옮긴 코드 문법 점검', syntax === 0 && done.length > 0, syntax ? `문법 오류 ${syntax}개 — 파일을 고친 뒤 다시 저장` : `${done.length}개 통과`],
    ['바꿀 코드 확인', done.length > 0 && reviewed === done.length, `확인 ${reviewed} / ${done.length}`],
    ['워크스페이스 폴더에 저장', done.length > 0 && saved === done.length, `${saved} / ${done.length}`],
    ['시험 실행 · 트레이스 확인', done.length > 0 && passed === done.length, `통과 ${passed} / ${done.length}`],
    ['바꿀 도구 정하기', laterN === 0, laterN ? `나중에 ${laterN}개 — 확인할 일에 넣음` : '모두 정함'],
    ['세션 · 기억 · 비밀 값 정하기', rtLater === 0, rtLater ? `나중에 ${rtLater}개 — 확인할 일 · MIGRATION.md 에 넣음` : '모두 정함'],
    ['평가 세트를 평가 데이터셋으로', evN === 0 || evSaved === done.filter((i) => i.eval_count).length,
      evN ? `${evN}행 · 넣음 ${evSaved}개 에이전트` : '원래 코드에 평가 세트 없음'],
    ['초안 에이전트 등록', done.length > 0 && drafts === done.length, `${drafts} / ${done.length}`],
    ['배포 (에이전트 앱)', false, '폴더에서 databricks bundle deploy → bundle run agent_app — 에이전트마다 앱 1개'],
  ]
}

// ── 기존 코드 옮기기 3 (T190K3) — 원래 기능표 · 차이 · 세션 · 기억 · 비밀 값 · 평가 변환 미리보기 ──────────────────
export interface Feature { id: string; label: string; here: string; state: 'ok' | 'chg' | 'no'; state_label: string; stage?: string; how: string; count: number; found: { file: string; line: number }[] }
export const FEATURE_TONE: Record<string, 'ok' | 'warn' | 'outline'> = { ok: 'ok', chg: 'warn', no: 'outline' }
export const FEATURE_STATES: ['ok' | 'chg' | 'no', string][] = [['ok', '되는 것'], ['chg', '바꿔야 함'], ['no', '아직 없음']]

/** 고른 에이전트들의 원래 기능표 합치기 — 같은 기능은 한 줄, 찾은 곳은 앞 3곳, 순서는 처음 나온 순서. */
export function mergeFeatures(lists: Feature[][]): Feature[] {
  const by = new Map<string, Feature>()
  for (const l of lists) for (const f of l || []) {
    const cur = by.get(f.id)
    if (!cur) { by.set(f.id, { ...f, found: [...f.found] }); continue }
    cur.count += f.count
    for (const x of f.found) if (cur.found.length < 3 && !cur.found.some((y) => y.file === x.file && y.line === x.line)) cur.found.push(x)
  }
  return [...by.values()]
}

export function where(f: { file: string; line: number }): string {
  return f.line ? `${f.file}:${f.line}` : f.file
}

/** 기대 도구 호출 이름 → 바꾼 도구 이름 (백엔드 rename_tool_calls 와 같은 규칙: 바꾸기 = key 의 마지막 칸). */
export function renameCalls(calls: { name: string }[], slots: ToolSlot[], picked: Record<string, Choice> = {}): { name: string; was?: string }[] {
  const m: Record<string, string> = {}
  for (const s of slots) {
    const c = picked[s.slot] || s.choice
    if (c.action === 'replace' && c.key) m[s.slot] = c.key.split('.').pop() as string
  }
  return calls.map((t) => (m[t.name] ? { name: m[t.name], was: t.name } : { name: t.name }))
}

export type Match = 'order' | 'contains' | 'exact'
export const MATCH_LABEL: [Match, string][] = [['order', '순서까지 같음'], ['contains', '들어 있기만'], ['exact', '정확히 같음']]

/** 채점 기준 미리보기 (eval/scorers.py 의 판정 한 줄) */
export function scorerSnippet(match: Match, args: boolean): string {
  const rule = match === 'exact' ? 'len(got) == len(want) and all(same(g, w) for g, w in zip(got, want))'
    : match === 'contains' ? 'all(any(same(g, w) for g in got) for w in want)'
      : 'all(any(same(g, w) for g in rest) for w in want)  # rest = 남은 호출 (순서대로)'
  return `@scorer\ndef tool_calls_match(trace, expectations):\n    got = [(s.name, s.inputs) for s in trace.search_spans(span_type="TOOL")]\n    want = expectations["expected_tool_calls"]\n    return ${rule}${args ? '\n    # same() = 이름 + 기대한 인자 값까지 같음' : '\n    # same() = 이름이 같음'}`
}

export type SesMode = 'memory' | 'managed' | 'later'
export type MemMode = 'off' | 'managed' | 'later'
export type SecAction = 'secret' | 'drop' | 'later'
export interface Runtime { session?: { mode: SesMode; store?: string }; memory?: { mode: MemMode; store?: string }; secrets: { name: string; action: SecAction; scope?: string; key?: string }[] }
export const SES_LABEL: [SesMode, string][] = [['memory', '프로세스 안 — 다시 시작하면 사라짐'], ['managed', '관리형 세션 저장소 (Lakebase)'], ['later', '나중에 — 원래 코드 그대로']]
export const MEM_LABEL: [MemMode, string][] = [['off', '쓰지 않음'], ['managed', '관리형 기억 저장소 — 기억하기 · 찾기 도구'], ['later', '나중에 — 원래 코드 그대로']]
export const SEC_LABEL: [SecAction, string][] = [['secret', '시크릿으로'], ['drop', '빼기 — 여기서 필요 없음'], ['later', '나중에']]

/** 보낼 runtime 본문 — 저장소를 고르지 않은 관리형은 '나중에', 범위 · 키 없는 시크릿은 '나중에' */
export function runtimeBody(rt: Runtime | undefined): Runtime | undefined {
  if (!rt) return undefined
  const fix = <T extends { mode: string; store?: string }>(c?: T) => (c && c.mode === 'managed' && !c.store ? { ...c, mode: 'later' } as T : c)
  return {
    ...(rt.session ? { session: fix(rt.session) } : {}),
    ...(rt.memory ? { memory: fix(rt.memory) } : {}),
    secrets: rt.secrets.map((s) => (s.action === 'secret' && !(s.scope && s.key) ? { name: s.name, action: 'later' } : s)),
  }
}

/** 남은 결정 수 (세션 · 기억 '나중에' + 비밀 값 '나중에') */
export function runtimeLater(rt?: Runtime): number {
  const b = runtimeBody(rt)
  if (!b) return 0
  return (b.session?.mode === 'later' ? 1 : 0) + (b.memory?.mode === 'later' ? 1 : 0) + b.secrets.filter((s) => s.action === 'later').length
}

export interface FileDiff { path: string; kind: 'changed' | 'new' | 'same'; was: string | null; add: number; del: number; lines: string[]; cut: number }
export const DIFF_KIND: Record<string, [string, 'warn' | 'ok' | 'outline']> = { changed: ['바뀜', 'warn'], new: ['새로', 'ok'], same: ['그대로', 'outline'] }

export function diffTotals(d: FileDiff[]): { files: number; add: number; del: number; changed: number; added: number; same: number } {
  return { files: d.length, add: d.reduce((n, x) => n + x.add, 0), del: d.reduce((n, x) => n + x.del, 0),
    changed: d.filter((x) => x.kind === 'changed').length, added: d.filter((x) => x.kind === 'new').length, same: d.filter((x) => x.kind === 'same').length }
}

/** 줄 색 — '+' 더함 · '-' 뺌 · '@@' 묶음 머리 · 나머지 그대로 */
export function lineKind(l: string): 'add' | 'del' | 'hunk' | 'ctx' {
  return l.startsWith('@@') ? 'hunk' : l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del' : 'ctx'
}
