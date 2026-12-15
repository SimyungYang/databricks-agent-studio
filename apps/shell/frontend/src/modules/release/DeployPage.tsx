import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, fmtTime } from '../../shared/ui'

function ms(v?: number | null) {
  return v ? fmtTime(new Date(v).toISOString()) : '—'
}

export function DeployPage() {
  const q = useQuery({ queryKey: ['release', 'jobs'], queryFn: () => api<any>('/api/release/jobs'), refetchInterval: 30000 })
  return (
    <>
      <div className="crumb">하네스 부품 › 배포</div>
      <h1>배포</h1>
      <p className="lead">플랫폼은 배포 묶음 하나로 셸 앱과 작업(과제 준비 · 에이전트 게시 등)을 함께 배포합니다. 작업 실행 이력과 앱 배포 상태를 여기서 보고, 자세한 로그는 작업 · 앱 화면에서 엽니다.</p>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && (
        <>
          <h2>앱</h2>
          <div className="grid cols-2">
            {q.data.apps.map((a: any) => (
              <div key={a.name} className="card stack">
                <div className="row between"><b>{a.role}</b>{a.readable ? <StatusBadge value={a.app_state === 'RUNNING' ? 'active' : a.app_state} /> : <span className="badge info">상태 보기 권한 없음</span>}</div>
                <span className="mono small">{a.name}</span>
                {a.readable && (
                  <dl className="kv">
                    <dt>마지막 배포</dt><dd>{fmtTime(a.deployment?.created_at)} · <StatusBadge value={a.deployment?.state === 'SUCCEEDED' ? 'succeeded' : a.deployment?.state} /></dd>
                    <dt>배포한 사람</dt><dd className="small">{a.deployment?.by || a.updated_by || '—'}</dd>
                    <dt>컴퓨트</dt><dd>{a.compute_state || '—'}{a.compute_size ? ` · ${a.compute_size}` : ''}</dd>
                  </dl>
                )}
                <div className="row">
                  <a className="btn small" href={a.links.app} target="_blank" rel="noreferrer">앱 화면</a>
                  <a className="btn small" href={a.links.logs} target="_blank" rel="noreferrer">로그</a>
                </div>
              </div>
            ))}
          </div>
          <h2>작업</h2>
          {q.data.error && <div className="alert info">작업 목록 일부를 읽지 못했습니다 ({q.data.error}) — 작업 화면 링크를 쓰세요.</div>}
          {!q.data.jobs.length && <EmptyState title="플랫폼 작업이 없습니다" />}
          <div className="stack">
            {q.data.jobs.map((j: any) => (
              <div key={j.job_id} className="card stack">
                <div className="row between">
                  <div className="row"><b>{j.role || j.name}</b><span className="mono small muted">{j.name}</span></div>
                  <a className="btn small" href={j.url} target="_blank" rel="noreferrer">작업 화면</a>
                </div>
                {j.runs.length ? (
                  <table className="t">
                    <thead><tr><th>시작</th><th>끝</th><th>상태</th><th>실행 방식</th><th /></tr></thead>
                    <tbody>{j.runs.map((r: any) => (
                      <tr key={r.run_id}><td>{ms(r.started_at)}</td><td>{ms(r.ended_at)}</td><td><StatusBadge value={r.state} /></td>
                        <td className="small">{r.trigger === 'ONE_TIME' ? '셸 요청' : r.trigger || '—'}</td>
                        <td>{r.url && <a href={r.url} target="_blank" rel="noreferrer">실행 기록</a>}</td></tr>
                    ))}</tbody>
                  </table>
                ) : <span className="small muted">실행 기록 없음</span>}
              </div>
            ))}
          </div>
          <p className="small muted">배포 묶음 {q.data.bundle.name} · 대상 {q.data.bundle.target} — 묶음 배포는 플랫폼 관리자가 합니다.</p>
        </>
      )}
    </>
  )
}
