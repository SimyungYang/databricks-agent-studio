// Extension rule (frontend): every `src/modules/<name>/index.ts` exports
//   routes:   RouteObject[]   — paths relative to the app root (e.g. 'skills', 'skills/:id')
//   navItems: NavItem[]       — sidebar entries (group · label · path · order · who can see it)
// Adding a module folder is enough: this file collects them with import.meta.glob (no edits needed here).
import type { RouteObject } from 'react-router-dom'

export type NavGroup = 'hub' | 'build' | 'parts' | 'ops'
export type NavRole = 'any' | 'builder' | 'admin'

export interface NavItem {
  group: NavGroup
  label: string
  path: string
  order?: number
  role?: NavRole // default 'any'
  end?: boolean // exact-match highlighting
}

export interface ShellModule {
  routes?: RouteObject[]
  navItems?: NavItem[]
}

export const NAV_GROUPS: { id: NavGroup; label: string }[] = [
  { id: 'hub', label: '허브' },
  { id: 'build', label: '만들기' },
  { id: 'parts', label: '하네스 부품' },
  { id: 'ops', label: '운영' },
]

const found = import.meta.glob<ShellModule>('./*/index.ts', { eager: true })

export const MODULES: { name: string; mod: ShellModule }[] = Object.entries(found)
  .map(([path, mod]) => ({ name: path.split('/')[1], mod }))
  .sort((a, b) => a.name.localeCompare(b.name))

export const ROUTES: RouteObject[] = MODULES.flatMap((m) => m.mod.routes || [])

export const NAV_ITEMS: NavItem[] = MODULES.flatMap((m) => m.mod.navItems || [])
  .sort((a, b) => (a.order ?? 100) - (b.order ?? 100) || a.label.localeCompare(b.label))

export function visibleItems(items: NavItem[], who: { isAdmin: boolean; isBuilder: boolean }): NavItem[] {
  return items.filter((i) => {
    const r = i.role || 'any'
    return r === 'any' || (r === 'builder' && (who.isBuilder || who.isAdmin)) || (r === 'admin' && who.isAdmin)
  })
}
