import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useProject } from '../../shared/store'
import { EmptyState, ProblemAlert, Skeleton } from '../../shared/ui'

export function InstructionsPage() {
  const project = useProject((s) => s.key)
  const q = useQuery({ queryKey: ['instructions', project], queryFn: () => api<any>(`/api/instructions/prompts${project ? `?project=${project}` : ''}`) })
  const [open, setOpen] = useState<string | null>(null)
  const [trial, setTrial] = useState<Record<string, string>>({})
  const test = useMutation({ mutationFn: (a: any) => api<any>('/api/model/test', { method: 'POST', json: { project_key: a.project_key, system: a.draft_text, prompt: trial[a.agent_id] || '자기소개를 해 주세요.' } }) })
  return (
    <>
      <div className="crumb">하네스 부품 › 지침</div>
      <h1>지침</h1>
      <p className="lead">에이전트마다 고정 지시(시스템 프롬프트)와 업무 범위가 있습니다. 게시할 때 프롬프트 레지스트리에 새 버전으로 등록되고 운영 별칭이 그 버전을 가리킵니다.</p>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="지침을 볼 수 있는 에이전트가 없습니다" />}
      <div className="stack">
        {q.data?.items.map((a: any) => (
          <div key={a.agent_id} className="card stack">
            <div className="row between">
              <div className="row"><b>{a.agent}</b><span className="mono small muted">{a.project_key}</span>
                {a.published_version ? <span className="badge ok">게시 v{a.published_semver} · 프롬프트 v{a.published_version}</span> : <span className="badge info">미게시</span>}
                {a.changed_since_publish && <span className="badge warn">게시 후 수정됨</span>}
              </div>
              <div className="row">
                <button className="btn small" onClick={() => setOpen(open === a.agent_id ? null : a.agent_id)}>{open === a.agent_id ? '접기' : '보기 · 시험'}</button>
                <Link className="btn small" to={`/build/agents/${a.agent_id}/spec?section=instructions`}>편집</Link>
              </div>
            </div>
            {a.registry_name && <span className="mono small muted">{a.registry_uri}</span>}
            {open === a.agent_id && (
              <>
                <pre className="msg bot" style={{ margin: 0 }}>{a.draft_text}</pre>
                {(a.scope?.allowed?.length || a.scope?.forbidden?.length) ? (
                  <div className="small">하는 일: {(a.scope.allowed || []).join(' · ') || '—'} / 하지 않는 일: {(a.scope.forbidden || []).join(' · ') || '—'}</div>) : null}
                <div className="row">
                  <input style={{ flex: 1 }} placeholder="이 지침으로 시험할 질문" value={trial[a.agent_id] || ''} onChange={(e) => setTrial({ ...trial, [a.agent_id]: e.target.value })} />
                  <button className="btn primary small" disabled={test.isPending} onClick={() => test.mutate(a)}>지침만으로 시험</button>
                </div>
                <ProblemAlert error={test.error} />
                {test.data && test.variables?.agent_id === a.agent_id && <div className="msg bot">{test.data.text}</div>}
              </>
            )}
          </div>
        ))}
      </div>
    </>
  )
}
