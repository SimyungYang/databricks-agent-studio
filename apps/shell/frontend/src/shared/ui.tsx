import { ReactNode, useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { errorDetail, errorText } from '../api/errors'
import type { JobRun } from '../api/types'

export function StatusBadge({ value }: { value?: string | null }) {
  const v = value || '—'
  const tone =
    ['active', 'succeeded', 'published', 'listed', 'completed', 'GA', 'present', 'approved'].includes(v) ? 'ok'
      : ['failed', 'rejected', 'err'].includes(v) ? 'err'
        : ['pending_approval', 'provisioning', 'running', 'queued', 'publishing', 'Beta', 'Public Preview', 'interrupted'].includes(v) ? 'warn'
          : 'info'
  const label: Record<string, string> = {
    pending_approval: '승인 대기', provisioning: '프로비저닝 중', active: '사용 가능', failed: '실패', rejected: '반려',
    queued: '대기', running: '실행 중', succeeded: '완료', published: '게시됨', publishing: '게시 중', validated: '검증됨',
    superseded: '이전 버전', listed: '허브 공개', private: '비공개', retired: '보관', interrupted: '승인 대기', completed: '완료',
  }
  return <span className={`badge ${tone}`}>{label[v] || v}</span>
}

export function Phase2() {
  return <span className="badge phase2">2차</span>
}

export function ProblemAlert({ error }: { error: unknown }) {
  if (!error) return null
  return <div className="alert err">{errorText(error)}{error instanceof Error && errorDetail(error) ? <details className="small mt8"><summary>자세히</summary><span className="mono">{errorDetail(error)}</span></details> : null}</div>
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children}
    </div>
  )
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  const [show, setShow] = useState(false)
  useEffect(() => {
    const t = setTimeout(() => setShow(true), 300) // avoid flicker (spec 5.6)
    return () => clearTimeout(t)
  }, [])
  if (!show) return null
  return <div className="stack">{Array.from({ length: rows }).map((_, i) => <div className="skeleton" key={i} />)}</div>
}

/** Polls a job run every 3 s while queued/running (spec 5.3). */
export function JobProgress({ jobRunId, label, onDone }: { jobRunId?: string | null; label: string; onDone?: (j: JobRun) => void }) {
  const [t0] = useState(() => Date.now())
  const q = useQuery({
    queryKey: ['job', jobRunId],
    queryFn: () => api<JobRun>(`/api/core/jobs/${jobRunId}`),
    enabled: !!jobRunId,
    refetchInterval: (query) => (['queued', 'running'].includes((query.state.data as JobRun | undefined)?.state || 'queued') ? 3000 : false),
  })
  const state = q.data?.state
  useEffect(() => {
    if (q.data && ['succeeded', 'failed'].includes(q.data.state)) onDone?.(q.data)
  }, [q.data?.state]) // eslint-disable-line react-hooks/exhaustive-deps
  if (!jobRunId) return null
  const secs = Math.round((Date.now() - t0) / 1000)
  return (
    <div className="card stack">
      <div className="row between">
        <b>{label}</b>
        <StatusBadge value={state || 'queued'} />
      </div>
      {['queued', 'running', undefined].includes(state) && (
        <>
          <div className="progress"><div /></div>
          <span className="small muted">경과 {secs}초 · 서버리스 Job 이 처리 중입니다 (보통 30초~2분, 첫 실행은 더 걸릴 수 있음)</span>
        </>
      )}
      {state === 'failed' && <div className="alert err">{q.data?.error || '작업이 실패했습니다'}</div>}
    </div>
  )
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="f">
      {label}
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  )
}

export function fmtTime(s?: string | null) {
  if (!s) return '—'
  const d = new Date(s)
  return d.toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}
