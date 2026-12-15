import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useProject } from '../../shared/store'
import { EmptyState, ProblemAlert, Skeleton, fmtTime } from '../../shared/ui'

export function CostsPage() {
  const project = useProject((s) => s.key)
  const [days, setDays] = useState(7)
  const q = useQuery({ queryKey: ['ops', 'costs', project, days], queryFn: () => api<any>(`/api/ops/costs?days=${days}${project ? `&project=${project}` : ''}`) })
  const total = (q.data?.items || []).reduce((s: number, r: any) => s + Number(r.total_tokens || 0), 0)
  const byProject: Record<string, number> = {}
  for (const r of q.data?.items || []) byProject[r.project_key] = (byProject[r.project_key] || 0) + Number(r.total_tokens || 0)
  const max = Math.max(1, ...Object.values(byProject))
  return (
    <>
      <div className="crumb">운영 › 비용</div>
      <div className="row between">
        <div><h1>비용</h1><p className="lead">과제 모델 서비스별 · 사용자별 토큰 사용량입니다. 대화는 요청한 사람 이름으로 집계됩니다.</p></div>
        <select className="in" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[1, 7, 30].map((d) => <option key={d} value={d}>최근 {d}일</option>)}</select>
      </div>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="이 기간 사용량이 없습니다" />}
      {q.data?.items.length > 0 && (
        <>
          <div className="card stack">
            <b>합계 {total.toLocaleString()} 토큰</b>
            {Object.entries(byProject).map(([k, v]) => (
              <div key={k} className="slider"><span>{k}</span><div className="progress" style={{ height: 10 }}><div style={{ width: `${(v / max) * 100}%`, animation: 'none', marginLeft: 0 }} /></div><span className="mono">{v.toLocaleString()}</span></div>
            ))}
          </div>
          <table className="t" style={{ marginTop: 12 }}>
            <thead><tr><th>과제</th><th>사용자</th><th>요청</th><th>입력</th><th>출력</th><th>합계 토큰</th></tr></thead>
            <tbody>{q.data.items.map((r: any, i: number) => (
              <tr key={i}><td>{r.project_key}</td><td className="small">{r.requester}</td><td>{r.requests}</td>
                <td>{Number(r.input_tokens).toLocaleString()}</td><td>{Number(r.output_tokens).toLocaleString()}</td><td><b>{Number(r.total_tokens).toLocaleString()}</b></td></tr>
            ))}</tbody>
          </table>
        </>
      )}
      <BillingSection />
    </>
  )
}

function BillingSection() {
  const [days, setDays] = useState(30)
  const q = useQuery({ queryKey: ['ops', 'billing', days], queryFn: () => api<any>(`/api/ops/billing?days=${days}`) })
  const by: Record<string, { dbu: number; usd: number; product: string }> = {}
  for (const r of q.data?.items || []) {
    const b = (by[r.resource] ||= { dbu: 0, usd: 0, product: r.product })
    b.dbu += Number(r.dbu || 0)
    b.usd += Number(r.list_cost_usd || 0)
  }
  const total = Object.values(by).reduce((s, b) => s + b.usd, 0)
  return (
    <>
      <div className="row between" style={{ marginTop: 18 }}>
        <div><h2>플랫폼 실행 비용</h2><span className="small muted">셸 앱 · 실행 서버 · 플랫폼 작업이 쓴 컴퓨트 (정가 기준)</span></div>
        <select className="in" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90].map((d) => <option key={d} value={d}>최근 {d}일</option>)}</select>
      </div>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton rows={2} />}
      {q.data && !q.data.items.length && <EmptyState title="이 기간 플랫폼 실행 비용이 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>대상</th><th>종류</th><th>DBU</th><th>정가 (USD)</th></tr></thead>
          <tbody>
            {Object.entries(by).sort((a, b) => b[1].usd - a[1].usd).map(([k, b]) => (
              <tr key={k}><td className="mono small">{k}</td><td>{b.product === 'APPS' ? '앱' : b.product === 'JOBS' ? '작업' : b.product}</td>
                <td>{b.dbu.toFixed(2)}</td><td>${b.usd.toFixed(2)}</td></tr>
            ))}
            <tr><td colSpan={3}><b>합계</b></td><td><b>${total.toFixed(2)}</b></td></tr>
          </tbody>
        </table>
      )}
    </>
  )
}

