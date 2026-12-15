import { describe, expect, it } from 'vitest'
import { roleText } from './ProjectsPages'
import { STEP_ST, keyOk, schemaOf, statusText, usd } from './api'
import { actionText, groupRole } from './tabs'
import * as NAV from '../../shell/adminNav'
import { ADMIN_PAGE_IDS } from '../admin/ids'

describe('projects', () => {
  it('reads roles and request states', () => {
    expect(roleText(['developers', 'users'])).toBe('만드는 사람')
    expect(roleText(['admin'])).toBe('관리자')
    const r = (state: any) => ({ state, label: '' })
    expect(statusText({ status: 'pending_approval', request: r('waiting') })[0]).toBe('승인 대기')
    expect(statusText({ status: 'pending_approval', request: r('returned') })[0]).toBe('보완 요청')
    expect(statusText({ status: 'provisioning', request: r('preparing') })[0]).toBe('준비 중')
    expect(statusText({ status: 'active', request: r('done') })).toEqual(['사용 중', 'ok'])
    expect(STEP_ST.missing[1]).toContain('다시 적용')
  })
  it('formats keys and money', () => {
    expect(keyOk('zz-v3b')).toBe(true)
    expect(keyOk('Zz')).toBe(false)
    expect(schemaOf('zz-v3b')).toBe('agt_zz_v3b')
    expect(usd(1234.5, 2)).toBe('$1,234.5')
    expect(usd(null)).toBe('—')
  })
  it('turns identifiers into words', () => {
    expect(groupRole('agt-plant-a-owners')).toBe('과제 오너 그룹')
    expect(actionText('project.member.add')).toBe('구성원 추가')
    expect(actionText('unknown.x')).toBe('unknown.x')
  })
  it('registers every admin console menu entry', () => {
    const all = [...NAV.ADMIN_NAV, ...(((NAV as any).ADMIN_NAV_NEXT || []) as { id: string }[])].map((n) => n.id)
    for (const id of all) expect(ADMIN_PAGE_IDS, id).toContain(id)
  })
})

import { noticeState } from '../admin/Announcements'
describe('notice state', () => {
  it('scheduled · showing · ended', () => {
    const n = { id: 'n', title: 't', body: '', audience: 'all', pinned: false }
    expect(noticeState({ ...n, starts: '2027-01-01' }, '2026-12-11')).toBe('예약')
    expect(noticeState({ ...n, ends: '2026-12-01' }, '2026-12-11')).toBe('끝남')
    expect(noticeState({ ...n, starts: '2026-12-01' }, '2026-12-11')).toBe('보이는 중')
  })
})

import { changedItems } from '../admin/Engines'
import { engineQuery } from '../knowledge/EngineChooser'
describe('engine policy', () => {
  it('sends only changed rows and builds the recommend query', () => {
    const o = [{ part: 'knowledge', engine: 'ai_search', label: 'a', allow: 'on', default: true }, { part: 'knowledge', engine: 'lakebase', label: 'b', allow: 'admin' }]
    expect(changedItems(o, [o[0], { ...o[1], allow: 'off' }])).toEqual([{ part: 'knowledge', engine: 'lakebase', allow: 'off', default: false }])
    expect(engineQuery('p', { purpose: 'stored_docs', update: 'daily', priority: 'accuracy', cost: true, size: 30 })).toContain('size=30')
  })
})

// ── T190B2 ──
import { monthCostText, ruleError, ruleText } from './api'
import { lifeLocks } from './ProjectMenu'

describe('projects T190B2', () => {
  const R = (o: any) => ({ scope: 'user_default', principal: null, period: 'minute', requests: 60, tokens: null, ...o })
  it('checks the limit rule table like the server', () => {
    expect(ruleError([R({}), R({ scope: 'group', principal: 'agt-x-users', period: 'hour', requests: null, tokens: 9000 })])).toBeNull()
    expect(ruleError([R({ scope: 'group' })])).toContain('대상')
    expect(ruleError([R({ principal: 'a' })])).toContain('적지 않습니다')
    expect(ruleError([R({ requests: null })])).toContain('하나는')
    expect(ruleError([R({ scope: 'user', principal: 'a@x' }), R({ scope: 'user', principal: 'A@x ' })])).toContain('두 개')
    expect(ruleError(Array.from({ length: 6 }, (_, i) => R({ scope: 'group', principal: `g${i}` })))).toContain('5개')
    expect(ruleText(R({ tokens: 1000 }))).toBe('분당 요청 60회 · 토큰 1,000')
  })
  it('shows month cost or pending', () => {
    expect(monthCostText(undefined, 'k')).toBe('집계 준비 중')
    expect(monthCostText({ state: 'pending', items: {}, basis: '' }, 'k')).toBe('집계 준비 중')
    expect(monthCostText({ state: 'ready', items: { k: { effective_usd: 1.234, list_usd: 2 } }, basis: '' }, 'k')).toBe('$1.23')
    expect(monthCostText({ state: 'ready', items: {}, basis: '' }, 'k')).toBe('$0')
  })
  it('locks archive · delete by role and state', () => {
    const p: any = { status: 'active', life: null, agents: 2 }
    expect(lifeLocks(p, false).archive).toContain('플랫폼 관리자')
    expect(lifeLocks(p, true).archive).toBeNull()
    expect(lifeLocks(p, true).del).toContain('에이전트 2개')
    expect(lifeLocks({ ...p, agents: 0 }, true).del).toBeNull()
    expect(lifeLocks({ ...p, life: 'archived' }, true).restore).toBeNull()
    expect(lifeLocks({ ...p, status: 'pending_approval' }, true).archive).toContain('준비 중')
    expect(statusText({ status: 'active', request: { state: 'done', label: '' }, life: 'archived' })[0]).toBe('보관됨')
  })
})

import { krwRef } from './api'
describe('budget KRW reference', () => {
  it('shows KRW only when the admin set a rate', () => {
    expect(krwRef(300, null)).toBe('')
    expect(krwRef(null, 1400)).toBe('')
    expect(krwRef(300, 1400)).toBe('≈ ₩420,000 참고')
  })
})
