import { Fragment, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Icon, type IconName } from './Icon'
import { useWho } from '../role'

type BtnVariant = 'primary' | 'secondary' | 'dark' | 'ghost' | 'success' | 'danger'
export function Button({ variant = 'secondary', size, icon, children, className = '', block, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; size?: 'sm' | 'xs'; icon?: IconName; block?: boolean }) {
  // 목업 class: btn · primary · dark · ghost · green · danger · sm · xs · ico-only(아이콘만 — 글자 단추 안 아이콘은 목업 규칙대로 숨김)
  const v = variant === 'secondary' ? '' : variant === 'success' ? 'green' : variant
  const cls = ['btn', v, size || '', block ? 'block' : '', icon && !children ? 'ico-only' : '', className].filter(Boolean).join(' ')
  return (
    <button type="button" className={cls} {...rest}>
      {icon && <Icon name={icon} size={size ? 14 : 16} />}{children}
    </button>
  )
}

export function Card({ children, pad = true, className = '', onClick, flat }:
  { children: ReactNode; pad?: boolean; className?: string; onClick?: () => void; flat?: boolean }) {
  return <div className={['card', pad ? 'pad' : '', onClick ? 'click' : '', flat ? 'flat' : '', className].filter(Boolean).join(' ')} onClick={onClick}>{children}</div>
}

export type Tone = 'ok' | 'warn' | 'err' | 'info' | 'neutral' | 'brand' | 'dark' | 'outline' | 'plain'
// 목업 배지 class(green · amber · red · blue · cool · lava · navy · outline). 앞의 이름(ok …)은 예전 화면 호환으로 같이 붙임
const TONE_ALIAS: Record<string, string> = { ok: 'green', warn: 'amber', err: 'red', info: 'blue', neutral: 'cool', brand: 'lava', dark: 'navy', outline: 'outline' }
/** 목업 규칙: 배지 안 아이콘은 그리지 않음(상태 배지는 점 · 글자) — icon 은 예전 호환으로만 받음 */
export function Badge({ tone = 'plain', children, title }: { tone?: Tone; icon?: IconName; children: ReactNode; title?: string }) {
  const cls = tone === 'plain' ? 'badge' : `badge ${TONE_ALIAS[tone]}${TONE_ALIAS[tone] === tone ? '' : ` ${tone}`}`
  return <span className={cls} title={title}>{children}</span>
}

/** Status code → Korean label + tone (one table for every object). Unknown codes pass through. */
export const STATUS: Record<string, [string, Tone]> = {
  draft: ['초안', 'neutral'], validated: ['검증됨', 'neutral'], in_review: ['검토 중', 'warn'], pending_approval: ['승인 대기', 'warn'],
  provisioning: ['준비 중', 'warn'], active: ['사용 중', 'ok'], failed: ['실패', 'err'], rejected: ['반려', 'err'],
  queued: ['대기', 'warn'], running: ['진행 중', 'info'], succeeded: ['완료', 'ok'], completed: ['완료', 'ok'],
  published: ['게시됨', 'ok'], publishing: ['게시 중', 'info'], superseded: ['이전 버전', 'plain'], listed: ['게시됨', 'ok'],
  private: ['초안', 'neutral'], retired: ['보관', 'plain'], interrupted: ['승인 대기', 'warn'], certified: ['인증됨', 'info'],
  deprecated: ['중단', 'plain'], ready: ['사용 가능', 'ok'], indexing: ['색인 중', 'info'], pending: ['대기', 'warn'],
  approved: ['승인됨', 'ok'], expired: ['만료', 'plain'], decided: ['처리됨', 'plain'], present: ['준비됨', 'ok'],
  syncing: ['반영 중', 'info'], online: ['정상', 'ok'], offline: ['응답 없음', 'err'],
}
export function statusLabel(v?: string | null): string { return v ? (STATUS[v]?.[0] ?? v) : '—' }
export function StatusBadge({ value }: { value?: string | null }) {
  const [label, tone] = (value && STATUS[value]) || [value || '—', 'plain' as Tone]
  return <Badge tone={tone}>{label}</Badge>
}

export const MODE_LABEL: Record<string, string> = { nocode: '노코드', skill: '스킬 기반', code: '코드', external: '외부 A2A' }
export function ModeBadge({ mode }: { mode?: string | null }) {
  const m = mode || 'nocode'
  return <Badge tone="outline">{MODE_LABEL[m] || m}</Badge>
}

/** 목업 .chip — 칩 안 아이콘은 목업 규칙대로 그리지 않음 (icon 은 예전 호환) */
export function Chip({ on, onClick, children, size }:
  { on?: boolean; onClick?: () => void; children: ReactNode; icon?: IconName; size?: 'sm' }) {
  return <button type="button" className={['chip', on ? 'on' : '', size || ''].filter(Boolean).join(' ')} onClick={onClick}>{children}</button>
}

/** 목업 .note (info · warn · ok · lava) — 왼쪽 작은 아이콘은 디자인 층이 그림(::before). err 는 목업에 없어 warn 모양 + err */
export function Note({ tone = 'info', children, actions }:
  { tone?: 'info' | 'warn' | 'ok' | 'err' | 'brand'; icon?: IconName; children: ReactNode; actions?: ReactNode }) {
  const cls = tone === 'brand' ? 'lava' : tone === 'err' ? 'warn err' : tone
  return <div className={`note ${cls}`}><div className="n-body">{children}</div>{actions && <div className="n-act">{actions}</div>}</div>
}

