// 플레이그라운드 — 모델 · 도구 · MCP 시험, 모델 나란히 비교, 코드 받기 (ui-plan-v2 5.16). 1층 메뉴는 셸(nav.ts)이 둡니다.
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { PlaygroundPage } from './PlaygroundPage'

export default defineObject({
  id: 'playground',
  routes: [
    { path: 'playground', element: h(PlaygroundPage) },
  ],
  redirects: [{ from: 'playground/:mode', to: '/playground' }],
})
