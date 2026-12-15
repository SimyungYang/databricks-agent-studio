// Skills object — pure helpers (unit tested in logic.test.ts). Search · filter state lives in the address so a
// list view can be shared and the back button keeps it. Kit promotion candidate: browseQuery (SkillPicker shares it).
import type { Tone } from '../../shared/kit'

export type Risk = 'read' | 'write' | 'external'

export interface SkillRow {
  id: string | null
  name: string
  ref: string
  description: string
  scope: 'standard' | 'project'
  kind: 'standard' | 'project'
  project_key: string | null
  category: string | null
  risk: Risk
  status: string
  latest_status?: string | null
  certified: boolean
  version?: string | null
  requires_tools: string[]
  used_by: number
  quality: number | null
  owner_group?: string | null
  external?: boolean
}

export interface BrowseFilters {
  tab: string
  q: string
  category: string
  kind: string
  status: string
  risk: string
  sort: string
  mine: boolean
}

// 목업 SkillsList (T190E): 탭 3개 · 왼쪽 분류 · 위험도 낱말 셋 (조회 · 쓰기 · 외부 전송)
export const TABS: [string, string][] = [['all', '스킬'], ['bundles', '묶음'], ['review', '인증 대기(전체)']]
export const SORTS: [string, string][] = [['popular', '많이 쓰는'], ['quality', '시험 점수'], ['recent', '최근 바뀐'], ['name', '이름'], ['standard_first', '표준 먼저']]
export const RISK_LABEL: Record<Risk, string> = { read: '조회', write: '쓰기', external: '외부 전송' }
export const RISK_TONE: Record<Risk, Tone> = { read: 'neutral', write: 'warn', external: 'err' }
export const RISK_HINT: Record<Risk, string> = {
  read: '데이터를 읽기만 합니다 — 시험을 통과하면 만든 사람이 바로 인증합니다',
  write: '데이터를 바꿉니다 — 과제 오너 승인이 필요하고, 쓰는 에이전트는 실행 전에 질문한 사람의 확인을 받습니다',
  external: '회사 밖으로 정보를 보냅니다 — 과제 오너 승인이 필요하고, 쓰는 에이전트는 실행 전에 과제 오너의 확인을 받습니다',
}
export const KIND_LABEL: Record<string, string> = { standard: '표준', project: '과제' }

/** Skill status → label · tone (skill lifecycle words differ from the shell table: in_review = 인증 대기). */
export const SKILL_STATUS: Record<string, [string, Tone]> = {
  draft: ['초안', 'neutral'], in_review: ['인증 대기', 'warn'], certified: ['인증됨', 'info'], rejected: ['반려', 'err'],
  publishing: ['게시 중', 'info'], published: ['게시됨', 'ok'], failed: ['게시 실패', 'err'], deprecated: ['이전 버전', 'plain'],
}

export const DEFAULT_FILTERS: BrowseFilters = {
  tab: 'all', q: '', category: '', kind: '', status: '', risk: '', sort: 'popular', mine: true,
}

/** Address (URLSearchParams) → filters. Unknown values fall back to defaults. */
export function filtersFrom(sp: URLSearchParams): BrowseFilters {
  const tab = sp.get('tab') || 'all'
  const sort = sp.get('sort') || 'popular'
  return {
    tab: TABS.some(([t]) => t === tab) ? tab : 'all',
    q: sp.get('q') || '',
    category: sp.get('cat') || '',
    kind: sp.get('kind') || '',
    status: sp.get('status') || '',
    risk: ['read', 'write', 'external'].includes(sp.get('risk') || '') ? (sp.get('risk') as string) : '',
    sort: SORTS.some(([s]) => s === sort) ? sort : 'popular',
    mine: sp.get('mine') !== '0',
  }
}

/** Filters → address params (defaults omitted so the address stays short). Keeps unrelated params (page · size). */
export function filtersTo(f: BrowseFilters, base?: URLSearchParams): URLSearchParams {
  const sp = new URLSearchParams(base)
  const set = (k: string, v: string, def = '') => (v && v !== def ? sp.set(k, v) : sp.delete(k))
  set('tab', f.tab, 'all'); set('q', f.q.trim()); set('cat', f.category); set('kind', f.kind)
  set('status', f.status); set('risk', f.risk); set('sort', f.sort, 'popular')
  if (f.mine) sp.delete('mine'); else sp.set('mine', '0')
  return sp
}

