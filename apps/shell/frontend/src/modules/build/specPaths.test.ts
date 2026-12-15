import { describe, expect, it } from 'vitest'
import { diffOverrides, getPath, linesToList, normalizeTool, pinIdentity, pruneOverrides, sectionOf, setPath } from './specPaths'

describe('spec serialization rules', () => {
  it('setPath is immutable and keeps unknown keys (S1/S12)', () => {
    const a = { spec: { harness: { profile: 'readonly@1' }, x: 1 }, keep: true }
    const b = setPath(a, 'spec.harness.overrides.max_steps', 30)
    expect(getPath(b, 'spec.harness.overrides.max_steps')).toBe(30)
    expect(a.spec.harness).toEqual({ profile: 'readonly@1' })
    expect(b.keep).toBe(true)
    expect(b.spec.x).toBe(1)
  })
  it('overrides hold only values that differ from the profile (S4)', () => {
    expect(diffOverrides({ max_steps: 25, retry: 3 }, { max_steps: 30, retry: 3 })).toEqual({ max_steps: 30 })
  })
  it('profile switch drops unknown overrides (S6)', () => {
    expect(pruneOverrides({ max_steps: 12 }, { max_steps: 30, poll_call_limit: 9 })).toEqual({ kept: { max_steps: 30 }, dropped: ['poll_call_limit'] })
  })
  it('risky tools are always approval=ask (S9)', () => {
    expect(normalizeTool({ risk: 'write', approval: 'none' }).approval).toBe('ask')
    expect(normalizeTool({ risk: 'read', approval: 'none' }).approval).toBe('none')
  })
  it('identity fields are pinned (S2)', () => {
    const orig = { metadata: { name: 'a', project: 'p' } }
    expect(pinIdentity({ metadata: { name: 'zz', project: 'qq', x: 1 } }, orig).metadata).toEqual({ name: 'a', project: 'p', x: 1 })
  })
  it('validation issues map to sections (S13)', () => {
    expect(sectionOf({ rule: 'R15', loc: '', message: '' })).toBe('harness')
    expect(sectionOf({ rule: 'SCHEMA', loc: 'spec.tools.0.include_tools', message: '' })).toBe('tools')
    expect(sectionOf({ rule: 'R04', loc: '', message: '' })).toBe('channels')
  })
  it('lines to list', () => {
    expect(linesToList(' a \n\n b')).toEqual(['a', 'b'])
  })
})
