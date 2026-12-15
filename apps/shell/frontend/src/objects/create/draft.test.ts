import { describe, expect, it } from 'vitest'
import {
  blankDraft, chipCounts, createBody, dataSpec, draftFromHandoff, draftFromTemplate, filterRows, missing, modelKey, saveHandoff,
  sectionsFor, serviceOf, specModelService, takeHandoff, toolId, toolSpec, withModelService, type TemplateLite,
} from './draft'

const qa: TemplateLite = {
  id: 'doc-qa-assistant', name: '문서 Q&A 비서', default_prompt: '근거와 함께 답합니다', default_skills: ['{catalog}.{platform_schema}.internal-search'],
  example_questions: ['지게차 속도 기준은?'], data_slots: [{ kind: 'search', label: '문서 폴더', required: true }], tools: [], harness_profile: 'readonly@1',
}
const S = 'cat.agt_zz_test'

describe('구성 화면 절', () => {
  it('템플릿이 쓰는 절만 펼친다', () => {
    expect(sectionsFor(qa, 'template')).toEqual(['instructions', 'model', 'skills', 'data', 'questions'])
    expect(sectionsFor(null, 'blank')).toEqual(['instructions', 'model'])
    expect(sectionsFor({ id: 'a', name: 'a', tools: ['dbsql'], harness_profile: 'action@1' }, 'template')).toContain('tools')
    expect(sectionsFor(null, 'skill')).toContain('skills')
  })
  it('템플릿 초안은 지침 · 스킬 · 시험 질문을 채운다', () => {
    const d = draftFromTemplate(qa, 'zz-test')
    expect(d.instructions).toBe('근거와 함께 답합니다')
    expect(d.skills).toEqual([{ ref: '{catalog}.{platform_schema}.internal-search', name: 'internal-search' }])
    expect(d.questions).toEqual(['지게차 속도 기준은?'])
    expect(missing(d)).toEqual(['이름'])
    expect(missing(blankDraft())).toEqual(['과제', '이름', '지침'])
  })
})

describe('넘겨받기 (플레이그라운드 · 스킬로 시작)', () => {
  it('한 번 읽으면 지운다', () => {
    const m = new Map<string, string>()
    const st = { setItem: (k: string, v: string) => m.set(k, v), getItem: (k: string) => m.get(k) ?? null, removeItem: (k: string) => { m.delete(k) } }
    saveHandoff({ from: 'playground', project_key: 'zz-test', instructions: '짧게 답한다', model: 'system.ai.gpt-5-5', skills: [{ ref: 'c.s.x' }] }, st)
    const h = takeHandoff(st)!
    expect(takeHandoff(st)).toBeNull()
    const d = draftFromHandoff(h, qa)
    expect(d.start).toBe('playground')
    expect(d.instructions).toBe('짧게 답한다')
    expect(d.model).toBe('system.ai.gpt-5-5')
    expect(d.skills).toEqual([{ ref: 'c.s.x', name: 'x' }])
    expect(d.questions).toEqual(['지게차 속도 기준은?'])
  })
})

describe('과제 × 모델 서비스', () => {
  it('기본 · 과제 서비스 · 새로 만듦', () => {
    expect(modelKey('system.ai.claude-sonnet-5-5')).toBe('claude_sonnet_5_5')
    expect(serviceOf(S, null, 'system.ai.claude-sonnet-5-5', [])).toEqual({ fq: `${S}.llm`, state: 'base' })
    expect(serviceOf(S, 'system.ai.claude-sonnet-5-5', 'system.ai.claude-sonnet-5-5', [])).toEqual({ fq: `${S}.llm`, state: 'base' })
    expect(serviceOf(S, 'system.ai.gpt-5-5', 'system.ai.claude-sonnet-5-5', [`${S}.gpt_5_5`]).state).toBe('have')
    expect(serviceOf(S, 'system.ai.gpt-5-5', 'system.ai.claude-sonnet-5-5', [])).toEqual({ fq: `${S}.gpt_5_5`, state: 'new' })
  })
  it('Spec 모델 ↔ 서비스', () => {
    const spec = { metadata: {}, spec: { model: { service: `${S}.llm` } } }
    const fixed = withModelService(spec, `${S}.gpt_5_5`)
    expect(fixed.spec.model).toEqual({ service: `${S}.llm`, mode: 'fixed', endpoint: `${S}.gpt_5_5` })
    expect(specModelService(fixed)).toBe(`${S}.gpt_5_5`)
    expect(withModelService(fixed, `${S}.llm`).spec.model).toEqual({ service: `${S}.llm`, mode: 'project_default' })
    expect(spec.spec.model).toEqual({ service: `${S}.llm` }) // 원본은 그대로
  })
})

