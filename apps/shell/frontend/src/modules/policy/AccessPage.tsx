import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { EmptyState, JobProgress, ProblemAlert } from '../../shared/ui'

export function AccessPage() {
  const me = useMe()
  const qc = useQueryClient()
  const selected = useProject((s) => s.key)
  const projects = (me.data?.projects || []).filter((p) => p.status === 'active')
  const [key, setKey] = useState<string>('')
  const pk = key || selected || projects[0]?.key || ''
  const access = useQuery({ queryKey: ['policy', 'access', pk], queryFn: () => api<any>(`/api/policy/projects/${pk}/access`), enabled: !!pk })
  const [member, setMember] = useState({ email: '', role: 'users' })
  const [job, setJob] = useState<string | null>(null)
  const add = useMutation({ mutationFn: () => api<any>(`/api/policy/projects/${pk}/members`, { method: 'POST', json: member }), onSuccess: (r) => setJob(r.job_run) })
  return (
    <>
      <div className="crumb">하네스 부품 › 권한</div>
      <h1>권한</h1>
      <p className="lead">과제마다 오너 · 개발자 · 사용자 그룹이 있고, 데이터 · 모델 · 프롬프트 권한은 이 그룹에 걸립니다. 멤버를 추가하면 과제 그룹과 사용자 그룹에 함께 들어갑니다.</p>
      {!projects.length ? <EmptyState title="사용 가능한 과제가 없습니다" /> : (
        <div className="stack">
          <select className="in" style={{ maxWidth: 360 }} value={pk} onChange={(e) => setKey(e.target.value)}>
            {projects.map((p) => <option key={p.key} value={p.key}>{p.name} ({p.key})</option>)}
          </select>
          <ProblemAlert error={access.error || add.error} />
          {access.data && (
            <div className="grid cols-2">
              <div className="card stack">
                <h3>그룹 · 멤버</h3>
                {access.data.groups.map((g: any) => (
                  <div key={g.natural_key} className="small"><b className="mono">{g.natural_key}</b>
                    <div className="muted">{access.data.members.filter((m: any) => m.group === g.natural_key).map((m: any) => m.member).join(', ') || '멤버 없음'}</div></div>
                ))}
                {access.data.roles.some((r: string) => ['owners', 'admin'].includes(r)) && (
                  <div className="row">
                    <input placeholder="이메일" value={member.email} onChange={(e) => setMember({ ...member, email: e.target.value })} />
                    <select className="in" value={member.role} onChange={(e) => setMember({ ...member, role: e.target.value })}>
                      <option value="users">사용자</option><option value="developers">개발자</option><option value="owners">오너</option>
                    </select>
                    <button className="btn primary small" disabled={!member.email || add.isPending} onClick={() => add.mutate()}>멤버 추가</button>
                  </div>
                )}
                {job && <JobProgress jobRunId={job} label="그룹 멤버 반영" onDone={() => qc.invalidateQueries({ queryKey: ['policy', 'access', pk] })} />}
              </div>
              <div className="card stack">
                <h3>데이터 권한</h3>
                <table className="t"><thead><tr><th>대상</th><th>객체</th><th>그룹</th></tr></thead>
                  <tbody>{access.data.grants.map((g: any, i: number) => <tr key={i}><td>{g.securable}</td><td className="mono small">{g.object}</td><td className="mono small">{g.principal}</td></tr>)}</tbody></table>
                <a className="small" href={access.data.links.catalog} target="_blank" rel="noreferrer">카탈로그 화면에서 권한 보기</a>
              </div>
            </div>
          )}
        </div>
      )}
    </>
  )
}
