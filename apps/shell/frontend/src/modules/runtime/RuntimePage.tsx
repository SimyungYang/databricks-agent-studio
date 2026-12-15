import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '../../api/client'
import { useMe } from '../../shared/me'
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, fmtTime } from '../../shared/ui'

export function RuntimePage() {
  const me = useMe()
  const q = useQuery({ queryKey: ['runtime', 'status'], queryFn: () => api<any>('/api/runtime/status'), refetchInterval: 30000 })
  const cache = useQuery({ queryKey: ['runtime', 'cache'], queryFn: () => api<any>('/api/runtime/cache'), enabled: !!me.data?.is_admin })
  const reload = useMutation({ mutationFn: () => api<any>('/api/runtime/reload', { method: 'POST' }), onSuccess: () => cache.refetch() })
  const qc = useQueryClient()
  const reqs = useQuery({ queryKey: ['runtime', 'dedicated'], queryFn: () => api<any>('/api/runtime/dedicated-requests') })
  const [ask, setAsk] = useState<{ agent_id: string; name: string; reason: string } | null>(null)
  const send = useMutation({
    mutationFn: () => api('/api/runtime/dedicated-requests', { method: 'POST', json: { agent_id: ask!.agent_id, reason: ask!.reason } }),
    onSuccess: () => { setAsk(null); qc.invalidateQueries({ queryKey: ['runtime', 'dedicated'] }) },
  })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data
  return (
    <>
      <div className="crumb">하네스 부품 › 실행 서버</div>
      <h1>실행 서버</h1>
      <p className="lead">게시한 에이전트는 공용 실행 서버에 배치되어 앱을 다시 배포하지 않고 바로 서비스됩니다. 요청한 사람의 권한으로 도구 · 모델을 부르고, 대화마다 그 에이전트의 트레이스를 남깁니다.</p>
      <div className="grid cols-2">
        <div className="card stack">
          <div className="row between"><h3>{d.runtime_id}</h3>{d.health.ok ? <span className="badge ok">응답 정상 · {d.health.latency_ms}ms</span> : <span className="badge err">응답 없음</span>}</div>
          <dl className="kv">
            <dt>앱</dt><dd className="mono small">{d.app}</dd>
            <dt>주소</dt><dd className="mono small">{d.url}</dd>
            <dt>방식</dt><dd>공용 하네스 런타임 (여러 에이전트 서빙)</dd>
            <dt>사용자 권한 전달</dt><dd>{d.health.identity_forwarded ? '정상' : '확인 필요'}</dd>
            <dt>배치된 에이전트</dt><dd>{d.placements.length}개</dd>
            {d.instance?.readable && <>
              <dt>앱 상태</dt><dd><StatusBadge value={d.instance.app_state === 'RUNNING' ? 'active' : d.instance.app_state} /> {d.instance.compute_state}{d.instance.compute_size ? ` · ${d.instance.compute_size}` : ''}</dd>
              <dt>마지막 배포</dt><dd>{fmtTime(d.instance.deployment?.created_at)} · {d.instance.deployment?.by || '—'}</dd>
            </>}
          </dl>
          <div className="row">
            <a className="btn small" href={d.links.app} target="_blank" rel="noreferrer">앱 화면</a>
            <a className="btn small" href={d.links.logs} target="_blank" rel="noreferrer">로그</a>
            <a className="btn small" href={d.links.agent} target="_blank" rel="noreferrer">에이전트 상세</a>
          </div>
        </div>
        {me.data?.is_admin && (
          <div className="card stack">
            <div className="row between"><h3>배치 캐시</h3><button className="btn small" disabled={reload.isPending} onClick={() => reload.mutate()}>새로 고침</button></div>
            <span className="small muted">실행 서버는 게시 사본을 30초 캐시합니다. 게시 직후 바로 바꿔야 할 때 새로 고칩니다.</span>
            <ProblemAlert error={cache.error || reload.error} />
            {(cache.data?.cached || []).map((c: any) => <div key={c.agent_id} className="mono small">{c.ref}</div>)}
            {cache.data && !cache.data.cached.length && <span className="small muted">캐시 비어 있음</span>}
          </div>
        )}
      </div>
      <h2>배치된 에이전트</h2>
      <table className="t">
        <thead><tr><th>에이전트</th><th>과제</th><th>버전</th><th>배치 시각</th><th /></tr></thead>
        <tbody>{d.placements.map((p: any) => (
          <tr key={p.id}><td>{p.display_name}</td><td>{p.project_key}</td><td>v{p.semver}</td><td>{fmtTime(p.published_at)}</td>
            <td className="row"><Link to={`/hub/agents/${p.id}`}>허브</Link>
              <button className="btn small" onClick={() => setAsk({ agent_id: p.id, name: p.display_name, reason: '' })}>전용 실행 서버 요청</button></td></tr>
        ))}</tbody>
      </table>
      {ask && (
        <div className="dialog-bg" onClick={() => setAsk(null)}>
          <div className="dialog stack" onClick={(e) => e.stopPropagation()}>
            <h3>전용 실행 서버 요청 — {ask.name}</h3>
            <span className="small muted">호출량이 많거나 격리가 필요한 에이전트는 전용 실행 서버로 옮깁니다. 플랫폼 관리자가 검토 후 전용 서버를 배포하고 배치를 옮깁니다.</span>
            <textarea placeholder="이유 (예: 하루 2만 건 · 대외 서비스 · 응답 지연 민감)" value={ask.reason} onChange={(e) => setAsk({ ...ask, reason: e.target.value })} />
            <ProblemAlert error={send.error} />
            <div className="row" style={{ justifyContent: 'flex-end' }}><button className="btn" onClick={() => setAsk(null)}>취소</button>
              <button className="btn primary" disabled={ask.reason.length < 2 || send.isPending} onClick={() => send.mutate()}>요청</button></div>
          </div>
        </div>
      )}
      <h2>전용 실행 서버 요청</h2>
      <ProblemAlert error={reqs.error} />
      {reqs.data && !reqs.data.items.length && <EmptyState title="요청이 없습니다" />}
      {reqs.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>시각</th><th>에이전트</th><th>요청자</th><th>이유</th></tr></thead>
          <tbody>{reqs.data.items.map((r: any) => (
            <tr key={r.id}><td>{fmtTime(r.at)}</td><td>{r.detail.agent}</td><td className="small">{r.actor}</td><td className="small">{r.detail.reason}</td></tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}
