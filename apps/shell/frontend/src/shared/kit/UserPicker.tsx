import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'

export interface DirEntry { kind: 'user' | 'group'; id?: string; name: string; email?: string | null; sub?: string }

/** Debounced value (shared by pickers). */
export function useDebounced<T>(v: T, ms = 220): T {
  const [d, setD] = useState(v)
  useEffect(() => { const t = setTimeout(() => setD(v), ms); return () => clearTimeout(t) }, [v, ms])
  return d
}

/**
 * 사람 · 그룹 고르기 (공용). Type part of a name or email → candidates from GET /api/directory/search.
 * value = selected entries (chips). `single` keeps one. Default value (e.g. 나) is set by the caller.
 */
export function UserPicker({ value, onChange, kind = 'user', single, placeholder, disabled }:
  { value: DirEntry[]; onChange: (v: DirEntry[]) => void; kind?: 'user' | 'group' | 'both'; single?: boolean; placeholder?: string; disabled?: boolean }) {
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const [cur, setCur] = useState(0)
  const dq = useDebounced(q.trim())
  const box = useRef<HTMLDivElement>(null)
  const kinds = kind === 'both' ? (['user', 'group'] as const) : [kind]
  const r = useQuery({
    queryKey: ['directory', kind, dq],
    enabled: dq.length >= 1,
    staleTime: 60_000,
    queryFn: async () => (await Promise.all(kinds.map((k) => api<{ items: DirEntry[] }>(`/api/directory/search?kind=${k}&q=${encodeURIComponent(dq)}`))))
      .flatMap((x) => x.items),
  })
  useEffect(() => {
    const f = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', f)
    return () => document.removeEventListener('mousedown', f)
  }, [])
  const keyOf = (e: DirEntry) => `${e.kind}:${e.email || e.name}`
  const chosen = new Set(value.map(keyOf))
  const items = (r.data || []).filter((e) => !chosen.has(keyOf(e)))
  const add = (e: DirEntry) => { onChange(single ? [e] : [...value, e]); setQ(''); setOpen(false) }
  return (
    <div className="picker" ref={box}>
      <div className={`picker-box ${disabled ? 'disabled' : ''}`} onClick={() => setOpen(true)}>
        {value.map((e) => (
          <span key={keyOf(e)} className="pick-chip" title={e.email || e.name}>
            {e.name}{e.kind === 'group' && <span className="faint"> · 그룹</span>}
            {!disabled && <button type="button" aria-label={`${e.name} 빼기`} onClick={(ev) => { ev.stopPropagation(); onChange(value.filter((v) => keyOf(v) !== keyOf(e))) }}>×</button>}
          </span>
        ))}
        {!(single && value.length) && !disabled && (
          <input value={q} placeholder={value.length ? '' : placeholder || '이름이나 이메일 일부를 입력하세요'}
            onChange={(e) => { setQ(e.target.value); setOpen(true); setCur(0) }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') { e.preventDefault(); setCur((c) => Math.min(c + 1, items.length - 1)) }
              if (e.key === 'ArrowUp') { e.preventDefault(); setCur((c) => Math.max(c - 1, 0)) }
              if (e.key === 'Enter' && items[cur]) { e.preventDefault(); add(items[cur]) }
              if (e.key === 'Backspace' && !q && value.length) onChange(value.slice(0, -1))
            }} />
        )}
      </div>
      {open && dq && (
        <div className="picker-list" role="listbox">
          {r.isLoading && <div className="pl-note">찾는 중…</div>}
          {r.error && <div className="pl-note">목록을 읽지 못했습니다 — 이메일을 그대로 입력해도 됩니다</div>}
          {r.data && !items.length && (
            <div className="pl-note">
              맞는 사람이 없습니다
              {kind !== 'group' && /^[^@\s]+@[^@\s]+$/.test(dq) && <button type="button" className="link" style={{ marginLeft: 8 }} onClick={() => add({ kind: 'user', name: dq, email: dq })}>"{dq}" 그대로 추가</button>}
            </div>
          )}
          {items.map((e, i) => (
            <div key={keyOf(e)} role="option" aria-selected={i === cur} className={`pl-item ${i === cur ? 'on' : ''}`} onMouseEnter={() => setCur(i)} onClick={() => add(e)}>
              <div className="strong">{e.name}{e.kind === 'group' && <span className="badge neutral" style={{ marginLeft: 6 }}>그룹</span>}</div>
              {e.sub && <div className="xsmall muted">{e.sub}</div>}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
