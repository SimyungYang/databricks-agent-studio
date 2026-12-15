// 에이전트 상세 — 머리(상태 · 방식 · 저장 상태 · 게시하기) + 등록된 탭 (구성 · 품질 · 게시 · 운영 현황 · 공유 · 권한 · 설정).
// Route 'agents/:agentId/*' — the first segment after the id is the tab; tabs may have sub routes (품질 단계).
import { useQuery } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../../api/client'
import { Badge, Button, DetailHead, DetailTabs, EntityAvatar, ErrorState, Loading, ModeBadge, fmtTime } from '../../shared/kit'
import { useWho } from '../../shared/role'
import { lifecycleOf, useBuilderAgent, type BuilderAgent } from './api'

export interface AgentCtx { id: string; data: BuilderAgent; projectName: string }

export function AgentDetail() {
  const { agentId = '', '*': rest = '' } = useParams()
  const tab = rest.split('/')[0] || undefined
  const q = useBuilderAgent(agentId)
  const qs = useQuery({ queryKey: ['quality', 'summary', agentId], queryFn: () => api<any>(`/api/quality/summary?agent=${agentId}`), retry: 0, staleTime: 60_000 })
  const who = useWho()
  const nav = useNavigate()
  if (q.isLoading) return <div className="page wide"><Loading rows={4} /></div>
  if (q.error || !q.data) return <div className="page"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  const d = q.data
  const a = d.agent
  const life = lifecycleOf(d.versions, a.hub_status)
  const projectName = who.me?.projects.find((p) => p.key === a.project_key)?.name || a.project_key
  const published = d.versions.find((v) => v.status === 'published')
  const ctx: AgentCtx = { id: agentId, data: d, projectName }
  return (
    <div className="page wide">
      <DetailHead
        crumb={[['에이전트', '/agents'], [projectName, `/agents?project=${a.project_key}`], [a.display_name]]}
        avatar={<EntityAvatar kind="agent" seed={a.id} size="lg" label={a.display_name} />}
        title={a.display_name}
        badges={<><Badge tone={life.code === 'published' ? 'ok' : life.code === 'publishing' ? 'info' : 'neutral'}>{life.label}</Badge><ModeBadge mode={a.draft_spec?.metadata?.authoring_mode} /></>}
        meta={<>
          <span>초안 저장됨 {fmtTime(a.draft_updated_at || a.created_at)}</span>
          {published && <span>· 게시된 버전 {published.semver}</span>}
          <span>· 만든 사람 {a.created_by}</span>
          {qs.data && !qs.data.error && <button type="button" className="link small" onClick={() => nav(`/agents/${a.id}/quality`)}>
            · 품질 {qs.data.score != null ? `${qs.data.score}점` : '평가 전'}{qs.data.new_issues ? ` · 새 문제 ${qs.data.new_issues}건` : ''}</button>}
        </>}
        actions={<>
          {published && <Button onClick={() => nav(`/hub/${a.id}/about`)}>허브에서 보기</Button>}
          <Button variant="primary" onClick={() => nav(`/agents/${a.id}/publish`)}>게시하기</Button>
        </>}
      />
      <DetailTabs kind="agent" base={`/agents/${agentId}`} ctx={ctx} current={tab} />
    </div>
  )
}
