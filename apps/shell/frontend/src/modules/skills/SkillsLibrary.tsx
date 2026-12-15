import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { EmptyState, ProblemAlert, Skeleton } from '../../shared/ui'
import { RISK_LABEL, SKILL_STATUS, pct, type Risk } from './util'

export function SkillStatus({ value }: { value?: string | null }) {
  const s = SKILL_STATUS[value || ''] || { label: value || '—', tone: 'info' }
  return <span className={`badge ${s.tone}`}>{s.label}</span>
}

export function SkillsLibrary() {
  const project = useProject()
  const me = useMe()
  const [q, setQ] = useState('')
  const [scope, setScope] = useState('')
  const [status, setStatus] = useState('')
  const params = new URLSearchParams()
  if (project.key) params.set('project', project.key)
  if (q.trim()) params.set('q', q.trim())
  if (scope) params.set('scope', scope)
  if (status) params.set('status', status)
  const lib = useQuery({ queryKey: ['skills', 'library', params.toString()], queryFn: () => api<any>(`/api/skills?${params}`) })
  const inbox = useQuery({ queryKey: ['skills', 'reviews'], queryFn: () => api<any>('/api/skills/reviews/inbox'), staleTime: 60_000 })
  const canBuild = !!me.data?.is_admin || !!me.data?.projects.some((p) => p.roles.includes('owners') || p.roles.includes('developers'))
  const items = lib.data?.items || []
  return (
    <>
      <div className="crumb">하네스 부품 › 스킬</div>
      <div className="row between">
        <h1>스킬</h1>
        <div className="row">
          {(inbox.data?.items?.length || 0) > 0 && <Link className="btn" to="/skills/reviews">인증 요청 {inbox.data.items.length}건</Link>}
          {canBuild && <Link className="btn primary" to={`/skills/new${project.key ? `?project=${project.key}` : ''}`}>새 스킬 만들기</Link>}
        </div>
      </div>
      <p className="lead">스킬은 에이전트가 특정 업무를 할 때 꺼내 보는 "일하는 요령" 문서입니다. 에이전트는 평소에 스킬의 이름 · 설명만 알고 있다가,
        필요한 순간에만 본문을 불러와 그 절차를 따릅니다. 만든 스킬은 검증 · 시험 · 인증을 거쳐 게시되고, 빌더에서 에이전트에 붙입니다.</p>
      <div className="row" style={{ marginBottom: 14 }}>
        <input style={{ minWidth: 260 }} placeholder="이름 · 설명 검색" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="in" value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="">전체 범위</option><option value="standard">표준 스킬</option><option value="project">과제 스킬</option>
        </select>
        <select className="in" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">전체 상태</option><option value="certified">인증됨</option><option value="published">게시됨</option>
          <option value="draft">초안</option>
        </select>
        <span className="small muted">{project.key ? `과제 ${project.key} 기준` : '모든 내 과제'} · {items.length}개</span>
      </div>
      <ProblemAlert error={lib.error} />
      {lib.isLoading && <Skeleton />}
      {lib.data && !items.length && (
        <EmptyState title="조건에 맞는 스킬이 없습니다">
          {canBuild && <p><Link to="/skills/new">새 스킬 만들기</Link>로 업무 요령을 설명하면 AI 가 초안을 써 줍니다.</p>}
        </EmptyState>
      )}
      <div className="grid cols-2">
        {items.map((s: any) => {
          const card = (
            <div className="card stack agent-card" style={{ cursor: s.id ? 'pointer' : 'default' }}>
              <div className="row between">
                <b className="name">{s.name}</b>
                <div className="row">
                  <SkillStatus value={s.status} />
                  {s.certified && s.status !== 'certified' && <span className="badge ok">인증</span>}
                  <span className="badge info">{RISK_LABEL[s.risk as Risk] || s.risk}</span>
                  {s.version && <span className="badge info">v{s.version}</span>}
                </div>
              </div>
              <span className="small">{s.description || '설명 없음'}</span>
              <span className="small muted">
                {s.scope === 'standard' ? '표준 스킬' : `과제 ${s.project_key || ''}`}
                {s.owner_group ? ` · 오너 ${s.owner_group}` : ''}
                {s.test_summary?.trigger_accuracy != null ? ` · 시험 정확도 ${pct(s.test_summary.trigger_accuracy)}` : ''}
                {s.external ? ' · 스튜디오 밖에서 만든 스킬' : ''}
              </span>
              {s.requires_tools?.length > 0 && <span className="small muted">필요한 도구: {s.requires_tools.join(', ')}</span>}
            </div>
          )
          return s.id ? <Link key={s.ref} to={`/skills/${s.id}`} style={{ textDecoration: 'none', color: 'inherit' }}>{card}</Link> : <div key={s.ref}>{card}</div>
        })}
      </div>
    </>
  )
}
