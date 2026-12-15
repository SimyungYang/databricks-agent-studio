// 자동 준비 상태 — 과제 개요 · 관리 › 과제 승인 상세가 같은 부품 (목업 PjSteps · PjPrepCard).
// 단계마다 지금 Databricks 에 있는지를 /api/projects/:key/steps 가 바로 확인한다.
import { useNavigate } from 'react-router-dom'
import { Badge, Card, ErrorState, Icon, Loading } from '../../shared/kit'
import { STEP_ST, type ProjectView, useSteps, usd } from './api'

const IN_APP: Record<string, string> = { groups: 'members', model: 'model', tags: 'cost' }

export function PrepSteps({ p, admin }: { p: ProjectView; admin?: boolean }) {
  const nav = useNavigate()
  const q = useSteps(p.key, p.status)
  if (q.isLoading) return <Loading rows={4} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} compact />
  const d = q.data!
  return (
    <div className="stack tight pj-steps">
      {d.items.map((s) => {
        const [tone, label] = STEP_ST[s.state]
        const ok = s.state === 'ok'
        return (
          <div key={s.id} className="row nowrap pj-step" data-step={s.id} data-state={s.state} style={{ gap: 10, alignItems: 'flex-start', padding: '6px 0', borderBottom: '1px solid var(--c-line-soft)' }}>
            <span style={{ width: 20, height: 20, borderRadius: 10, flex: 'none', display: 'grid', placeItems: 'center',
              background: ok ? 'var(--c-ok-bg)' : s.state === 'fail' || s.state === 'missing' ? 'var(--c-err-bg)' : s.state === 'run' ? 'var(--c-warn-bg)' : 'var(--c-bg-muted)',
              color: ok ? 'var(--c-ok)' : 'var(--c-muted)' }}>{ok && <Icon name="check" size={12} strokeWidth={3} />}</span>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div className="small">{s.label}</div>
              {s.name && <div className="xsmall muted mono" style={{ wordBreak: 'break-all' }}>{s.name}</div>}
              {s.error && <div className="xsmall" style={{ color: 'var(--c-err)' }}>{s.error}</div>}
              {ok && <div className="row mt4" style={{ gap: 10 }}>
                {!admin && IN_APP[s.id] && <button type="button" className="link xsmall" onClick={() => nav(`/projects/${p.key}/${IN_APP[s.id]}`)}>보기 ›</button>}
                {s.link && <a className="link xsmall" href={s.link} target="_blank" rel="noreferrer">콘솔에서 열기 ↗</a>}
              </div>}
            </div>
            <Badge tone={tone}>{label}</Badge>
          </div>
        )
      })}
      <div className="xsmall muted mt4">{d.summary} · 원본 {d.source}</div>
    </div>
  )
}

export function PrepCard({ p }: { p: ProjectView }) {
  const a = p.approval_values || {}
  return (
    <Card className="pj-prep">
      <div className="between"><b className="strong">자동 준비 상태</b>
        {a.model && <span className="xsmall muted">{String(a.model).replace('system.ai.', '')}{a.tier ? ` · 등급 ${a.tier}` : ''}{a.budget_usd ? ` · 월 ${usd(a.budget_usd)}` : ''}</span>}</div>
      <div className="mt8"><PrepSteps p={p} /></div>
    </Card>
  )
}
