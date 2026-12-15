// 왼쪽 메뉴 — 목업 `const MENU` 그대로 (T190A · 목업 T175E: 역할 3개 같은 메뉴, 차이는 단추 잠금 · 대시보드 범위뿐).
// (머리) 홈 · 작업함 · 플레이그라운드 · 허브 / 자산 에이전트 · 스킬 · 데이터 · 지식 · 연결 · 과제 / 품질 · 운영 현황 대시보드
// / 바로가기 / 사내 링크 / 메뉴 편집. 항목 목록 · 초기값은 여기(코드)에, 관리자 · 개인이 바꾼 값은 /api/menu 에.
// 메뉴는 보이기만 바꾼다 — 권한 없는 항목('none')은 어떤 설정으로도 나타나지 않는다.
import type { IconName } from '../shared/kit'
import type { Audience, Who } from '../shared/role'

// 역할 3개 (설계 결정): 사용자 · 과제 오너 · 관리자. 과제 안 '만드는 사람'은 메뉴 역할이 아님(pjRole).
export type RoleId = 'user' | 'owner' | 'admin'
export const ROLES: { id: RoleId; label: string }[] = [
  { id: 'user', label: '사용자' }, { id: 'owner', label: '과제 오너' }, { id: 'admin', label: '관리자' },
]
/** 역할 기본값: on = 기본으로 보임 · off = 기본 숨김(본인이 켤 수 있음) · none = 권한 없음 */
export type Cell = 'on' | 'off' | 'none'
/** 관리자 설정: on = 보임 · off = 숨김 · lock = 보임 + 사용자가 못 숨김 */
export type AdminState = 'on' | 'off' | 'lock'

/** create = 만드는 방법(새 에이전트 화면이 쓰는 판정용 — 왼쪽 메뉴에는 그리지 않음) */
export type GroupId = 'head' | 'assets' | 'ops' | 'create'
export interface MenuGroup { id: GroupId; label: string; to?: string; hidden?: boolean }
export const GROUPS: MenuGroup[] = [
  { id: 'head', label: '기본' },
  { id: 'assets', label: '자산' },
  { id: 'ops', label: '품질 · 운영' },
  { id: 'create', label: '새 에이전트', to: '/create', hidden: true },
]

export interface MenuItem {
  id: string; label: string; icon: IconName; to: string; group: GroupId
  base: Record<RoleId, Cell>
  /** 관리자가 따로 정하지 않으면 잠금(홈 · 작업함 · 허브) */
  lock?: boolean
  /** 끄면 이 메뉴가 숨는 기능 이름(관리자 메뉴 › 기능 연동) */
  feature?: string
  /** 주소에 과제 key 가 들어감 */
  perProject?: boolean
  /** 마우스를 올리면 보이는 한 줄 설명 (목업 MENU_DESC) */
  desc?: string
  /** 바로 위 항목의 하위(들여쓰기) */
  sub?: boolean
  /** 보이는 조건(역할 밖 조건 — 예: 오너인 과제가 있을 때만) */
  when?: (who: Pick<Who, 'ownsAny' | 'isAdmin'>) => boolean
}

const ALL: Record<RoleId, Cell> = { user: 'on', owner: 'on', admin: 'on' }

