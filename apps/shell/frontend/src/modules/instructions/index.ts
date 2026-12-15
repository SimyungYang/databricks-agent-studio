import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { InstructionsPage } from './InstructionsPage'

export const routes = [{ path: 'parts/instructions', element: h(InstructionsPage) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '지침', path: '/parts/instructions', order: 20, role: 'builder' }]
