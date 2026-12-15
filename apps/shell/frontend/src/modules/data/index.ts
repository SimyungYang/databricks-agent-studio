// Data connection module — catalog · structured (Genie Agent) · metric views · business terms · documents (RAG wizard)
// · search options & comparison · external sources · structured + documents preset.
import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { ConnectionDetail, DataHome } from './DataPage'
import { CombinePage, ExternalPage, MetricViewForm, TermsForm } from './Other'
import { DocsWizard, GenieWizard } from './Wizards'

export const routes = [
  { path: 'data', element: h(DataHome) },
  { path: 'data/new/genie', element: h(GenieWizard) },
  { path: 'data/new/documents', element: h(DocsWizard) },
  { path: 'data/new/metric-view', element: h(MetricViewForm) },
  { path: 'data/new/terms', element: h(TermsForm) },
  { path: 'data/external', element: h(ExternalPage) },
  { path: 'data/combine', element: h(CombinePage) },
  { path: 'data/:id', element: h(ConnectionDetail) },
]
export const navItems: NavItem[] = [{ group: 'parts', label: '데이터 연결', path: '/data', order: 50, role: 'builder' }]
