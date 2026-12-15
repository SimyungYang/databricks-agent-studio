import { describe, expect, it } from 'vitest'
import { defaultPicked, inferRisk, matchQ, maxRisk } from './api'
import { connRows } from './ConnectionsV3'

describe('risk words (same rule as backend tools.infer_tool_risk)', () => {
  it('infers 조회 · 쓰기 · 외부 전송', () => {
    expect(inferRisk('list_issues')).toBe('read')
    expect(inferRisk('create_issue')).toBe('write')
    expect(inferRisk('send_message', '', true)).toBe('external')
    expect(inferRisk('issue', 'Delete an issue')).toBe('write')
    expect(maxRisk(['read', 'write'])).toBe('write')
    expect(maxRisk(['read', 'external', 'write'])).toBe('external')
    expect(maxRisk([])).toBe('read')
  })
  it('picks only read tools by default', () => {
    const t = [{ name: 'search', description: '', selectable: true, reason: null, default: true },
      { name: 'delete_page', description: '', selectable: true, reason: null, default: true },
      { name: 'skill_a.b', description: '', selectable: false, reason: 'x', default: false }]
    expect(defaultPicked(t, (n, d) => inferRisk(n, d))).toEqual(['search'])
    expect(matchQ('날씨', 'x', '오늘 날씨')).toBe(true)
    expect(matchQ('', null)).toBe(true)
  })
})

describe('connections list rows', () => {
  it('merges project connections · managed MCP · external agents', () => {
    const rows = connRows(
      [{ name: 'agt_zz_test_api', display_name: '날씨 API', kind: 'http', kind_label: 'HTTP 도구', host: 'https://a', base_path: '/', auth: 'NONE',
        auth_label: '없음 (사내 전용)', user_login: false, owner: 'me', project_key: 'zz-test', comment: '', mcp_service: null,
        functions: ['c.s.f'], used_by: [], login_url: null, uc_url: 'u' }],
      [{ full_name: 'system.ai.slack', name: 'slack', kind: 'mcp_service', source: 'managed', user_login: true, login_url: 'L', description: '' }],
      [{ id: 'e1', display_name: '협력사 에이전트', description: '', provider: 'P', allowed_groups: [] }],
      (k) => (k === 'zz-test' ? 'zz 시험' : ''))
    expect(rows.map((r) => [r.kind, r.from, r.href])).toEqual([
      ['http', '과제 zz 시험', '/connections/uc/agt_zz_test_api/overview'],
      ['mcp', 'Databricks 기본 제공', '/connections/mcp/system.ai.slack/overview'],
      ['agent', 'P', null]])
    expect(rows[0].fnCount).toBe(1)
    expect(rows[1].auth).toBe('사용자별 계정 연결')
  })
})
