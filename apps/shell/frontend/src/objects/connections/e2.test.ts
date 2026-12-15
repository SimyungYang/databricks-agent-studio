// T190E2 — 함수 편집기 칸 검사 · 허용 도메인 (서버 tools.function_sql · domain_allowed 와 같은 규칙)
import { describe, expect, it } from 'vitest'
import { blankFn, domainAllowed, fnErrors } from './e2logic'

describe('함수 편집기', () => {
  it('빈 양식은 칸마다 오류', () => {
    const e = fnErrors(blankFn())
    expect(Object.keys(e).sort()).toEqual(['body', 'description', 'name', 'params', 'project'])
  })
  it('SQL 본문 — 식 하나 · 조회만', () => {
    const f = { ...blankFn('zz-test'), name: 'add_tax', description: '부가세', params: [{ name: 'amount', type: 'DOUBLE', comment: '' }], body: 'round(amount * 1.1, 2)' }
    expect(fnErrors(f)).toEqual({})
    expect(fnErrors({ ...f, body: '1; drop table t' }).body).toBeTruthy()
    expect(fnErrors({ ...f, body: 'delete from t' }).body).toBe('조회 식만 쓸 수 있습니다')
    expect(fnErrors({ ...f, params: [{ name: 'a', type: 'INT', comment: '' }] }).params).toBeTruthy()
    expect(fnErrors({ ...f, params: [f.params[0], f.params[0]] }).params).toBe('입력 이름이 겹칩니다')
  })
  it('Python 본문 — return 필요 · $$ 불가', () => {
    const f = { ...blankFn('zz-test'), name: 'slug', description: 'd', params: [{ name: 'text', type: 'STRING', comment: '' }], language: 'python' as const }
    expect(fnErrors({ ...f, body: 'return text.lower()' })).toEqual({})
    expect(fnErrors({ ...f, body: 'x = 1' }).body).toContain('return')
    expect(fnErrors({ ...f, body: "return '$$'" }).body).toContain('$$')
  })
})

describe('인증 없는 연결 허용 도메인', () => {
  it('도메인 · 하위 주소 · 별표', () => {
    const al = ['example.com', '*.corp.io']
    expect(domainAllowed('example.com', al)).toBe(true)
    expect(domainAllowed('api.example.com', al)).toBe(true)
    expect(domainAllowed('badexample.com', al)).toBe(false)
    expect(domainAllowed('x.corp.io', al)).toBe(true)
    expect(domainAllowed('corp.io', al)).toBe(false)
    expect(domainAllowed('a.b', [])).toBe(false)
  })
})