export const MENU: MenuItem[] = [
  { id: 'home', label: '홈', icon: 'home', to: '/home', group: 'head', base: ALL, lock: true, desc: '질문으로 에이전트 찾기 · 이어서 하기 · 확인할 일' },
  { id: 'inbox', label: '작업함', icon: 'inbox', to: '/inbox', group: 'head', base: ALL, lock: true, desc: '처리할 승인 · 확인 · 내 요청' },
  { id: 'playground', label: '플레이그라운드', icon: 'play', to: '/playground', group: 'head', base: ALL, desc: '모델 · 지침을 바로 시험' },
  { id: 'hub', label: '허브', icon: 'hub', to: '/hub', group: 'head', base: ALL, lock: true, desc: '공식 에이전트를 찾아 씁니다' },
  { id: 'agents', label: '에이전트', icon: 'agent', to: '/agents', group: 'assets', base: ALL, desc: '내가 만들고 관리하는 에이전트 — 나만 · 과제 · 공식' },
  { id: 'skills', label: '스킬', icon: 'sparkles', to: '/skills', group: 'assets', base: ALL, desc: '에이전트에 붙이는 업무 요령 — 만들기 · 시험 · 붙이기' },
  { id: 'knowledge', label: '데이터 · 지식', icon: 'knowledge', to: '/knowledge', group: 'assets', base: ALL, desc: '표 · 문서 · 업무 용어' },
  { id: 'connections', label: '연결', icon: 'link', to: '/connections', group: 'assets', base: ALL, desc: '도구 · MCP · 외부 에이전트' },
  { id: 'projects', label: '과제', icon: 'project', to: '/projects', group: 'assets', base: ALL, lock: true, desc: '과제 구성원 · 예산 · 게시 기준' },
  // '내 과제 관리' (목업 T187CX · 트랙 B3) — 오너인 과제가 있을 때만, 과제 바로 아래 · 하위 4개 들여쓰기
  { id: 'my-projects', label: '내 과제 관리', icon: 'project', to: '/my-projects/overview', group: 'assets', base: ALL, when: (w) => ownsAnyProject(w), desc: '내가 오너인 과제의 승인 대기 · 예산 · 비용 · 구성원 · 역할 · 게시 현황' },
  { id: 'my-projects-approvals', label: '승인 대기', icon: 'approval', to: '/my-projects/approvals', group: 'assets', base: ALL, sub: true, when: (w) => ownsAnyProject(w) },
  { id: 'my-projects-budget', label: '예산 · 비용', icon: 'cost', to: '/my-projects/budget', group: 'assets', base: ALL, sub: true, when: (w) => ownsAnyProject(w) },
  { id: 'my-projects-members', label: '구성원 · 역할', icon: 'users', to: '/my-projects/members', group: 'assets', base: ALL, sub: true, when: (w) => ownsAnyProject(w) },
  { id: 'my-projects-publish', label: '게시 현황', icon: 'publish', to: '/my-projects/publish', group: 'assets', base: ALL, sub: true, when: (w) => ownsAnyProject(w) },
  { id: 'dashboard', label: '현황 대시보드', icon: 'chart', to: '/dashboard', group: 'ops', base: ALL, desc: '사용량 · 비용 · 품질 — 사용자는 내 에이전트 · 내 과제, 과제 오너는 내 과제, 관리자는 전체' },
  // 새 에이전트 › 만드는 방법 (왼쪽 메뉴에는 없음 — 새 에이전트 화면이 baseFor 로 판정). 모든 사용자가 '나만' 초안은 만듦
  { id: 'nocode', label: '노코드', icon: 'wand', to: '/create/nocode', group: 'create', base: ALL, desc: '말 · 폼으로 지침 · 스킬 · 데이터를 채워 시작' },
  { id: 'skill', label: '스킬', icon: 'skill', to: '/create/skill', group: 'create', base: ALL, desc: '짧은 지시문 + 스킬 묶음으로 시작' },
  { id: 'code', label: '프레임워크', icon: 'code', to: '/create/code', group: 'create', base: ALL, feature: 'agentbricks-cli', desc: 'LangGraph · OpenAI Agents SDK 코드로 시작 (Agent Bricks CLI)' },
  { id: 'team', label: '멀티 에이전트', icon: 'subagent', to: '/create/team', group: 'create', base: ALL, desc: '여러 에이전트를 묶어 대화형 · 예약 · 배치로 실행' },
  { id: 'data', label: '데이터 질문', icon: 'table', to: '/create/data', group: 'create', base: ALL, desc: '표를 골라 말로 묻는 Genie 에이전트' },
]

/** '내 과제 관리' 메뉴 조건 — 사용 중인 과제 하나 이상의 과제 오너 (목업 T187CX). */
export function ownsAnyProject(who: Pick<Who, 'ownsAny'>): boolean {
  return !!who.ownsAny
}

export const FEATURES: { id: string; label: string; affects: string }[] = [
  { id: 'agentbricks-cli', label: 'Agent Bricks CLI 코드 프로젝트', affects: '만들기 › 코드 프레임워크' },
  { id: 'coding-harness', label: '코딩 에이전트 하네스', affects: '스킬로 만들기 › 실행 틀' },
  { id: 'genie-subagents', label: '데이터 에이전트 묶음', affects: '협업 에이전트 › 패턴' },
]

