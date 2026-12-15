import { describe, expect, it } from 'vitest'
import { matchPath } from 'react-router-dom'
import { LEGACY_REDIRECTS, fillPath } from './redirects'
import { MENU, NAV, ROLES, activeNav, baseFor, move, ownsAnyProject, projectPath, resolveMenu, rolesOf, stateFor, toggleItem } from './nav'
import { ADMIN_MENU, ADMIN_NAV, ADMIN_NAV_SOON, adminActive } from './adminNav'
import { filterInbox, kindCounts, ownerTodo } from './inboxApi'
import { bandNotices } from './NoticeBand'
import { claimedTops, tabsFor, type TabDef } from '../objects/registry'
import { pjRoleOf, whoOf } from '../shared/role'
import { seedSlot } from '../shared/kit/Icon'
import { ICON_NAMES } from '../shared/theme/icons'

// every v1 sidebar address (27 menus + sub pages) must land somewhere new
const OLD = ['/hub/agents', '/hub/mine', '/hub/chats', '/hub/agents/a1', '/hub/agents/a1/chat', '/build', '/build/new', '/build/code',
  '/build/agents/a1', '/build/agents/a1/versions', '/parts/model', '/parts/instructions', '/parts/harness-profiles', '/parts/approvals',
  '/parts/runtime', '/parts/publish', '/parts/deploy', '/parts/subagents', '/parts/policy', '/parts/access', '/memory', '/tools',
  '/quality', '/quality/a1/issues', '/observe', '/observe/traces', '/data', '/data/new/documents', '/data/c1', '/skills/reviews',
  '/console/projects', '/console/projects/k1', '/console/approvals', '/ops/costs', '/ops/audit']

describe('legacy redirects', () => {
  it('cover every old menu address', () => {
    for (const p of OLD) expect(LEGACY_REDIRECTS.some((r) => matchPath('/' + r.from, p)), p).toBe(true)
  })
  it('carry params into the new address', () => {
    expect(fillPath('/agents/:id/build', { id: 'x 1' })).toBe('/agents/x%201/build')
    const r = LEGACY_REDIRECTS.find((x) => x.from === 'console/projects/:key')!
    expect(fillPath(r.to, matchPath('/' + r.from, '/console/projects/k1')!.params)).toBe('/projects/k1/overview')
  })
  it('point only at new 1층 places', () => {
    const tops = new Set([...NAV.map((n) => n.to.slice(1)), 'admin', 'me'])
    for (const r of LEGACY_REDIRECTS) expect(tops.has(r.to.split('?')[0].split('/')[1]), r.to).toBe(true)
  })
})

