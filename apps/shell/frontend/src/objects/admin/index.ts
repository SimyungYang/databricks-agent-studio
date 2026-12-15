// 관리 콘솔 화면 등록 (T190H). 왼쪽 관리 메뉴는 셸(src/shell/adminNav.ts, 트랙 A)이 그리고, 여기서는 'admin/<id>' 화면만.
// id 는 목업 관리 콘솔 묶음(index.html AdminConsole groups) 그대로 + 옛 메뉴 id(announcements · approval-rules · skills …)도 같은 화면.
import { createElement as h, type ComponentType } from 'react'
import { Navigate } from 'react-router-dom'
import { defineObject } from '../define'
import * as A from './AdminPages'
import * as M from './MorePages'
import { AdminPolicyRoot } from './PolicyPage'
import { AdminEnginesV2 } from './Engines'
import { AdminGroups, AdminUsers } from './People'
import { AdminModels } from './Models'
import { AdminApps } from './Apps'
import { AdminAudit } from './Audit'
import { ConfigMenu, DefaultsPage } from './Config'
import { AdminCost } from './Cost'
import { AdminServicePrincipals, ApprovalsRoot } from './Governance'
import { AdminCoding, AdminPreviews, AdminTemplatesV3 } from './Platform'
import { ProjectAdmin } from '../projects/AdminApprovals'
import { ADMIN_PAGE_IDS, NESTED } from './ids'

const notice = (base: string) => () => h(ConfigMenu, { kind: 'notice', base })
const rules = (base: string) => () => h(ApprovalsRoot, { base })

const PAGES: Record<string, ComponentType> = {
  // 과제 승인 화면 = 트랙 B (objects/projects/AdminApprovals)
  overview: A.AdminOverview, projects: () => h(ProjectAdmin, {}), users: AdminUsers, groups: AdminGroups,
  models: AdminModels, coding: AdminCoding, runtime: AdminApps, profiles: A.AdminProfiles, engines: AdminEnginesV2,
  templates: AdminTemplatesV3, stdskills: M.AdminSkills, skills: M.AdminSkills, tools: A.AdminTools, connectors: A.AdminConnectors,
  policy: AdminPolicyRoot, approvals: rules('/admin/approvals'), 'approval-rules': rules('/admin/approval-rules'), audit: AdminAudit,
  cost: AdminCost, deploy: A.AdminDeploy, quality: M.AdminQuality, memory: A.AdminMemory,
  settings: () => h(DefaultsPage, { base: '/admin/settings' }), notice: notice('/admin/notice'), announcements: notice('/admin/announcements'),
  previews: AdminPreviews, api: AdminServicePrincipals,
}
// element per route is created lazily so an import cycle (kit → registry → objects) never sees an undefined page
function AdminPage({ id }: { id: string }) {
  return h(PAGES[id])
}

export default defineObject({
  id: 'admin',
  routes: [
    { path: 'admin', element: h(Navigate, { to: '/admin/overview', replace: true }) },
    ...ADMIN_PAGE_IDS.flatMap((id) => [
      { path: `admin/${id}`, element: h(AdminPage, { id }) },
      ...(NESTED.includes(id) ? [{ path: `admin/${id}/*`, element: h(AdminPage, { id }) }] : []),
    ]),
  ],
})
