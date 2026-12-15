import { describe, expect, it } from 'vitest'
import { lifecycleOf, readiness, type BuilderAgent } from './api'
import { newTarget, slugOf } from './AgentNew'
import { chatReducer } from '../hub/ChatPanel'
import { filterSkills, attachable } from '../../shared/kit/SkillPicker'

const agent = (spec: any, versions: any[] = []): BuilderAgent => ({
  agent: { id: 'a1', name: 'x', display_name: 'X', project_key: 'p', hub_status: 'private', draft_spec: { spec, metadata: {} }, created_by: 'me' },
  validation: { ok: true, errors: [], warnings: [], spec_hash: 'h', spec: null }, placement: null, versions,
})

describe('agent helpers', () => {
  it('lifecycle from versions', () => {
    expect(lifecycleOf([]).code).toBe('draft')
    expect(lifecycleOf([{ status: 'published' } as any]).label).toBe('게시됨')
    expect(lifecycleOf([{ status: 'publishing' } as any, { status: 'published' } as any]).code).toBe('publishing')
    expect(lifecycleOf([], 'retired').label).toBe('보관')
  })
  it('readiness counts the 6 checks', () => {
    const empty = readiness(agent({ instructions: { text: '' }, skills: [] }), { previewReady: false, previewTurns: 0, gate: null, knowledgeCount: 0 })
    expect(empty).toHaveLength(6)
    expect(empty.filter((i) => i.state === 'ok')).toHaveLength(0)
    const full = readiness(agent({ instructions: { text: '지침' }, skills: [{ ref: 'c.s.a' }], skills_auto_discover: { enabled: true } }, [{ status: 'published' } as any]),
      { previewReady: true, previewTurns: 2, gate: { evaluated: true, passed: true }, knowledgeCount: 1 })
    expect(full.every((i) => i.state === 'ok')).toBe(true)
    expect(full.find((i) => i.id === 'skills')!.label).toContain('자동 찾기 켬')
  })
  it('slug from a display name', () => {
    expect(slugOf('Safety Helper 2')).toBe('safety-helper-2')
    expect(slugOf('안전 규정 도우미')).toMatch(/^agent-[a-z0-9]{6}$/)
  })
})

describe('chat reducer', () => {
  it('streams, interrupts and resumes', () => {
    let s = chatReducer({ sessionId: null, turns: [], streaming: false }, { t: 'start', question: 'q' })
    s = chatReducer(s, { t: 'event', event: 'turn', data: { turn_id: 't1', session_id: 's1' } })
    s = chatReducer(s, { t: 'event', event: 'delta', data: { content: '답' } })
    s = chatReducer(s, { t: 'event', event: 'interrupt', data: { id: 'i', value: { action_requests: [{ name: 'send' }] } } })
    s = chatReducer(s, { t: 'end' })
    expect(s.sessionId).toBe('s1')
    expect(s.turns[0].status).toBe('interrupted')
    expect(s.turns[0].answer).toBe('답')
    s = chatReducer(s, { t: 'start', question: '허락', resume: true })
    s = chatReducer(s, { t: 'event', event: 'done', data: { status: 'completed', latency_ms: 5 } })
    expect(s.turns[1].status).toBe('completed')
    expect(chatReducer(s, { t: 'reset' }).turns).toHaveLength(0)
  })
})

describe('skill search (shared kit)', () => {
  const items = [
    { ref: 'c.p.a', name: 'cite', description: '근거 인용', scope: 'standard', risk: 'read', certified: true, status: 'certified', used_by: 3 },
    { ref: 'c.p.b', name: 'mail', description: '메일 보내기', scope: 'project', risk: 'write', certified: true, status: 'published', used_by: 9 },
    { ref: 'c.p.c', name: 'draft', description: '초안', scope: 'project', risk: 'read', certified: false, status: 'draft', used_by: 0, in_uc: false },
  ]
  it('filters by text · scope · risk · certification and sorts', () => {
    expect(filterSkills(items, { q: '근거', scope: '', status: '', risk: '', sort: 'recommended' }).map((i) => i.name)).toEqual(['cite'])
    expect(filterSkills(items, { q: '', scope: 'project', status: 'certified', risk: '', sort: 'popular' }).map((i) => i.name)).toEqual(['mail'])
    expect(filterSkills(items, { q: '', scope: '', status: '', risk: 'read', sort: 'popular' }).map((i) => i.name)).toEqual(['cite', 'draft'])
    expect(items.filter(attachable).map((i) => i.name)).toEqual(['cite', 'mail'])
  })
})

describe('옛 새 에이전트 주소 → /new (T190C)', () => {
  it('start 값마다 새 입구', () => {
    expect(newTarget('')).toBe('/new')
    expect(newTarget('?start=skill&project=zz-test')).toBe('/new/skill?project=zz-test')
    expect(newTarget('?start=template')).toBe('/new/template')
    expect(newTarget('?start=template&tpl=doc-qa-assistant')).toBe('/new/build?tpl=doc-qa-assistant')
    expect(newTarget('?start=code')).toBe('/new/code')
    expect(newTarget('?start=talk&text=x')).toBe('/new?text=x')
  })
})
