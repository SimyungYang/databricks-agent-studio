import { describe, expect, it } from 'vitest'
import { agentLine, continueFromSessions, continueList, lastGenieConversation, myAgentsOrder, pastQuestions, trim, whereOf, type Msg } from './assistant/logic'

describe('home · assistant rules', () => {
  it('whereOf names the screen', () => {
    expect(whereOf('/home')).toBe('홈')
    expect(whereOf('/playground')).toBe('플레이그라운드')
    expect(whereOf('/agents/1/build')).toBe('에이전트')
    expect(whereOf('/x')).toBe('홈')
  })
  it('continueList keeps one latest turn per agent, newest first, drops resume rows', () => {
    const t = [
      { id: '1', agent_id: 'a', agent_display_name: 'A', session_id: 's1', question_preview: '옛 질문', created_at: '2026-12-01' },
      { id: '2', agent_id: 'a', agent_display_name: 'A', session_id: 's2', question_preview: '새 질문', created_at: '2026-12-10' },
      { id: '3', agent_id: 'b', agent_display_name: 'B', session_id: 's3', question_preview: '[resume] x', created_at: '2026-12-11' },
      { id: '4', agent_id: 'c', session_id: 's4', question_preview: 'C 질문', created_at: '2026-12-05' },
    ]
    const out = continueList(t)
    expect(out.map((x) => x.question)).toEqual(['새 질문', 'C 질문'])
    expect(out[0].to).toBe('/hub/a/chat?session=s2')
    expect(out[1].agent).toBe('에이전트')
    expect(continueList(t, 1)).toHaveLength(1)
  })
  it('myAgentsOrder puts mine first, then recent, hides retired', () => {
    const a = [
      { id: '1', display_name: 'x', project_key: 'p', mine: false, created_at: '2026-12-10' },
      { id: '2', display_name: 'y', project_key: 'p', mine: true, created_at: '2026-12-01' },
      { id: '3', display_name: 'z', project_key: 'p', hub_status: 'retired', mine: true, created_at: '2026-12-12' },
      { id: '4', display_name: 'w', project_key: 'p', mine: false, created_at: '2026-12-01', draft_updated_at: '2026-12-14' },
    ]
    expect(myAgentsOrder(a).map((x) => x.id)).toEqual(['2', '4', '1'])
  })
  it('history helpers', () => {
    const m: Msg[] = [
      { id: 'q1', me: true, text: '내가 승인할 것', where: '홈', at: 1 },
      { id: 'a1', answer: { route: 'genie', path_label: 'Genie One 에 물음', text: 'x', cards: [], actions: [], sources: [], conversation_id: 'c1' }, at: 2 },
      { id: 'q2', me: true, text: '지난달 매출', where: '허브', at: 3 },
      { id: 'q3', me: true, text: '내가 승인할 것', where: '홈', at: 4 },
    ]
    expect(pastQuestions(m).map((x) => x.text)).toEqual(['내가 승인할 것', '지난달 매출'])
    expect(lastGenieConversation(m)).toBe('c1')
    expect(lastGenieConversation(m.slice(0, 1))).toBeUndefined()
    expect(trim(m, 2).map((x) => x.id)).toEqual(['q2', 'q3'])
  })
  it('continueFromSessions — one latest session per agent, newest first, opens that session', () => {
    const rows = [
      { session_id: 's1', agent_id: 'a', agent_display_name: 'A', title: '옛 질문', last_at: '2026-12-01' },
      { session_id: 's2', agent_id: 'a', agent_display_name: 'A', title: '새 질문', last_at: '2026-12-10' },
      { session_id: 's3', agent_id: 'b', agent_display_name: 'B', title: '', last_at: '2026-12-11' },
      { session_id: 's 4', agent_id: 'c', title: 'C 질문', last_at: '2026-12-05' },
    ]
    const out = continueFromSessions(rows)
    expect(out.map((x) => x.question)).toEqual(['새 질문', 'C 질문'])
    expect(out[0].to).toBe('/hub/a/chat?session=s2')
    expect(out[1].to).toBe('/hub/c/chat?session=s%204')
    expect(out[1].agent).toBe('에이전트')
  })
  it('agentLine — 문제 있음 > 승인 대기 > 게시 상태', () => {
    const ago = () => '방금'
    const base = { id: '1', display_name: 'x', project_key: 'p' }
    expect(agentLine({ ...base, state: 'draft', problem: { code: 'SPEC_INVALID', text: '구성에 고칠 곳 1곳', go: '/agents/1/build' },
      pending: { kind: 'publish', status: 'pending_owner' } }, '과제', ago))
      .toEqual({ badge: '문제 있음', tone: 'err', sub: '과제 · 구성에 고칠 곳 1곳', go: '/agents/1/build' })
    const p = agentLine({ ...base, state: 'draft', pending: { kind: 'publish', status: 'pending_owner', semver: '0.1.0' }, pending_label: '게시 승인 대기' }, '과제', ago)
    expect(p.badge).toBe('게시 승인 대기'); expect(p.tone).toBe('warn'); expect(p.go).toBe('/agents/1/publish'); expect(p.sub).toBe('과제 · v0.1.0 · 요청 방금')
    expect(agentLine({ ...base, state: 'published', official: true }, '과제', ago).badge).toBe('공식')
    expect(agentLine({ ...base, state: 'published' }, '과제', ago).badge).toBe('게시됨')
    expect(agentLine({ ...base, hub_status: 'listed' }, '과제', ago).badge).toBe('게시됨')
    expect(agentLine({ ...base }, '과제', ago)).toMatchObject({ badge: '초안', sub: '과제 · 고치는 중 · 방금' })
  })
})