describe('nav · roles (목업 MENU — 역할 3개 같은 메뉴, T190A)', () => {
  const mk = (roles: string[], admin = false, extra: Record<string, unknown> = {}) => whoOf({ email: 'x@x', is_admin: admin, has_user_token: true, groups: [],
    projects: roles.length ? [{ key: 'p', name: 'P', status: 'active', roles }] : [], ...extra } as any)
  const ids = (who: ReturnType<typeof whoOf>) => resolveMenu({ roles: rolesOf(who), who }).flatMap((g) => g.items.filter((i) => i.visible).map((i) => i.id))
  const SAME = ['home', 'inbox', 'playground', 'hub', 'agents', 'skills', 'knowledge', 'connections', 'projects', 'dashboard']
  it('user · owner · admin see the same menu; 만드는 방법 묶음은 왼쪽 메뉴에 없음', () => {
    expect(ROLES.map((r) => r.id)).toEqual(['user', 'owner', 'admin'])
    expect(rolesOf(mk(['users']))).toEqual(['user'])
    expect(rolesOf(mk(['owners', 'developers', 'users']))).toEqual(['user', 'owner'])
    expect(rolesOf(mk([], true))).toEqual(['user', 'admin'])
    for (const w of [mk([]), mk(['users']), mk(['developers']), mk(['owners']), mk([], true)]) expect(ids(w).filter((i) => !i.startsWith('my-projects'))).toEqual(SAME)
    expect(ids(mk(['owners'])).filter((i) => i.startsWith('my-projects')).length).toBe(5)  // 오너만 내 과제 관리
    const g = resolveMenu({ roles: ['user'] })
    expect(g.map((x) => x.id)).toEqual(['head', 'assets', 'ops'])
    expect(g.find((x) => x.id === 'assets')!.items.map((i) => i.label)).toEqual(['에이전트', '스킬', '데이터 · 지식', '연결', '과제'])
    // 만드는 방법(새 에이전트 화면 판정)은 모든 사용자에게 열림
    expect(baseFor(MENU.find((m) => m.id === 'nocode')!, ['user'])).toBe('on')
  })
  it('locked items cannot be hidden; an unlocked one can', () => {
    const items = resolveMenu({ roles: ['user'] }).flatMap((x) => x.items)
    for (const id of ['home', 'inbox', 'hub', 'projects']) expect(items.find((i) => i.id === id)!.state).toBe('lock')
    const home = items.find((i) => i.id === 'home')!
    expect(toggleItem({}, home)).toEqual({})
    const pg = items.find((i) => i.id === 'playground')!
    const me = toggleItem({}, pg)
    expect(me.hidden).toEqual(['playground'])
    expect(resolveMenu({ roles: ['user'], me }).flatMap((x) => x.items).find((i) => i.id === 'playground')!.visible).toBe(false)
  })
  it('admin settings: role default · lock · feature off · group label · order', () => {
    const platform = { roles: { user: { playground: 'off' as const, agents: 'lock' as const } }, features: { 'agentbricks-cli': false },
      groups: { assets: { label: '내 자산' } }, group_order: ['head', 'ops', 'assets'] }
    const g = resolveMenu({ roles: ['user'], platform })
    const all = g.flatMap((x) => x.items)
    expect(all.find((i) => i.id === 'playground')!.visible).toBe(false)
    expect(all.find((i) => i.id === 'agents')!.state).toBe('lock')
    expect(g.find((x) => x.id === 'assets')!.label).toBe('내 자산')
    expect(g.map((x) => x.id)).toEqual(['head', 'ops', 'assets'])
    expect(stateFor(MENU.find((m) => m.id === 'code')!, ['user'], platform)).toBe('on')
  })
  it('personal order · collapsed · served filter · when condition', () => {
    const g = resolveMenu({ roles: ['user'], me: { item_order: { assets: ['projects', 'agents'] }, collapsed: ['assets'] }, served: (t) => t !== 'dashboard' })
    const a = g.find((x) => x.id === 'assets')!
    expect(a.items.slice(0, 2).map((i) => i.id)).toEqual(['projects', 'agents'])
    expect(a.collapsed).toBe(true)
    expect(g.some((x) => x.id === 'ops')).toBe(false)
    expect(move([1, 2, 3], 0, 2)).toEqual([2, 3, 1])
    expect(move([1, 2, 3], 0, -1)).toEqual([1, 2, 3])
    expect(ownsAnyProject(mk(['owners']))).toBe(true)
    const own = mk(['owners'])
    const mineIds = resolveMenu({ roles: rolesOf(own), who: own }).flatMap((x) => x.items).map((i) => i.id)
    expect(mineIds.slice(mineIds.indexOf('projects'), mineIds.indexOf('projects') + 6)).toEqual(['projects', 'my-projects', 'my-projects-approvals', 'my-projects-budget', 'my-projects-members', 'my-projects-publish'])
    expect(resolveMenu({ roles: ['user'], who: mk(['developers']) }).flatMap((x) => x.items).some((i) => i.id.startsWith('my-projects'))).toBe(false)
    expect(ownsAnyProject(mk(['developers']))).toBe(false)
  })
  it('active entry from the path', () => {
    expect(activeNav('/agents/x/build')).toBe('agents')
    expect(activeNav('/')).toBe('home')
    expect(activeNav('/me/memory')).toBe('home')
    expect(activeNav('/inbox')).toBe('inbox')
    expect(activeNav('/knowledge/k1/overview')).toBe('knowledge')
    expect(activeNav('/projects/k1/overview')).toBe('projects')
    expect(projectPath('/projects/:key/keys', 'a b')).toBe('/projects/a%20b/keys')
    expect(projectPath('/projects/:key/keys', '')).toBe('/projects')
  })
})