describe('도구 · 지식 → Spec', () => {
  it('도구 id · 확인 받기', () => {
    expect(toolId('Web Search', [])).toBe('web_search')
    expect(toolId('web search', ['web_search'])).toBe('web_search_2')
    expect(toolId('사내 검색', [])).toBe('tool')
    const t = toolSpec({ id: 'dbsql', kind: 'mcp_service', label: 'dbsql', target: 'system.ai.dbsql', risk: 'write', include_tools: ['execute_sql'] })
    expect(t).toMatchObject({ kind: 'mcp_service', service: 'system.ai.dbsql', include_tools: ['execute_sql'], approval: 'ask', risk: 'write' })
    expect(toolSpec({ id: 'f', kind: 'uc_function', label: 'f', target: 'c.s.f', risk: 'read' })).toMatchObject({ function: 'c.s.f', approval: 'none' })
  })
  it('문서 검색 = 지식 블록, 데이터 질문 = Genie 도구', () => {
    expect(dataSpec({ id: '1', kind: 'search', label: '사내 규정', ref: `${S}.kb_idx` }, [])).toEqual({ knowledge: { block: `${S}.kb_idx` } })
    expect(dataSpec({ id: '2', kind: 'genie', label: 'booking', ref: 'space1' }, []).tool).toMatchObject({ kind: 'genie_agent', space_id: 'space1', id: 'data_booking' })
  })
  it('만들기 몸통', () => {
    const d = { ...draftFromTemplate(qa, 'zz-test'), display_name: 'Safety Helper', data: [{ id: '1', kind: 'search', label: 'k', ref: `${S}.kb` }] }
    const b = createBody(d, `${S}.gpt_5_5`)
    expect(b).toMatchObject({ project_key: 'zz-test', template_id: 'doc-qa-assistant', name: 'safety-helper', model_service: `${S}.gpt_5_5`,
      knowledge: [{ block: `${S}.kb` }], tools: [], authoring_mode: 'nocode' })
  })
})

describe('목록 칩', () => {
  const rows = [
    { visibility: 'me', mine: true, hub_status: 'private' }, { visibility: 'project', mine: true, hub_status: 'listed' },
    { visibility: 'project', mine: false, hub_status: 'listed' }, { visibility: 'retired', mine: true, hub_status: 'retired' },
  ]
  it('보관 뺀 수 · 관계 · 공개 범위', () => {
    expect(chipCounts(rows)).toEqual({ '': 3, mine: 2, project: 1, 's:me': 1, 's:project': 2 })
    expect(filterRows(rows, 'mine', '').length).toBe(2)
    expect(filterRows(rows, '', 'me').length).toBe(1)
    expect(filterRows(rows, 'shared', '').length).toBe(0)
  })
})

// ── T190C2 ─────────────────────────────────────────────────────────────────────────────────
import { dataSpec as dataSpec2, groupByProject, splitProjects, pickFromSpec, readReturn, returnUrl, safeReturn, stateCounts, stateMatch, toolSpec as toolSpec2, uniqueId } from './draft'

