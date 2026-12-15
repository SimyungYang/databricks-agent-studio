// 머리 아래 공지 띠 — 목업 NoticeBand (트랙 L L-06). 원본 = H 의 GET /api/announcements (대상 역할 · 그룹 · 기간을 서버가 거름).
// where = 'band'(위 띠 + 공지 목록)만 띠에 보임. 닫기는 공지 id + 버전마다 이 브라우저에 기억 (dismiss=false 면 닫기 없음).
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'

export interface Notice { id: string; title: string; body?: string; kind?: string; where?: string; dismiss?: boolean; link?: string | null; version?: number | null }
const KEY = 'as.notice.hidden'
const KIND_LABEL: Record<string, string> = { info: '안내', urgent: '긴급', maintenance: '점검', release: '새 기능' }

const ls = typeof localStorage !== 'undefined' ? localStorage : null
export const noticeKey = (n: Notice) => `${n.id}@${n.version ?? 0}`
function hidden(): Set<string> {
  try { return new Set(JSON.parse(ls?.getItem(KEY) || '[]')) } catch { return new Set() }
}

/** 띠에 보일 공지 — 띠 자리 · 닫지 않은 것 (긴급이 먼저 — 서버 순서 그대로) */
export function bandNotices(items: Notice[], hid: Set<string>): Notice[] {
  return items.filter((n) => (n.where || 'band') === 'band' && !(n.dismiss !== false && hid.has(noticeKey(n))))
}

export function NoticeBand() {
  const q = useQuery({ queryKey: ['announcements'], queryFn: () => api<{ items: Notice[] }>('/api/announcements'), staleTime: 5 * 60_000, retry: 0 })
  const [hid, setHid] = useState(hidden)
  const list = bandNotices(q.data?.items || [], hid)
  if (!list.length) return null
  const n = list[0]
  const close = () => {
    const next = new Set(hid); next.add(noticeKey(n))
    ls?.setItem(KEY, JSON.stringify([...next].slice(-100)))
    setHid(next)
  }
  return (
    <div className={`note ${n.kind === 'urgent' ? 'warn' : 'info'} as-announce`} role="status" style={{ margin: '14px 34px 0', alignItems: 'center', gap: 10 }}>
      <span className="badge outline">{KIND_LABEL[n.kind || 'info'] || n.kind}</span>
      <span className="small" style={{ flex: 1 }}>
        <b>{n.title}</b>{n.body ? ` — ${n.body.slice(0, 120)}` : ''}{list.length > 1 ? ` · 공지 ${list.length - 1}개 더` : ''}
        {n.link && <> · <a href={n.link} target="_blank" rel="noopener noreferrer">자세히</a></>}
      </span>
      {n.dismiss !== false && <button type="button" className="btn xs ghost" onClick={close}>닫기</button>}
    </div>
  )
}
