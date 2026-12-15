// Pure helpers shared by the observe and quality screens (unit-tested in util.test.ts).

export interface TraceRow {
  trace_id: string
  time_ms?: number | null
  state: string
  ms?: number | null
  tokens?: { input_tokens?: number; output_tokens?: number; total_tokens?: number } | null
  question?: string
  answer?: string
  user?: string | null
  session?: string | null
  version?: string | null
  channel?: string | null
  labels?: Record<string, string>
  feedback?: { value: any; comment?: string | null; by?: string | null } | null
  scores?: Record<string, any>
  expectations?: Record<string, any>
}

export interface TraceFilters {
  since_h?: string
  status?: string
  min_ms?: string
  min_tokens?: string
  user?: string
  session?: string
  feedback?: string
  tag?: string
  channel?: string
  version?: string
  q?: string
}

/** Filters → query string (empty values dropped, stable order). */
export function filterQuery(f: TraceFilters): string {
  const p = new URLSearchParams()
  for (const k of Object.keys(f).sort() as (keyof TraceFilters)[]) {
    const v = (f[k] ?? '').toString().trim()
    if (v) p.set(k, v)
  }
  const s = p.toString()
  return s ? `?${s}` : ''
}

export function secs(ms?: number | null): string {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)}초`
}

export function fmtMs(t?: number | null): string {
  if (!t) return '—'
  return new Date(t).toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

export function compactNum(n?: number | null): string {
  if (n === null || n === undefined) return '—'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`
  return String(n)
}

/** Pass/fail of an assessment value (same rule as the server's value_ok). */
export function valueOk(v: any): boolean | null {
  if (v === null || v === undefined) return null
  if (typeof v === 'boolean') return v
  if (typeof v === 'number') return v >= 0.5
  const s = String(v).trim().toLowerCase()
  if (['yes', 'true', 'pass', 'y', '1'].includes(s)) return true
  if (['no', 'false', 'fail', 'n', '0'].includes(s)) return false
  const n = Number(s)
  return Number.isFinite(n) && s !== '' ? n >= 0.5 : null
}

export function feedbackIcon(v: any): string {
  return v === true ? '👍' : v === false ? '👎' : '—'
}

export function pct(rate?: number | null): string {
  return rate === null || rate === undefined ? '—' : `${Math.round(rate * 100)}%`
}

export function rateTone(rate?: number | null, threshold = 0.8): 'ok' | 'warn' | 'err' | 'info' {
  if (rate === null || rate === undefined) return 'info'
  if (rate >= threshold) return 'ok'
  return rate >= threshold * 0.75 ? 'warn' : 'err'
}

export interface SpanRow { id: string; depth: number; start_ms: number; ms?: number | null; name: string; type: string }

/** Timeline bar geometry (percent of the root span) for the span tree. */
export function spanBar(s: SpanRow, totalMs: number): { left: number; width: number } {
  if (!totalMs || totalMs <= 0) return { left: 0, width: 100 }
  const left = Math.max(0, Math.min(100, (s.start_ms / totalMs) * 100))
  const width = Math.max(0.5, Math.min(100 - left, ((s.ms || 0) / totalMs) * 100))
  return { left, width }
}

/** Lines of a textarea → trimmed non-empty list. */
export function lines(s: string): string[] {
  return s.split('\n').map((x) => x.trim()).filter(Boolean)
}

/** Template variables used in a judge instruction ({{ inputs }} …). */
export function judgeVars(s: string): string[] {
  const out = new Set<string>()
  for (const m of s.matchAll(/\{\{\s*(\w+)\s*\}\}/g)) out.add(m[1])
  return [...out]
}
