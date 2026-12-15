import { describe, expect, it } from 'vitest'
import { describedPct, projectOfSchema } from './CatalogTab'
import { viewOf } from './KnowledgeList'
import { ownsSchemaOf } from './MapTab'
import { rowsOk } from './MetricWizard'
import { filterReady, kindsOfParam, rowTarget, type ReadyItem } from './ready'

const it0 = (o: Partial<ReadyItem>): ReadyItem => ({
  id: 'x', connection_id: null, kind: 'genie', kind_label: '데이터 질문', name: '숙박', project_key: 'zz-test', member: true,
  source: 'Genie 에이전트', detail: '', status: 'ready', status_label: '사용 가능', used_by: 0, ref: 'sp', registered: false, link: 'https://h/genie/rooms/sp', ...o,
})

describe('데이터 · 지식 v3', () => {
  it('tab address and old kind links', () => {
    expect(viewOf(null)).toBe('ready')
    expect(viewOf('review')).toBe('review')
    expect(viewOf('graph')).toBe('ready')
    expect(kindsOfParam('table')).toEqual(['genie', 'metric_view'])
    expect(kindsOfParam('docs')).toEqual(['search'])
    expect(kindsOfParam('metric_view')).toEqual(['metric_view'])
    expect(kindsOfParam('nope')).toEqual([])
  })
  it('filters and row targets', () => {
    const items = [it0({ id: 'a' }), it0({ id: 'b', kind: 'search', name: '규정', source: '볼륨 /Volumes/c/s/v', status: 'locked' }),
      it0({ id: 'c', connection_id: 'cid', kind: 'metric_view', name: '예약 지표' })]
    expect(filterReady(items, ['search'], '', '').map((i) => i.id)).toEqual(['b'])
    expect(filterReady(items, [], 'locked', '').map((i) => i.id)).toEqual(['b'])
    expect(filterReady(items, [], '', '/volumes').map((i) => i.id)).toEqual(['b'])
    expect(rowTarget(items[0])).toEqual({ href: 'https://h/genie/rooms/sp' })
    expect(rowTarget(items[1])).toEqual({})
    expect(rowTarget(items[2])).toEqual({ to: '/knowledge/cid/overview' })
  })
  it('catalog helpers', () => {
    expect(projectOfSchema('agt_zz_test', ['hr-regs', 'zz-test'])).toBe('zz-test')
    expect(projectOfSchema('samples', ['zz-test'])).toBeNull()
    expect(describedPct(2, 7)).toBe(29)
    expect(describedPct(0, 0)).toBe(0)
    expect(ownsSchemaOf('c.agt_zz_test.mv', ['zz-test'])).toBe(true)
    expect(ownsSchemaOf('c.agt_hr_regs.mv', ['zz-test'])).toBe(false)
  })
  it('metric rows the server accepts', () => {
    expect(rowsOk([{ name: 'revenue', expr: 'SUM(x)' }])).toBe(true)
    expect(rowsOk([{ name: 'Revenue', expr: 'SUM(x)' }])).toBe(false)
    expect(rowsOk([{ name: 'r', expr: 'SUM(x); DROP' }])).toBe(false)
    expect(rowsOk([])).toBe(false)
  })
})
