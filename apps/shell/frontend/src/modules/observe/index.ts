import { createElement as h } from 'react'
import { Navigate } from 'react-router-dom'
import type { NavItem } from '../registry'
import { SessionPage, Sessions, TracePage, Traces, Usage } from './ObservePages'

export const routes = [
  { path: 'observe', element: h(Navigate, { to: '/observe/traces', replace: true }) },
  { path: 'observe/traces', element: h(Traces) },
  { path: 'observe/traces/:traceId', element: h(TracePage) },
  { path: 'observe/sessions', element: h(Sessions) },
  { path: 'observe/sessions/:sessionId', element: h(SessionPage) },
  { path: 'observe/usage', element: h(Usage) },
]

export const navItems: NavItem[] = [{ group: 'parts', label: '관측', path: '/observe', order: 95, role: 'builder' }]
