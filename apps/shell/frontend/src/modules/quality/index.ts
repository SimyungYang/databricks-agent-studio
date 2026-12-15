import { createElement as h } from 'react'
import { Navigate } from 'react-router-dom'
import type { NavItem } from '../registry'
import { Compare, EvalDetail, QualityAgent, QualityHome, StepDataset, StepEvals, StepFix, StepIssues, StepMonitor, StepScorers,
  StepTrace } from './QualityPages'

export const routes = [
  { path: 'quality', element: h(QualityHome) },
  {
    path: 'quality/:agentId', element: h(QualityAgent), children: [
      { index: true, element: h(Navigate, { to: 'issues', replace: true }) },
      { path: 'trace', element: h(StepTrace) },
      { path: 'issues', element: h(StepIssues) },
      { path: 'dataset', element: h(StepDataset) },
      { path: 'scorers', element: h(StepScorers) },
      { path: 'fix', element: h(StepFix) },
      { path: 'evals', element: h(StepEvals) },
      { path: 'evals/:evalId', element: h(EvalDetail) },
      { path: 'compare', element: h(Compare) },
      { path: 'monitor', element: h(StepMonitor) },
    ],
  },
]

export const navItems: NavItem[] = [{ group: 'parts', label: '평가 · 품질', path: '/quality', order: 100, role: 'builder' }]
