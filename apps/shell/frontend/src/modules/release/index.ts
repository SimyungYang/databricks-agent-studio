import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { DeployPage } from './DeployPage'
import { PublishPage } from './ReleasePage'

export const routes = [
  { path: 'parts/release', element: h(PublishPage) },
  { path: 'parts/publish', element: h(PublishPage) },
  { path: 'parts/deploy', element: h(DeployPage) },
]
export const navItems: NavItem[] = [
  { group: 'parts', label: '게시', path: '/parts/publish', order: 120, role: 'builder' },
  { group: 'parts', label: '배포', path: '/parts/deploy', order: 125, role: 'builder' },
]
