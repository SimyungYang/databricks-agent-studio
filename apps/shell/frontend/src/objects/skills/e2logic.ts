// T190E2 — 스킬 가져오기 · 바로 시험 · 사용 지표 화면의 순수 함수 (vitest: e2.test.ts).
import type { Tone } from '../../shared/kit'

export type Verdict = 'pass' | 'fixed' | 'blocked'
export const VERDICT_TONE: Record<Verdict, Tone> = { pass: 'ok', fixed: 'warn', blocked: 'err' }
export const IMPORT_SOURCES: [string, string, string][] = [
  ['git', 'Git 저장소', '공개 저장소 주소 (GitHub · GitLab · .zip) — 하위 폴더까지 SKILL.md 를 찾음'],
  ['zip', 'zip 파일', '내려받은 스킬 묶음을 골라 올리기'],
  ['md', 'SKILL.md 하나', '외부 SKILL.md 를 붙여 넣거나 주소로'],
  ['workspace', '워크스페이스 폴더', '내 워크스페이스 · Git 폴더 경로 (사내 저장소는 Git 폴더로 받은 뒤)'],
]
export const IMPORT_STEPS = ['가져올 곳', '고르기', '검사', '올리기']

export interface ImportCheck {
  dir: string; name: string; original_name: string; description: string; files_n: number; skipped: string[]
  tools: { name: string; risk: string; risk_label: string }[]; risk: 'read' | 'write' | 'external'; risk_label: string
  approval: string | null; fixes: string[]; secrets: string[]; urls: string[]
  dupe: { title: string; pct: number; text: string; ref: string; kind: string } | null; name_taken: boolean
  warnings: string[]; errors: string[]; verdict: Verdict; verdict_label: string
}

/** 지금 단계 번호(1~4) — 찾음 · 검사 · 올림 여부로. */
export function importStep(found: boolean, checked: boolean, done: boolean): number {
  return done ? 4 : checked ? 3 : found ? 2 : 1
}

/** 올릴 수 있는 것 = 고른 것 중 막힘이 아닌 것 (같은 이름은 덮어쓰기를 골라야). */
export function uploadable(checks: ImportCheck[], picked: string[], overwrite: string[]): ImportCheck[] {
  return checks.filter((c) => picked.includes(c.dir) && c.verdict !== 'blocked' && (!c.name_taken || overwrite.includes(c.dir)))
}

/** zip · 파일 → base64 (data: 앞부분 뺌). */
export function stripDataUrl(s: string): string {
  const i = s.indexOf(',')
  return s.startsWith('data:') && i > 0 ? s.slice(i + 1) : s
}

/** git 주소 검사 — https 만. */
export const gitUrlOk = (u: string) => /^https:\/\/[^\s/]+\.[^\s/]+\/\S+$/.test(u.trim())

/** 0.8123 → "81%" · null → "—". */
export function pctText(v: number | null | undefined): string {
  return v == null ? '—' : `${Math.round(v * 100)}%`
}

/** 바로 시험 결과 한 줄 — 불러 씀 여부 · 걸린 시간 · 토큰. */
export function tryLine(r: { loaded?: boolean; ms: number; tokens?: number }, withSkill: boolean): string {
  const s = (r.ms / 1000).toFixed(1)
  const head = withSkill ? (r.loaded ? '스킬을 불러 씀' : '스킬 안 불림 — 질문이 "언제 쓰나" 와 맞지 않음') : '스킬 없이'
  return `${head} · ${s}초${r.tokens ? ` · ${r.tokens.toLocaleString()} 토큰` : ''}`
}
