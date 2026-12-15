// 내 메뉴 — 내 기억 · 외부 서비스 계정 연결 (spec 4.3 전역 헤더)
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { MyAccounts, MyMemory } from './MePages'

export default defineObject({
  id: 'me',
  routes: [
    { path: 'me/memory', element: h(MyMemory) },
    { path: 'me/accounts', element: h(MyAccounts) },
  ],
})