// ── 설정 모양 (/api/menu) ───────────────────────────────────────────────────────────────────────────
export interface MenuLink { id: string; label: string; url: string; new_tab?: boolean; groups?: string[] }
export interface PlatformMenu {
  roles?: Partial<Record<RoleId, Record<string, AdminState>>>
  groups?: Partial<Record<GroupId, { label?: string | null }>>
  group_order?: string[]
  item_order?: Record<string, string[]>
  links?: MenuLink[]
  split_knowledge?: boolean
  features?: Record<string, boolean>
}
export interface Shortcut { to: string; label: string; kind?: string }
export interface UserMenu {
  hidden?: string[]; shown?: string[]; group_order?: string[]; item_order?: Record<string, string[]>
  collapsed?: string[]; shortcuts?: Shortcut[]; guide?: { dismissed?: boolean; done?: string[] }
}
export interface MenuResp {
  platform: { version: number; config: PlatformMenu; published_by?: string; published_at?: string } | null
  me: { config: UserMenu; updated_at?: string } | null
  warnings: string[]
}
export const MAX_SHORTCUTS = 8

// ── 역할 · 해석 ─────────────────────────────────────────────────────────────────────────────────────
/** 화면 역할 요약(메뉴 기본값용): 'user' 는 모두, 오너인 과제가 있으면 'owner', 플랫폼 관리자면 'admin'. */
export function rolesOf(who: Pick<Who, 'isAdmin'> & { me?: { projects?: { roles: string[] }[] } }): RoleId[] {
  const out = new Set<RoleId>(['user'])
  for (const p of who.me?.projects || []) if (p.roles.includes('owners')) out.add('owner')
  if (who.isAdmin) out.add('admin')
  return ROLES.map((r) => r.id).filter((r) => out.has(r))
}

const CELL_RANK: Record<Cell, number> = { none: 0, off: 1, on: 2 }
const STATE_RANK: Record<AdminState, number> = { off: 0, on: 1, lock: 2 }

/** 역할 하나의 관리자 상태 (권한 없음이면 null). */
export function adminState(item: MenuItem, role: RoleId, p?: PlatformMenu | null): AdminState | null {
  const b = item.base[role]
  if (b === 'none') return null
  const set = p?.roles?.[role]?.[item.id]
  if (set) return set
  return b === 'on' ? (item.lock ? 'lock' : 'on') : 'off'
}

/** 여러 역할을 합친 상태: 하나라도 잠금이면 잠금, 하나라도 보임이면 보임 (권한 없음이면 null). */
export function stateFor(item: MenuItem, roles: RoleId[], p?: PlatformMenu | null): AdminState | null {
  let best: AdminState | null = null
  for (const r of roles) {
    const s = adminState(item, r, p)
    if (s && (best === null || STATE_RANK[s] > STATE_RANK[best])) best = s
  }
  return best
}

export function baseFor(item: MenuItem, roles: RoleId[]): Cell {
  return roles.reduce<Cell>((acc, r) => (CELL_RANK[item.base[r]] > CELL_RANK[acc] ? item.base[r] : acc), 'none')
}

function ordered<T extends { id: string }>(list: T[], ...orders: (string[] | undefined)[]): T[] {
  const order = orders.find((o) => o && o.length)
  if (!order) return list
  const pos = new Map(order.map((id, i) => [id, i]))
  return [...list].sort((a, b) => (pos.get(a.id) ?? 999 + list.indexOf(a)) - (pos.get(b.id) ?? 999 + list.indexOf(b)))
}

export interface ResolvedItem extends MenuItem { state: AdminState; visible: boolean }
export interface ResolvedGroup extends MenuGroup { items: ResolvedItem[]; collapsed: boolean }

