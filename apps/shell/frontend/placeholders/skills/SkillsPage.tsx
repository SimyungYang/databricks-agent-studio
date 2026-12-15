import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from '../../shared/ui'

export function SkillsLibrary() {
  const q = useQuery({ queryKey: ['builder', 'skills'], queryFn: () => api<any>('/api/builder/skills') })
  return (
    <>
      <div className="crumb">하네스 부품 › 스킬</div>
      <h1>스킬</h1>
      <p className="lead">스킬은 에이전트가 필요할 때 불러 쓰는 업무 지식 묶음(설명 · 절차 · 보조 파일)입니다. 에이전트에 붙은 스킬만 불러올 수 있습니다.</p>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="등록된 스킬이 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>스킬</th><th>설명</th><th>위험도</th><th>상태</th></tr></thead>
          <tbody>{q.data.items.map((s: any) => (
            <tr key={s.ref}><td><b>{s.name}</b><br /><span className="mono small muted">{s.ref}</span></td><td className="small">{s.description}</td>
              <td>{s.risk}</td><td><StatusBadge value={s.status === 'certified' ? 'approved' : s.status} /></td></tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}
