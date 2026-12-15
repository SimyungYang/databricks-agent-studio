import { createElement as h } from 'react'
import { Navigate } from 'react-router-dom'
import type { NavItem } from '../registry'
import { AgentWorkspace, BuildStart, Playground, PublishWizard, TemplateGallery, Versions } from './BuildPages'
import { SpecForm } from './SpecForm'
import { CodeStart } from './AuthoringPages'

export const routes = [
  { path: 'build', element: h(BuildStart) },
  { path: 'build/new', element: h(TemplateGallery) },
  { path: 'build/code', element: h(CodeStart) },
  {
    path: 'build/agents/:agentId', element: h(AgentWorkspace), children: [
      { index: true, element: h(Navigate, { to: 'spec', replace: true }) },
      { path: 'spec', element: h(SpecForm) },
      { path: 'playground', element: h(Playground) },
      { path: 'versions', element: h(Versions) },
      { path: 'publish', element: h(PublishWizard) },
    ],
  },
]

export const navItems: NavItem[] = [
  { group: 'build', label: '에이전트', path: '/build', order: 1, role: 'builder', end: true },
  { group: 'build', label: '템플릿', path: '/build/new', order: 2, role: 'builder' },
]
