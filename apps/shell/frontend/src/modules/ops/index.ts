import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { AuditPage, CostsPage } from './OpsPages'

export const routes = [{ path: 'ops/costs', element: h(CostsPage) }, { path: 'ops/audit', element: h(AuditPage) }]
export const navItems: NavItem[] = [
  { group: 'ops', label: '비용', path: '/ops/costs', order: 3, role: 'builder' },
  { group: 'ops', label: '감사', path: '/ops/audit', order: 4 },
]
