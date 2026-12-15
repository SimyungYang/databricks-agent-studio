import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, ProblemAlert, Skeleton } from '../../shared/ui'

export function SubagentsPage() {
  const links = useQuery({ queryKey: ['subagents', 'links'], queryFn: () => api<any>('/api/subagents/links') })
  const cands = useQuery({ queryKey: ['subagents', 'candidates'], queryFn: () => api<any>('/api/subagents/candidates') })
  return (
    <>
      <div className="crumb">하네스 부품 › 하위 에이전트</div>
      <h1>하위 에이전트</h1>
      <p className="lead">한 에이전트가 다른 에이전트(또는 데이터 질문 에이전트)에게 일을 나눠 맡길 수 있습니다. 하위 에이전트는 요청한 사람의 권한으로 같은 대화 기록 안에서 실행됩니다.
        연결은 빌더의 도구 섹션에서 추가합니다.</p>
      <h2>연결 현황</h2>
      <ProblemAlert error={links.error} />
      {links.isLoading && <Skeleton />}
      {links.data && !links.data.items.length && <EmptyState title="하위 에이전트를 쓰는 에이전트가 없습니다" />}
      {links.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>에이전트</th><th>과제</th><th>맡기는 대상</th><th>종류</th><th /></tr></thead>
          <tbody>{links.data.items.map((l: any) => (
            <tr key={l.agent_id + l.tool_id}><td>{l.agent}</td><td>{l.project_key}</td><td>{l.target_name}</td>
              <td>{l.kind === 'a2a' ? '배치된 에이전트' : '데이터 질문 에이전트'}</td>
              <td><Link to={`/build/agents/${l.agent_id}/spec?section=tools`}>편집</Link></td></tr>
          ))}</tbody>
        </table>
      )}
      <h2>맡길 수 있는 에이전트</h2>
      <ProblemAlert error={cands.error} />
      <div className="grid cols-3">
        {(cands.data?.items || []).map((c: any) => (
          <div key={c.id} className="card stack"><b>{c.display_name}</b><span className="small muted">{c.description}</span>
            <span className="mono small">{c.ref}</span><span className="small">과제 {c.project_key} · v{c.semver}</span></div>
        ))}
      </div>
    </>
  )
}
