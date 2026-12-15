import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { AccessPage } from './AccessPage'
import { PolicyPage } from './PolicyPage'

export const routes = [{ path: 'parts/policy', element: h(PolicyPage) }, { path: 'parts/access', element: h(AccessPage) }]
export const navItems: NavItem[] = [
  { group: 'parts', label: '정책', path: '/parts/policy', order: 110, role: 'any' },
  { group: 'parts', label: '권한', path: '/parts/access', order: 115, role: 'any' },
]
