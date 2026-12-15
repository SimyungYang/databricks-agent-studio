// 홈 — 큰 입력창(말로 · 스킬로 · 템플릿) · 내 할 일 · 내 에이전트 상태 · 최근 대화 · 허브 추천 (spec 5.1)
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { HomePage } from './HomePage'

export default defineObject({ id: 'home', routes: [{ path: 'home', element: h(HomePage) }] })
