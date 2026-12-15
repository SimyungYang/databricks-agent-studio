import { describe, expect, it } from 'vitest'
import { usageText } from './Pools'

describe('pool usage text', () => {
  it('shows used / limit and what is left', () => {
    expect(usageText(3, 10)).toBe('3 / 10 (남음 7)')
    expect(usageText(12, 10)).toBe('12 / 10 (남음 0)')
    expect(usageText(4, null)).toBe('4회')
  })
})

import { koDescription } from './ConnectionsPages'
describe('tool description', () => {
  it('keeps Korean, replaces English with a Korean line', () => {
    expect(koDescription({ description: '설비 상태 조회' })).toBe('설비 상태 조회')
    expect(koDescription({ description: 'Connects to the third-party …', kind: 'mcp_service', source: 'managed', name: 'github' })).toBe('Databricks 기본 제공 MCP 서버 — github (영문 설명은 자세히에)')
  })
})

import { expiryState } from './ConnectionsPages'
describe('credential expiry', () => {
  it('marks expired and soon', () => {
    const now = new Date('2026-12-11')
    expect(expiryState('2026-12-01', now)).toBe('expired')
    expect(expiryState('2026-12-31', now)).toBe('soon')
    expect(expiryState('2027-06-01', now)).toBe('ok')
  })
})
