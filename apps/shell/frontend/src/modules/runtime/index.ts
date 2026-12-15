import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { RuntimePage } from './RuntimePage'

export const routes = [{ path: 'parts/runtime', element: h(RuntimePage) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '실행 서버', path: '/parts/runtime', order: 90, role: 'any' }]
