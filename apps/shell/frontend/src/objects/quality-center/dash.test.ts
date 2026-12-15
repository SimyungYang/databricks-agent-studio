import { describe, expect, it } from 'vitest'
import { byDay, cell, plainText, ratio, scopeOf, scopeQuery, summaryLine, tabOf, usd } from './dash'

describe('현황 대시보드 helpers', () => {
  it('reads scope from the URL with safe defaults', () => {
    expect(scopeOf(new URLSearchParams(''))).toEqual({ kind: 'all', value: '', days: 30, channel: '' })
    expect(scopeOf(new URLSearchParams('k=agent&v=hr-regs/regs-helper&d=7'))).toEqual({ kind: 'agent', value: 'hr-regs/regs-helper', days: 7, channel: '' })
    expect(scopeOf(new URLSearchParams('k=dept&v=인사팀&ch=a2a'))).toEqual({ kind: 'dept', value: '인사팀', days: 30, channel: 'a2a' })
    expect(scopeOf(new URLSearchParams('k=x&d=11')).kind).toBe('all')
    expect(tabOf('cost')).toBe('cost'); expect(tabOf('zz')).toBe('usage')
  })
  it('turns a scope into API params per tab', () => {
    const a = { kind: 'agent' as const, value: 'hr-regs/regs-helper', days: 7, channel: '' }
    expect(scopeQuery(a, 'usage')).toBe('days=7&project=hr-regs&agent=regs-helper')
    expect(scopeQuery(a, 'cost')).toBe('days=7&project=hr-regs')  // 비용은 과제 단위까지 (에이전트 태그 전)
    expect(scopeQuery({ kind: 'model', value: 'llm', days: 30, channel: '' }, 'quality')).toBe('days=30')
    // 부서 = 그 부서 과제들 · 채널 = 대화 · 품질만 (비용에는 안 걸림)
    const d = { kind: 'dept' as const, value: '인사팀', days: 30, channel: 'hub-chat' }
    expect(scopeQuery(d, 'usage')).toBe('days=30&dept=%EC%9D%B8%EC%82%AC%ED%8C%80&channel=hub-chat')
    expect(scopeQuery(d, 'cost')).toBe('days=30&dept=%EC%9D%B8%EC%82%AC%ED%8C%80')
  })
  it('sums per day and formats', () => {
    expect(byDay([{ day: '2026-12-10', v: 1 }, { day: '2026-12-09', v: 2 }, { day: '2026-12-10', v: 3 }] , 'v'))
      .toEqual([{ day: '2026-12-09', v: 2 }, { day: '2026-12-10', v: 4 }])
    expect(usd(8.2724)).toBe('$8.27'); expect(usd(1234.5)).toBe('$1,235'); expect(usd(null)).toBe('—')
    expect(ratio(5, 10)).toBe(0.5); expect(ratio(5, 0)).toBe(0)
  })
  it('builds the summary from API numbers only', () => {
    const s = summaryLine({ month: { effective_usd: 8.27, forecast_usd: 17.1, last_month_usd: 0 }, spikes: [{ project_key: 'hr-regs', pct: 50 }] },
      { tiles: { requests: 851, users: 1 } }, { tiles: { open_issues: 4 } })
    expect(s).toContain('$8.27'); expect(s).toContain('$17.10'); expect(s).toContain('hr-regs 지난주보다 50%')
    expect(s).toContain('851'); expect(s).toContain('열린 문제 4건')
    expect(summaryLine(null, null, null)).toBe('이 범위에 아직 숫자가 없습니다')
  })
  it('Genie text and cells are shown plainly', () => {
    expect(plainText('비용은 **USD 8.27** 이고 `llm`')).toBe('비용은 USD 8.27 이고 llm')
    expect(cell('8.272466400447506')).toBe('8.27'); expect(cell('1078')).toBe('1078'); expect(cell(null)).toBe('—')
  })
})
