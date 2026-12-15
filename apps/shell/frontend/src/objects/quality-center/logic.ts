// 시험 센터 — pure helpers (unit-tested). The originals live in MLflow; the screen only arranges them.
export interface SimCase { goal: string; persona?: string }

/** "목표 | 사용자 모습" one per line → cases (max 20). */
export function parseGoals(text: string): SimCase[] {
  return text.split('\n').map((l) => l.trim()).filter(Boolean).slice(0, 20).map((l) => {
    const [goal, persona] = l.split('|').map((x) => x.trim())
    return persona ? { goal, persona } : { goal }
  }).filter((c) => c.goal)
}

export const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`)

export type Cell = boolean | null | undefined
export function cellText(c: Cell): string {
  return c === true ? '통과' : c === false ? '실패' : '—'
}

/** Question rows where the runs disagree first (the interesting ones), then the rest. */
export function sortRows<T extends { cells: Record<string, Cell> }>(rows: T[]): T[] {
  const mixed = (r: T) => new Set(Object.values(r.cells).filter((v) => v != null)).size > 1
  return [...rows].sort((a, b) => Number(mixed(b)) - Number(mixed(a)))
}

export const JOB_STATE: Record<string, string> = {
  queued: '대기', running: '실행 중', succeeded: '완료', failed: '실패', canceled: '취소',
}

export function delta(a: number | null | undefined, b: number | null | undefined): string {
  if (a == null || b == null) return '—'
  const d = Math.round((b - a) * 100)
  return d === 0 ? '같음' : d > 0 ? `+${d}%p` : `${d}%p`
}
