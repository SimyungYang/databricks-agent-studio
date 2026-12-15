import { describe, expect, it } from 'vitest'
import {
  addTool, allTools, canSend, chatBody, EMPTY_SETTINGS, exportBody, fmtCost, history, nextCompareModel, paneReducer, paneStats,
  expiryText, fmtSize, mdBlocks, paneSession, readable, removeTool, toolShort, skillTools, systemWithSkills, toolChipLabel, validateFunction, type ModelItem, type Pane, type Settings,
} from './logic'

const HAIKU: ModelItem = {
  name: 'system.ai.claude-haiku-5-5', label: 'Claude Haiku 5.5', kind: 'allowed', default: false, capabilities: {},
  params: [{ id: 'max_tokens', label: '최대', kind: 'number', min: 64, max: 8192, step: 64, default: 1024 }],
  speed: '빠름', cost: '낮음', price_in: 1, price_out: 5,
}
const LLAMA: ModelItem = { ...HAIKU, name: 'system.ai.llama-4-maverick', params: [...HAIKU.params, { id: 'temperature', label: '온도', kind: 'number', default: 0.5 }] }
const PROJECT: ModelItem = { ...HAIKU, name: 'c.agt_x.llm', kind: 'project', default: true }

describe('settings start empty', () => {
  it('has no prefilled values and blocks sending until project + model', () => {
    expect(EMPTY_SETTINGS.system).toBe('')
    expect(EMPTY_SETTINGS.tools).toEqual([])
    expect(canSend(EMPTY_SETTINGS)).toBe('과제를 고르세요')
    expect(canSend({ ...EMPTY_SETTINGS, project: 'p' })).toBe('모델을 고르세요')
    expect(canSend({ ...EMPTY_SETTINGS, project: 'p', model: 'm' })).toBeNull()
  })
})

describe('pane reducer', () => {
  it('streams text, folds tool calls with results, records stats and trace', () => {
    let p: Pane = { model: 'm', turns: [] }
    p = paneReducer(p, { t: 'ask', question: '계산' })
    p = paneReducer(p, { t: 'sse', event: 'tool_call', data: { id: 'c1', name: 'system__ai__python_exec', label: '기본 함수', arguments: { code: '1+1' } } })
    p = paneReducer(p, { t: 'sse', event: 'tool_result', data: { id: 'c1', ok: true, text: '2', ms: 900 } })
    p = paneReducer(p, { t: 'sse', event: 'delta', data: { content: '답은 ' } })
    p = paneReducer(p, { t: 'sse', event: 'delta', data: { content: '2' } })
    p = paneReducer(p, { t: 'sse', event: 'done', data: { latency_ms: 2400, usage: { total_tokens: 312 }, cost: 0.0012 } })
    p = paneReducer(p, { t: 'sse', event: 'trace', data: { trace_id: 'tr-1', url: 'u' } })
    const t = p.turns[0]
    expect(t.answer).toBe('답은 2')
    expect(t.status).toBe('done')
    expect(t.tools[0]).toMatchObject({ name: 'system__ai__python_exec', ok: true, text: '2' })
    expect(t.trace?.trace_id).toBe('tr-1')
    expect(paneStats(p)).toBe('2.4초 · 312 토큰 · $0.0012')
  })
  it('keeps error state even if done arrives', () => {
    let p: Pane = { model: 'm', turns: [] }
    p = paneReducer(p, { t: 'ask', question: 'x' })
    p = paneReducer(p, { t: 'sse', event: 'error', data: { code: 'RATE_LIMITED', message: '한도' } })
    p = paneReducer(p, { t: 'sse', event: 'done', data: { latency_ms: 1 } })
    expect(p.turns[0].status).toBe('error')
  })
  it('builds history from finished turns only', () => {
    const p: Pane = { model: 'm', turns: [
      { question: 'a', answer: 'A', status: 'done', tools: [] },
      { question: 'b', answer: '', status: 'error', tools: [] },
    ] }
    expect(history(p, 'c')).toEqual([{ role: 'user', content: 'a' }, { role: 'assistant', content: 'A' }, { role: 'user', content: 'c' }])
  })
})

