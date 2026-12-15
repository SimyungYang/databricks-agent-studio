// Collects every src/objects/<object>/index.ts (see define.ts for the contract). Shell-owned.
import type { RouteObject } from 'react-router-dom'
import type { ObjectKind, ObjectModule, Redirect, TabDef } from './define'

export type { ObjectKind, ObjectModule, Redirect, TabDef } from './define'
export { defineObject } from './define'

const found = import.meta.glob<{ default: ObjectModule }>('./*/index.ts', { eager: true })

export const OBJECTS: ObjectModule[] = Object.values(found)
  .map((m) => m.default)
  .filter(Boolean)
  .sort((a, b) => a.id.localeCompare(b.id))

export const OBJECT_ROUTES: RouteObject[] = OBJECTS.flatMap((o) => o.routes || [])
export const OBJECT_REDIRECTS: Redirect[] = OBJECTS.flatMap((o) => o.redirects || [])
const TABS: TabDef[] = OBJECTS.flatMap((o) => o.tabs || [])

export function tabsFor<C = any>(kind: ObjectKind, all: TabDef[] = TABS): TabDef<C>[] {
  return all.filter((t) => t.kind === kind).sort((a, b) => (a.order ?? 100) - (b.order ?? 100)) as TabDef<C>[]
}

/** First path segment claimed by object routes ('skills/:id' → 'skills'). */
export function claimedTops(routes: RouteObject[] = OBJECT_ROUTES): Set<string> {
  return new Set(routes.map((r) => (r.path || '').split('/')[0]).filter(Boolean))
}
