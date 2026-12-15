// Hub list helpers (pure — hub.test.ts). 추천 = 최근 쓴 것 → 별점 높은 것, "모든 공식 에이전트" 첫 줄(많이 쓰는 순 3개)과 겹치지 않게.
import type { HubCard, HubSession } from './HubPages'

export type HubSort = 'users' | 'new' | 'rating' | 'name'

export function hubSort(list: HubCard[], sort: HubSort): HubCard[] {
  const by: Record<HubSort, (a: HubCard, b: HubCard) => number> = {
    users: (a, b) => b.users - a.users || a.display_name.localeCompare(b.display_name, 'ko'),
    new: (a, b) => String(b.official?.since || b.published_at || '').localeCompare(String(a.official?.since || a.published_at || '')),
    rating: (a, b) => (b.rating.score ?? -1) - (a.rating.score ?? -1) || b.rating.votes - a.rating.votes,
    name: (a, b) => a.display_name.localeCompare(b.display_name, 'ko'),
  }
  return [...list].sort(by[sort])
}

export function recommend(cards: HubCard[], sessions: HubSession[], n = 3): { c: HubCard; why: string }[] {
  const top = new Set(hubSort(cards, 'users').slice(0, 3).map((c) => c.id))
  const pool = cards.filter((c) => !top.has(c.id) && c.access === 'ok')
  const out: { c: HubCard; why: string }[] = []
  for (const s of sessions) {
    const c = pool.find((x) => x.id === s.agent_id)
    if (c && !out.some((o) => o.c.id === c.id)) out.push({ c, why: `최근 씀 · ${s.title.slice(0, 24)}` })
    if (out.length >= n) return out
  }
  for (const c of hubSort(pool, 'rating')) {
    if (!out.some((o) => o.c.id === c.id) && c.rating.score != null) out.push({ c, why: `별점 ${c.rating.score} · 의견 ${c.rating.votes}건` })
    if (out.length >= n) break
  }
  return out
}

/** 허브 카드가 Agent Studio 도우미인가 — 도우미 소개 API(`/api/assistant/about`)의 허브 공식 에이전트 id 와 같으면. */
export function isHelperCard(cardId: string | undefined, helperId: string | null | undefined): boolean {
  return !!cardId && !!helperId && cardId === helperId
}
