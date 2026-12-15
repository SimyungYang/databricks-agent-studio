// 코딩 에이전트 · 코드 옮기기 (트랙 K, T190K)
//   과제 상세 탭 '코딩 에이전트' (kind 'project', id 'coding') — 허용 에이전트 · 권한 점검 · ug 명령 · 사용량
//   화면 'create/code/migrate' — 코드로 만들기 › 기존 코드 옮기기 (LLM 마이그레이션)
//   관리 콘솔 내용은 <AdminCodingPanel /> 만 내보냄 (화면 · 메뉴 = 트랙 H · A)
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { CodeMigratePage } from './CodeMigrate'
import { ProjectCodingTab } from './ProjectCodingTab'

export { AdminCodingPanel } from './AdminCoding'
export { CodeMigrate } from './CodeMigrate'

export default defineObject({
  id: 'coding',
  routes: [{ path: 'create/code/migrate', element: h(CodeMigratePage) }],
  tabs: [{
    kind: 'project', id: 'coding', label: '코딩 에이전트', order: 62,
    render: (c: any) => h(ProjectCodingTab, { c }),
    visible: (c: any, who) => c.d.project.status === 'active' && (who.builderOf(c.key) || who.ownerOf(c.key) || who.isAdmin),
  }],
})