describe('E · G 고르기 조각', () => {
  it('도구 = E 의 Spec 조각 그대로, id 만 겹치지 않게', () => {
    const t = pickFromSpec({ kind: 'uc_function', id: 'zz_weather', function: 'c.s.zz_weather', auth: 'user', risk: 'read', approval: 'none' }, '날씨', ['zz_weather'])
    expect(t.id).toBe('zz_weather_2')
    expect(toolSpec2(t)).toEqual({ kind: 'uc_function', id: 'zz_weather_2', function: 'c.s.zz_weather', auth: 'user', risk: 'read', approval: 'none', description: '날씨' })
    expect(uniqueId('a', ['a', 'a_2'])).toBe('a_3')
  })
  it('지식 = G 의 attach 조각 — 데이터 질문은 도구, 문서는 지식 블록, 지표는 넣지 않음', () => {
    const g = dataSpec2({ id: 'genie:1', kind: 'genie', label: '예약', ref: 'S1', attach: { tools: [{ kind: 'genie_agent', id: 'genie_x', space_id: 'S1', auth: 'user', risk: 'read' }], knowledge: [] } }, ['genie_x'])
    expect(g.tool).toMatchObject({ kind: 'genie_agent', id: 'genie_x_2', space_id: 'S1', description: '예약' })
    const k = dataSpec2({ id: 'search:i', kind: 'search', label: '규정', ref: 'c.s.kb_idx', attach: { tools: [], knowledge: [{ block: 'c.s.kb_idx', answer: { citation: 'required' } }] } }, [])
    expect(k.knowledge).toEqual({ block: 'c.s.kb_idx', answer: { citation: 'required' } })
    expect(dataSpec2({ id: 'mv', kind: 'metric_view', label: '지표', ref: 'c.s.mv', attach: { tools: [], knowledge: [], genie_sources: ['c.s.mv'] } }, [])).toEqual({})
  })
})

describe('목록 상태 칩 · 과제별 묶기', () => {
  const rows = [
    { project_key: 'a', state: 'draft', problem: { code: 'SPEC_INVALID', text: 'x' } },
    { project_key: 'b', state: 'published', pending: { kind: 'publish', status: 'pending_owner' } },
    { project_key: 'a', state: 'publishing' },
    { project_key: 'b', state: 'retired', hub_status: 'retired' },
  ]
  it('보관은 보관 칩에서만, 게시 중은 게시됨에 포함', () => {
    expect(stateCounts(rows)).toEqual({ '': 3, problem: 1, pending: 1, draft: 1, published: 2, retired: 1 })
    expect(stateMatch(rows[3], '')).toBe(false)
    expect(stateMatch(rows[3], 'retired')).toBe(true)
  })
  it('과제 차례 그대로 묶음', () => {
    expect(groupByProject(rows).map(([k, l]) => [k, l.length])).toEqual([['a', 2], ['b', 2]])
  })
})

describe('새 서브에이전트 돌아가기 (J 규약)', () => {
  const mem = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) } }
  it('앱 안 주소만 받는다', () => {
    expect(safeReturn('/agents/1/flow')).toBe('/agents/1/flow')
    expect(safeReturn('//evil.com')).toBeNull()
    expect(safeReturn('https://evil.com')).toBeNull()
    expect(safeReturn(null)).toBeNull()
  })
  it('주소 → 기억 → 다음 화면에서 읽기 · 그냥 /new 는 지움', () => {
    const s = mem()
    const r = readReturn(new URLSearchParams('project=zz-test&parent=P1&return=%2Fagents%2FP1%2Fflow'), s, true)
    expect(r).toEqual({ parent: 'P1', to: '/agents/P1/flow', project: 'zz-test' })
    expect(readReturn(new URLSearchParams('tpl=x'), s)).toEqual(r)
    expect(readReturn(new URLSearchParams(''), s, true)).toBeNull()
    expect(readReturn(new URLSearchParams(''), s)).toBeNull()
  })
  it('return?added=<새 id>', () => {
    expect(returnUrl({ parent: 'P', to: '/agents/P/flow' }, 'N1')).toBe('/agents/P/flow?added=N1')
    expect(returnUrl({ parent: 'P', to: '/agents/P/flow?x=1' }, 'N1')).toBe('/agents/P/flow?x=1&added=N1')
  })
})

describe('과제 고르기 (L-10)', () => {
  const ps = [{ key: 'a', name: 'A', status: 'active' }, { key: 'b', name: 'B', status: 'active' }, { key: 'c', name: 'C', status: 'active' }, { key: 'd', name: 'D', status: 'pending' }]
  const role = (k: string) => ({ a: 'owner', b: 'user' } as Record<string, string>)[k] || null
  it('만드는 사람 이상인 과제만 — 쓰는 사람 · 역할 없음 · 준비 전은 빠짐', () => {
    expect(splitProjects(ps, role, false)).toEqual({ mine: [ps[0]], others: [] })
  })
  it('관리자는 그 밖 사용 중 과제를 따로', () => {
    const r = splitProjects(ps, role, true)
    expect(r.mine.map((p) => p.key)).toEqual(['a'])
    expect(r.others.map((p) => p.key)).toEqual(['b', 'c'])
  })
})