export interface ResolveIn {
  roles: RoleId[]
  /** 역할 밖 조건(when) 판정용 — 없으면 when 이 있는 항목은 숨김 */
  who?: Pick<Who, 'ownsAny' | 'isAdmin'>
  platform?: PlatformMenu | null
  me?: UserMenu | null
  /** 첫 경로가 화면으로 등록돼 있나 ('create' · 'quality' …) — 없으면 그 메뉴는 그리지 않음 */
  served?: (top: string) => boolean
}

/** 편집 화면용: 이 사람이 권한 있는 모든 항목(보임 여부 포함). 사이드바는 visible 만 그린다. */
export function resolveMenu({ roles, platform, me, served, who }: ResolveIn): ResolvedGroup[] {
  const hidden = new Set(me?.hidden || [])
  const shown = new Set(me?.shown || [])
  const collapsed = new Set(me?.collapsed || [])
  const groups = ordered(GROUPS, me?.group_order, platform?.group_order)
  return groups.filter((g) => !g.hidden).map((g) => {
    const items: ResolvedItem[] = []
    for (const it of MENU.filter((m) => m.group === g.id)) {
      if (it.when && !(who && it.when(who))) continue
      if (it.feature && platform?.features?.[it.feature] === false) continue
      if (served && !served(it.to.split('?')[0].split('/')[1])) continue
      const state = stateFor(it, roles, platform)
      if (!state) continue
      const visible = state === 'lock' || (state === 'on' ? !hidden.has(it.id) : shown.has(it.id))
      items.push({ ...it, state, visible })
    }
    const label = platform?.groups?.[g.id]?.label || g.label
    return { ...g, label, items: ordered(items, me?.item_order?.[g.id], platform?.item_order?.[g.id]), collapsed: collapsed.has(g.id) }
  }).filter((g) => g.items.length > 0)
}

/** 사용자가 숨기기 · 켜기 를 눌렀을 때 개인 설정 갱신 (잠금은 바꾸지 않음). */
export function toggleItem(me: UserMenu, item: ResolvedItem): UserMenu {
  if (item.state === 'lock') return me
  const hidden = new Set(me.hidden || [])
  const shown = new Set(me.shown || [])
  if (item.visible) { hidden.add(item.id); shown.delete(item.id) } else { hidden.delete(item.id); if (item.state === 'off') shown.add(item.id) }
  return { ...me, hidden: [...hidden], shown: [...shown] }
}

export function move<T>(list: T[], from: number, to: number): T[] {
  if (to < 0 || to >= list.length || from === to) return list
  const out = [...list]
  const [x] = out.splice(from, 1)
  out.splice(to, 0, x)
  return out
}

export function projectPath(to: string, key?: string | null): string {
  return key ? to.replace(':key', encodeURIComponent(key)) : '/projects'
}

/** 어느 메뉴가 켜져 있나 — 주소가 가장 길게 맞는 항목, 거르기(?kind=)까지 맞으면 우선. */
export function activeNav(pathname: string, search = '', items: MenuItem[] = MENU): string {
  const segs = pathname.split('/').filter(Boolean)
  if (!segs.length || (segs[0] === 'me' && segs[1] !== 'menu')) return 'home'
  const q = new URLSearchParams(search)
  let best: { id: string; score: number } | null = null
  for (const it of items) {
    const [path, query] = it.to.split('?')
    const ps = path.split('/').filter(Boolean)
    if (ps.length > segs.length || !ps.every((p, i) => p.startsWith(':') || p === segs[i])) continue
    let score = ps.length * 10
    if (query) {
      const want = new URLSearchParams(query)
      const ok = [...want.entries()].every(([k, v]) => q.get(k) === v)
      score += ok ? 5 : -1
    }
    if (!best || score > best.score) best = { id: it.id, score }
  }
  return best?.id || segs[0]
}

// ── 예전 이름 호환 (shell.test · 다른 담당 시험이 참조) ─────────────────────────────────────────────
export interface NavEntry { id: string; label: string; icon: IconName; to: string; audience: Audience }
/** 1층 메뉴 + 만드는 방법 (옛 주소 넘기기 시험이 첫 칸을 봄). 역할 판정은 resolveMenu 를 쓴다. */
export const NAV: NavEntry[] = MENU.filter((m) => !m.perProject).map((m) => ({ id: m.id, label: m.label, icon: m.icon, to: m.to, audience: 'all' }))
