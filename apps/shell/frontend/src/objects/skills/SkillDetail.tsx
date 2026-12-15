// 스킬 상세 — 머리(이름 · 종류 · 위험도 · 수명 단계 막대 · 다음 할 일) + 등록된 탭 (spec 4.4 스킬 · 5.10.3).
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, DetailHead, DetailTabs, ErrorState, Icon, Loading } from '../../shared/kit'
import { KIND_LABEL, LIFECYCLE, RISK_LABEL, RISK_TONE, lifecycleDone, nextAction, type Risk } from './logic'
import { SkillStatusBadge } from './SkillsList'
import { AgentAttachModal } from '../connections/AgentAttach'

export interface SkillCtx {
  data: any
  standard: boolean
  base: string
  refresh: () => void
}

export function useSkillDetail(id: string, standard: boolean) {
  return useQuery({
    queryKey: ['skills', 'detail', standard ? `std:${id}` : id],
    queryFn: () => api<any>(standard ? `/api/skills/standard/${encodeURIComponent(id)}` : `/api/skills/${id}`),
    refetchInterval: (q) => {
      const d = q.state.data as any
      const busy = d?.versions?.some((v: any) => v.status === 'publishing') || d?.tests?.some((t: any) => ['queued', 'running'].includes(t.status))
      return busy ? 4000 : false
    },
  })
}

export function Lifecycle({ done }: { done: number }) {
  return (
    <div className="row nowrap xsmall" aria-label="수명 단계">
      {LIFECYCLE.map((s, i) => (
        <span key={s} className="row nowrap" style={{ gap: 6 }}>
          {i > 0 && <span style={{ width: 18, height: 2, background: i < done ? 'var(--c-ok)' : 'var(--c-line)' }} />}
          <Badge tone={i < done ? 'ok' : i === done ? 'brand' : 'plain'}>{i < done && <Icon name="check" size={11} strokeWidth={2.4} />}{s}</Badge>
        </span>
      ))}
    </div>
  )
}

export function SkillDetailPage({ standard = false }: { standard?: boolean }) {
  const { id = '', name = '', tab = '' } = useParams()
  const key = standard ? name : id
  const nav = useNavigate()
  const qc = useQueryClient()
  const d = useSkillDetail(key, standard)
  const [attach, setAttach] = useState(false)
  const base = standard ? `/skills/std/${encodeURIComponent(name)}` : `/skills/${id}`
  if (d.isLoading) return <div className="page"><Loading rows={6} /></div>
  if (d.error || !d.data) return <div className="page"><ErrorState error={d.error || new Error('스킬을 찾지 못했습니다')} onRetry={() => d.refetch()} /></div>
  const { skill, versions = [] } = d.data
  const ctx: SkillCtx = { data: d.data, standard, base, refresh: () => qc.invalidateQueries({ queryKey: ['skills'] }) }
  const next = nextAction(versions, !!d.data.can_edit)
  const title = skill.title || skill.name
  const done = standard ? 5 : lifecycleDone(versions)
  const kind = skill.scope === 'standard' ? 'standard' : 'project'
  const attachable = standard || ['published'].includes(skill.status) || !!skill.published_version
  return (
    <div className="page">
      <DetailHead
        crumb={[['스킬', '/skills'], [title]]}
        title={title}
        badges={<><Badge tone="outline">{KIND_LABEL[kind]} 스킬</Badge><Badge tone={RISK_TONE[skill.risk as Risk]}>{RISK_LABEL[skill.risk as Risk]}</Badge>
          {!standard && <SkillStatusBadge value={skill.status} />}</>}
        meta={<Lifecycle done={done} />}
        actions={<>
          {next && <Button onClick={() => nav(`${base}/${({ content: 'settings', review: 'versions' } as Record<string, string>)[next.tab] || next.tab}`)}>{next.label}</Button>}
          <Button onClick={() => nav(`${base}/try`)}>이 스킬로 바로 시험</Button>
          {attachable && <Button variant="primary" onClick={() => setAttach(true)}>에이전트에 붙이기</Button>}
        </>}
      />
      {skill.description && <p className="page-sub" style={{ marginTop: -8, marginBottom: 16 }}>{skill.description}</p>}
      <DetailTabs kind="skill" base={base} ctx={ctx} current={({ content: 'overview', usage: 'uses' } as Record<string, string>)[tab] || tab} />
      {attach && <AgentAttachModal what={title} skill={skill.uc_name || skill.ref} project={skill.project_key} onClose={() => setAttach(false)} />}
    </div>
  )
}
