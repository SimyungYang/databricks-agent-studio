// 과제 — 목록 · 등록 신청 · 상세 탭 + 관리 › 과제 승인 하위 주소 (T190B) + 내 과제 관리 (T190B3).
// 'admin/projects' 첫 화면은 관리 콘솔 묶음(H)이 ProjectAdmin 을 씀 — 하위(list · 신청 상세)는 여기서 등록.
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { ProjectAdmin } from './AdminApprovals'
import { MyProjects } from './MyProjects'
import { ProjectDetail, ProjectNew, ProjectsList } from './ProjectsPages'
import { PROJECT_TABS } from './tabs'

export { ProjectAdmin }

export default defineObject({
  id: 'projects',
  routes: [
    { path: 'projects', element: h(ProjectsList) },
    { path: 'projects/new', element: h(ProjectNew) },
    { path: 'projects/:key/:tab?', element: h(ProjectDetail) },
    { path: 'admin/projects/:sub', element: h(ProjectAdmin) },
    { path: 'my-projects/:tab?', element: h(MyProjects) },  // 내 과제 관리 (T190B3 — 메뉴 항목은 트랙 A nav.ts)
  ],
  tabs: PROJECT_TABS,
})
