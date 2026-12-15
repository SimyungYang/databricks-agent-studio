import { describe, expect, it } from 'vitest'
import { FIELDS, SINGLE, gsetText, localErrors } from './Config'
import { exportHref } from './Audit'
import { ADMIN_PAGE_IDS, NESTED } from './ids'

describe('admin console 2nd round (T190H2)', () => {
  it('every new kind keeps fields inside its sections', () => {
    for (const k of ['guard_set', 'user_rules', 'defaults'] as const) {
      const secs = FIELDS[k].secs.map(([s]) => s)
      for (const r of FIELDS[k].rows) expect(secs, `${k}.${r.k}`).toContain(r.sec)
    }
    expect(FIELDS.defaults.rows.map((r) => r.k)).toEqual(expect.arrayContaining(['p_gset', 'http_allowed_domains', 'ai_genie_per_user_day']))
    expect(SINGLE).toEqual(['defaults', 'user_rules'])
  })
  it('checks domains · guard sets · user rules like the server', () => {
    const d = { ai_model: 'system.ai.a', p_model: 'system.ai.a', p_budget_usd: 700, p_tier: 'std', krw_per_usd: null, ai_genie_per_user_day: 50 }
    expect(localErrors('defaults', { ...d, http_allowed_domains: ['api.open-meteo.com', '*.example.co.kr'] }, {}, true)).toEqual({})
    expect(Object.keys(localErrors('defaults', { ...d, http_allowed_domains: ['https://x.com'] }, {}, true))).toEqual(['http_allowed_domains'])
    const g = { desc: '', pii_action: '', pii_classifiers: [], kr_pii: [], prompt_attack: false, mode: 'LOG', msg: '막음' }
    expect(Object.keys(localErrors('guard_set', g, {}, true)).sort()).toEqual(['desc', 'kr_pii'])
    expect(localErrors('guard_set', { ...g, desc: 'x', pii_action: 'MASK' }, {}, true)).toHaveProperty('pii_classifiers')
    expect(localErrors('guard_set', { ...g, desc: 'x', prompt_attack: true }, {}, true)).toEqual({})
    expect(localErrors('user_rules', { access: 'groups', access_groups: [], rate_qpm: 120, idle_days: 30 }, {}, true)).toHaveProperty('access_groups')
    expect(localErrors('user_rules', { access: 'all', access_groups: [], rate_qpm: 5, idle_days: 400 }, {}, true)).toEqual({ rate_qpm: '10~1,000 회 / 분', idle_days: '30~365 일' })
  })
  it('summarises a guard set in words', () => {
    expect(gsetText({ pii_action: 'MASK', pii_classifiers: ['a', 'b', 'c'], kr_pii: ['rrn'], prompt_attack: true })).toBe('개인정보 3종 MASK · 한국 개인정보 1종 · 프롬프트 공격')
    expect(gsetText({ pii_action: '', kr_pii: [], prompt_attack: false })).toBe('없음')
  })
  it('builds export links with only the set filters', () => {
    expect(exportHref('app', { days: '7', actor: '', kind: '승인', project: '' })).toBe('/api/admin/audit/export?source=app&days=7&kind=%EC%8A%B9%EC%9D%B8')
  })
  it('registers the service principal page and nested routes', () => {
    expect(ADMIN_PAGE_IDS).toContain('api')
    for (const id of ['policy', 'runtime', 'api', 'audit']) expect(NESTED).toContain(id)
  })
})
