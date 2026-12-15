// Tools module — catalog · external tool registration · function tools · per-agent allowlist · usage.
import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { Allowlist } from './Allowlist'
import { ExternalMcp } from './ExternalMcp'
import { FunctionNew } from './FunctionNew'
import { ToolsCatalog } from './ToolsCatalog'

export const routes = [
  { path: 'tools', element: h(ToolsCatalog) },
  { path: 'tools/external', element: h(ExternalMcp) },
  { path: 'tools/functions/new', element: h(FunctionNew) },
  { path: 'tools/allowlist', element: h(Allowlist) },
]
export const navItems: NavItem[] = [{ group: 'parts', label: '도구', path: '/tools', order: 31, role: 'builder' }]