export function Toggle({ on, onChange, disabled, label }: { on: boolean; onChange?: (v: boolean) => void; disabled?: boolean; label?: string }) {
  return <button type="button" aria-label={label} aria-pressed={on} disabled={disabled} className={`toggle ${on ? 'on' : ''}`} onClick={() => onChange?.(!on)} />
}

export function Field({ label, hint, error, children }: { label?: ReactNode; hint?: ReactNode; error?: string | null; children: ReactNode }) {
  return (
    <div className="field">
      {label && <label className="label">{label}</label>}
      {children}
      {error ? <div className="err-text">{error}</div> : hint ? <div className="hint">{hint}</div> : null}
    </div>
  )
}

export function Kpi({ k, v, d, tone }: { k: ReactNode; v: ReactNode; d?: ReactNode; tone?: 'up' | 'down' }) {
  return <div className="card kpi"><div className="k">{k}</div><div className="v">{v}</div>{d && <div className={`d ${tone || 'muted'}`}>{d}</div>}</div>
}

export function Progress({ value, indeterminate }: { value?: number; indeterminate?: boolean }) {
  return <div className="progress">{indeterminate || value == null ? <div /> : <i style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />}</div>
}

/** Score ring (0~100). Colors from tokens. */
export function Ring({ value, size = 64, label }: { value: number; size?: number; label?: ReactNode }) {
  const r = size / 2 - 6
  const c = 2 * Math.PI * r
  const col = value >= 85 ? 'var(--c-ok)' : value >= 70 ? 'var(--c-warn)' : 'var(--c-primary)'
  return (
    <svg width={size} height={size} aria-hidden="true">
      <circle cx={size / 2} cy={size / 2} r={r} stroke="var(--c-bg-muted)" strokeWidth="6" fill="none" />
      <circle cx={size / 2} cy={size / 2} r={r} stroke={col} strokeWidth="6" fill="none" strokeDasharray={c}
        strokeDashoffset={c * (1 - value / 100)} strokeLinecap="round" transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      <text x="50%" y="50%" dominantBaseline="central" textAnchor="middle" fontSize={size / 4} fontWeight="800" fill="var(--c-heading)">{label ?? value}</text>
    </svg>
  )
}

/** "자세히" — technical identifiers live here only (spec 5.0). Open by default for developers · admins. */
export function Details({ title = '자세히 (개발자 · 관리자용)', rows, children, open }:
  { title?: string; rows?: [string, ReactNode][]; children?: ReactNode; open?: boolean }) {
  const who = useWho()
  return (
    <details className="details" open={open ?? who.detailsOpen}>
      <summary><Icon name="code" size={14} />{title}</summary>
      {rows && <div className="kv">{rows.map(([k, v]) => <Fragment key={k}><div>{k}</div><div>{v ?? '—'}</div></Fragment>)}</div>}
      {children && <div className="d-body">{children}</div>}
    </details>
  )
}

export function Crumb({ items }: { items: [string, string?][] }) {
  return (
    <div className="crumb">
      {items.map(([label, to], i) => (
        <Fragment key={i}>
          {i > 0 && <Icon name="chevron-right" size={12} />}
          {to ? <Link to={to}>{label}</Link> : <span>{label}</span>}
        </Fragment>
      ))}
    </div>
  )
}

export function PageHead({ title, sub, actions, crumb }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode; crumb?: [string, string?][] }) {
  return (
    <>
      {crumb && <Crumb items={crumb} />}
      <div className="page-head">
        <div><h1 className="page-title">{title}</h1>{sub && <p className="page-sub">{sub}</p>}</div>
        {actions && <div className="actions">{actions}</div>}
      </div>
    </>
  )
}

/** Detail page head: avatar · name · badges · one meta line · actions (spec 4.4). */
export function DetailHead({ avatar, title, badges, meta, actions, crumb }:
  { avatar?: ReactNode; title: ReactNode; badges?: ReactNode; meta?: ReactNode; actions?: ReactNode; crumb?: [string, string?][] }) {
  return (
    <>
      {crumb && <Crumb items={crumb} />}
      <div className="detail-head">
        {avatar}
        <div className="dh-main">
          <div className="row dh-title"><h1 className="page-title">{title}</h1>{badges}</div>
          {meta && <div className="meta">{meta}</div>}
        </div>
        {actions && <div className="actions">{actions}</div>}
      </div>
    </>
  )
}

export function SectionTitle({ children, more, onMore }: { children: ReactNode; more?: ReactNode; onMore?: () => void }) {
  return <div className="section-title">{children}{more && <a className="more" role="button" tabIndex={0} onClick={onMore} onKeyDown={(e) => { if (e.key === 'Enter') onMore?.() }}>{more}</a>}</div>
}

export function fmtTime(s?: string | null) {
  if (!s) return '—'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  return d.toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

/** "3분 전" style relative time (falls back to the date after a week). */
export function fmtAgo(s?: string | null, now = Date.now()) {
  if (!s) return '—'
  const t = new Date(s).getTime()
  if (Number.isNaN(t)) return s
  const m = Math.round((now - t) / 60000)
  if (m < 1) return '방금'
  if (m < 60) return `${m}분 전`
  const h = Math.round(m / 60)
  if (h < 24) return `${h}시간 전`
  const d = Math.round(h / 24)
  if (d < 7) return `${d}일 전`
  return fmtTime(s)
}
