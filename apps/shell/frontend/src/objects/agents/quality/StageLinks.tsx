// 품질 7단계 머리 — 단계마다 같은 일을 하는 Databricks 원본으로 가는 "MLflow 에서 열기" (리뷰 R29 · 티켓 T16).
// 링크 원본 = GET /api/quality/agents/{id}/links (backend quality.step_links). 기능 이름은 "자세히" 안에만 둔다.
import { useQuery } from '@tanstack/react-query'
import { api } from '../../../api/client'
import { Details } from '../../../shared/kit'

export type StageLink = { step: number; step_label: string; label: string; url: string }
export type StepDef = { id: string; n: number; label: string }

// 같은 단계 화면으로 보는 하위 주소(평가 상세 · 비교 → 6 수정 평가)
const ALIAS: Record<string, string> = { compare: 'evals' }

/** `/agents/<id>/quality/<step>[/...]` → 단계 번호. 품질 탭이 아니거나 모르는 단계면 null. */
export function stepOfPath(pathname: string, steps: StepDef[]): number | null {
  const seg = pathname.split('/quality/')[1]?.split('/')[0]
  if (!seg) return null
  const id = ALIAS[seg] || seg
  return steps.find((s) => s.id === id)?.n ?? null
}

export function linksForStep(items: StageLink[] | undefined, n: number | null): StageLink[] {
  if (!items || n == null) return []
  return items.filter((i) => i.step === n && !!i.url)
}

/** 단계 머리 버튼 — 첫 링크. MLflow 화면이 아니면(카탈로그 탐색기 등) "Databricks 에서 열기". */
export function primaryOf(links: StageLink[]): { url: string; text: string } | null {
  const first = links[0]
  if (!first) return null
  return { url: first.url, text: first.url.includes('/ml/') ? 'MLflow 에서 열기' : 'Databricks 에서 열기' }
}

export function StageLinksView({ links }: { links: StageLink[] }) {
  const main = primaryOf(links)
  if (!main) return null
  return (
    <div className="stage-links mb12">
      <div className="between">
        <span className="small muted">이 단계의 원본은 Databricks 에 있습니다</span>
        <a className="btn sm" href={main.url} target="_blank" rel="noreferrer">{main.text}</a>
      </div>
      <Details title="자세히 — Databricks 기능"
        rows={links.map((l) => [l.label, <a key={l.url} className="link" href={l.url} target="_blank" rel="noreferrer">열기</a>])} />
    </div>
  )
}

export function useStageLinks(agentId: string) {
  return useQuery({
    queryKey: ['quality', 'links', agentId],
    queryFn: () => api<{ items: StageLink[] }>(`/api/quality/agents/${agentId}/links`),
    staleTime: 300_000, retry: 0,
  })
}

/** 품질 탭 단계 머리. 링크를 못 읽으면 조용히 비운다(단계 화면 자체는 그대로 보임). */
export function StageLinks({ agentId, step }: { agentId: string; step: number | null }) {
  const q = useStageLinks(agentId)
  return <StageLinksView links={linksForStep(q.data?.items, step)} />
}
