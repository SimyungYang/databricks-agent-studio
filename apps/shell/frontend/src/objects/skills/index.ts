// 스킬 — 목록(수백 개 기준 · 묶음) · 새 스킬(빈 상태 시작 5갈래) · 상세 탭(내용 · 시험 · 인증 · 버전 · 사용처) (spec 5.10 · 5.11)
// 표준 스킬(앱과 함께 배포된 것)은 id 가 없어 /skills/std/<이름> 으로 엽니다 (읽기 전용 · 복제 가능).
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { SkillDetailPage } from './SkillDetail'
import { SkillImport } from './SkillImport'
import { SkillNew } from './SkillNew'
import { SkillsList } from './SkillsList'
import { SKILL_TABS } from './tabs'

export default defineObject({
  id: 'skills',
  routes: [
    { path: 'skills', element: h(SkillsList) },
    { path: 'skills/new', element: h(SkillNew) },
    { path: 'skills/import', element: h(SkillImport) },
    { path: 'skills/std/:name/:tab?', element: h(SkillDetailPage, { standard: true }) },
    { path: 'skills/:id/:tab?', element: h(SkillDetailPage) },
  ],
  tabs: SKILL_TABS,
})