describe('request bodies', () => {
  const s: Settings = {
    ...EMPTY_SETTINGS, project: 'p', model: HAIKU.name, system: '짧게', params: { temperature: 0.9, max_tokens: 300 },
    tools: [{ path: '/api/2.0/mcp/functions/system/ai', label: '기본 함수', tools: ['system__ai__python_exec'], source: 'functions' }],
    skills: [{ ref: 'c.agent_platform.web-search', name: '웹 검색', description: '웹에서 찾기' }],
  }
  it('sends only params the model supports', () => {
    const b = chatBody(s, HAIKU, [{ role: 'user', content: 'q' }], 'sid')
    expect(b.temperature).toBeNull()
    expect(b.max_tokens).toBe(300)
    expect(chatBody(s, LLAMA, [], 'sid').temperature).toBe(0.9)
  })
  it('adds Skills MCP per schema and lists skill names in the system prompt', () => {
    const b = chatBody(s, HAIKU, [], 'sid')
    expect(b.tools.map((t) => t.path)).toEqual(['/api/2.0/mcp/functions/system/ai', '/ai-gateway/skills/?schema=c.agent_platform'])
    expect(b.system).toContain('짧게')
    expect(b.system).toContain('- c.agent_platform.web-search — 웹에서 찾기')
    expect(systemWithSkills('', [])).toBe('')
  })
  it('export body carries skills refs and the example question', () => {
    const e = exportBody(s, PROJECT, '안녕')
    expect(e.model).toBe('c.agt_x.llm')
    expect(e.skills).toEqual(['c.agent_platform.web-search'])
    expect(e.question).toBe('안녕')
  })
})

describe('tool picks', () => {
  const a = { path: '/x', label: 'X', tools: ['t1'], source: 'managed' }
  it('merges the same server and removes one tool or the server', () => {
    const l = addTool(addTool([], a), { ...a, tools: ['t2', 't1'] })
    expect(l).toHaveLength(1)
    expect(l[0].tools).toEqual(['t1', 't2'])
    expect(removeTool(l, '/x', 't1')[0].tools).toEqual(['t2'])
    expect(removeTool(removeTool(l, '/x', 't1'), '/x', 't2')).toEqual([])
    expect(removeTool(l, '/x')).toEqual([])
    expect(addTool([], { ...a, tools: [] })).toEqual([])
  })
  it('skills chosen twice from one schema → one server', () => {
    expect(skillTools([{ ref: 'c.s.a', name: 'a' }, { ref: 'c.s.b', name: 'b' }])).toHaveLength(1)
    expect(allTools({ ...EMPTY_SETTINGS, tools: [{ ...a, source: 'skills' }] })).toEqual([])
  })
  it('chip labels hide technical prefixes', () => {
    expect(toolChipLabel('functions', '기본 함수', 'system__ai__python_exec')).toBe('기본 함수 · python exec')
    expect(toolChipLabel('managed', 'web search', 'web_search')).toBe('web search · web search')
    expect(toolChipLabel('genie', '숙박 데이터', 'query_space_x')).toBe('숙박 데이터')
  })
  it('validates function definitions', () => {
    expect(validateFunction('get weather', '', '').error).toBeTruthy()
    expect(validateFunction('get_weather', '', '{bad').error).toBeTruthy()
    expect(validateFunction('get_weather', '', '{"type":"array"}').error).toBeTruthy()
    expect(validateFunction('get_weather', '날씨', '').fn?.parameters).toEqual({ type: 'object', properties: {} })
  })
})

describe('compare', () => {
  it('picks an unused allowed model next', () => {
    expect(nextCompareModel([PROJECT, HAIKU, LLAMA], [PROJECT.name])).toBe(HAIKU.name)
    expect(nextCompareModel([PROJECT, HAIKU], [PROJECT.name, HAIKU.name])).toBeNull()
    const routed = { ...PROJECT, routed_model: 'system.ai.databricks-claude-haiku-5-5' }
    expect(nextCompareModel([routed, HAIKU, LLAMA], [routed.name])).toBe(LLAMA.name)
  })
  it('formats cost', () => {
    expect(fmtCost(null)).toBe('—')
    expect(fmtCost(0.000508)).toBe('$0.0005')
    expect(fmtCost(0.25)).toBe('$0.250')
  })
})

describe('readable', () => {
  it('unescapes line breaks and keeps plain text', () => {
    expect(readable({ code: 'a\nb' })).toBe('{\n  "code": "a\nb"\n}')
    expect(readable('그냥 글')).toBe('그냥 글')
    expect(readable('{"x":1}')).toBe('{\n  "x": 1\n}')
  })
})

