// 작업함 읽기 · 처리 (/api/inbox — 규약 docs/impl-v3-a.md 3장). 머리 막대 · 왼쪽 메뉴 숫자 · 작업함 페이지 · 홈이 같은 queryKey 를 씀.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import type { IconName } from '../shared/kit'

export interface InboxAction { id: string; label: string; reason?: boolean }
export interface InboxItem {
  id: string; kind: string; kind_label: string; ref?: string; title: string; sub?: string; at?: string | null; to: string
  icon?: IconName; by?: string | null; project?: { key: string; name: string } | null
  status?: string | null; status_label?: string | null; rows?: [string, string][]
  actions?: InboxAction[]; screen?: boolean; approver?: 'owner' | 'admin' | 'self'; rule?: string | null
  /** 단독 관리자 자기 승인 항목 (배지 · 사유 필수) */
  self_approve?: boolean; self_approve_label?: string
}
export interface InboxKindInfo { kind: string; label: string; box: string; approver: string; rule?: string | null; actions: InboxAction[] }
export interface InboxResp {
  todo: InboxItem[]; mine: InboxItem[]; done?: InboxItem[]; notices: InboxItem[]
  counts?: Record<string, number>; kinds?: InboxKindInfo[]; warnings?: string[]
}

export const INBOX_KEY = ['inbox'] as const

export function useInbox() {
  return useQuery({ queryKey: INBOX_KEY, queryFn: () => api<InboxResp>('/api/inbox'), refetchInterval: 60_000, staleTime: 20_000 })
}

export interface DecideReq { ids: string[]; action: string; comment?: string }
export interface DecideRes { ok: number; failed: number; items: { ok: boolean; id: string; title?: string; code?: string }[] }

/** 한 건이면 /decide, 여러 건이면 /decide-many — 끝나면 작업함 · 신원(역할이 바뀌었을 수 있음)을 다시 읽음. */
export function useDecide() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ ids, action, comment }: DecideReq): Promise<DecideRes> => {
      if (ids.length === 1) {
        await api('/api/inbox/decide', { method: 'POST', json: { id: ids[0], action, comment } })
        return { ok: 1, failed: 0, items: [{ ok: true, id: ids[0] }] }
      }
      return api<DecideRes>('/api/inbox/decide-many', { method: 'POST', json: { ids, action, comment } })
    },
    onSettled: () => { qc.invalidateQueries({ queryKey: INBOX_KEY }); qc.invalidateQueries({ queryKey: ['me'] }) },
  })
}

/** 종류 칩 — 수 많은 순 */
export function kindCounts(items: InboxItem[]): [string, string, number][] {
  const m = new Map<string, [string, number]>()
  for (const i of items) { const c = m.get(i.kind); m.set(i.kind, [i.kind_label, (c?.[1] || 0) + 1]) }
  return [...m.entries()].map(([k, [l, n]]) => [k, l, n] as [string, string, number]).sort((a, b) => b[2] - a[2])
}

/** 찾기 · 종류 · 과제 거르기 */
export function filterInbox(items: InboxItem[], { q = '', kinds = [], project = '' }: { q?: string; kinds?: string[]; project?: string }): InboxItem[] {
  const t = q.trim().toLowerCase()
  return items.filter((i) => (!kinds.length || kinds.includes(i.kind)) && (!project || i.project?.key === project)
    && (!t || [i.kind_label, i.title, i.sub, i.by, i.project?.name].join(' ').toLowerCase().includes(t)))
}

/** 내 과제 관리 › 승인 대기 숫자 — 처리할 것 중 과제 오너가 처리하는 종류이고 내가 그 과제 오너인 것 (B 의 ownerTodo 와 같은 규칙) */
export function ownerTodo(items: InboxItem[], isOwner: (projectKey?: string | null) => boolean): InboxItem[] {
  return items.filter((i) => i.approver !== 'admin' && i.approver !== 'self' && !!i.project && isOwner(i.project.key))
}
