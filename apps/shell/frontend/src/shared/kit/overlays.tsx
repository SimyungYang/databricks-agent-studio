import { useEffect, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { create } from 'zustand'
import { api } from '../../api/client'
import type { JobRun } from '../../api/types'
import { Icon } from './Icon'
import { Progress, StatusBadge } from './primitives'

function useEsc(onClose: () => void) {
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [onClose])
}

/** 목업 .scrim > .modal(.modal-h · .modal-b · .modal-f) + 오른쪽 위 닫기(.as-modal-x, 목업 디자인 층과 같음). 바깥 누르기 · Esc = 닫기 */
export function Modal({ title, children, footer, onClose, wide, width }:
  { title: ReactNode; children: ReactNode; footer?: ReactNode; onClose: () => void; wide?: boolean; width?: number }) {
  useEsc(onClose)
  return (
    <div className="scrim" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className={`modal ${wide ? 'wide' : ''}`} role="dialog" aria-modal="true" style={width || wide ? { width: width || 760 } : undefined}>
        <div className="modal-h"><h3>{title}</h3><button type="button" className="as-modal-x" title="닫기" aria-label="닫기" onClick={onClose}><Icon name="close" size={16} /></button></div>
        <div className="modal-b">{children}</div>
        {footer && <div className="modal-f">{footer}</div>}
      </div>
    </div>
  )
}

/** 목업 오른쪽 서랍 — .drawer-scrim + .drawer(.drawer-h · 본문 · .drawer-f) */
export function Drawer({ title, children, onClose, wide, head, foot }:
  { title: ReactNode; children: ReactNode; onClose: () => void; wide?: boolean; head?: ReactNode; foot?: ReactNode }) {
  useEsc(onClose)
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <aside className={`drawer ${wide ? 'wide' : ''}`} role="dialog" aria-modal="true">
        <div className="drawer-h"><h3>{title}</h3><button type="button" className="btn ghost sm ico-only" style={{ marginLeft: 'auto' }} onClick={onClose} aria-label="닫기" title="닫기"><Icon name="close" size={16} /></button></div>
        {head}
        <div className="drawer-b">{children}</div>
        {foot && <div className="drawer-f ibx-drawer-f">{foot}</div>}
      </aside>
    </>
  )
}

interface ToastState { msg: string | null; tone: 'ok' | 'err'; show: (m: string, tone?: 'ok' | 'err') => void; clear: () => void }
export const useToast = create<ToastState>((set) => ({
  msg: null, tone: 'ok',
  show: (m, tone = 'ok') => set({ msg: m, tone }),
  clear: () => set({ msg: null }),
}))
export function toast(m: string, tone: 'ok' | 'err' = 'ok') { useToast.getState().show(m, tone) }

export function Toaster() {
  const { msg, tone, clear } = useToast()
  useEffect(() => {
    if (!msg) return
    const t = setTimeout(clear, 3200)
    return () => clearTimeout(t)
  }, [msg, clear])
  if (!msg) return null
  // 목업 Toast: <div class="toast"><I check 16 c="#7DE3BC"/>글</div>
  return <div className={`toast ${tone === 'err' ? 'err' : ''}`} role="status"><Icon name={tone === 'err' ? 'alert' : 'check'} size={16} style={{ color: tone === 'err' ? '#FF9B8A' : '#7AD6AE' }} />{msg}</div>
}

/** Long work (spec 5.0): progress + elapsed + "끝나면 알림" wording. Polls a job run every 3 s while it runs. */
export function JobProgress({ jobRunId, label, onDone, hint = '보통 30초~2분 걸립니다. 끝나면 알림으로 알려 드립니다.' }:
  { jobRunId?: string | null; label: string; onDone?: (j: JobRun) => void; hint?: string }) {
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
    <div className="card pad stack">
      <div className="between"><b>{label}</b><StatusBadge value={state || 'queued'} /></div>
      {['queued', 'running', undefined].includes(state) && (
        <>
          <Progress indeterminate />
          <span className="small muted">{secs}초 지남 · {hint}</span>
        </>
      )}
      {state === 'failed' && <div className="note warn err"><div className="n-body">작업이 끝나지 못했습니다 — 다시 시도하거나 담당자에게 알려 주세요{q.data?.error ? <div className="xsmall mono mt8">{q.data.error.slice(0, 300)}</div> : null}</div></div>}
    </div>
  )
}
