import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { SubagentsPage } from './SubagentsPage'

export const routes = [{ path: 'parts/subagents', element: h(SubagentsPage) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '하위 에이전트', path: '/parts/subagents', order: 55, role: 'builder' }]
