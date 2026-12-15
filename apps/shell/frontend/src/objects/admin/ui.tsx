// 관리 콘솔 화면 공용 조각 (T190H) — 관리자 문 · 묶음 칩 · 찾기 칸 · 표기 함수. 셸 공용 kit 위에 얹기만 합니다.
import { type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, Icon, Loading, PageHead } from '../../shared/kit'
import { useWho } from '../../shared/role'

export function AdminGate({ children }: { children: ReactNode }) {
  const who = useWho()
  if (!who.ready) return <Loading rows={3} />
  if (!who.isAdmin) return <EmptyState icon="lock" title="권한 없음 — 관리 콘솔은 플랫폼 관리자만 볼 수 있습니다">플랫폼 관리자 그룹 가입을 관리자에게 요청하세요.</EmptyState>
  return <>{children}</>
}

export function AdminPage({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return <div className="page wide"><PageHead title={title} actions={actions} /><AdminGate>{children}</AdminGate></div>
}

/** 화면 안 하위 칩 (목업 `chips mb12`) — [주소, 이름, 숫자?] */
export function SubChips({ items, cur }: { items: [string, string, number?][]; cur: string }) {
  const nav = useNavigate()
  return (
    <div className="chips mb12">
      {items.map(([to, label, n]) => (
        <button key={to} type="button" className={`chip ${cur === to ? 'on' : ''}`} onClick={() => nav(to)}>{label}{n ? ` ${n}` : ''}</button>
      ))}
    </div>
  )
}

export function SearchBox({ value, onChange, placeholder, width = 260 }: { value: string; onChange: (v: string) => void; placeholder: string; width?: number }) {
  return (
    <div className="hub-search" style={{ height: 34, width, boxShadow: 'none' }}>
      <Icon name="search" size={15} /><input aria-label={placeholder} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} style={{ fontSize: 13 }} />
    </div>
  )
}

export function Seg<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: [T, string][] }) {
  return <div className="seg">{items.map(([k, l]) => <button key={k} type="button" className={value === k ? 'on' : ''} onClick={() => onChange(k)}>{l}</button>)}</div>
}

export function Ext({ href, children, cls = 'tp-link small' }: { href?: string | null; children: ReactNode; cls?: string }) {
  if (!href) return null
  return <a className={cls} href={href} target="_blank" rel="noreferrer">{children} ↗</a>
}

/** 화면 고르기 칸 선택지(코드 → 사람 말) — 백엔드 한 원본 */
export function useOptions() {
  return useQuery({ queryKey: ['admin', 'options'], staleTime: 600_000, queryFn: () => api<any>('/api/admin/options') })
}

export const usd = (v?: number | null) => (v == null ? '—' : `US$${Number(v).toLocaleString(undefined, { maximumFractionDigits: v < 100 ? 2 : 0 })}`)
export const num = (v?: number | null) => (v == null ? '—' : Number(v).toLocaleString())
export function when(s?: string | null) {
  if (!s) return '—'
  const d = new Date(s)
  if (Number.isNaN(d.getTime())) return s
  const p = (x: number) => String(x).padStart(2, '0')
  const today = new Date()
  const same = d.toDateString() === today.toDateString()
  return same ? `오늘 ${p(d.getHours())}:${p(d.getMinutes())}` : `${p(d.getMonth() + 1)}. ${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
export const modelName = (m?: string | null) => (m ? m.replace(/^system\.ai\./, '') : '—')

/** 한도 한 줄: 120회 / 분 · 2,000,000 토큰 / 분 */
const PER: Record<string, string> = { minute: '분', hour: '시간', day: '일' }
export function limitText(l: { requests?: number | null; tokens?: number | null; period?: string }) {
  const u = PER[l.period || 'minute'] || l.period
  return [l.requests != null ? `${l.requests.toLocaleString()}회 / ${u}` : '', l.tokens != null ? `${l.tokens.toLocaleString()} 토큰 / ${u}` : ''].filter(Boolean).join(' · ')
}
