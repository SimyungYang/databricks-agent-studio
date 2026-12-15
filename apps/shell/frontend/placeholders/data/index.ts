// Owned by the data · memory agent — placeholder until data connections land.
import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { DataHome } from './DataPage'

export const routes = [{ path: 'data', element: h(DataHome) }, { path: 'data/*', element: h(DataHome) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '데이터 연결', path: '/data', order: 50, role: 'builder' }]
