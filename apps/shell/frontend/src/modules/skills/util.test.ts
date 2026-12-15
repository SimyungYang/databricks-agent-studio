import { describe, expect, it } from 'vitest'
import { byteLength, issuesFor, lifecycleStep, lineCount, parseList, slugify, versionActions } from './util'

describe('skill editor helpers', () => {
  it('counts UTF-8 bytes like the server validator', () => {
    expect(byteLength('abc')).toBe(3)
    expect(byteLength('가나')).toBe(6)
  })
  it('counts lines like the server (trailing newline is not a line)', () => {
    expect(lineCount('')).toBe(0)
    expect(lineCount('a\nb\n')).toBe(2)
    expect(lineCount('a\nb')).toBe(2)
  })
  it('parses tool lists', () => {
    expect(parseList('genie, sql ,, genie,x')).toEqual(['genie', 'sql', 'x'])
  })
  it('slugifies names', () => {
    expect(slugify('Leave Policy!! v2')).toBe('leave-policy-v2')
    expect(slugify('--a--b--')).toBe('a-b')
    expect(slugify('x'.repeat(70)).length).toBe(64)
  })
  it('maps issues to fields', () => {
    const v = { ok: false, errors: [{ code: 'NAME_FORMAT', field: 'name', message: 'm' }], warnings: [{ code: 'W', field: 'description', message: 'w' }] }
    expect(issuesFor(v, 'name').map((i) => i.code)).toEqual(['NAME_FORMAT'])
    expect(issuesFor(v, 'description').length).toBe(1)
    expect(issuesFor(null, 'name')).toEqual([])
  })
})

describe('version lifecycle', () => {
  it('offers the next action per status', () => {
    expect(versionActions({ status: 'draft', risk: 'read' }, true)).toEqual(['test'])
    expect(versionActions({ status: 'draft', risk: 'read', test_summary: { passed: true } }, true)).toEqual(['test', 'review'])
    expect(versionActions({ status: 'in_review', risk: 'write' }, true)).toEqual([])
    expect(versionActions({ status: 'certified', risk: 'read' }, true)).toEqual(['publish'])
    expect(versionActions({ status: 'published', risk: 'read' }, true)).toEqual(['mcp_check', 'publish'])
    expect(versionActions({ status: 'certified', risk: 'read' }, false)).toEqual([])
  })
  it('computes the stepper position', () => {
    expect(lifecycleStep([])).toBe(0)
    expect(lifecycleStep([{ status: 'draft' }])).toBe(2)
    expect(lifecycleStep([{ status: 'draft', test_summary: {} }])).toBe(3)
    expect(lifecycleStep([{ status: 'certified' }])).toBe(4)
    expect(lifecycleStep([{ status: 'published' }])).toBe(5)
  })
})
