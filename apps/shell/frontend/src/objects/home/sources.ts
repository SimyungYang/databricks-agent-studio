// 홈이 읽는 원본 — 한 곳(어댑터)에 모음. 다른 트랙의 새 API 가 생기면 여기만 바꿈.
//   이어서 하기 = 내 최근 대화 (트랙 D 대화 목록 — /api/hub/me/sessions, 대화 하나 = 한 줄)
//   확인할 일   = 작업함 처리할 것 (트랙 A /api/inbox — 셸 useInbox 와 같은 쿼리)
//   내 에이전트 = 에이전트 목록 (트랙 C /api/builder/agents — 상태 · 문제 · 게시 승인 대기 · 공식, counts)
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useInbox } from '../../shell/Shell'
import { continueFromSessions, myAgentsOrder, type MyAgent, type Session } from './assistant/logic'

export function useContinue(n = 4) {
  const q = useQuery({ queryKey: ['hub', 'me', 'sessions'], queryFn: () => api<{ items: Session[] }>('/api/hub/me/sessions?limit=30'), staleTime: 30_000 })
  return { ...q, items: continueFromSessions(q.data?.items || [], n) }
}

export function useTodos() {
  const q = useInbox()
  return { ...q, items: q.data?.todo || [] }
}

export function useMyAgents(n = 6) {
  const q = useQuery({ queryKey: ['builder', 'agents'], queryFn: () => api<{ items: MyAgent[]; counts?: Record<string, number> }>('/api/builder/agents'), staleTime: 30_000 })
  const all = (q.data?.items || []).filter((a) => a.hub_status !== 'retired' && a.state !== 'retired')
  // 문제 있음 · 승인 대기가 있으면 6줄 안에 먼저 보이게 (목록 순서는 그 다음 내 것 · 최근)
  const flagged = all.filter((a) => a.problem || a.pending)
  const items = myAgentsOrder([...flagged, ...all.filter((a) => !a.problem && !a.pending)], all.length)
  const ordered = [...items.filter((a) => a.problem || a.pending), ...items.filter((a) => !a.problem && !a.pending)].slice(0, n)
  return { ...q, total: q.data?.counts?.all ?? all.length, problems: q.data?.counts?.problem ?? flagged.filter((a) => a.problem).length, items: ordered }
}
