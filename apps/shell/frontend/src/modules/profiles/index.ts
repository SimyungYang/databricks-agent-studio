import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { ProfilesPage } from './ProfilesPage'

export const routes = [{ path: 'parts/harness-profiles', element: h(ProfilesPage) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '하네스 프로필', path: '/parts/harness-profiles', order: 60, role: 'any' }]
