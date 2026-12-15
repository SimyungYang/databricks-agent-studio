import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { ApprovalsPage } from './ApprovalsPage'

export const routes = [{ path: 'parts/approvals', element: h(ApprovalsPage) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '사람 승인', path: '/parts/approvals', order: 70, role: 'any' }]
