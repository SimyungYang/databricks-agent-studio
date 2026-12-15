// Memory module — my memory (view · delete), per-agent memory settings, stores · rules · retention (admin).
import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { MemoryHome } from './MemoryPage'

export const routes = [{ path: 'memory', element: h(MemoryHome) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '기억', path: '/memory', order: 85 }]
