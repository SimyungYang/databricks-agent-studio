// Skills module — local types and pure helpers (unit tested in util.test.ts).

export type Risk = 'read' | 'write' | 'external'

export interface SkillFields {
  name: string
  description: string
  body: string
  risk: Risk
  requires_tools: string[]
  files: Record<string, string>
}

export interface TestCase { question: string; should_trigger: boolean }

export interface Issue { code: string; field: string; message: string }
export interface SkillValidation { ok: boolean; errors: Issue[]; warnings: Issue[]; meta?: any; skill_md?: string }

export const EMPTY_FIELDS: SkillFields = { name: '', description: '', body: '', risk: 'read', requires_tools: [], files: {} }

export const RISK_LABEL: Record<Risk, string> = { read: '조회', write: '변경', external: '사외 전송' }
export const RISK_HINT: Record<Risk, string> = {
  read: '데이터를 읽기만 합니다 — 시험을 통과하면 만든 사람이 바로 인증합니다',
  write: '데이터를 바꿉니다 — 과제 오너 승인이 필요하고, 쓰는 에이전트는 실행 전에 사람 확인을 받습니다',
  external: '사외로 정보를 보냅니다 — 과제 오너 승인이 필요하고, 쓰는 에이전트는 실행 전에 사람 확인을 받습니다',
}

export const SKILL_STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: '초안', tone: 'info' },
  in_review: { label: '인증 대기', tone: 'warn' },
  certified: { label: '인증됨', tone: 'ok' },
  rejected: { label: '반려', tone: 'err' },
  publishing: { label: '게시 중', tone: 'warn' },
  published: { label: '게시됨', tone: 'ok' },
  failed: { label: '게시 실패', tone: 'err' },
  deprecated: { label: '이전 버전', tone: 'info' },
}

/** UTF-8 byte length (the description limit is 1024 bytes, about 340 Korean characters). */
export function byteLength(s: string): number {
  return new TextEncoder().encode(s).length
}

export function lineCount(s: string): number {
  if (!s) return 0
  return s.split('\n').length - (s.endsWith('\n') ? 1 : 0)
}

/** "genie, sql ,, x" → ["genie", "sql", "x"] (unique, order kept). */
export function parseList(s: string): string[] {
  const out: string[] = []
  for (const t of s.split(',').map((x) => x.trim()).filter(Boolean)) if (!out.includes(t)) out.push(t)
  return out
}

/** Free text → folder-safe skill name (same rule as the server: lowercase · digits · single hyphens, ≤ 64). */
export function slugify(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/-{2,}/g, '-').replace(/^-|-$/g, '').slice(0, 64).replace(/-$/, '')
}

export const NAME_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/

/** Which issues belong to which editor field (server validator codes → field). */
export function issuesFor(v: SkillValidation | null | undefined, field: string): Issue[] {
  if (!v) return []
  return [...v.errors, ...v.warnings].filter((i) => i.field === field)
}

/** Next step of the lifecycle for one frozen version — drives the action buttons. */
export function versionActions(v: { status: string; risk: Risk; test_summary?: any }, canEdit: boolean): string[] {
  if (!canEdit) return []
  switch (v.status) {
    case 'draft':
    case 'rejected':
      return v.test_summary ? ['test', 'review'] : ['test']
    case 'certified':
    case 'failed':
      return ['publish']
    case 'published':
      return ['mcp_check', 'publish']
    default:
      return []
  }
}

/** Lifecycle stepper: index of the current step (0 초안 · 1 버전 · 2 시험 · 3 인증 · 4 게시). */
export function lifecycleStep(versions: { status: string; test_summary?: any }[]): number {
  const v = versions[0]
  if (!v) return 0
  if (v.status === 'published') return 5
  if (['certified', 'publishing', 'failed'].includes(v.status)) return 4
  if (v.status === 'in_review' || v.test_summary) return 3
  return 2
}

export function pct(n?: number | null): string {
  return n == null ? '—' : `${Math.round(n * 100)}%`
}
