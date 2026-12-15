// 새 에이전트 (T190C) — 입구 하나(#/new) · 템플릿 · 스킬 · 하나의 구성 화면 · 코드로 만들기(기존 코드 옮기기는 트랙 K 의 /create/code/migrate).
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { NewCode } from './NewCode'
import { NewBuild, NewSkill, NewStart, NewTemplate } from './NewPages'

export default defineObject({
  id: 'create',
  routes: [
    { path: 'new', element: h(NewStart) },
    { path: 'new/template', element: h(NewTemplate) },
    { path: 'new/templates', element: h(NewTemplate) },
    { path: 'new/skill', element: h(NewSkill) },
    { path: 'new/build', element: h(NewBuild) },
    { path: 'new/code', element: h(NewCode) },
  ],
  redirects: [
    { from: 'create', to: '/new' },
    { from: 'create/nocode', to: '/new/template' },
    { from: 'create/skill', to: '/new/skill' },
    { from: 'templates', to: '/new/template' },
  ],
})
