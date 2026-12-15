// 품질 탭 (v3) — pure helpers (unit-tested). 원본은 MLflow · UC, 화면은 고쳐 보이기만 한다.

export const STEPS = ['추적', '문제함', '정답 · 시험 문제', '채점 기준', '수정', '평가 실행', '운영 모니터링'] as const

/** "Databricks 에서 열기" 대상 — 실험 화면 탭 이름 (공식 문서 이름). */
export const DB_TAB: Record<number, { tab: string; label: string }> = {
  1: { tab: 'traces', label: '실험 › Traces' }, 2: { tab: 'issues', label: '실험 › Issues' },
  3: { tab: 'datasets', label: '실험 › Datasets' }, 4: { tab: 'judges', label: '실험 › Judges' },
  5: { tab: 'traces', label: '실험 › Traces' }, 6: { tab: 'evaluation-runs', label: '실험 › Evaluation runs' },
  7: { tab: 'judges', label: '실험 › Judges' },
}

export function stepOf(v: string | null | undefined): number {
  const n = Number(v)
  return Number.isInteger(n) && n >= 1 && n <= 7 ? n : 1
}

export function expLink(host: string | undefined, exp: string | null | undefined, step: number): string | null {
  if (!exp || !host) return null
  return `${host.replace(/\/$/, '')}/ml/experiments/${exp}/${DB_TAB[step]?.tab || 'traces'}`
}

export const CHANNEL: Record<string, string> = { 'hub-chat': '허브', api: 'API', a2a: 'A2A', teams: 'Teams', slack: 'Slack', eval: '평가', playground: '플레이그라운드' }
export const chName = (c?: string | null) => (c ? CHANNEL[c] || c : '—')

/** 평가 값 한 칸 — 판정 · 피드백 값을 예/아니오/숫자 글자로. */
export function valText(v: any): string {
  if (v === true) return '예'
  if (v === false) return '아니오'
  if (v == null) return '—'
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(2)
  const s = String(v).toLowerCase()
  if (['yes', 'pass', 'true'].includes(s)) return '예'
  if (['no', 'fail', 'false'].includes(s)) return '아니오'
  return String(v).length > 14 ? String(v).slice(0, 14) + '…' : String(v)
}
export const valTone = (v: any) => (valText(v) === '예' ? 'ok' : valText(v) === '아니오' ? 'warn' : 'outline') as 'ok' | 'warn' | 'outline'

/** 트레이스 행의 '아니오' 평가 개수 — 목록 칩 "아니오 평가 있음". */
export function noCount(row: { scores?: Record<string, any>; feedback?: { value: any } | null }): number {
  const vals = [...Object.values(row.scores || {}), ...(row.feedback ? [row.feedback.value] : [])]
  return vals.filter((v) => valText(v) === '아니오').length
}

export interface TraceRowLite { trace_id: string; question?: string; answer?: string; state?: string; channel?: string | null; scores?: Record<string, any>; feedback?: { value: any } | null }

export function filterTraces<T extends TraceRowLite>(rows: T[], f: { q?: string; state?: string; no?: boolean; ch?: string }): T[] {
  const q = (f.q || '').trim().toLowerCase()
  return rows.filter((r) =>
    (!q || `${r.question || ''} ${r.answer || ''}`.toLowerCase().includes(q)) &&
    (!f.state || f.state === 'all' || (f.state === 'error' ? r.state === 'ERROR' : r.state !== 'ERROR')) &&
    (!f.no || noCount(r) > 0) &&
    (!f.ch || f.ch === 'all' || (f.ch === 'live' ? r.channel !== 'eval' : r.channel === f.ch)))
}

export const lines = (s: string) => s.split('\n').map((x) => x.trim()).filter(Boolean)

/** 시험 문제 행 편집 → API RecordIn. */
export interface RowDraft { question: string; history: { role: 'user' | 'assistant'; content: string }[]; expected_response: string; facts: string; guidelines: string; tags: string }
export function recordOf(d: RowDraft) {
  const tags: Record<string, string> = {}
  for (const t of d.tags.split(/[,\n]/)) {
    const [k, ...v] = t.split('=')
    if (k?.trim() && v.join('=').trim()) tags[k.trim()] = v.join('=').trim()
  }
  return {
    question: d.question.trim(), history: d.history.filter((m) => m.content.trim()),
    expected_response: d.expected_response.trim() || null, expected_facts: lines(d.facts), guidelines: lines(d.guidelines), tags,
  }
}
export function draftOf(r?: any): RowDraft {
  const e = r?.expectations || {}
  const arr = (v: any) => (Array.isArray(v) ? v.join('\n') : v ? String(v) : '')
  return {
    question: r?.question || '', history: r?.history || [], expected_response: e.expected_response || '',
    facts: arr(e.expected_facts), guidelines: arr(e.guidelines),
    tags: Object.entries(r?.tags || {}).map(([k, v]) => `${k}=${v}`).join(', '),
  }
}
export const canSave = (d: RowDraft) => !!d.question.trim()