describe('who · pjRole (T190A)', () => {
  const me = { email: 'A@x.com', is_admin: false, has_user_token: true, groups: [], owns_projects: true,
    projects: [{ id: 'u1', key: 'sales', name: '영업', status: 'active', roles: ['owners', 'developers', 'users'], role: 'owner' },
      { id: 'u2', key: 'hr', name: '인사', status: 'active', roles: ['developers'] },
      { id: 'u3', key: 'ops', name: '운영', status: 'active', roles: ['users'], role: 'user' }] } as any
  const w = whoOf(me)
  it('role per project from server role or group names, by key or id', () => {
    expect(w.pjRole('sales')).toBe('owner')
    expect(w.pjRole('u1')).toBe('owner')
    expect(w.pjRole('hr')).toBe('builder')
    expect(w.pjRole('ops')).toBe('user')
    expect(w.pjRole('nope')).toBeNull()
    expect(pjRoleOf(undefined, 'sales')).toBeNull()
    expect(w.pjRoleLabel('hr')).toBe('만드는 사람')
    expect(w.pjRoleLabel('nope')).toBe('역할 없음')
    expect(w.ownsAny).toBe(true)
  })
  it('lockWhy · self request · canApprove', () => {
    expect(w.lockWhy('sales', 'approve')).toBeNull()
    expect(w.lockWhy('hr', 'approve')).toBe('과제 오너가 승인합니다 — 이 과제에서 나는 만드는 사람')
    expect(w.lockWhy('hr', 'build')).toBeNull()
    expect(w.lockWhy('ops', 'build')).toBe('과제 오너 · 만드는 사람만 고칩니다 — 이 과제에서 나는 쓰는 사람')
    expect(w.lockWhy('nope', 'build')).toContain('이 과제 구성원이 아님')
    expect(w.lockWhy('sales', 'admin')).toBe('플랫폼 관리자만 합니다')
    expect(w.selfReqWhy('a@X.com')).toContain('자기 요청')
    expect(w.selfReqWhy('b@x.com')).toBeNull()
    expect(w.canApprove('sales', 'b@x.com')).toBe(true)
    expect(w.canApprove('sales', 'a@x.com')).toBe(false)
    const adm = whoOf({ ...me, is_admin: true, projects: [] })
    expect(adm.canApprove('any', 'b@x.com')).toBe(true)
    expect(adm.canApprove('any', 'a@x.com')).toBe(false)  // 자기 요청 — 규칙 꺼짐
    const solo = whoOf({ ...me, is_admin: true, projects: [], self_approve: { rule_on: true, single_admin: true, allowed: true, label: '자기 승인(단독 관리자)' } })
    expect(solo.canApprove('any', 'a@x.com')).toBe(true)
    expect(solo.selfReqWhy('a@x.com')).toContain('사유')
    expect(solo.selfApproveOn).toBe(true)
    expect(adm.pjRole('sales')).toBeNull()
    expect(adm.lockWhy('sales', 'build')).toBeNull()
  })
})

