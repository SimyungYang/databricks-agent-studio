// 옛 주소 /agents/new?start=… → 새 에이전트 입구(/new · T190C). 화면은 objects/create/NewPages.tsx.
import { Navigate, useLocation } from 'react-router-dom'

export { slugOf } from '../create/draft'
/** 홈 '말로 만들기' 예시 (홈 화면이 씀) — 새 에이전트 입구와 같은 문장. */
export { EXAMPLES as TALK_EXAMPLES } from '../create/NewPages'

/** start=talk|skill|template|code + 나머지 값 → 새 주소 (pure, agents.test.ts). */
export function newTarget(search: string): string {
  const sp = new URLSearchParams(search)
  const start = sp.get('start') || ''
  sp.delete('start')
  const path = start === 'skill' ? '/new/skill' : start === 'template' ? (sp.get('tpl') ? '/new/build' : '/new/template')
    : start === 'code' ? '/new/code' : '/new'
  const q = sp.toString()
  return q ? `${path}?${q}` : path
}

export function AgentNew() {
  const loc = useLocation()
  return <Navigate to={newTarget(loc.search)} replace />
}
