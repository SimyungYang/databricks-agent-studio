import { describe, expect, it } from 'vitest'
import { turnsFromHistory } from './ChatPanel'
import { downText, type HubCard } from './HubPages'
import { hubSort, isHelperCard, recommend } from './hub'

const card = (id: string, users: number, score: number | null, extra: Partial<HubCard> = {}): HubCard => ({
  id, source: 'internal', display_name: id, name: id, description: '', project_name: 'p', category: '일반', authoring_mode: 'nocode', runtime: 'x',
  semver: '1', access: 'ok', rating: { score, votes: score == null ? 0 : 5, up: 0, down: 0 }, users, example_questions: [], is_builder: false, ...extra,
})

describe('hub list', () => {
  it('sorts by users · rating · name · new', () => {
    const l = [card('b', 5, 4), card('a', 9, null), card('c', 1, 4.8, { official: { team: 't', since: '2026-12-15' } })]
    expect(hubSort(l, 'users').map((c) => c.id)).toEqual(['a', 'b', 'c'])
    expect(hubSort(l, 'rating').map((c) => c.id)).toEqual(['c', 'b', 'a'])
    expect(hubSort(l, 'name').map((c) => c.id)).toEqual(['a', 'b', 'c'])
    expect(hubSort(l, 'new')[0].id).toBe('c')
  })
  it('recommends recent then rated, never the top-3 by users or locked cards', () => {
    const l = [card('t1', 90, 3), card('t2', 80, 3), card('t3', 70, 3), card('r', 1, null), card('s', 2, 4.9), card('lk', 3, 5, { access: 'locked' })]
    const out = recommend(l, [{ session_id: 's1', agent_id: 'r', title: '출장 일비', last_at: '', last_status: 'completed', turns: 1 },
      { session_id: 's2', agent_id: 't1', title: 'x', last_at: '', last_status: 'completed', turns: 1 }])
    expect(out.map((o) => o.c.id)).toEqual(['r', 's'])
    expect(out[0].why).toBe('최근 씀 · 출장 일비')
  })
})

describe('hub chat', () => {
  it('locks when the agent app is stopped or failing', () => {
    expect(downText({ name: 'a', state: 'stopped', down: true })).toBe('지금 쓸 수 없음 — 앱 중지됨 (담당 팀에 알림이 갔습니다)')
    expect(downText({ name: 'a', state: 'error', down: true })).toContain('앱 오류')
    expect(downText({ name: 'a', state: 'waking', down: false })).toBeNull()
    expect(downText(null)).toBeNull()
  })
  it('restores saved turns of a session (resume rows · interrupt · feedback)', () => {
    const t = turnsFromHistory([
      { id: '1', question_preview: '휴가?', answer_preview: '15일', status: 'completed', trace_id: 'tr', latency_ms: 1200, feedback_value: true },
      { id: '2', question_preview: '메일 보내줘', answer_preview: '', status: 'interrupted', interrupt: { id: 'i', value: { action_requests: [{ name: 'send' }] } } },
      { id: '3', question_preview: '[resume] {"decisions"}', answer_preview: '보냈습니다', status: 'completed' },
    ])
    expect(t[0]).toMatchObject({ question: '휴가?', answer: '15일', status: 'completed', traceId: 'tr', feedback: true, latency: 1200 })
    expect(t[1].status).toBe('interrupted')
    expect(t[1].interrupt?.id).toBe('i')
    expect(t[2]).toMatchObject({ question: '실행 확인에 답했습니다', resumeOf: true })
  })
})

describe('isHelperCard (허브 › 도우미 › 대화 = 머리글 도우미와 같은 대화)', () => {
  it('도우미 id 와 같은 카드만', () => {
    expect(isHelperCard('a1', 'a1')).toBe(true)
    expect(isHelperCard('a1', 'a2')).toBe(false)
    expect(isHelperCard('a1', null)).toBe(false)
    expect(isHelperCard(undefined, 'a1')).toBe(false)
  })
})
