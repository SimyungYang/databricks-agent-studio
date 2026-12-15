import { createElement as h } from 'react'
import { Navigate } from 'react-router-dom'
import type { NavItem } from '../registry'
import { Approvals, ProjectDetail, ProjectNew, Projects, TraceDetail, Turns } from './ConsolePages'

export const routes = [
  { path: 'console', element: h(Navigate, { to: '/console/projects', replace: true }) },
  { path: 'console/projects', element: h(Projects) },
  { path: 'console/projects/new', element: h(ProjectNew) },
  { path: 'console/projects/:projectKey', element: h(ProjectDetail) },
  { path: 'console/approvals', element: h(Approvals) },
  { path: 'console/agents/:agentId/turns', element: h(Turns) },
  { path: 'console/traces/:traceId', element: h(TraceDetail) },
]

export const navItems: NavItem[] = [
  { group: 'ops', label: '과제', path: '/console/projects', order: 1 },
  { group: 'ops', label: '과제 승인함', path: '/console/approvals', order: 2, role: 'admin' },
]