describe('inbox helpers · admin menu (T190A)', () => {
  const items = [
    { id: 'publish:1', kind: 'publish', kind_label: '게시 승인', title: '규정 비서 v2', to: '/a', project: { key: 'p', name: 'P' }, by: 'b@x' },
    { id: 'publish:2', kind: 'publish', kind_label: '게시 승인', title: '경비 도우미', to: '/b', project: { key: 'q', name: 'Q' } },
    { id: 'tool_run:3', kind: 'tool_run', kind_label: '도구 실행 확인', title: '메일 보내기', to: '/c' },
  ]
  it('owner todo count (내 과제 관리 › 승인 대기)', () => {
    const t = [{ ...items[0], approver: 'owner' as const }, { ...items[1], approver: 'admin' as const }, { ...items[2], approver: 'self' as const }]
    expect(ownerTodo(t, (k) => k === 'p').map((i) => i.id)).toEqual(['publish:1'])
  })
  it('notice band: band only · dismissed hidden · undismissable stays', () => {
    const n = [{ id: 'a', title: 'A', where: 'band', version: 1 }, { id: 'b', title: 'B', where: 'list' }, { id: 'c', title: 'C', dismiss: false, version: 2 }]
    expect(bandNotices(n, new Set()).map((x) => x.id)).toEqual(['a', 'c'])
    expect(bandNotices(n, new Set(['a@1', 'c@2'])).map((x) => x.id)).toEqual(['c'])
    expect(bandNotices(n, new Set(['a@0'])).map((x) => x.id)).toEqual(['a', 'c'])  // 새 버전이면 다시 보임
  })
  it('kind counts and filters', () => {
    expect(kindCounts(items)).toEqual([['publish', '게시 승인', 2], ['tool_run', '도구 실행 확인', 1]])
    expect(filterInbox(items, { q: '규정' }).map((i) => i.id)).toEqual(['publish:1'])
    expect(filterInbox(items, { project: 'q' }).map((i) => i.id)).toEqual(['publish:2'])
    expect(filterInbox(items, { kinds: ['tool_run'] }).map((i) => i.id)).toEqual(['tool_run:3'])
    expect(filterInbox(items, { q: 'b@x' }).map((i) => i.id)).toEqual(['publish:1'])
  })
  it('admin menu follows the mockup groups; active id via alias', () => {
    expect([...new Set(ADMIN_MENU.map((n) => n.group))]).toEqual(['', '과제 · 사람', '실행 기반', '카탈로그', '거버넌스', '운영', '플랫폼 설정'])
    expect(ADMIN_MENU.length).toBe(29)
    expect(ADMIN_NAV.length + ADMIN_NAV_SOON.length).toBe(29)
    expect(adminActive('/admin/quality')).toBe('dash')
    expect(adminActive('/admin')).toBe('overview')
    expect(adminActive('/admin/skills/x')).toBe('stdskills')
    expect(adminActive('/admin/approvals/r1')).toBe('approvals')
  })
})

describe('registry', () => {
  it('orders tabs per kind', () => {
    const all: TabDef[] = [
      { kind: 'agent', id: 'b', label: 'B', order: 20, render: () => null },
      { kind: 'agent', id: 'a', label: 'A', order: 10, render: () => null },
      { kind: 'skill', id: 'c', label: 'C', render: () => null },
    ]
    expect(tabsFor('agent', all).map((t) => t.id)).toEqual(['a', 'b'])
  })
  it('claimed tops', () => {
    expect([...claimedTops([{ path: 'skills' }, { path: 'skills/:id/:tab?' }, { path: 'me/memory' }])]).toEqual(['skills', 'me'])
  })
})

describe('kit', () => {
  it('avatar slot is stable and 1..8', () => {
    expect(seedSlot('abc')).toBe(seedSlot('abc'))
    for (const s of ['a', 'bb', 'ccc', 'x-y-z']) expect(seedSlot(s)).toBeGreaterThanOrEqual(1)
  })
  it('icon names used by the shell exist', () => {
    for (const n of ['home', 'hub', 'agent', 'skill', 'knowledge', 'project', 'admin', 'inbox', 'bell', 'search']) expect(ICON_NAMES).toContain(n)
  })
})

import { pageWindow, paginate } from '../shared/kit/Pagination'
describe('pagination', () => {
  it('window: first · last · current ±2 with gaps', () => {
    expect(pageWindow(1, 1)).toEqual([1])
    expect(pageWindow(7, 14)).toEqual([1, '…', 5, 6, 7, 8, 9, '…', 14])
    expect(pageWindow(2, 5)).toEqual([1, 2, 3, 4, 5])
  })
  it('client slice clamps the page', () => {
    const r = paginate(Array.from({ length: 45 }, (_, i) => i), 9, 20)
    expect(r.page).toBe(3)
    expect(r.rows).toEqual([40, 41, 42, 43, 44])
    expect(r.pages).toBe(3)
  })
})
