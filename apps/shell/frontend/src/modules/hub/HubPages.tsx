import { useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { HarnessPart, HubAgent } from '../../api/types'
import { ChatThread } from '../../shared/ChatThread'
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, fmtTime } from '../../shared/ui'
import { useMe } from '../../shared/me'

function useAgents() {
  return useQuery({ queryKey: ['hub', 'agents'], queryFn: () => api<{ items: HubAgent[] }>('/api/hub/agents') })
}

export function HubHome() {
  const q = useAgents()
  const me = useMe()
  const nav = useNavigate()
  const canBuild = me.data?.is_admin || me.data?.projects.some((p) => p.roles.includes('owners') || p.roles.includes('developers'))
  return (
    <>
      <div className="crumb">허브 › 홈</div>
      <h1>쓸 수 있는 에이전트</h1>
      <p className="lead">권한이 있는 에이전트만 보입니다. 대화는 내 권한으로 실행되고, 좋아요 · 싫어요는 그 대화의 트레이스에 기록됩니다.</p>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && (
        <EmptyState title="쓸 수 있는 에이전트가 아직 없습니다">
          {canBuild && <button className="btn primary" onClick={() => nav('/build')}>에이전트 만들기</button>}
        </EmptyState>
      )}
      <div className="grid cols-3">
        {q.data?.items.map((a) => (
          <Link key={a.id} to={`/hub/agents/${a.id}`} className="card agent-card">
            <div className="row between">
              <span className="name">{a.display_name}</span>
              <span className="badge info">v{a.semver}</span><span className="badge info">{MODE[a.authoring_mode || 'nocode']}</span>
            </div>
            <span className="muted small">{a.description}</span>
            <div className="row">
              <span className="badge lava">{a.runtime === 'code-app' ? '전용 실행 서버' : '공용 실행 서버'}</span>
              {a.badges.template_status && <span className="badge warn">{a.badges.template_status}</span>}
              <span className="badge info">과제 {a.project_key}</span>
            </div>
          </Link>
        ))}
      </div>
    </>
  )
}

export function AgentDetail() {
  const { agentId = '' } = useParams()
  const [tab, setTab] = useState<'overview' | 'harness' | 'versions'>('overview')
  const q = useQuery({ queryKey: ['hub', 'agent', agentId], queryFn: () => api<any>(`/api/hub/agents/${agentId}`) })
  const h = useQuery({ queryKey: ['hub', 'harness', agentId], queryFn: () => api<any>(`/api/hub/agents/${agentId}/harness`),
    enabled: tab === 'harness' })
  const a = q.data
  return (
    <>
      <div className="crumb"><Link to="/hub">허브</Link> › 에이전트</div>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {a && (
        <>
          <div className="row between">
            <div>
              <h1>{a.display_name}</h1>
              <div className="row small muted">
                <span>오너 {a.owner_email}</span><span>· 과제 {a.project_key}</span><span>· 버전 {a.semver}</span><span>· {MODE[a.authoring_mode] || '노코드'} 방식</span>
                {a.template?.status_badge && <span className="badge warn">{a.template.status_badge}</span>}
              </div>
            </div>
            <div className="row">
              {a.is_builder && <Link className="btn" to={`/build/agents/${agentId}/spec`}>빌더에서 열기</Link>}
              <Link className="btn primary" to={`/hub/agents/${agentId}/chat`}>대화하기</Link>
            </div>
          </div>
          <div className="row" style={{ margin: '18px 0 12px' }}>
            {(['overview', 'harness', 'versions'] as const).map((t) => (
              <button key={t} className={`btn small ${tab === t ? 'dark' : ''}`} onClick={() => setTab(t)}>
                {{ overview: '개요', harness: '하네스 구성', versions: '버전' }[t]}
              </button>
            ))}
          </div>
          {tab === 'overview' && (
            <div className="card stack">
              <p style={{ margin: 0 }}>{a.description}</p>
              <h3>예시 질문</h3>
              <div className="row">{a.example_questions.map((x: string) => <span key={x} className="badge info">{x}</span>)}</div>
            </div>
          )}
          {tab === 'harness' && <HarnessTab q={h} />}
          {tab === 'versions' && (
            <table className="t">
              <thead><tr><th>버전</th><th>상태</th><th>만든 시각</th></tr></thead>
              <tbody>{a.versions.map((v: any) => <tr key={v.semver}><td>{v.semver}</td><td><StatusBadge value={v.status} /></td><td>{fmtTime(v.created_at)}</td></tr>)}</tbody>
            </table>
          )}
        </>
      )}
    </>
  )
}

const MODE: Record<string, string> = { nocode: '노코드', skill: '스킬 기반', code: '코드' }

