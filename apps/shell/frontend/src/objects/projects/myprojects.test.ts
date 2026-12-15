// T190B3 — 과제 종료 · 삭제 요청 잠금 · 내 과제 관리 원본 거르기
import { describe, expect, it } from 'vitest'
import { lifeReqWaiting } from './api'
import { monthBudgetText, ownedOf, ownerTodo } from './MyProjects'
import { reqLocks } from './ProjectMenu'

const pv = (o: any = {}): any => ({ key: 'k', name: 'K', status: 'active', roles: ['owners'], agents: 0, life: null, life_request: null, ...o })

describe('life requests', () => {
  it('says what is waiting', () => {
    expect(lifeReqWaiting(null)).toBeNull()
    expect(lifeReqWaiting({ action: 'archive', state: 'waiting' } as any)).toBe('종료 요청됨 · 관리자 승인 대기')
    expect(lifeReqWaiting({ action: 'delete', state: 'waiting' } as any)).toBe('삭제 요청됨 · 관리자 승인 대기')
    expect(lifeReqWaiting({ action: 'delete', state: 'rejected' } as any)).toBeNull()
  })
  it('locks request buttons like the server', () => {
    expect(reqLocks(pv(), true)).toEqual({ archive: null, del: null })
    expect(reqLocks(pv({ agents: 2 }), true).del).toContain('에이전트 2개')
    expect(reqLocks(pv({ agents: 2 }), true).archive).toBeNull()
    expect(reqLocks(pv({ life: 'archived' }), true)).toEqual({ archive: '이미 보관된 과제입니다', del: null })
    expect(reqLocks(pv({ status: 'provisioning' }), true).archive).toContain('준비가 끝난')
    const w = reqLocks(pv({ life_request: { action: 'archive', state: 'waiting' } }), true)
    expect(w.archive).toBe('종료 요청됨 · 관리자 승인 대기')
    expect(w.del).toBe('종료 요청됨 · 관리자 승인 대기')
    expect(reqLocks(pv(), false).del).toContain('관리자만')
  })
})

describe('my projects', () => {
  it('keeps owned projects and owner-approved inbox items only', () => {
    const ps = [pv({ key: 'a' }), pv({ key: 'b', roles: ['developers', 'users'] }), pv({ key: 'c', life: 'deleted' })]
    expect(ownedOf(ps).map((p) => p.key)).toEqual(['a'])
    const it = (o: any) => ({ id: o.id, kind: 'k', kind_label: 'K', title: 't', to: '/', ...o })
    const todo = [it({ id: '1', approver: 'owner', project: { key: 'a', name: 'A' } }), it({ id: '2', approver: 'admin', project: { key: 'a', name: 'A' } }),
      it({ id: '3', approver: 'owner', project: { key: 'z', name: 'Z' } }), it({ id: '4', approver: 'self', project: { key: 'a', name: 'A' } })]
    expect(ownerTodo(todo, ['a']).map((x) => x.id)).toEqual(['1'])
  })
  it('overview month text uses the list-card cost source', () => {
    const c: any = { state: 'ready', items: { a: { effective_usd: 9, list_usd: 12 } }, basis: '' }
    expect(monthBudgetText(c, { key: 'a', budget_usd: 120, approval_values: {} })).toBe('$9 · 월 예산의 10%')
    expect(monthBudgetText(c, { key: 'b', budget_usd: null, approval_values: { budget_usd: 50 } })).toBe('$0 · 월 예산의 0%')
    expect(monthBudgetText(undefined, { key: 'a', budget_usd: 120, approval_values: {} })).toBe('집계 준비 중 · 월 예산 $120')
    expect(monthBudgetText(c, { key: 'a', budget_usd: null, approval_values: {} })).toBe('$9 · 과제 예산 없음')
  })
})