describe('answer formatting', () => {
  it('splits tables and headings from text', () => {
    const b = mdBlocks('앞 글\n\n| 숙소 | 건수 |\n|---|---|\n| A | 14 |\n| B | 13 |\n## 끝\n뒤 글')
    expect(b.map((x) => x.kind)).toEqual(['text', 'table', 'heading', 'text'])
    expect(b[1]).toEqual({ kind: 'table', head: ['숙소', '건수'], rows: [['A', '14'], ['B', '13']] })
  })
  it('shortens tool names', () => {
    expect(toolShort('query_space_01f1f47bbb251cdbac5b0198572080cd')).toBe('query space')
    expect(toolShort('system__ai__python_exec')).toBe('python exec')
  })
})

describe('session workspace', () => {
  it('one session id per compare pane, safe characters only', () => {
    expect(paneSession('ab12-cd', 0)).toBe('ab12-cd-p0')
    expect(paneSession('a/b c', 2)).toBe('abc-p2')
    expect(paneSession('ab12-cd', 1)).not.toBe(paneSession('ab12-cd', 0))
  })
  it('workspace flag goes to chat and export bodies', () => {
    const s = { ...EMPTY_SETTINGS, project: 'p', model: HAIKU.name, workspace: true }
    expect(chatBody(s, HAIKU, [], 'x').workspace).toBe(true)
    expect(exportBody(s, HAIKU).workspace).toBe(true)
    expect(EMPTY_SETTINGS.workspace).toBe(false)
  })
  it('expiry and size text', () => {
    expect(expiryText(1000 + 5 * 3600, 1000)).toBe('약 5시간 뒤 만료')
    expect(expiryText(1000 + 600, 1000)).toBe('약 10분 뒤 만료')
    expect(expiryText(900, 1000)).toBe('만료됨')
    expect(expiryText(null)).toBeNull()
    expect(fmtSize(512)).toBe('512B')
    expect(fmtSize(2048)).toBe('2.0KB')
  })
})

import { budgetLine, makeBody } from './logic'
describe('에이전트로 만들기 · 예산 한 줄', () => {
  const b = { project_key: 'p', model: 'agt_p.claude', system: '지침', question: null, temperature: 0.2, max_tokens: 1024, reasoning_effort: null,
    tools: [{ path: '/ai-gateway/mcp-services/system.ai.web_search', label: '웹', tools: ['web_search'] },
      { path: '/ai-gateway/skills/?schema=c.s', label: '스킬', tools: ['load_skill'] }], functions: [], skills: ['c.s.x'], workspace: true }
  it('keeps only what is carried', () => {
    const all = makeBody(b as any, { system: true, model: true, tools: true, skills: true }, 'agt_p.llm')
    expect(all.tools).toHaveLength(2)
    const none = makeBody(b as any, { system: false, model: false, tools: false, skills: false }, 'agt_p.llm')
    expect(none).toMatchObject({ system: '', model: 'agt_p.llm', temperature: null, tools: [], workspace: false, skills: [] })
    const noSkill = makeBody(b as any, { system: true, model: true, tools: true, skills: false }, 'x')
    expect(noSkill.tools.map((t: any) => t.label)).toEqual(['웹'])
  })
  it('budgetLine', () => {
    expect(budgetLine(undefined)).toBe('')
    expect(budgetLine({ month_to_date_usd: 1.5, budget: null })).toBe('이번 달 US$1.50 · 과제 예산 없음')
    expect(budgetLine({ month_to_date_usd: 5, budget: { monthly_usd: 20, used_pct: 25 } })).toBe('이번 달 US$5.00 · 예산 US$20의 25% 사용')
  })
})

describe('비교 칸 모델 고르기 — 과제 모델 서비스 먼저', () => {
  const mk = (name: string, kind: any, locked = false) => ({ name, label: name, kind, default: kind === 'project', capabilities: {}, params: [], speed: '', cost: '', price_in: 0, price_out: 0, locked }) as any
  it('custom project service before foundation, skips locked', () => {
    const ms = [mk('c.agt_p.llm', 'project'), mk('system.ai.a', 'foundation'), mk('c.agt_p.gpt', 'custom'), mk('system.ai.b', 'foundation', true)]
    expect(nextCompareModel(ms, ['c.agt_p.llm'])).toBe('c.agt_p.gpt')
    expect(nextCompareModel(ms, ['c.agt_p.llm', 'c.agt_p.gpt'])).toBe('system.ai.a')
    expect(nextCompareModel(ms, ['c.agt_p.llm', 'c.agt_p.gpt', 'system.ai.a'])).toBeNull()
  })
})