// harness part → the menu that manages it (feature menus only — no platform feature names on screen)
const PART_MENU: Record<string, string> = {
  loop: '/parts/harness-profiles', model: '/parts/model', context: '/parts/instructions', hitl: '/parts/approvals',
  subagents: '/parts/subagents', governance: '/parts/policy', release: '/parts/publish',
}

function HarnessTab({ q }: { q: any }) {
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data
  if (!d) return <EmptyState title="게시하면 실제로 쓰는 하네스 구성이 여기에 보입니다" />
  return (
    <div className="stack">
      <div className="card row between">
        <div className="row">
          <b>하네스 프로필</b><span className="badge lava">{d.profile.label} ({d.profile.id})</span>
          <span className="small muted">{d.profile.description}</span>
        </div>
        <span className="small muted mono">spec {String(d.spec_hash).slice(0, 12)} · v{d.semver}</span>
      </div>
      {Object.keys(d.profile.overrides || {}).length > 0 && (
        <div className="alert info">프로필과 다르게 정한 값: {Object.entries(d.profile.overrides).map(([k, v]) => `${k}=${v}`).join(' · ')}</div>
      )}
      <div className="grid cols-2">
        {d.parts.map((p: HarnessPart) => (
          <div key={p.part} className="card part">
            <div className="row between"><h3>{p.label}</h3>{PART_MENU[p.part] && <Link className="small" to={PART_MENU[p.part]}>메뉴 열기</Link>}</div>
            <span>{p.summary}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export function AgentChat() {
  const { agentId = '' } = useParams()
  const [params] = useSearchParams()
  const q = useQuery({ queryKey: ['hub', 'agent', agentId], queryFn: () => api<any>(`/api/hub/agents/${agentId}`) })
  return (
    <>
      <div className="crumb"><Link to="/hub">허브</Link> › <Link to={`/hub/agents/${agentId}`}>{q.data?.display_name || '에이전트'}</Link> › 대화</div>
      <div className="row between" style={{ marginBottom: 12 }}>
        <h1 style={{ margin: 0 }}>{q.data?.display_name || '대화'}</h1>
        <span className="small muted">내 권한으로 실행 · 답마다 트레이스 기록</span>
      </div>
      <ProblemAlert error={q.error} />
      {q.data && <ChatThread agentId={agentId} examples={q.data.example_questions} initialSession={params.get('session')} />}
    </>
  )
}

export function MyAgents() {
  const q = useQuery({ queryKey: ['builder', 'agents', 'mine'], queryFn: () => api<any>('/api/builder/agents') })
  const hub = useAgents()
  return (
    <>
      <div className="crumb">허브 › 내 에이전트</div>
      <h1>내 에이전트</h1>
      <p className="lead">내가 오너 · 개발자인 과제의 에이전트입니다. 게시된 것은 허브에서 바로 대화할 수 있습니다.</p>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="만든 에이전트가 없습니다"><Link className="btn primary" to="/build/new">템플릿으로 만들기</Link></EmptyState>}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>에이전트</th><th>과제</th><th>허브</th><th>만든 시각</th><th /></tr></thead>
          <tbody>{q.data.items.map((a: any) => {
            const placed = hub.data?.items.some((x) => x.id === a.id)
            return (
              <tr key={a.id}><td><b>{a.display_name}</b> <span className="mono muted">{a.name}</span></td><td>{a.project_key}</td>
                <td><StatusBadge value={a.hub_status} /></td><td>{fmtTime(a.created_at)}</td>
                <td className="row"><Link to={`/build/agents/${a.id}/spec`}>편집</Link>{placed && <Link to={`/hub/agents/${a.id}/chat`}>대화</Link>}</td></tr>
            )
          })}</tbody>
        </table>
      )}
    </>
  )
}

export function MyChats() {
  const q = useQuery({ queryKey: ['hub', 'me', 'turns'], queryFn: () => api<any>('/api/hub/me/turns') })
  return (
    <>
      <div className="crumb">허브 › 대화</div>
      <h1>내 대화</h1>
      <p className="lead">최근 대화입니다. 이어서 묻거나, 승인을 기다리는 도구 실행을 처리할 수 있습니다.</p>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="아직 대화가 없습니다"><Link className="btn primary" to="/hub/agents">에이전트 찾기</Link></EmptyState>}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>시각</th><th>에이전트</th><th>질문</th><th>상태</th><th>피드백</th><th /></tr></thead>
          <tbody>{q.data.items.map((t: any) => (
            <tr key={t.id}><td>{fmtTime(t.created_at)}</td><td>{t.agent_display_name}</td><td className="small" style={{ maxWidth: 420 }}>{t.question_preview}</td>
              <td><StatusBadge value={t.status} /></td><td>{t.feedback_value === true ? '👍' : t.feedback_value === false ? '👎' : '—'}</td>
              <td><Link to={`/hub/agents/${t.agent_id}/chat?session=${encodeURIComponent(t.session_id)}`}>이어서 대화</Link></td></tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}
