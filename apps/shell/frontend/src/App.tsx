// Route table: shell frame → object routes (src/objects/*) → shell pages (작업함 · 메뉴 편집 · 관리 콘솔 준비 화면)
// → interim screens for unclaimed menus → old addresses. Object routes win over shell pages on the same path
// (react-router ranks static segments above ':sec').
import { Navigate, useRoutes, type RouteObject } from 'react-router-dom'
import { OBJECT_REDIRECTS, OBJECT_ROUTES, claimedTops } from './objects/registry'
import { FALLBACKS } from './shell/fallbacks'
import { InboxPage } from './shell/InboxPage'
import { AdminSoon } from './shell/Interim'
import { MenuEdit } from './shell/MenuEdit'
import { LEGACY_REDIRECTS, redirectRoutes } from './shell/redirects'
import { NotFound, Shell } from './shell/Shell'

/** 셸이 직접 그리는 화면 (menuApi SHELL_TOPS 와 맞춤) */
export const SHELL_ROUTES: RouteObject[] = [
  { path: 'inbox', element: <InboxPage /> },
  { path: 'me/menu', element: <MenuEdit /> },
  { path: 'admin/:sec', element: <AdminSoon /> },
]

export function buildRoutes(objectRoutes: RouteObject[] = OBJECT_ROUTES): RouteObject[] {
  const claimed = claimedTops(objectRoutes)
  const interim = Object.entries(FALLBACKS).filter(([top]) => !claimed.has(top)).flatMap(([, r]) => r)
  const taken = new Set(objectRoutes.map((r) => r.path))
  return [
    {
      element: <Shell />,
      children: [
        { index: true, element: <Navigate to="/home" replace /> },
        ...objectRoutes,
        ...SHELL_ROUTES.filter((r) => !taken.has(r.path)),
        ...interim,
        ...redirectRoutes([...LEGACY_REDIRECTS, ...OBJECT_REDIRECTS]),
        { path: '*', element: <NotFound /> },
      ],
    },
  ]
}

const ROUTES = buildRoutes()

export function App() {
  return useRoutes(ROUTES)
}
