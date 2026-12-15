import { describe, expect, it } from 'vitest'
import { detailKpis, progressTitle, retrievalText, searchScore } from './detail'
import { fixesOf, type Gap } from './GapsReview'
import { askGenieOne } from './MapTab'
import { filterTargets, menuOf, mergeAttach, type AttachTarget, type ReadyItem } from './ready'
import { statusLine } from './ReadyTab'

const item = (o: Partial<ReadyItem>): ReadyItem => ({
  id: 'c1', connection_id: 'c1', kind: 'search', kind_label: '문서 검색', name: '사내 규정', project_key: 'zz-v3b', member: true,
  source: '볼륨', detail: '', status: 'ready', status_label: '사용 가능', used_by: 0, ref: 'c.s.kb_x_idx', registered: true, link: null,
  can_edit: true, can_refresh: true, can_archive: true, can_delete: true, archived: false, ...o,
})

describe('T190G2 줄 메뉴 · 붙이기 · 상세', () => {
  it('row menu locks: delete blocked while agents use it, refresh only for docs · data questions', () => {
    expect(menuOf(item({})).del).toBeNull()
    expect(menuOf(item({ used_by: 2 })).del).toContain('쓰는 에이전트 2개')
    expect(menuOf(item({ can_delete: false })).del).toContain('만든 사람 · 과제 오너 · 관리자')
    expect(menuOf(item({ kind: 'metric_view' })).refreshable).toBe(false)
    expect(menuOf(item({ progress: { phase: 'running', pct: 40, eta: '약 10분 남음' } })).refresh).toBe('이미 갱신 중입니다')
    expect(menuOf(item({ can_edit: false, can_refresh: false, can_archive: false, lock: '잠김' })).why).toContain('잠김')
  })

  it('status line under the badge: failure reason · progress', () => {
    expect(statusLine(item({ status: 'failed', reason: { title: '권한이 없어 멈췄습니다', hint: '', step: null, step_label: null, detail: '' } }))).toBe('권한이 없어 멈췄습니다')
    expect(statusLine(item({ status: 'preparing', progress: { phase: 'running', pct: 12, eta: '약 22분 남음' } }))).toBe('12% · 약 22분 남음')
    expect(statusLine(item({}))).toBeNull()
  })

  it('attach merges once (same Genie space · same block), renames a clashing tool id', () => {
    const draft = { metadata: { name: 'a' }, spec: { tools: [{ kind: 'mcp_service', id: 'genie_g' }], knowledge: [{ block: 'c.s.kb_a_idx' }] } }
    const g = { tools: [{ kind: 'genie_agent', id: 'genie_g', space_id: 'sp1' }], knowledge: [] }
    const r1 = mergeAttach(draft, g)
    expect(r1.added).toBe(1)
    expect(r1.spec.spec.tools.map((t: any) => t.id)).toEqual(['genie_g', 'genie_g_2'])
    expect(draft.spec.tools).toHaveLength(1) // 원본은 그대로
    expect(mergeAttach(r1.spec, g).added).toBe(0)
    const r2 = mergeAttach(r1.spec, { tools: [], knowledge: [{ block: 'c.s.kb_a_idx' }, { block: 'c.s.kb_b_idx' }] })
    expect(r2.added).toBe(1)
    expect(r2.spec.spec.knowledge.map((k: any) => k.block)).toEqual(['c.s.kb_a_idx', 'c.s.kb_b_idx'])
    expect(mergeAttach({ metadata: {} }, { knowledge: [{ block: 'x' }] }).spec.spec.knowledge).toHaveLength(1)
  })

  it('attach targets filter: words · same project', () => {
    const t = (o: Partial<AttachTarget>): AttachTarget => ({ id: '1', name: 'a', display_name: '규정 비서', project_key: 'zz-v3b', same_project: true,
      visibility: 'me', hub_status: 'private', authoring_mode: 'nocode', attached: false, can_attach: true, why: null, ...o })
    const rows = [t({}), t({ id: '2', display_name: '예약 비서', project_key: 'zz-test', same_project: false })]
    expect(filterTargets(rows, '', 'same').map((r) => r.id)).toEqual(['1'])
    expect(filterTargets(rows, '예약', 'all').map((r) => r.id)).toEqual(['2'])
    expect(filterTargets(rows, 'zz-test', 'all').map((r) => r.id)).toEqual(['2'])
  })

  it('detail KPIs per kind (mockup 4 cells)', () => {
    const s = detailKpis({ kind: 'search', status: 'ready', retrieval: { mode: 'hybrid', code_match: true }, config: { documents: 3, chunks: 3, evalset: { questions: 3 } } },
      { evals: [{ results: { k: 5, best: 1, combos: [{ label: '벡터', metrics: { 'recall@5': 0.5 } }, { label: '하이브리드', metrics: { 'recall@5': 1 } }] } }] })
    expect(s.map((x) => x.k)).toEqual(['문서', '조각', '검색 방식', '평가 점수'])
    expect(s[0].v).toBe('3건')
    expect(s[2].v).toBe('하이브리드 · 코드 일치')
    expect(s[3]).toEqual({ k: '평가 점수', v: '100%', d: '상위 5 적중 · 하이브리드' })
    expect(detailKpis({ kind: 'search', status: 'indexing', config: {} }, {})[1].v).toBe('진행 중')
    const g = detailKpis({ kind: 'genie', config: { genie: { tables: ['a', 'b'], benchmarks: [1, 2, 3], sample_questions: ['q'] }, tests: [{ status: 'COMPLETED' }] } },
      { genie_eval: { running: false, pct: 80, questions: 5, done: 5, correct: 4, needs_review: 0 } })
    expect(g.map((x) => x.k)).toEqual(['표', '지표', '예시 질문', '정답률'])
    expect(g[3].v).toBe('80%')
    expect(detailKpis({ kind: 'genie', config: { genie: { benchmarks: [1] } } }, { genie_eval: { none: true } })[3].d).toContain('아직 재지 않음')
    expect(retrievalText(null)).toBe('—')
    expect(searchScore([])).toBeNull()
  })

  it('progress title', () => {
    const p: any = { phase: 'running', kind: 'rag_ingest', steps: [], pct: 10, eta: null, error: null, can_retry: false, run_url: null }
    expect(progressTitle(p, 'search')).toBe('색인 준비 중')
    expect(progressTitle({ ...p, queued: true }, 'search')).toBe('작업 대기 중')
    expect(progressTitle({ ...p, phase: 'failed', error: { title: '권한이 없어 멈췄습니다' } }, 'search')).toBe('권한이 없어 멈췄습니다')
  })

  it('gap fixes: docs · terms for retrieval misses, comments · metrics for misreads', () => {
    const g = { project_key: 'zz-v3b', cause: 'retrieval_miss' } as Gap
    expect(fixesOf(g, 'https://h').map((f) => f.to || f.href)).toEqual(['/knowledge/new/docs?project=zz-v3b', '/knowledge/new/terms?project=zz-v3b', 'https://h/explore/pages'])
    expect(fixesOf({ ...g, cause: 'data_misread' }, '')[0].to).toBe('/knowledge?v=catalog')
  })

  it('Genie One: starts, polls until the answer comes', async () => {
    const calls: string[] = []
    let n = 0
    const call: any = async (path: string) => {
      calls.push(path)
      if (path === '/api/knowledge/ask-one') return { conversation_id: 'c1', response_id: 'r1' }
      n += 1
      return n < 3 ? { pending: { conversation_id: 'c1' }, progress: ['표 찾는 중'] } : { text: '총 21,932건', sources: [] }
    }
    const ticks: string[][] = []
    const a = await askGenieOne('택시 몇 건?', (p) => ticks.push(p), async () => {}, call)
    expect(a.text).toBe('총 21,932건')
    expect(calls[1]).toContain('conversation_id=c1&response_id=r1')
    expect(ticks).toHaveLength(2)
  })
})
