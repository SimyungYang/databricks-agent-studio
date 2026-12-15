import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useProject } from '../../shared/store'
import { EmptyState, JobProgress, ProblemAlert, Skeleton, StatusBadge, fmtTime } from '../../shared/ui'

export function PublishPage() {
  const qc = useQueryClient()
  const project = useProject((s) => s.key)
  const q = useQuery({ queryKey: ['release', project], queryFn: () => api<any>(`/api/release/deployments${project ? `?project=${project}` : ''}`), refetchInterval: 20000 })
  const [job, setJob] = useState<string | null>(null)
  const re = useMutation({ mutationFn: (agentId: string) => api<any>(`/api/release/agents/${agentId}/republish`, { method: 'POST' }), onSuccess: (r) => setJob(r.job_run) })
  return (
    <>
      <div className="crumb">하네스 부품 › 게시</div>
      <h1>게시</h1>
      <p className="lead">게시하면 에이전트 버전이 고정되고 실행 서버에 배치되어 허브에 바로 나타납니다. 게시 작업이 실험 · 트레이스 위치 · 프롬프트 버전을 함께 준비합니다. 프롬프트 운영 별칭을 옮긴 뒤에는 다시 게시해 반영합니다.</p>
      <ProblemAlert error={q.error || re.error} />
      {job && <JobProgress jobRunId={job} label="다시 게시" onDone={() => qc.invalidateQueries({ queryKey: ['release'] })} />}
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="게시 기록이 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>시각</th><th>에이전트</th><th>버전</th><th>대상</th><th>배치</th><th>게시 작업</th><th>요청자</th><th /></tr></thead>
          <tbody>{q.data.items.map((d: any) => (
            <tr key={d.id}>
              <td>{fmtTime(d.created_at)}</td><td><b>{d.display_name}</b> <span className="muted small">{d.project_key}</span></td>
              <td>v{d.semver} <StatusBadge value={d.version_status} /></td><td className="small">{d.target === 'shared' ? '공용 실행 서버' : d.target}</td>
              <td><StatusBadge value={d.status} /></td>
              <td>{d.run_url ? <a href={d.run_url} target="_blank" rel="noreferrer"><StatusBadge value={d.job_state} /></a> : <StatusBadge value={d.job_state} />}</td>
              <td className="small">{d.submitted_by}</td>
              <td className="row">
                <Link to={`/build/agents/${d.agent_id}/publish`}>게시 화면</Link>
                {d.version_status === 'published' && <button className="btn small" disabled={re.isPending} onClick={() => re.mutate(d.agent_id)}>다시 게시</button>}
              </td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}
