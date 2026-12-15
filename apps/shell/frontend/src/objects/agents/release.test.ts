import { describe, expect, it } from 'vitest'
import { deployLine, officialSteps, usageOf, versionAction, type PubReq, type PublishState } from './release'

const req = (o: Partial<PubReq>): PubReq => ({ id: 'r', agent_id: 'a', project_key: 'k', kind: 'official', requester: 'o@x', status: 'pending_owner',
  status_label: '', checks: [{ id: 'q', label: '', detail: '', ok: true }, { id: 'e', label: '', detail: '', ok: true }], meta: {}, created_at: '', ...o })
const state = (o: Partial<PublishState>): PublishState => ({ agent_id: 'a', project_key: 'k', scope: 'team', published: null, official: null, open_publish: null,
  open_official: null, requests: [], criteria: {}, checks: [], score: null, gate: null, approver: '', my_role: [], can: { request_publish: null, request_official: null, retire_official: null },
  app: null, app_acl: [], ...o })

describe('publish tab helpers', () => {
  it('official steps follow owner → admin → badge', () => {
    expect(officialSteps(req({}), false).map((s) => s[1])).toEqual(['ok', 'warn', 'todo', 'todo'])
    expect(officialSteps(req({ status: 'pending_admin', owner_by: 'o2@x' }), false).map((s) => s[1])).toEqual(['ok', 'ok', 'warn', 'todo'])
    expect(officialSteps(req({ status: 'approved' }), true).every((s) => s[1] === 'ok')).toBe(true)
    expect(officialSteps(req({}), false)[0][2]).toBe('2/2 통과')
  })
  it('deploy line: job running → 배포 중, app states', () => {
    expect(deployLine(state({ requests: [req({ job: { id: 'j', state: 'running' } })] })).label).toBe('배포 중')
    expect(deployLine(state({})).label).toBe('게시 전')
    const pub = { version_id: 'v', semver: '0.1.0', compiled: {} }
    expect(deployLine(state({ published: pub, app: { name: 'x', state: 'ready', down: false } })).label).toBe('실행 중')
    expect(deployLine(state({ published: pub, app: { name: 'x', state: 'stopped', down: true } })).tone).toBe('warn')
    expect(deployLine(state({ published: pub })).label).toBe('공용 실행 서버')
  })
  it('version row action', () => {
    const s = state({})
    expect(versionAction({ id: 'v2', status: 'validated' }, 0, s)).toBe('request')
    expect(versionAction({ id: 'v1', status: 'published' }, 1, s)).toBeNull()
    expect(versionAction({ id: 'v0', status: 'superseded' }, 2, s)).toBe('revert')
    const o = state({ open_publish: req({ kind: 'publish', version_id: 'v2' }) })
    expect(versionAction({ id: 'v2', status: 'validated' }, 0, o)).toBe('open')
    expect(versionAction({ id: 'v0', status: 'superseded' }, 2, o)).toBeNull()
  })
})

describe('activity summary', () => {
  it('counts the same rows the conversation table shows', () => {
    const d = Date.UTC(2026, 11, 15, 3)
    const u = usageOf([{ time_ms: d, user: 'a', session: 's1', feedback: true, ms: 1000 }, { time_ms: d, user: 'b', session: 's2', feedback: false, ms: 3000 },
      { time_ms: d - 86400000, user: 'a', session: 's1', feedback: null }], 3)
    expect(u).toMatchObject({ traces: 3, sessions: 2, users: 2, up: 1, down: 1, avg_ms: 2000, truncated: false })
    expect(u.by_day).toEqual([{ day: '2026-12-14', traces: 1 }, { day: '2026-12-15', traces: 2 }])
    expect(usageOf([], 250).truncated).toBe(true)
  })
})
