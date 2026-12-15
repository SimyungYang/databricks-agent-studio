import { describe, expect, it } from 'vitest'
import { accessText, allCommands, dirty, fmtNum, stripDataUrl, taskText, toggleIn, AGENT_IDS, type Settings } from './logic'

describe('coding agents', () => {
  it('toggles keep order and at least one', () => {
    expect(toggleIn(['codex'], 'claude', AGENT_IDS)).toEqual(['claude', 'codex'])
    expect(toggleIn(['claude', 'codex'], 'claude', AGENT_IDS)).toEqual(['codex'])
    expect(toggleIn(['codex'], 'codex', AGENT_IDS)).toEqual(['codex'])
  })
  it('detects unsaved changes', () => {
    const a: Settings = { agents: ['claude'], roles: ['owners'], default_model: 'c.s.llm', skills_via: 'download' }
    expect(dirty(a, { ...a })).toBe(false)
    expect(dirty(a, { ...a, skills_via: 'mcp' })).toBe(true)
    expect(dirty(a, { ...a, default_model: null })).toBe(true)
  })
  it('copies all commands with step titles', () => {
    expect(allCommands([{ id: 'a', title: '설치', cmd: 'uv tool install unity-gateway' }, { id: 'b', title: '열기', cmd: 'ug claude' }]))
      .toBe('# 설치\nuv tool install unity-gateway\n\n# 열기\nug claude\n')
  })
  it('summarises access, numbers, files, tasks', () => {
    expect(accessText(null)).toBe('점검 전')
    expect(accessText({ ok: true, missing: 0, unknown: 0 })).toBe('모두 열려 있습니다')
    expect(accessText({ ok: false, missing: 2, unknown: 1 })).toBe('권한 없음 2곳 · 확인 못 함 1곳')
    expect(fmtNum(43)).toBe('43')
    expect(fmtNum(12_345)).toBe('12K')
    expect(fmtNum(2_500_000)).toBe('2.5M')
    expect(stripDataUrl('data:application/zip;base64,QUJD')).toBe('QUJD')
    expect(taskText([{ state: 'done' }, { state: 'running' }, { state: 'failed' }])).toBe('끝남 1 · 실패 1 · 남음 1')
  })
})

import { checklist, choiceOf, choiceValue, planCounts, stepTones, toolsBody, type ToolSlot } from './logic'

const SLOT: ToolSlot = {
  slot: 'google_search', category: 'web_search', label: '웹 검색', kind: 'vendor', file: 'a.py', line: 2,
  options: [{ kind: 'mcp', key: 'system.ai.web_search', name: 'web_search', spec: { kind: 'mcp_service', id: 'web_search' } }],
  suggested: 'system.ai.web_search', choice: { action: 'replace', kind: 'mcp', key: 'system.ai.web_search', name: 'web_search' },
}
const FN: ToolSlot = { ...SLOT, slot: 'lookup', kind: 'function', category: 'function', options: [], suggested: null, choice: { action: 'keep' } }

