import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'

export const PAGE_SIZES = [20, 50, 100] as const

/** Page numbers to show: first · last · current ±2, gaps as '…'. */
export function pageWindow(page: number, pages: number, around = 2): (number | '…')[] {
  if (pages <= 1) return [1]
  const set = new Set<number>([1, pages])
  for (let p = page - around; p <= page + around; p++) if (p >= 1 && p <= pages) set.add(p)
  const sorted = [...set].sort((a, b) => a - b)
  const out: (number | '…')[] = []
  sorted.forEach((p, i) => {
    if (i && p - sorted[i - 1] > 1) out.push('…')
    out.push(p)
  })
  return out
}

/** Page state in the address (?page=3&size=50) — survives reload · back · shared links. `key` prefixes for 2 lists. */
export function usePageParams(defaultSize: number = 20, key = '') {
  const [sp, setSp] = useSearchParams()
  const pk = `${key}page`, sk = `${key}size`
  const size = PAGE_SIZES.includes(Number(sp.get(sk)) as any) ? Number(sp.get(sk)) : defaultSize
  const page = Math.max(1, Number(sp.get(pk)) || 1)
  const set = (p: number, s: number = size) => {
    const n = new URLSearchParams(sp)
    if (p > 1) n.set(pk, String(p)); else n.delete(pk)
    if (s !== defaultSize) n.set(sk, String(s)); else n.delete(sk)
    setSp(n, { replace: false })
  }
  return { page, size, setPage: (p: number) => set(p), setSize: (s: number) => set(1, s), offset: (page - 1) * size }
}

/** Client-side slice for lists the API returns whole (keeps one UI for both cases). */
export function paginate<T>(items: T[], page: number, size: number): { rows: T[]; total: number; pages: number; page: number } {
  const total = items.length
  const pages = Math.max(1, Math.ceil(total / size))
  const p = Math.min(Math.max(1, page), pages)
  return { rows: items.slice((p - 1) * size, p * size), total, pages, page: p }
}

/** 목록 바닥 줄 — 목업 Pager 와 같은 마크업(.pager > .pg-range · .pg > .pgb · 쪽 이동 · 쪽 크기).
 *  한 쪽에 다 들어가면 "전체 N개"만 (목업 디자인 층 as-single). `.list-area` 의 마지막에 두면 바닥에 붙음 */
export function Pagination({ page, size, total, onPage, onSize, sizes = PAGE_SIZES as unknown as number[], unit = '개', compact }:
  { page: number; size: number; total: number; onPage: (p: number) => void; onSize?: (s: number) => void; sizes?: number[]; unit?: string; compact?: boolean }) {
  const pages = Math.max(1, Math.ceil(total / size))
  const [jump, setJump] = useState('')
  const cur = Math.min(Math.max(1, page), pages)
  const many = pages > 1
  if (!many) {
    return <div className="pager as-single" data-page={1} data-last={1} data-total={total}><span className="small muted pg-range">전체 {total.toLocaleString()}{unit}</span></div>
  }
  const from = total ? (cur - 1) * size + 1 : 0
  const to = Math.min(total, cur * size)
  const go = (p: number) => onPage(Math.min(Math.max(1, p), pages))
  const nums = pageWindow(cur, pages, 1)
  return (
    <nav className="pager" aria-label="쪽 이동" data-page={cur} data-last={pages} data-total={total}>
      <span className="small muted pg-range">{total ? `${from.toLocaleString()}-${to.toLocaleString()} / ${total.toLocaleString()}${unit}` : `0${unit}`}</span>
      {many && (
        <div className="pg">
          {!compact && <button type="button" className="pgb" disabled={cur === 1} onClick={() => go(1)}>처음</button>}
          <button type="button" className="pgb" aria-label="앞 쪽" disabled={cur === 1} onClick={() => go(cur - 1)}>‹</button>
          {nums.map((n, i) => n === '…'
            ? <span key={`g${i}`} className="pgdots">…</span>
            : <button type="button" key={n} className={`pgb ${n === cur ? 'on' : ''}`} aria-current={n === cur ? 'page' : undefined} onClick={() => go(n)}>{n}</button>)}
          <button type="button" className="pgb" aria-label="다음 쪽" disabled={cur === pages} onClick={() => go(cur + 1)}>›</button>
          {!compact && <button type="button" className="pgb" disabled={cur === pages} onClick={() => go(pages)}>끝</button>}
        </div>
      )}
      {!compact && (
        <div className="row small">
          {many && <>
            <span className="muted">쪽 이동</span>
            <input className="input pg-jump" style={{ width: 56, height: 30, padding: '0 8px' }} inputMode="numeric" value={jump} placeholder={String(cur)} aria-label="쪽 번호로 이동"
              onChange={(e) => setJump(e.target.value.replace(/\D/g, ''))} onKeyDown={(e) => { if (e.key === 'Enter' && jump) { go(Number(jump)); setJump('') } }} />
          </>}
          {onSize && (
            <select className="select pg-size" style={{ width: 96, height: 30, padding: '0 6px' }} value={size} onChange={(e) => onSize(Number(e.target.value))} aria-label="쪽 크기">
              {[...new Set([...sizes, size])].sort((x, y) => x - y).map((n) => <option key={n} value={n}>{n}개씩</option>)}
            </select>
          )}
        </div>
      )}
    </nav>
  )
}
