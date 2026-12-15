import { describe, expect, it } from 'vitest'
import { drawerSession, hasWorkspace, withWorkspace, WORKSPACE_TOOL } from './logic'

const draft = { metadata: { name: 'a' }, spec: { tools: [{ kind: 'uc_function', id: 'f', function: 'c.s.f' }] } }

describe('작업 공간 도구 (Spec kind sandbox)', () => {
  it('켜면 sandbox 한 줄이 뒤에 붙고 다른 도구는 그대로', () => {
    const on = withWorkspace(draft, true)
    expect(on.spec.tools.map((t: any) => t.kind)).toEqual(['uc_function', 'sandbox'])
    expect(on.spec.tools[1]).toEqual(WORKSPACE_TOOL)
    expect(hasWorkspace(on.spec)).toBe(true)
    expect(draft.spec.tools).toHaveLength(1) // 원본은 바꾸지 않음
  })
  it('두 번 켜도 한 줄, 끄면 빠짐', () => {
    const twice = withWorkspace(withWorkspace(draft, true), true)
    expect(twice.spec.tools.filter((t: any) => t.kind === 'sandbox')).toHaveLength(1)
    expect(hasWorkspace(withWorkspace(twice, false).spec)).toBe(false)
  })
  it('도구가 없는 초안 · 빈 값도 처리', () => {
    expect(withWorkspace({ spec: {} }, true).spec.tools).toHaveLength(1)
    expect(hasWorkspace(undefined)).toBe(false)
  })
  it('서랍은 셸 작업 공간 API 형식의 대화 id 만 연다', () => {
    expect(drawerSession('pv-0f6e8a8e-1b2c-4d5e-8f90-123456789abc')).toBe('pv-0f6e8a8e-1b2c-4d5e-8f90-123456789abc')
    expect(drawerSession(null)).toBeNull()
    expect(drawerSession('a:b:c:d')).toBeNull()
  })
})
