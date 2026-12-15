import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, ProblemAlert, Skeleton } from '../../shared/ui'
import { RISK_LABEL, pct, type Risk } from './util'

/** Certification inbox: write · external skill versions waiting for an owner (standard skills: platform admins). */
export function SkillReviews() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['skills', 'reviews'], queryFn: () => api<any>('/api/skills/reviews/inbox') })
  const [comment, setComment] = useState<Record<string, string>>({})
  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string }) =>
      api<any>(`/api/skills/reviews/${id}/decide`, { method: 'POST', json: { decision, comment: comment[id] || null } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['skills'] }),
  })
  const items = q.data?.items || []
  return (
    <>
      <div className="crumb"><Link to="/skills">스킬</Link> › 인증 요청</div>
      <h1>스킬 인증 요청</h1>
      <p className="lead">데이터를 바꾸거나 사외로 보내는 스킬은 과제 오너가 내용 · 검증 결과 · 시험 결과를 보고 인증합니다.
        직접 만든 버전은 다른 오너가 승인합니다. 인증된 버전만 게시할 수 있습니다.</p>
      <ProblemAlert error={q.error || decide.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !items.length && <EmptyState title="기다리는 인증 요청이 없습니다" />}
      <div className="stack">
        {items.map((r: any) => (
          <div key={r.id} className="card stack">
            <div className="row between">
              <div><Link to={`/skills/${r.skill_id}`}><b>{r.name}</b></Link> <span className="badge info">v{r.semver}</span> <span className="badge warn">{RISK_LABEL[r.risk as Risk]}</span></div>
              <span className="small muted">요청 {r.requested_by} · 승인 그룹 {r.approver_group}</span>
            </div>
            <span className="small">{r.description}</span>
            <span className="small muted">
              검증 {r.validation?.ok ? '통과' : '오류'}{r.validation?.warnings?.length ? ` · 권고 ${r.validation.warnings.length}` : ''}
              {r.test_summary ? ` · 시험 정확도 ${pct(r.test_summary.trigger_accuracy)} · 스킬 효과 ${r.test_summary.with_skill_wins ?? 0}건` : ''}
            </span>
            {(r.validation?.warnings || []).map((w: any, i: number) => <div key={i} className="alert warn small">{w.message}</div>)}
            <div className="row">
              <input style={{ flex: 1 }} placeholder="의견 (선택)" value={comment[r.id] || ''} onChange={(e) => setComment({ ...comment, [r.id]: e.target.value })} />
              <button className="btn" disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, decision: 'rejected' })}>반려</button>
              <button className="btn primary" disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, decision: 'approved' })}>인증</button>
            </div>
          </div>
        ))}
      </div>
    </>
  )
}
