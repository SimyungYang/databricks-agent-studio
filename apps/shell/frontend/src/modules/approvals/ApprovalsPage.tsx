import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, postSSE } from '../../api/client'
import { errorText } from '../../api/errors'
import { EmptyState, ProblemAlert, Skeleton, fmtTime } from '../../shared/ui'

export function ApprovalsPage() {
  const qc = useQueryClient()
  const pending = useQuery({ queryKey: ['approvals', 'pending'], queryFn: () => api<any>('/api/approvals/pending'), refetchInterval: 15000 })
  const policies = useQuery({ queryKey: ['approvals', 'policies'], queryFn: () => api<any>('/api/approvals/policies') })
  const [busy, setBusy] = useState<string | null>(null)
  const [result, setResult] = useState<Record<string, string>>({})
  const [reason, setReason] = useState<Record<string, string>>({})

  async function decide(t: any, type: 'approve' | 'reject') {
    setBusy(t.id)
    let answer = ''
    try {
      const decisions = (t.requests.length ? t.requests : [1]).map(() => (type === 'approve' ? { type } : { type, message: reason[t.id] || '사용자가 거절함' }))
      await postSSE(`/api/hub/agents/${t.agent_id}/chat`, { session_id: t.session_id, resume: { decisions } }, (ev, d) => {
        if (ev === 'delta') answer += d.content || ''
        if (ev === 'interrupt') answer += '\n(다음 도구 실행도 승인이 필요합니다)'
        if (ev === 'error') answer += `\n오류: ${d.message}`
      })
      setResult({ ...result, [t.id]: answer || '처리했습니다' })
    } catch (e) {
      setResult({ ...result, [t.id]: errorText(e) })
    } finally {
      setBusy(null)
      qc.invalidateQueries({ queryKey: ['approvals'] })
    }
  }

  return (
    <>
      <div className="crumb">하네스 부품 › 사람 승인</div>
      <h1>사람 승인</h1>
      <p className="lead">승인이 필요한 도구 앞에서 에이전트가 멈추면 여기에 모입니다. 승인하면 같은 대화가 내 권한으로 이어서 실행되고, 거절하면 사유가 에이전트에게 전달됩니다.</p>
      <h2>내가 결정할 도구 실행</h2>
      <ProblemAlert error={pending.error} />
      {pending.isLoading && <Skeleton />}
      {pending.data && !pending.data.items.length && <EmptyState title="기다리는 승인이 없습니다" />}
      <div className="stack">
        {pending.data?.items.map((t: any) => (
          <div key={t.id} className="card stack approval">
            <div className="row between"><b>{t.agent_display_name}</b><span className="small muted">{fmtTime(t.created_at)}</span></div>
            <span className="small">질문: {t.question_preview}</span>
            {t.requests.map((r: any, i: number) => <div key={i} className="small"><code>{r.name}</code> <code>{JSON.stringify(r.args)}</code></div>)}
            <div className="row">
              <input placeholder="거절 사유 (선택)" value={reason[t.id] || ''} onChange={(e) => setReason({ ...reason, [t.id]: e.target.value })} />
              <button className="btn primary small" disabled={busy === t.id} onClick={() => decide(t, 'approve')}>승인하고 실행</button>
              <button className="btn small" disabled={busy === t.id} onClick={() => decide(t, 'reject')}>거절</button>
              <Link className="small" to={`/hub/agents/${t.agent_id}/chat?session=${encodeURIComponent(t.session_id)}`}>대화에서 보기</Link>
            </div>
            {result[t.id] && <div className="msg bot small">{result[t.id]}</div>}
          </div>
        ))}
      </div>
      <h2>에이전트별 승인 규칙</h2>
      <ProblemAlert error={policies.error} />
      <table className="t">
        <thead><tr><th>에이전트</th><th>과제</th><th>규칙</th><th>승인 후 실행되는 도구</th><th /></tr></thead>
        <tbody>{(policies.data?.items || []).map((p: any) => (
          <tr key={p.agent_id}><td>{p.agent}</td><td>{p.project_key}</td>
            <td>{({ risky_tools: '위험 도구만', all_tools: '모든 도구', none: '위험 도구만 (예외 없음)' } as any)[p.policy] || p.policy}{p.expires_min ? ` · ${p.expires_min}분 만료` : ''}</td>
            <td className="mono small">{p.gated_tools.join(', ') || '없음'}</td>
            <td><Link to={`/build/agents/${p.agent_id}/spec?section=tools`}>도구 승인 설정</Link></td></tr>
        ))}</tbody>
      </table>
    </>
  )
}
