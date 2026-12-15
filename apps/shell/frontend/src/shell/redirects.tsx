// Old addresses (v1 기능 메뉴 27개) → new places (spec 4.5 · 6.4). Params are carried over.
import { Navigate, useLocation, useParams, type RouteObject } from 'react-router-dom'
import type { Redirect } from '../objects/registry'

export const LEGACY_REDIRECTS: Redirect[] = [
  // 허브
  { from: 'hub/agents', to: '/hub' },
  { from: 'hub/agents/:id', to: '/hub/:id/about' },
  { from: 'hub/agents/:id/chat', to: '/hub/:id/chat' },
  { from: 'hub/mine', to: '/agents' },
  { from: 'hub/chats', to: '/home' },
  // 만들기
  { from: 'build', to: '/agents' },
  { from: 'build/new', to: '/agents/new?start=template' },
  { from: 'build/code', to: '/agents/new?start=code' },
  { from: 'build/agents/:id', to: '/agents/:id/build' },
  { from: 'build/agents/:id/spec', to: '/agents/:id/build' },
  { from: 'build/agents/:id/playground', to: '/agents/:id/build' },
  { from: 'build/agents/:id/versions', to: '/agents/:id/publish' },
  { from: 'build/agents/:id/publish', to: '/agents/:id/publish' },
  // 하네스 부품
  { from: 'parts/model', to: '/projects' },
  { from: 'parts/instructions', to: '/agents' },
  { from: 'parts/harness-profiles', to: '/admin/profiles' },
  { from: 'parts/approvals', to: '/inbox' },
  { from: 'parts/runtime', to: '/admin/runtime' },
  { from: 'parts/release', to: '/agents' },
  { from: 'parts/publish', to: '/agents' },
  { from: 'parts/deploy', to: '/admin/deploy' },
  { from: 'parts/subagents', to: '/agents' },
  { from: 'parts/policy', to: '/admin/policy' },
  { from: 'parts/access', to: '/projects' },
  { from: 'memory', to: '/me/memory' },
  { from: 'tools', to: '/admin/tools' },
  { from: 'tools/external', to: '/admin/connectors' },
  { from: 'tools/functions/new', to: '/projects' },
  { from: 'tools/allowlist', to: '/agents' },
  { from: 'quality', to: '/agents' },
  { from: 'quality/:id', to: '/agents/:id/quality' },
  { from: 'quality/:id/*', to: '/agents/:id/quality' },
  { from: 'observe', to: '/agents' },
  { from: 'observe/*', to: '/agents' },
  // 데이터 연결 → 데이터 · 지식
  { from: 'data', to: '/knowledge' },
  { from: 'data/new/genie', to: '/knowledge/new/table' },
  { from: 'data/new/metric-view', to: '/knowledge/new/table' },
  { from: 'data/new/documents', to: '/knowledge/new/docs' },
  { from: 'data/new/terms', to: '/knowledge/new/terms' },
  { from: 'data/external', to: '/knowledge/new/external' },
  { from: 'data/combine', to: '/knowledge' },
  { from: 'data/:id', to: '/knowledge/:id/overview' },
  // 스킬
  { from: 'skills/reviews', to: '/inbox' },
  // 운영
  { from: 'console', to: '/projects' },
  { from: 'console/projects', to: '/projects' },
  { from: 'console/projects/new', to: '/projects/new' },
  { from: 'console/projects/:key', to: '/projects/:key/overview' },
  { from: 'console/approvals', to: '/admin/projects' },
  { from: 'console/agents/:id/turns', to: '/agents/:id/activity' },
  { from: 'console/traces/:tid', to: '/agents' },
  { from: 'ops/costs', to: '/admin/cost' },
  { from: 'ops/audit', to: '/admin/audit' },
]

/** '/agents/:id/build' + {id:'x'} → '/agents/x/build' (query string kept as written). */
export function fillPath(to: string, params: Record<string, string | undefined>): string {
  return to.replace(/:([A-Za-z_]+)/g, (_, k) => encodeURIComponent(params[k] ?? ''))
}

function RedirectTo({ to }: { to: string }) {
  const params = useParams()
  const loc = useLocation()
  const target = fillPath(to, params)
  const sep = target.includes('?') ? '&' : '?'
  return <Navigate to={loc.search && !target.includes('?') ? `${target}${loc.search}` : loc.search ? `${target}${sep}${loc.search.slice(1)}` : target} replace />
}

export function redirectRoutes(list: Redirect[]): RouteObject[] {
  return list.map((r) => ({ path: r.from, element: <RedirectTo to={r.to} /> }))
}