function WorkspaceAudit() {
  const [days, setDays] = useState(1)
  const [on, setOn] = useState(false)
  const q = useQuery({ queryKey: ['ops', 'wsaudit', days], queryFn: () => api<any>(`/api/ops/workspace-audit?days=${days}`), enabled: on })
  return (
    <div className="stack">
      <div className="row">
        <select className="in" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[1, 3, 7].map((d) => <option key={d} value={d}>최근 {d}일</option>)}</select>
        <button className="btn small primary" disabled={q.isFetching} onClick={() => (on ? q.refetch() : setOn(true))}>{q.isFetching ? '조회 중… (최대 2분)' : '조회'}</button>
        <span className="small muted">앱 · 작업 · 과제 데이터에 대한 워크스페이스 기록입니다. 관리자가 아니면 내 기록만 보입니다.</span>
      </div>
      <ProblemAlert error={q.error} />
      {q.data && !q.data.items.length && <EmptyState title="기록이 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>시각</th><th>누가</th><th>서비스</th><th>동작</th><th>결과</th><th>내용</th></tr></thead>
          <tbody>{q.data.items.map((e: any, i: number) => (
            <tr key={i}><td>{fmtTime(e.event_time)}</td><td className="small">{e.actor}</td><td className="small">{e.service_name}</td>
              <td className="mono small">{e.action_name}</td><td>{e.status_code}</td>
              <td className="mono small" style={{ maxWidth: 360, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={e.params}>{e.params}</td></tr>
          ))}</tbody>
        </table>
      )}
    </div>
  )
}

export function AuditPage() {
  const project = useProject((s) => s.key)
  const [action, setAction] = useState('')
  const [tab, setTab] = useState<'platform' | 'workspace'>('platform')
  const q = useQuery({ queryKey: ['ops', 'audit', project, action], queryFn: () => api<any>(`/api/ops/audit?limit=200${project ? `&project=${project}` : ''}${action ? `&action=${action}` : ''}`) })
  return (
    <>
      <div className="crumb">운영 › 감사</div>
      <h1>감사</h1>
      <p className="lead">상태를 바꾼 모든 요청(과제 등록 · 승인 · 프로비저닝 · 에이전트 저장 · 게시 · 대화 · 피드백 · 권한 변경)이 기록됩니다.</p>
      <div className="row" style={{ marginBottom: 10 }}>
        <button className={`btn small ${tab === 'platform' ? 'primary' : ''}`} onClick={() => setTab('platform')}>플랫폼 기록</button>
        <button className={`btn small ${tab === 'workspace' ? 'primary' : ''}`} onClick={() => setTab('workspace')}>워크스페이스 기록</button>
      </div>
      {tab === 'workspace' ? <WorkspaceAudit /> : <>
      <div className="row" style={{ marginBottom: 10 }}>
        <select className="in" value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">모든 동작</option><option value="project">과제</option><option value="agent">에이전트</option><option value="hub">허브</option>
          <option value="model">모델</option><option value="policy">정책</option><option value="runtime">실행 서버</option>
        </select>
      </div>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && !q.data.items.length && <EmptyState title="기록이 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>시각</th><th>누가</th><th>동작</th><th>대상</th><th>과제</th><th>내용</th></tr></thead>
          <tbody>{q.data.items.map((e: any) => (
            <tr key={e.id}><td>{fmtTime(e.at)}</td><td className="small">{e.actor}</td><td className="mono small">{e.action}</td>
              <td className="small">{e.target_type} <span className="mono muted">{String(e.target_id).slice(0, 18)}</span></td><td>{e.project_key || '—'}</td>
              <td className="mono small" style={{ maxWidth: 320, overflow: 'hidden', textOverflow: 'ellipsis' }}>{JSON.stringify(e.detail)}</td></tr>
          ))}</tbody>
        </table>
      )}
      </>}
    </>
  )
}
