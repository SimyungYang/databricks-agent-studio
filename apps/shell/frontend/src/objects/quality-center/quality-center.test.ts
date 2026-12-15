import { describe, expect, it } from 'vitest'
import { cellText, delta, parseGoals, pct, sortRows } from './logic'

describe('quality center logic', () => {
  it('parses goals with optional persona', () => {
    expect(parseGoals('연차 이월 확인 | 신입 사원\n\n  출장비 기준 ')).toEqual([
      { goal: '연차 이월 확인', persona: '신입 사원' }, { goal: '출장비 기준' }])
    expect(parseGoals(Array(30).fill('g').join('\n'))).toHaveLength(20)
  })
  it('formats', () => {
    expect(pct(0.856)).toBe('86%')
    expect(pct(null)).toBe('—')
    expect(cellText(false)).toBe('실패')
    expect(delta(0.5, 0.75)).toBe('+25%p')
    expect(delta(0.5, null)).toBe('—')
  })
  it('puts disagreeing questions first', () => {
    const rows = [{ q: 'same', cells: { a: true, b: true } }, { q: 'diff', cells: { a: true, b: false } }]
    expect(sortRows(rows).map((r) => r.q)).toEqual(['diff', 'same'])
  })
})
