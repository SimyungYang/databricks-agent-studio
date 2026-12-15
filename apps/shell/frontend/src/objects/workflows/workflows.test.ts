import { describe, expect, it } from 'vitest'
import { addNode, connect, designed, emptyFlow, normalize, removeNode, subtitle, variablesFor } from './logic'
import { memberCount } from './MembersFlow'

describe('구성원 · 흐름 logic (T190J)', () => {
  it('대화형은 되돌아가는 연결을 허용하고 예약 · 배치는 막는다', () => {
    let f = emptyFlow()
    const a = addNode(f, 'llm', 'start'); f = a.flow
    const b = addNode(f, 'code', a.id); f = b.flow
    const back = connect(f, b.id, a.id)
    expect(back.edges.some((e) => e.from === b.id && e.to === a.id)).toBe(true)
    const batch = { ...f, run: { ...f.run, mode: 'batch' as const } }
    expect(connect(batch, b.id, a.id).edges.some((e) => e.from === b.id && e.to === a.id)).toBe(false)
  })
  it('모델 호출 노드의 두 번째 연결부터 갈래 이름을 붙인다', () => {
    let f = emptyFlow()
    const a = addNode(f, 'llm', 'start'); f = a.flow
    const x = addNode(f, 'agent', null); f = x.flow
    f = connect(f, a.id, x.id)
    expect(f.edges.find((e) => e.from === a.id && e.to === x.id)?.label).toBe('갈래 2')
  })
  it('감독형 · ReAct 는 손으로 고쳐도 그 방식을 지키고 나머지는 직접 그린 흐름이 된다', () => {
    expect(designed('supervisor')).toBe('supervisor')
    expect(designed('react')).toBe('react')
    expect(designed('sequential')).toBe('custom')
    const f = normalize({ pattern: 'sequential', nodes: emptyFlow().nodes, edges: emptyFlow().edges })
    expect(removeNode(addNode(f, 'tool', 'start').flow, 'tool_1').pattern).toBe('custom')
  })
  it('상태 모양 · 반복 한도를 읽고 틀 변수에 상태 칸을 보인다', () => {
    const f = normalize({ pattern: 'custom', nodes: emptyFlow().nodes, edges: emptyFlow().edges, state: [{ name: 'notes', reducer: 'append' }] })
    expect(f.max_steps).toBe(25)
    expect(f.state?.[0]).toMatchObject({ name: 'notes', type: 'text', reducer: 'append' })
    expect(variablesFor(f, 'finish').map((v) => v.value)).toContain('{{state.notes}}')
    expect(subtitle({ id: 'c', kind: 'code', lang: 'set', save_as: 'notes' })).toBe('상태 notes 에 쓰기')
  })
  it('구성원 수 표기', () => {
    expect(memberCount(2)).toBe('서브에이전트 2 + 대표')
    expect(memberCount(0)).toBe('서브에이전트 없음 — 혼자 답함')
  })
})

describe('구성원 · 흐름 빈칸 (T190J2)', () => {
  it('내 부품을 고른 노드 뒤에 넣으면 이름표를 새로 매기고 앞뒤를 잇는다', async () => {
    const { insertGroup, emptyFlow: ef } = await import('./logic')
    const f = ef()
    const part = { nodes: [{ id: 'llm_1', kind: 'llm' as const, name: '요약', ui: { x: 0, y: 0 }, input: '{{input}}' },
      { id: 'code_1', kind: 'code' as const, name: '쓰기', ui: { x: 240, y: 0 }, template: '{{nodes.llm_1.output}}' }],
    edges: [{ from: 'llm_1', to: 'code_1' }] }
    const r = insertGroup(f, part, 'start')
    expect(r.ids).toEqual(['llm_1', 'code_1'])
    const r2 = insertGroup(r.flow, part, 'start')
    expect(r2.ids).toEqual(['llm_2', 'code_2'])
    expect(r2.flow.nodes.find((n) => n.id === 'code_2')?.template).toBe('{{nodes.llm_2.output}}')
    expect(r2.flow.edges).toContainEqual({ from: 'start', to: 'llm_2' })
    expect(r2.flow.edges).toContainEqual({ from: 'code_2', to: 'llm_1' })
    expect(r2.flow.edges.some((e) => e.from === 'start' && e.to === 'llm_1')).toBe(false)
  })
  it('감독형 미리보기 — 대표가 부른 구성원이 진행 중 → 완료로, 두 번 부르면 회차', async () => {
    const { applyPreviewEvent } = await import('./logic')
    let s = applyPreviewEvent({}, 'member_start', { node: 'regs', via: 'lead' })
    expect(s.regs.state).toBe('running')
    s = applyPreviewEvent(s, 'member_done', { node: 'regs', ms: 1200 })
    expect(s.regs).toMatchObject({ state: 'succeeded', ms: 1200, round: undefined })
    s = applyPreviewEvent(applyPreviewEvent(s, 'member_start', { node: 'regs' }), 'member_done', { node: 'regs' })
    expect(s.regs.round).toBe(2)
  })
  it('예약 · 배치에서 막는 맡길 에이전트 — Genie 만 됨', async () => {
    const { batchBlocked } = await import('./logic')
    expect(batchBlocked({ source: 'genie', ref: 'genie://x', name: '' })).toBeNull()
    expect(batchBlocked({ source: 'hub', ref: 'hub://a', name: '' })).toContain('Genie · UC 함수')
    expect(batchBlocked({ source: 'hub', ref: 'self', name: '' })).toContain('대표')
    expect(batchBlocked({ source: 'a2a', ref: 'https://x', name: '' })).toContain('외부 A2A')
  })
  it('모델 호출 노드 한 줄 — 스킬 · 생각 깊이', async () => {
    const { subtitle } = await import('./logic')
    expect(subtitle({ id: 'm', kind: 'llm', skills: ['c.s.cite'], effort: 'high' })).toBe('스킬 cite · 생각 깊게')
  })
})
