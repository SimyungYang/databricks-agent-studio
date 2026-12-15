import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { linksForStep, primaryOf, stepOfPath, StageLinksView, type StageLink } from './StageLinks'

const STEPS = [
  { id: 'trace', n: 1, label: '추적' }, { id: 'issues', n: 2, label: '문제함' }, { id: 'dataset', n: 3, label: '정답 · 시험 문제' },
  { id: 'scorers', n: 4, label: '채점 기준' }, { id: 'fix', n: 5, label: '수정' }, { id: 'evals', n: 6, label: '수정 평가' },
  { id: 'monitor', n: 7, label: '운영 모니터링' },
]
const H = 'https://ws.example.com'
// GET /api/quality/agents/{id}/links 실제 응답 모양(regs-helper, 2026-12-11)
const ITEMS: StageLink[] = [
  { step: 1, step_label: '추적', label: '트레이스', url: `${H}/ml/experiments/1/traces` },
  { step: 2, step_label: '문제함', label: 'MLflow 문제 찾기', url: `${H}/ml/experiments/1/issues` },
  { step: 3, step_label: '피드백 · 데이터셋', label: '평가 데이터셋', url: `${H}/ml/experiments/1/datasets?selectedDatasetId=d` },
  { step: 3, step_label: '피드백 · 데이터셋', label: '데이터셋 표 (Unity Catalog)', url: `${H}/explore/data/c/s/eval_x` },
  { step: 3, step_label: '피드백 · 데이터셋', label: '전문가 검토 대기열', url: `${H}/ml/experiments/1/review-queue` },
  { step: 4, step_label: '스코어러', label: '스코어러 · 판정자', url: `${H}/ml/experiments/1/judges` },
  { step: 6, step_label: '수정 평가', label: '평가 실행', url: `${H}/ml/experiments/1/evaluation-runs` },
  { step: 7, step_label: '운영 모니터링', label: '운영 스코어러', url: `${H}/ml/experiments/1/judges` },
  { step: 7, step_label: '운영 모니터링', label: '운영 트레이스', url: `${H}/ml/experiments/1/traces` },
]
const html = (links: StageLink[]) =>
  renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}><StageLinksView links={links} /></QueryClientProvider>)

describe('quality stage links', () => {
  it('maps the route to the step number', () => {
    expect(stepOfPath('/agents/a1/quality/trace', STEPS)).toBe(1)
    expect(stepOfPath('/agents/a1/quality/evals/r9', STEPS)).toBe(6)
    expect(stepOfPath('/agents/a1/quality/compare', STEPS)).toBe(6)
    expect(stepOfPath('/agents/a1/quality', STEPS)).toBeNull()
    expect(stepOfPath('/agents/a1/quality/zzz', STEPS)).toBeNull()
  })
  it('filters by step — step 5 has no Databricks page', () => {
    expect(linksForStep(ITEMS, 3)).toHaveLength(3)
    expect(linksForStep(ITEMS, 5)).toHaveLength(0)
    expect(linksForStep(undefined, 1)).toHaveLength(0)
    expect(linksForStep(ITEMS, null)).toHaveLength(0)
  })
  it('head button says MLflow unless the first page is not MLflow', () => {
    expect(primaryOf(linksForStep(ITEMS, 3))).toEqual({ url: `${H}/ml/experiments/1/datasets?selectedDatasetId=d`, text: 'MLflow 에서 열기' })
    // 실험 없는 에이전트 — 데이터셋 표(카탈로그 탐색기)만 남음
    expect(primaryOf([ITEMS[3]])!.text).toBe('Databricks 에서 열기')
    expect(primaryOf([])).toBeNull()
  })
  it('renders the head link and keeps feature names inside 자세히', () => {
    const out = html(linksForStep(ITEMS, 7))
    expect(out).toContain('MLflow 에서 열기')
    expect(out).toContain('target="_blank"')
    const head = out.split('<details')[0]
    expect(head).not.toContain('운영 스코어러')
    expect(head).not.toContain('운영 트레이스')
    const det = out.split('<details')[1]
    expect(det).toContain('자세히')
    expect(det).toContain('운영 스코어러')
    expect(det).toContain('운영 트레이스')
    expect(html([])).toBe('')
  })
  it('has no emoji', () => {
    const out = html(linksForStep(ITEMS, 3))
    expect(/\p{Extended_Pictographic}/u.test(out)).toBe(false)
  })
})
