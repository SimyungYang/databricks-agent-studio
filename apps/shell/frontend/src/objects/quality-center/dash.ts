// 현황 대시보드 — pure helpers (unit-tested). 숫자 원본 = /api/ops/dash/* (셸 SP 소유 동적 뷰, 보는 사람의 과제만).

export type DashTab = 'usage' | 'cost' | 'quality'
export const TABS: [DashTab, string][] = [['usage', '사용량'], ['cost', '비용'], ['quality', '품질']]
export const tabOf = (v?: string): DashTab => (v === 'cost' || v === 'quality' ? v : 'usage')

export interface Scope { kind: 'all' | 'dept' | 'project' | 'agent' | 'model'; value: string; days: number; channel: string }
export function scopeOf(sp: URLSearchParams): Scope {
  const k = sp.get('k')
  const kind = k === 'dept' || k === 'project' || k === 'agent' || k === 'model' ? k : 'all'
  const d = Number(sp.get('d'))
  return { kind, value: kind === 'all' ? '' : sp.get('v') || '', days: [7, 30, 90].includes(d) ? d : 30, channel: sp.get('ch') || '' }
}

/** 채널은 대화 · 품질 숫자에만 걸림 (모델 호출 · 비용은 채널 태그가 붙기 전). */
export const channelApplies = (tab: DashTab) => tab !== 'cost'

/** 범위 → API 쿼리. 에이전트 범위는 "과제/이름" 모양으로 받는다. */
export function scopeQuery(s: Scope, tab: DashTab): string {
  const p = new URLSearchParams({ days: String(s.days) })
  if (s.kind === 'dept' && s.value) p.set('dept', s.value)
  if (s.kind === 'project' && s.value) p.set('project', s.value)
  if (s.kind === 'agent' && s.value) {
    const [proj, name] = s.value.split('/')
    if (proj) p.set('project', proj)
    if (name && tab !== 'cost') p.set('agent', name)
  }
  if (s.kind === 'model' && s.value && tab !== 'quality') p.set('model', s.value)
  if (s.channel && channelApplies(tab)) p.set('channel', s.channel)
  return p.toString()
}

export const usd = (v?: number | null) => (v == null ? '—' : v >= 100 ? `$${Math.round(v).toLocaleString()}` : `$${v.toFixed(2)}`)
export const num = (v?: number | null) => (v == null ? '—' : v.toLocaleString())
export const pctOf = (v?: number | null) => (v == null ? '—' : `${Math.round(v * 100)}%`)

/** 일별 합계 — [{day, ...value}] (과제마다 나뉜 행을 날짜로 합침, 날짜 순). */
export function byDay(rows: { day: string; [k: string]: any }[], key: string): { day: string; v: number }[] {
  const m = new Map<string, number>()
  for (const r of rows) m.set(r.day, (m.get(r.day) || 0) + Number(r[key] || 0))
  return [...m.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([day, v]) => ({ day, v }))
}

/** 이번 달 요약 한 줄 — 숫자는 API 값 그대로. */
export function summaryLine(cost: any, usage: any, quality: any): string {
  const parts: string[] = []
  if (cost?.month) {
    parts.push(`모델 비용 ${usd(cost.month.effective_usd)} · 월말 예상 ${usd(cost.month.forecast_usd)}(추정)`)
    if (cost.month.last_month_usd) parts.push(`지난달 ${usd(cost.month.last_month_usd)}`)
    const top = (cost.spikes || [])[0]
    if (top && top.pct != null) parts.push(`${top.project_key} 지난주보다 ${Math.round(top.pct)}% 늘어남`)
  }
  if (usage?.tiles) parts.push(`모델 호출 ${num(usage.tiles.requests)}회 · 사용자 ${num(usage.tiles.users)}명`)
  if (quality?.tiles?.open_issues) parts.push(`열린 문제 ${quality.tiles.open_issues}건`)
  return parts.join(' · ') || '이 범위에 아직 숫자가 없습니다'
}

/** 막대 높이 비율 (0~1). */
export const ratio = (v: number, max: number) => (max > 0 ? Math.max(0, Math.min(1, v / max)) : 0)

/** 범위 글자 → Genie 질문에 붙이는 말. */
export function scopeText(s: Scope, label: string): string {
  return `${label}${s.channel ? ` · 채널 ${s.channel}` : ''}`
}

/** Genie 글 — 굵게 표시(**) 같은 마크다운 기호를 뺀 글 (내용은 그대로). */
export const plainText = (t: string) => t.replace(/\*\*(.+?)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1')
/** Genie 표 칸 — 긴 소수는 둘째 자리까지. */
export function cell(v: any): string {
  if (v == null) return '—'
  const s = String(v)
  return /^-?\d+\.\d{3,}$/.test(s) ? Number(s).toFixed(2) : s
}