describe('code migrate plan', () => {
  it('maps select values and builds the convert body', () => {
    expect(choiceValue(SLOT.choice)).toBe('mcp:system.ai.web_search')
    expect(choiceOf('later', SLOT)).toEqual({ action: 'later' })
    expect(choiceOf('mcp:system.ai.web_search', SLOT).key).toBe('system.ai.web_search')
    expect(choiceOf('fn:gone', FN)).toEqual({ action: 'keep' })
    const b = toolsBody({ a: [SLOT, FN] }, { a: { lookup: { action: 'later' } } }, ['a'])
    expect(b.a[0]).toMatchObject({ slot: 'google_search', action: 'replace', kind: 'mcp', spec: { id: 'web_search' } })
    expect(b.a[1]).toEqual({ slot: 'lookup', action: 'later' })
    expect(planCounts([SLOT, FN], { lookup: { action: 'later' } })).toEqual({ replace: 1, keep: 0, later: 1 })
  })
  it('shows step badges per agent', () => {
    expect(stepTones({ state: 'queued', step: 0 })).toEqual(['outline', 'outline', 'outline', 'outline'])
    expect(stepTones({ state: 'running', step: 2 })).toEqual(['ok', 'warn', 'outline', 'outline'])
    expect(stepTones({ state: 'failed', step: 2 })).toEqual(['ok', 'err', 'outline', 'outline'])
    expect(stepTones({ state: 'done', step: 4 })).toEqual(['ok', 'ok', 'ok', 'ok'])
  })
  it('lists what is left', () => {
    const c = checklist([{ state: 'done', reviewed: true, saved: '/u', syntax_ok: true, test: { state: 'passed' }, eval_count: 2, draft: { eval: { state: 'pending' } } }], 1, 2)
    expect(c.map((r) => r[1])).toEqual([true, true, true, true, false, false, false, true, false])
    expect(c[4][2]).toBe('나중에 1개 — 확인할 일에 넣음')
    expect(c[5][2]).toBe('나중에 2개 — 확인할 일 · MIGRATION.md 에 넣음')
  })
})

import { diffTotals, lineKind, mergeFeatures, renameCalls, runtimeBody, runtimeLater, scorerSnippet, where } from './logic'

describe('code migrate 3 (T190K3)', () => {
  it('merges the feature table of picked agents', () => {
    const f = (id: string, file: string, line: number) => ({ id, label: id, here: '', state: 'ok' as const, state_label: '되는 것', how: '자동', count: 1, found: [{ file, line }] })
    const m = mergeFeatures([[f('model', 'a.py', 3), f('session', 'a.py', 9)], [f('model', 'b.py', 1), f('model', 'a.py', 3)]])
    expect(m.map((x) => x.id)).toEqual(['model', 'session'])
    expect(m[0].count).toBe(3)
    expect(m[0].found.map(where)).toEqual(['a.py:3', 'b.py:1'])
    expect(where({ file: 'Dockerfile', line: 0 })).toBe('Dockerfile')
  })
  it('renames expected tool calls like the backend', () => {
    expect(renameCalls([{ name: 'google_search' }, { name: 'lookup' }], [SLOT, FN], { lookup: { action: 'later' } }))
      .toEqual([{ name: 'web_search', was: 'google_search' }, { name: 'lookup' }])
  })
  it('falls back to later when a store or secret is not chosen', () => {
    const b = runtimeBody({ session: { mode: 'managed' }, memory: { mode: 'managed', store: 'm' },
      secrets: [{ name: 'A_KEY', action: 'secret', scope: 's' }, { name: 'B', action: 'drop' }] })!
    expect(b.session).toEqual({ mode: 'later' })
    expect(b.memory).toEqual({ mode: 'managed', store: 'm' })
    expect(b.secrets).toEqual([{ name: 'A_KEY', action: 'later' }, { name: 'B', action: 'drop' }])
    expect(runtimeLater({ session: { mode: 'managed' }, secrets: [{ name: 'A_KEY', action: 'secret', scope: 's' }] })).toBe(2)
    expect(runtimeBody(undefined)).toBeUndefined()
  })
  it('summarises diffs and colours lines', () => {
    const d = [{ path: 'agent.py', kind: 'changed' as const, was: 'x/agent.py', add: 5, del: 2, lines: [], cut: 0 },
      { path: 'app.yaml', kind: 'new' as const, was: null, add: 4, del: 0, lines: [], cut: 0 },
      { path: 'x/tools.py', kind: 'same' as const, was: 'x/tools.py', add: 0, del: 0, lines: [], cut: 0 }]
    expect(diffTotals(d)).toEqual({ files: 3, add: 9, del: 2, changed: 1, added: 1, same: 1 })
    expect(['@@ -1 +1 @@', '+a', '-b', ' c'].map(lineKind)).toEqual(['hunk', 'add', 'del', 'ctx'])
    expect(scorerSnippet('contains', true)).toContain('all(any(same(g, w) for g in got) for w in want)')
  })
})
