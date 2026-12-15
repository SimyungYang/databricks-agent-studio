import { describe, expect, it } from 'vitest'
import { canSave, draftOf, expLink, filterTraces, noCount, recordOf, stepOf, valText } from './logic'

describe('품질 탭 helpers', () => {
  it('step from URL and Databricks link per step', () => {
    expect(stepOf('3')).toBe(3); expect(stepOf('9')).toBe(1); expect(stepOf(null)).toBe(1)
    expect(expLink('https://h/', '235', 2)).toBe('https://h/ml/experiments/235/issues')
    expect(expLink('https://h', '235', 6)).toBe('https://h/ml/experiments/235/evaluation-runs')
    expect(expLink('', '235', 1)).toBeNull()
  })
  it('assessment values in plain words', () => {
    expect(valText(true)).toBe('예'); expect(valText('no')).toBe('아니오'); expect(valText(0.5)).toBe('0.50'); expect(valText(null)).toBe('—')
    expect(noCount({ scores: { a: 'no', b: 'yes' }, feedback: { value: false } })).toBe(2)
  })
  it('filters traces like the mockup chips', () => {
    const rows = [{ trace_id: '1', question: '출장비', state: 'OK', channel: 'hub-chat', scores: {} },
      { trace_id: '2', question: '연차', state: 'ERROR', channel: 'eval', scores: { s: 'no' } }]
    expect(filterTraces(rows, { ch: 'live' }).map((r) => r.trace_id)).toEqual(['1'])
    expect(filterTraces(rows, { ch: 'all', state: 'error' }).map((r) => r.trace_id)).toEqual(['2'])
    expect(filterTraces(rows, { ch: 'all', no: true }).map((r) => r.trace_id)).toEqual(['2'])
    expect(filterTraces(rows, { ch: 'all', q: '출장' }).length).toBe(1)
  })
  it('dataset row draft ↔ API record (MLflow fields)', () => {
    const d = draftOf({ question: 'q', history: [{ role: 'user', content: 'h' }], expectations: { expected_facts: ['a', 'b'], guidelines: ['g'] }, tags: { topic: '출장' } })
    expect(d.facts).toBe('a\nb'); expect(d.tags).toBe('topic=출장')
    const r = recordOf({ ...d, tags: 'topic=출장, difficulty=hard, bad' })
    expect(r).toEqual({ question: 'q', history: [{ role: 'user', content: 'h' }], expected_response: null, expected_facts: ['a', 'b'], guidelines: ['g'], tags: { topic: '출장', difficulty: 'hard' } })
    expect(canSave({ ...d, question: '  ' })).toBe(false)
  })
})

describe('T190F2 빈칸 helpers', async () => {
  const L = await import('./logic')
  it('guardrail card uses agent-tagged numbers first, project service numbers otherwise', () => {
    const t = (hits: number, denied = 0, transformed = 0) => ({ hits, denied, transformed, failed: 0 })
    expect(L.guardCard({ tiles: t(5, 3, 2), agent_tagged: t(0) }).title).toBe('가드레일 걸림 5건')
    expect(L.guardCard({ tiles: t(5, 3, 2), agent_tagged: t(0) }).sub).toContain('과제 모델 서비스 기준')
    expect(L.guardCard({ tiles: t(5), agent_tagged: t(2, 2) }).sub).toContain('이 에이전트')
    expect(L.guardCard({ tiles: t(0) }).sub).toContain('걸린 요청 없음')
    expect(L.guardCard(null, { code: 'DASH_VIEWS_MISSING' }).sub).toContain('준비')
  })
  it('legacy dataset rows are only labelled, never moved', () => {
    expect(L.isLegacyRow({ shape: 'question' })).toBe(true); expect(L.isLegacyRow({ shape: 'messages' })).toBe(false)
  })
  it('align button rules', () => {
    expect(L.alignState({ alignable: false, why: '기본 제공' }).can).toBe(false)
    expect(L.alignState({ alignable: true, human_n: 3, min_needed: 10 }).why).toContain('지금 3건')
    expect(L.alignState({ alignable: true, human_n: 12, min_needed: 10, run: { state: 'running' } }).can).toBe(false)
    expect(L.alignState({ alignable: true, human_n: 12, min_needed: 10, run: { state: 'succeeded', applied: true } }).can).toBe(true)
  })
  it('documents split on blank lines and review name', () => {
    const a = 'x'.repeat(50), b = 'y'.repeat(60)
    expect(L.splitDocs(`${a}\n\n\n${b}\n\n\nshort`)).toEqual([a, b])
    expect(L.reviewName('사내 규정', new Date(2026, 11, 16))).toBe('사내 규정 · 12월 3주 검토')
  })
})
