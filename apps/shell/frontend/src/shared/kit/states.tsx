import { useEffect, useState, type ReactNode } from 'react'
import type { UseQueryResult } from '@tanstack/react-query'
import { ApiError } from '../../api/client'
import { errorCode, errorDetail, errorText } from '../../api/errors'
import { Icon, type IconName } from './Icon'
import { Button, Details } from './primitives'

/** 빈 상태 — 목업 StateBox(kind="empty"): 무엇이 없는지 한 줄 + 다음 행동 하나 (spec 5.0). compact = 카드 안 작은 상자 */
export function EmptyState({ icon = 'inbox', title, children, action, compact }:
  { icon?: IconName; title: ReactNode; children?: ReactNode; action?: ReactNode; compact?: boolean }) {
  return (
    <div className={`statebox sb-empty${compact ? ' compact' : ''}`} role="status">
      <span className="sb-ico"><Icon name={icon} size={18} /></span>
      <b>{title}</b>
      {children && <div className="small muted">{children}</div>}
      {action && <div className="row mt12" style={{ justifyContent: 'center', gap: 8 }}>{action}</div>}
    </div>
  )
}

/** 오류 — 목업 StateBox(kind="error" · 권한 없음은 "denied"): 사람 말 한 줄 + 할 일, 코드는 "자세히" 안 (spec 5.0) */
export function ErrorState({ error, onRetry, compact }: { error: unknown; onRetry?: () => void; compact?: boolean }) {
  if (!error) return null
  const offline = error instanceof TypeError || (error instanceof Error && /fetch/i.test(error.message) && !(error instanceof ApiError))
  const text = offline ? '서버에 연결하지 못했습니다 — 잠시 뒤 다시 시도하세요' : errorText(error)
  const locked = error instanceof ApiError && error.status === 403
  return (
    <div className={`statebox ${locked ? 'sb-denied' : 'sb-error'} compact`} role="alert" style={compact ? undefined : { margin: '8px 0' }}>
      <span className="sb-ico"><Icon name={locked ? 'lock' : 'alert'} size={18} /></span>
      <b>{text}</b>
      {!compact && error instanceof ApiError && (
        <Details title="자세히" rows={[['오류 코드', errorCode(error)], ['상태', String(error.status)], ...(errorDetail(error) ? [['내용', errorDetail(error)!] as [string, string]] : [])]} />
      )}
      {onRetry && <div className="row mt12" style={{ justifyContent: 'center', gap: 8 }}><Button size="sm" onClick={onRetry}>다시 시도</Button></div>}
    </div>
  )
}

/** 불러오는 중 — 목업 StateBox(kind="loading"): 돌아가는 표시 + "불러오는 중". 깜빡임을 막으려고 300ms 뒤에 보임.
 *  rows · height 는 예전 호환 — height 가 있거나 rows ≤ 2 면 작은 상자(compact) */
export function Loading({ rows = 3, height, label = '불러오는 중', compact }: { rows?: number; height?: number; label?: ReactNode; compact?: boolean }) {
  const [show, setShow] = useState(false)
  useEffect(() => {
    const t = setTimeout(() => setShow(true), 300)
    return () => clearTimeout(t)
  }, [])
  if (!show) return null
  const small = compact ?? (height != null || rows <= 2)
  return <div className={`statebox sb-loading${small ? ' compact' : ''}`} role="status" aria-busy="true"><span className="sb-spin" /><b>{label}</b></div>
}

/** Renders loading / error / empty for a query, then children(data). */
export function QueryState<T>({ q, children, empty, isEmpty, rows }:
  { q: UseQueryResult<T>; children: (d: T) => ReactNode; empty?: ReactNode; isEmpty?: (d: T) => boolean; rows?: number }) {
  if (q.isLoading) return <Loading rows={rows} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  if (q.data === undefined) return null
  if (empty && isEmpty?.(q.data)) return <>{empty}</>
  return <>{children(q.data)}</>
}
