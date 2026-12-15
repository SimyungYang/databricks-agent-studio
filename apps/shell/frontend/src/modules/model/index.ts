import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { ModelPage } from './ModelPage'

export const routes = [{ path: 'parts/model', element: h(ModelPage) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '모델', path: '/parts/model', order: 10, role: 'builder' }]