export const SOURCE: Record<string, string> = { trace: '트레이스', human: '직접 작성', document: '문서에서 생성' }

/** 채점 기준 종류 → 쉬운 말. */
export const KIND: Record<string, string> = { builtin: '기본 제공', guidelines: '말로 규칙', judge: '맞춤 판정기', code: '코드' }
export const NEEDS: Record<string, string> = { expectations: '정답 필요', retrieval: '검색 단계 필요', trace: '실행 과정 필요' }

export const pct = (v?: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`)
export function delta(a?: number | null, b?: number | null): string {
  if (a == null || b == null) return '—'
  const d = Math.round((b - a) * 100)
  return d === 0 ? '0' : d > 0 ? `+${d}` : String(d)
}

/** 두 실행 행 비교 변화 글자. */
export const CHANGE: Record<string, string> = { improved: '좋아짐', regressed: '나빠짐', same: '같음', new: '새 문항', removed: '빠짐' }

export const ISSUE_ST: Record<string, string> = { open: '미해결', labeled: '정답 달림', in_dataset: '시험지에 넣음', fixing: '고치는 중', fixed: '해결됨', dismissed: '제외' }
export const SEV: Record<string, [string, 'err' | 'warn' | 'outline']> = { HIGH: ['높음', 'err'], MEDIUM: ['보통', 'warn'], LOW: ['낮음', 'outline'] }

// ── T190F2 ────────────────────────────────────────────────────────────────────────
/** 가드레일 걸림 카드 — 에이전트 태그가 붙은 요청이 있으면 그 숫자, 없으면 과제 모델 서비스 숫자. */
export interface GuardTiles { hits: number; denied: number; transformed: number; failed: number }
export function guardCard(g: { tiles: GuardTiles; agent_tagged?: GuardTiles | null } | undefined | null, err?: any):
  { title: string; sub: string } {
  if (err?.code === 'DASH_VIEWS_MISSING') return { title: '가드레일 걸림 —', sub: '가드레일 기록 원천을 준비하고 있습니다' }
  if (err) return { title: '가드레일 걸림 —', sub: '가드레일 기록을 읽지 못했습니다' }
  if (!g) return { title: '가드레일 걸림 …', sub: '읽는 중' }
  const tagged = g.agent_tagged && g.agent_tagged.hits > 0
  const t = tagged ? g.agent_tagged! : g.tiles
  const scope = tagged ? '이 에이전트' : '과제 모델 서비스 기준'
  return {
    title: `가드레일 걸림 ${t.hits}건`,
    sub: t.hits ? `최근 7일 · ${scope} · 막음 ${t.denied} · 가림 ${t.transformed}${t.failed ? ` · 검사 실패 ${t.failed}` : ''}` : `최근 7일 걸린 요청 없음 · ${scope}`,
  }
}

/** 시험 문제 행이 옛 모양({"question"})인지 — 옮기지 않음(결정), 표시만. */
export const isLegacyRow = (r: { shape?: string }) => r.shape === 'question'

/** 판정 기준 맞추기 상태 → 단추 · 안내. */
export function alignState(s: any): { can: boolean; why: string | null } {
  if (!s) return { can: false, why: null }
  if (!s.alignable) return { can: false, why: s.why || '맞추기 대상이 아닙니다' }
  if (s.run && !s.run.applied && ['queued', 'running'].includes(s.run.state)) return { can: false, why: '맞추는 중입니다 — 몇 분 걸립니다' }
  if ((s.human_n || 0) < (s.min_needed || 10)) return { can: false, why: `같은 이름의 사람 피드백 ${s.min_needed || 10}건 이상 필요 — 지금 ${s.human_n || 0}건` }
  return { can: true, why: null }
}

/** 검토 요청 이름 기본값 — "에이전트 · 12월 3주 검토". */
export function reviewName(agent: string, d = new Date()): string {
  return `${agent} · ${d.getMonth() + 1}월 ${Math.ceil(d.getDate() / 7)}주 검토`
}

/** 문서 붙여 넣기 → 문서 목록 (빈 줄 두 개 이상 = 문서 나눔, 너무 짧은 조각은 뺌). */
export function splitDocs(text: string, minLen = 40): string[] {
  return text.split(/\n\s*\n\s*\n+|^-{3,}$/m).map((x) => x.trim()).filter((x) => x.length >= minLen).slice(0, 20)
}

export const ALERT_ST: Record<string, [string, 'ok' | 'warn' | 'err' | 'outline']> = {
  OK: ['정상', 'ok'], TRIGGERED: ['기준 아래', 'err'], ERROR: ['오류', 'warn'], UNKNOWN: ['아직 계산 전', 'outline'],
}
