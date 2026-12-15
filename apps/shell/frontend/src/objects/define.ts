// Object registry (UI v2 · spec 4 "3층 구조"). The left menu is fixed by the shell (src/shell/nav.ts);
// each object folder only adds screens:
//
//   src/objects/<object>/index.ts   →   export default defineObject({ id, routes, tabs, redirects })
//
//   routes     RouteObject[] — paths from the app root, e.g. 'skills', 'skills/new', 'skills/:id/:tab?'
//   tabs       detail tabs   — { kind, id, label, order, render(ctx), visible?(ctx, who), count?(ctx), alert?(ctx) }
//              any folder may add a tab to any kind (e.g. a tools tab on 'project'); the detail page renders
//              them with <DetailTabs kind base ctx /> in `order`
//   redirects  old address → new address ({ from: 'data/:id', to: '/knowledge/:id/overview' }), params carried over
//
// Adding a folder is enough (import.meta.glob). Files under src/shared/* and this file belong to the shell owner.
import type { ReactNode } from 'react'
import type { RouteObject } from 'react-router-dom'
import type { Who } from '../shared/role'

export type ObjectKind = 'hub' | 'agent' | 'skill' | 'knowledge' | 'project' | 'admin'

export interface TabDef<C = any> {
  kind: ObjectKind
  id: string
  label: string
  order?: number
  render: (ctx: C) => ReactNode
  visible?: (ctx: C, who: Who) => boolean
  count?: (ctx: C) => number | null | undefined
  alert?: (ctx: C) => boolean
}

export interface Redirect { from: string; to: string }

export interface ObjectModule {
  id: string
  routes?: RouteObject[]
  tabs?: TabDef[]
  redirects?: Redirect[]
}

export function defineObject(m: ObjectModule): ObjectModule {
  return m
}

