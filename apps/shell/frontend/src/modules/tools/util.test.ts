import { describe, expect, it } from 'vitest'
import { IDENT_RE, defaultSelection, groupCatalog, toggle, toolIdFrom, urlOk } from './util'

describe('tools helpers', () => {
  it('derives valid Spec tool ids', () => {
    expect(toolIdFrom('system.ai.genie_one_mcp')).toBe('genie_one_mcp')
    expect(toolIdFrom('c.s.Leave-Days')).toBe('leave_days')
    expect(toolIdFrom('9x')).toBe('t_9x')
    for (const n of ['a', 'system.ai.web_search', 'x'.repeat(80), '___']) expect(IDENT_RE.test(toolIdFrom(n))).toBe(true)
  })
  it('groups the catalog', () => {
    const g = groupCatalog([
      { kind: 'mcp_service', source: 'managed', full_name: 'a', name: 'a', label: 'a', description: '', risk: 'read' },
      { kind: 'mcp_service', source: 'project', full_name: 'b', name: 'b', label: 'b', description: '', risk: 'read' },
      { kind: 'uc_function', source: 'project', full_name: 'c', name: 'c', label: 'c', description: '', risk: 'read' },
    ])
    expect([g.managed.length, g.project.length, g.functions.length]).toEqual([1, 1, 1])
  })
  it('selects defaults and toggles', () => {
    const tools = [
      { name: 'load_skill', description: '', selectable: true, default: true },
      { name: 'skill_c.s.x', description: '', selectable: false, default: false },
      { name: 'list_skills', description: '', selectable: true, default: false },
    ]
    expect(defaultSelection(tools)).toEqual(['load_skill'])
    expect(toggle(['a'], 'b')).toEqual(['a', 'b'])
    expect(toggle(['a', 'b'], 'a')).toEqual(['b'])
  })
  it('accepts https urls only', () => {
    expect(urlOk('https://mcp.example.com/v1')).toBe(true)
    expect(urlOk('http://mcp.example.com')).toBe(false)
    expect(urlOk('nope')).toBe(false)
  })
})
