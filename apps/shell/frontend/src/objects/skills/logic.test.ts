import { describe, expect, it } from 'vitest'
import { browseQuery, DEFAULT_FILTERS, documentPrompt, filtersFrom, filtersTo, lifecycleDone, nextAction, section, skillTitle, slugify } from './logic'
import { diffLines } from './tabs'

describe('skills list address', () => {
  it('round-trips filters through the address and omits defaults', () => {
    const f = { ...DEFAULT_FILTERS, tab: 'review', q: '설비', risk: 'write', mine: false }
    const sp = filtersTo(f, new URLSearchParams('page=2'))
    expect(sp.get('tab')).toBe('review')
    expect(sp.get('sort')).toBeNull()
    expect(sp.get('mine')).toBe('0')
    expect(sp.get('page')).toBe('2')
    expect(filtersFrom(sp)).toEqual(f)
  })
  it('falls back on unknown values', () => {
    expect(filtersFrom(new URLSearchParams('tab=zzz&sort=x&risk=boom'))).toEqual(DEFAULT_FILTERS)
  })
  it('builds the browse query (bundles tab browses all)', () => {
    const q = new URLSearchParams(browseQuery({ ...DEFAULT_FILTERS, tab: 'bundles', category: '데이터' }, 3, 50))
    expect(q.get('tab')).toBe('all')
    expect(q.get('category')).toBe('데이터')
    expect(q.get('page')).toBe('3')
    expect(q.get('size')).toBe('50')
    expect(q.get('mine_first')).toBe('true')
  })
})

describe('skill lifecycle', () => {
  it('counts done steps', () => {
    expect(lifecycleDone([])).toBe(1)
    expect(lifecycleDone([{ status: 'draft' }])).toBe(2)
    expect(lifecycleDone([{ status: 'draft', test_summary: {} }])).toBe(3)
    expect(lifecycleDone([{ status: 'certified' }])).toBe(4)
    expect(lifecycleDone([{ status: 'published' }])).toBe(5)
  })
  it('picks the next action', () => {
    expect(nextAction([], true)?.id).toBe('freeze')
    expect(nextAction([{ status: 'draft', risk: 'read' }], true)?.id).toBe('test')
    expect(nextAction([{ status: 'draft', risk: 'write', test_summary: {} }], true)?.label).toBe('인증 요청')
    expect(nextAction([{ status: 'certified', risk: 'read' }], true)?.tab).toBe('versions')
    expect(nextAction([{ status: 'draft', risk: 'read' }], false)).toBeNull()
  })
})

describe('helpers', () => {
  it('slugify · documentPrompt · diffLines', () => {
    expect(slugify('Equipment Fault  Report!')).toBe('equipment-fault-report')
    const p = documentPrompt('m.md', 'x'.repeat(20), '금형', 10)
    expect(p).toContain('특히 이 부분: 금형')
    expect(p).toContain('뒤쪽 10자 생략')
    expect(diffLines('a\nb\nc', 'a\nc\nd')).toBe(2)
  })
})

describe('overview helpers (T190E)', () => {
  it('reads one ## section and the display title', () => {
    const body = '# 제목\n\n## 언제 쓰나\n- 휴가 질문\n- 연차\n\n## 순서\n1. 찾기\n'
    expect(section(body, '언제 쓰나')).toBe('- 휴가 질문\n- 연차')
    expect(section(body, '없는 절')).toBe('')
    expect(skillTitle({ title: '담당자 연결 안내', name: 'escalation-guide' })).toBe('담당자 연결 안내')
    expect(skillTitle({ title: null, name: 'zz-leave' })).toBe('zz-leave')
  })
})
