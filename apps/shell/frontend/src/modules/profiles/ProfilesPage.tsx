import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { HarnessField, HarnessProfile } from '../../api/types'
import { ProblemAlert, Skeleton } from '../../shared/ui'

export function ProfilesPage() {
  const q = useQuery({ queryKey: ['harnessProfiles'], queryFn: () => api<{ items: HarnessProfile[]; fields: HarnessField[] }>('/api/builder/harness-profiles') })
  const agents = useQuery({ queryKey: ['builder', 'agents', 'all'], queryFn: () => api<any>('/api/builder/agents') })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data!
  return (
    <>
      <div className="crumb">하네스 부품 › 하네스 프로필</div>
      <h1>하네스 프로필</h1>
      <p className="lead">에이전트가 일하는 규칙 묶음 — 루프 한도 · 재시도 · 응답 시간 · 사람 승인 · 기억 · 실행 방식입니다. 에이전트는 프로필을 고르고 필요한 값만 덮어씁니다.</p>
      <table className="t">
        <thead><tr><th>항목</th>{d.items.map((p) => <th key={p.id}>{p.label}<br /><span className="mono small">{p.id} · 에이전트 {p.used_by}개</span><br /><span className="small muted">{p.description}</span></th>)}</tr></thead>
        <tbody>{d.fields.map((f) => (
          <tr key={f.key}><td>{f.label}<br /><span className="mono small muted">{f.key}</span></td>
            {d.items.map((p) => <td key={p.id}>{String(p.values[f.key])}{f.unit ? ` ${f.unit}` : ''}</td>)}</tr>
        ))}</tbody>
      </table>
      <h2>프로필을 쓰는 에이전트</h2>
      <table className="t">
        <thead><tr><th>에이전트</th><th>과제</th><th /></tr></thead>
        <tbody>{(agents.data?.items || []).map((a: any) => (
          <tr key={a.id}><td>{a.display_name}</td><td>{a.project_key}</td><td><Link to={`/build/agents/${a.id}/spec?section=harness`}>프로필 · 덮어쓰기 편집</Link></td></tr>
        ))}</tbody>
      </table>
    </>
  )
}
