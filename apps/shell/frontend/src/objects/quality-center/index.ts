// 시험 센터(여러 에이전트 · 버전 비교, 가상 사용자 시험, 지침 자동 개선, A/B) + 품질 · 운영 › 현황 대시보드.
// 1층 메뉴 자리는 메뉴 담당(nav)이 둡니다 — 현황 대시보드 = /dashboard/usage.
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { DashboardPage } from './DashboardPage'
import { QualityCenterPage } from './QualityCenterPage'

export default defineObject({
  id: 'quality-center',
  routes: [
    { path: 'quality-center', element: h(QualityCenterPage) },
    { path: 'dashboard', element: h(DashboardPage) },
    { path: 'dashboard/:tab', element: h(DashboardPage) },
  ],
})
