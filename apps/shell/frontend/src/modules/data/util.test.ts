import { describe, expect, it } from 'vitest'
import { mergeFragment, parseFilters, parseFolderGroups, filtersText, retrievalLabel, toSlug } from './util'

describe('data util', () => {
  it('labels retrieval combinations', () => {
    expect(retrievalLabel({ mode: 'hybrid', rerank: true, code_match: true, query_rewrite: 'none' })).toBe('하이브리드 + 리랭커 + 코드 일치')
    expect(retrievalLabel({ mode: 'ann', code_match: false })).toBe('벡터')
  })
  it('parses static filters and folder groups', () => {
    expect(parseFilters('folder=all\n meta_department = 인사팀, 총무팀 \nbad')).toEqual({ folder: 'all', meta_department: ['인사팀', '총무팀'] })
    expect(parseFolderGroups('hr=agt-a-dev')).toEqual({ hr: ['agt-a-dev'] })
    expect(filtersText({ a: ['x', 'y'], b: 'z' })).toBe('a=x,y\nb=z')
  })
  it('merges a combined preset into a draft once', () => {
    const spec = { metadata: { name: 'a' }, spec: { instructions: { text: '기본' }, tools: [{ id: 'genie_one' }], harness: { mode: 'passthrough' } } }
    const frag = { tools: [{ id: 'genie_x', kind: 'genie_agent' }], knowledge: [{ block: 'c.s.kb_r_idx' }], instructions_hint: '규정은 search_documents' }
    const once = mergeFragment(spec, frag)
    const twice = mergeFragment(once, frag)
    expect(twice.spec.tools.map((t: any) => t.id)).toEqual(['genie_one', 'genie_x'])
    expect(twice.spec.knowledge).toHaveLength(1)
    expect(twice.spec.instructions.text.match(/search_documents/g)).toHaveLength(1)
    expect(twice.spec.harness.mode).toBe('agent')
    expect(spec.spec.tools).toHaveLength(1) // input untouched
  })
  it('slugs names', () => {
    expect(toSlug('Sales Data 2026!')).toBe('sales_data_2026')
  })
})
