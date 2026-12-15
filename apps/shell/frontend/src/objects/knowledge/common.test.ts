import { describe, expect, it } from 'vitest'
import { blockName, connSummary, fmtBytes, toSlug } from './common'

describe('knowledge helpers', () => {
  it('names blocks the server accepts', () => {
    expect(toSlug('Plant MES 2026')).toBe('plant_mes_2026')
    expect(blockName('설비 매뉴얼', 'docs', 123456789)).toMatch(/^docs_[a-z0-9]+$/)
    expect(blockName('Maintenance Manuals', 'docs')).toBe('maintenance_manuals')
  })
  it('summarizes each kind in plain words', () => {
    expect(connSummary({ kind: 'search', config: { documents: 1284, chunks: 18920 } } as any)).toBe('문서 1,284건 · 조각 18,920개')
    expect(connSummary({ kind: 'genie', config: { genie: { tables: ['a', 'b'], metric_views: ['m'] } } } as any)).toBe('표 2개 · 지표 1개')
    expect(connSummary({ kind: 'external', config: { source_name: 'Oracle', method: 'live' } } as any)).toBe('Oracle · 실시간 조회')
  })
  it('formats bytes', () => {
    expect(fmtBytes(512)).toBe('512B')
    expect(fmtBytes(2048)).toBe('2KB')
    expect(fmtBytes(5 * 1024 ** 2)).toBe('5.0MB')
  })
})
