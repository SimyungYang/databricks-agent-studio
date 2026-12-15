// T190E2 — 함수 편집기 · 허용 도메인 순수 함수 (vitest: e2.test.ts). 서버 규칙(tools.function_sql · domain_allowed)과 같게.
import type { RiskWord } from './api'

export const FN_TYPES = ['STRING', 'INT', 'BIGINT', 'DOUBLE', 'DECIMAL(18,2)', 'BOOLEAN', 'DATE', 'TIMESTAMP']
const IDENT = /^[a-z][a-z0-9_]{1,40}$/

export interface FnParam { name: string; type: string; comment: string }
export interface FnForm {
  project_key: string; name: string; description: string; params: FnParam[]; returns: string
  language: 'sql' | 'python'; body: string; risk: RiskWord; scope: string
}

export const blankFn = (project = ''): FnForm => ({
  project_key: project, name: '', description: '', params: [{ name: '', type: 'STRING', comment: '' }], returns: 'STRING',
  language: 'sql', body: '', risk: 'read', scope: 'project',
})

/** 칸별 오류 (빈 객체 = 시험 호출 가능). */
export function fnErrors(f: FnForm): Partial<Record<'name' | 'description' | 'params' | 'body' | 'project', string>> {
  const e: Partial<Record<'name' | 'description' | 'params' | 'body' | 'project', string>> = {}
  if (!f.project_key) e.project = '과제를 고르세요'
  if (!IDENT.test(f.name)) e.name = '영문 소문자로 시작, 소문자 · 숫자 · 밑줄 2~41자'
  if (!f.description.trim()) e.description = '설명을 넣으세요 — 에이전트가 이 글로 부를지 정합니다'
  const names = f.params.map((p) => p.name)
  if (names.some((n) => !IDENT.test(n))) e.params = '입력 이름은 영문 소문자로 시작 (2자 이상)'
  else if (new Set(names).size !== names.length) e.params = '입력 이름이 겹칩니다'
  const b = f.body.trim()
  if (!b) e.body = '본문을 넣으세요'
  else if (f.language === 'sql') {
    if (/;|--|\/\*/.test(b)) e.body = 'SQL 식 하나만 (세미콜론 · 주석 불가)'
    else if (/\b(drop|delete|insert|update|merge|alter|grant|revoke|truncate|create)\b/i.test(b)) e.body = '조회 식만 쓸 수 있습니다'
  } else {
    if (b.includes('$$')) e.body = 'Python 본문에 $$ 를 쓸 수 없습니다'
    else if (!/^\s*return\b/m.test(f.body)) e.body = 'return 으로 값을 돌려주세요'
  }
  return e
}

/** ``example.com`` = 그 주소와 하위 주소, ``*.example.com`` = 하위 주소만 (서버 tools.domain_allowed 와 같음). */
export function domainAllowed(host: string, allowed: string[]): boolean {
  const h = host.toLowerCase().replace(/\.$/, '')
  return allowed.some((d) => (d.startsWith('*.') ? h.endsWith(d.slice(1)) : h === d || h.endsWith(`.${d}`)))
}
