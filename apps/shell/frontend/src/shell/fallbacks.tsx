// Interim screens for 1층 menus whose object folder is not shipped yet (src/objects/<id>/ absent):
// the v1 page opens at the NEW address inside the v2 frame. An object folder that claims the same top path
// replaces these automatically (App.tsx filters by claimedTops).
import { lazy, Suspense, type ComponentType } from 'react'
import { Navigate, type RouteObject } from 'react-router-dom'
import { EmptyState, Loading } from '../shared/kit'

function L<T extends Record<string, any>>(load: () => Promise<T>, name: keyof T) {
  const C = lazy(async () => ({ default: (await load())[name] as ComponentType }))
  return (
    <div className="page legacy">
      <Suspense fallback={<Loading />}><C /></Suspense>
    </div>
  )
}

const skills = () => import('../modules/skills/SkillsLibrary')
const skillNew = () => import('../modules/skills/SkillNew')
const skillDetail = () => import('../modules/skills/SkillDetail')
const data = () => import('../modules/data/DataPage')
const wiz = () => import('../modules/data/Wizards')
const other = () => import('../modules/data/Other')
const consoleP = () => import('../modules/console/ConsolePages')

const interim = () => import('./Interim')
const DashboardLazy = lazy(async () => ({ default: (await interim()).DashboardInterim }))
function InterimDashboard() {
  return <Suspense fallback={<Loading />}><DashboardLazy /></Suspense>
}

function Pending({ title }: { title: string }) {
  return <div className="page"><h1 className="page-title mb16">{title}</h1><EmptyState title="이 관리 화면은 곧 열립니다">관리 담당 화면이 배포되면 여기에 나타납니다.</EmptyState></div>
}

function inner<T extends Record<string, any>>(load: () => Promise<T>, name: keyof T, title: string) {
  const C = lazy(async () => ({ default: (await load())[name] as ComponentType }))
  return <div className="page legacy"><h1 className="page-title mb16">{title}</h1><Suspense fallback={<Loading />}><C /></Suspense></div>
}

export const FALLBACKS: Record<string, RouteObject[]> = {
  dashboard: [
    { path: 'dashboard', element: <InterimDashboard /> },
    { path: 'dashboard/*', element: <InterimDashboard /> },
  ],
  connections: [
    { path: 'connections', element: L(() => import('../modules/tools/ToolsCatalog'), 'ToolsCatalog') },
    { path: 'connections/*', element: L(() => import('../modules/tools/ToolsCatalog'), 'ToolsCatalog') },
  ],
  skills: [
    { path: 'skills', element: L(skills, 'SkillsLibrary') },
    { path: 'skills/new', element: L(skillNew, 'SkillNew') },
    { path: 'skills/:id', element: L(skillDetail, 'SkillDetail') },
    { path: 'skills/:id/:tab', element: L(skillDetail, 'SkillDetail') },
  ],
  knowledge: [
    { path: 'knowledge', element: L(data, 'DataHome') },
    { path: 'knowledge/new', element: L(data, 'DataHome') },
    { path: 'knowledge/new/table', element: L(wiz, 'GenieWizard') },
    { path: 'knowledge/new/docs', element: L(wiz, 'DocsWizard') },
    { path: 'knowledge/new/terms', element: L(other, 'TermsForm') },
    { path: 'knowledge/new/external', element: L(other, 'ExternalPage') },
    { path: 'knowledge/:id', element: L(data, 'ConnectionDetail') },
    { path: 'knowledge/:id/:tab', element: L(data, 'ConnectionDetail') },
  ],
  projects: [
    { path: 'projects', element: L(consoleP, 'Projects') },
    { path: 'projects/new', element: L(consoleP, 'ProjectNew') },
    { path: 'projects/:projectKey', element: L(consoleP, 'ProjectDetail') },
    { path: 'projects/:projectKey/:tab', element: L(consoleP, 'ProjectDetail') },
  ],
  admin: [
    { path: 'admin', element: <Navigate to="/admin/overview" replace /> },
    { path: 'admin/overview', element: inner(consoleP, 'Approvals', '개요') },
    { path: 'admin/projects', element: inner(consoleP, 'Approvals', '과제 승인') },
    { path: 'admin/users', element: <Pending title="사용자" /> },
    { path: 'admin/groups', element: inner(() => import('../modules/policy/AccessPage'), 'AccessPage', '그룹') },
    { path: 'admin/policy', element: inner(() => import('../modules/policy/PolicyPage'), 'PolicyPage', '정책') },
    { path: 'admin/models', element: inner(() => import('../modules/model/ModelPage'), 'ModelPage', '모델 서비스') },
    { path: 'admin/runtime', element: inner(() => import('../modules/runtime/RuntimePage'), 'RuntimePage', '실행 서버') },
    { path: 'admin/profiles', element: inner(() => import('../modules/profiles/ProfilesPage'), 'ProfilesPage', '하네스 프로필') },
    { path: 'admin/tools', element: inner(() => import('../modules/tools/ToolsCatalog'), 'ToolsCatalog', '도구 카탈로그') },
    { path: 'admin/connectors', element: inner(other, 'ExternalPage', '커넥터 승인') },
    { path: 'admin/memory', element: inner(() => import('../modules/memory/MemoryPage'), 'MemoryHome', '기억 저장소') },
    { path: 'admin/cost', element: inner(() => import('../modules/ops/OpsPages'), 'CostsPage', '비용') },
    { path: 'admin/audit', element: inner(() => import('../modules/ops/OpsPages'), 'AuditPage', '감사') },
    { path: 'admin/deploy', element: inner(() => import('../modules/release/DeployPage'), 'DeployPage', '배포') },
    { path: 'admin/settings', element: <Pending title="플랫폼 설정" /> },
    { path: 'admin/standards', element: <Navigate to="/admin/profiles" replace /> },
  ],
}