/** Filters + page → GET /api/skills/browse query. */
export function browseQuery(f: BrowseFilters, page: number, size: number, project?: string | null): string {
  const p = new URLSearchParams()
  p.set('tab', f.tab === 'bundles' ? 'all' : f.tab)
  if (f.q.trim()) p.set('q', f.q.trim())
  if (f.category) p.set('category', f.category)
  if (f.kind) p.set('kind', f.kind)
  if (f.status) p.set('status', f.status)
  if (f.risk) p.set('risk', f.risk)
  p.set('sort', f.sort)
  p.set('mine_first', f.mine ? 'true' : 'false')
  if (project) p.set('project', project)
  p.set('page', String(page))
  p.set('size', String(size))
  return p.toString()
}

/** Lifecycle bar: 초안 → 버전 확정 → 시험 → 인증 → 게시. Returns how many steps are done (0..5). */
export const LIFECYCLE = ['초안', '버전 확정', '시험', '인증', '게시']
export function lifecycleDone(versions: { status: string; test_summary?: any }[]): number {
  const v = versions[0]
  if (!v) return 1
  if (v.status === 'published') return 5
  if (['certified', 'publishing', 'failed'].includes(v.status)) return 4
  if (v.test_summary) return 3
  return 2
}

/** Next action shown in the head for the latest version. */
export function nextAction(versions: { status: string; risk: string; test_summary?: any }[], canEdit: boolean):
  { id: string; label: string; tab: string } | null {
  if (!canEdit) return null
  const v = versions[0]
  if (!v) return { id: 'freeze', label: '버전 확정', tab: 'content' }
  if (['draft', 'rejected'].includes(v.status)) return v.test_summary
    ? { id: 'review', label: v.risk === 'read' ? '인증하기' : '인증 요청', tab: 'review' }
    : { id: 'test', label: '시험하기', tab: 'test' }
  if (['certified', 'failed'].includes(v.status)) return { id: 'publish', label: '게시하기', tab: 'versions' }
  return null
}

export function pct(n?: number | null): string {
  return n == null ? '—' : `${Math.round(n * 100)}%`
}

/** Free text → folder-safe skill name (server rule: lowercase · digits · single hyphens, ≤ 64). */
export function slugify(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/-{2,}/g, '-').replace(/^-|-$/g, '').slice(0, 64).replace(/-$/, '')
}
export const NAME_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/

/** Plain-text document → AI draft request text (문서에서 시작). Long documents are cut to keep the request small. */
export function documentPrompt(fileName: string, text: string, focus: string, max = 12000): string {
  const body = text.length > max ? `${text.slice(0, max)}\n…(뒤쪽 ${text.length - max}자 생략)` : text
  return [
    `아래 문서(${fileName || '붙여 넣은 문서'})에서 에이전트가 따를 업무 요령을 스킬로 뽑아 주세요.`,
    focus.trim() ? `특히 이 부분: ${focus.trim()}` : '',
    '언제 쓰나 · 절차(번호 목록) · 하지 말 것으로 정리하고, 문서에 없는 내용은 지어내지 마세요.',
    '--- 문서 시작 ---', body, '--- 문서 끝 ---',
  ].filter(Boolean).join('\n')
}

/** 본문에서 "## 제목" 절 하나 (개요 탭 — 언제 쓰나 · 하는 일 · 좋은 답 기준). 없으면 ''. */
export function section(body: string, ...titles: string[]): string {
  const lines = (body || '').split('\n')
  const i = lines.findIndex((l) => /^##\s/.test(l) && titles.some((t) => l.replace(/^##\s+/, '').trim().startsWith(t)))
  if (i < 0) return ''
  const out: string[] = []
  for (const l of lines.slice(i + 1)) {
    if (/^#{1,2}\s/.test(l)) break
    out.push(l)
  }
  return out.join('\n').trim()
}
/** 보이는 이름 — 표준 스킬은 화면 이름(title), 나머지는 이름. */
export const skillTitle = (s: { title?: string | null; name: string }) => s.title || s.name
