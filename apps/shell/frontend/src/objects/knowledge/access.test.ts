import { describe, expect, it } from 'vitest'
import { accessLabel } from './access'

describe('access label', () => {
  it('reads access + sent request', () => {
    expect(accessLabel(undefined)).toEqual(['plain', '확인 중'])
    expect(accessLabel({ name: 'a', can_read: true })[1]).toBe('읽기 가능')
    expect(accessLabel({ name: 'a', can_read: true }, 1)[1]).toBe('승인됨')
    expect(accessLabel({ name: 'a', can_read: false })[1]).toBe('권한 없음')
    expect(accessLabel({ name: 'a', can_read: false }, 1)[1]).toBe('요청 보냄')
    expect(accessLabel({ name: 'a', can_read: null })[1]).toBe('확인 못함')
    expect(accessLabel({ name: 'a', can_read: false, requestable: false, reason: '다른 작업 공간 전용' })[1]).toBe('다른 작업 공간 전용')
  })
})

import { explorerPath, requestText } from './access'
describe('request access handoff', () => {
  it('points at the asset page and prefills the request', () => {
    expect(explorerPath({ name: 'c.s.t', kind: 'table' })).toBe('/explore/data/c/s/t')
    expect(explorerPath({ name: 'c.s.v', kind: 'volume' })).toBe('/explore/data/volumes/c/s/v')
    const t = requestText({ name: 'c.s.t', kind: 'table' }, '나', '')
    expect(t).toContain('SELECT')
    expect(t).toContain('c.s.t')
  })
})
