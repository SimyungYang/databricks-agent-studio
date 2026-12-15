import { describe, expect, it } from 'vitest'
import { limitText, modelName } from './ui'
import { changeText } from './Audit'
import { FIELDS, localErrors, nowKst } from './Config'
import { ADMIN_PAGE_IDS, NESTED } from './ids'

describe('admin console helpers (T190H)', () => {
  it('writes limits and model names in words', () => {
    expect(limitText({ requests: 120, period: 'minute' })).toBe('120회 / 분')
    expect(limitText({ tokens: 2000000, period: 'minute' })).toBe('2,000,000 토큰 / 분')
    expect(modelName('system.ai.claude-sonnet-5-5')).toBe('claude-sonnet-5-5')
  })
  it('summarises audit details', () => {
    expect(changeText({ changes: [{ field: 'body', from: '', to: '점검' }] })).toBe('body: 없음 → 점검')
    expect(changeText({ version: 2, memo: '' })).toBe('version 2 · memo 없음')
    expect(changeText(null)).toBe('—')
  })
  it('flags required fields while editing (same rules as the server)', () => {
    const blank = { title: '점검', body: '', kind: 'info', roles: [], groups: [], where: 'band', dismiss: true, starts: '2026-12-15 09:00', ends: '2026-12-22 18:00', link: '' }
    expect(Object.keys(localErrors('notice', blank, {}, true)).sort()).toEqual(['body', 'roles'])
    expect(localErrors('notice', { ...blank, body: 'b', roles: ['user'], ends: '2026-12-15 09:00' }, {}, true)).toEqual({ ends: '끝이 시작보다 늦어야 합니다' })
    expect(localErrors('notice', blank, { x: 'server' }, false)).toEqual({ x: 'server' })
    const r = { target: 'tool_external', scope: ['*'], cond: 'always', amount: 0, approver: 'asker', approver_groups: [], expire_hours: 24, on_expire: 'reject', remind_pct: 50, channels: ['inbox'] }
    expect(localErrors('approval_rule', r, {}, true)).toEqual({ approver: '외부 전송은 과제 오너 이상이 승인해야 합니다' })
  })
  it('keeps field tables and routes consistent', () => {
    for (const k of ['notice', 'approval_rule', 'defaults'] as const) {
      const secs = FIELDS[k].secs.map(([s]) => s)
      for (const r of FIELDS[k].rows) expect(secs, `${k}.${r.k}`).toContain(r.sec)
    }
    for (const id of NESTED) expect(ADMIN_PAGE_IDS).toContain(id)
    expect(nowKst(new Date('2026-12-15T00:00:00Z'))).toBe('2026-12-15 09:00')
  })
})
