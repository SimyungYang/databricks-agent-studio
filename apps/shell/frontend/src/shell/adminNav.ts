// 관리 콘솔 왼쪽 메뉴 — 목업 AdminConsole groups 그대로 (T190A). /admin/* 에 들어가면 셸이 일반 메뉴 대신 이 목록을 그린다.
// 화면은 src/objects/admin/ (H · 과제 승인은 B)이 'admin/<id>' 경로로 등록한다 — id = 경로 칸.
// ADMIN_NAV = 화면이 등록된 항목, ADMIN_NAV_SOON = 아직 화면이 없는 항목(셸 준비 화면 · Databricks 바로 가기).
// SOON 항목도 같은 id 로 화면이 등록되면 경로가 이겨 그 화면이 열린다 — 목록 정리는 통합 때 A.
import type { IconName } from '../shared/kit'

export interface AdminEntry {
  id: string
  label: string
  icon: IconName
  group: string
  /** 목업 키가 경로 id 와 다를 때 (stdskills → skills …) */
  key?: string
  /** 메뉴 숫자 = 작업함 처리할 것 중 이 종류 수 */
  countKind?: string
  /** 준비 화면에서 여는 Databricks 화면 (워크스페이스 주소 뒤 경로) */
  native?: { label: string; path: string }
  soon?: boolean
}

const G = { ppl: '과제 · 사람', run: '실행 기반', cat: '카탈로그', gov: '거버넌스', ops: '운영', set: '플랫폼 설정' }

/** 목업 순서 그대로 — 화면 있음 · 준비 중 섞여 있음 */
export const ADMIN_MENU: AdminEntry[] = [
  { id: 'overview', label: '개요', icon: 'home', group: '' },
  { id: 'projects', label: '과제 승인', icon: 'project', group: G.ppl, countKind: 'project_register' },
  { id: 'users', label: '사용자', icon: 'user', group: G.ppl },
  { id: 'groups', label: '그룹', icon: 'users', group: G.ppl },
  { id: 'api', label: '서비스 주체 · API', icon: 'key', group: G.ppl, native: { label: '서비스 주체 관리', path: '/settings/workspace/identity-and-access/service-principals' } },
  { id: 'models', label: '모델 서비스', icon: 'model', group: G.run },
  { id: 'coding', label: '코딩 에이전트', icon: 'code', group: G.run },
  { id: 'runtime', label: '에이전트 앱', icon: 'server', group: G.run },
  { id: 'profiles', label: '하네스 프로필', icon: 'layers', group: G.run },
  { id: 'engines', label: '검색 · 기억 엔진', icon: 'flow', group: G.run },
  { id: 'channels', label: '채널', icon: 'chat', group: G.run, soon: true },
  { id: 'templates', label: '템플릿', icon: 'template', group: G.cat },
  { id: 'stdskills', label: '표준 스킬', icon: 'sparkles', group: G.cat },
  { id: 'tools', label: '도구 카탈로그', icon: 'tool', group: G.cat },
  { id: 'connectors', label: '커넥터 승인', icon: 'plug', group: G.cat, countKind: 'connector_request' },
  { id: 'official', label: '공식 에이전트', icon: 'star', group: G.gov, soon: true, countKind: 'official_publish' },
  { id: 'assistant', label: '비서 기능', icon: 'instructions', group: G.gov, soon: true },
  { id: 'policy', label: '정책', icon: 'shield', group: G.gov },
  { id: 'approvals', label: '승인 규칙', icon: 'approval', group: G.gov },
  { id: 'audit', label: '감사', icon: 'list', group: G.gov },
  { id: 'retention', label: '보존 · 내보내기', icon: 'clock', group: G.gov, soon: true },
  { id: 'cost', label: '비용 · 예산', icon: 'cost', group: G.ops },
  { id: 'dash', label: '현황 대시보드', icon: 'chart', group: G.ops, soon: true, native: { label: 'AI/BI 대시보드', path: '/dashboardsv3' } },
  { id: 'deploy', label: '배포', icon: 'upload', group: G.ops },
  { id: 'alerts', label: '알림', icon: 'bell', group: G.ops, soon: true },
  { id: 'settings', label: '기본값 · 기억', icon: 'settings', group: G.set },
  { id: 'menu', label: '메뉴', icon: 'list', group: G.set, soon: true },
  { id: 'notice', label: '공지', icon: 'doc', group: G.set },
  { id: 'previews', label: '미리 보기 기능', icon: 'eye', group: G.set },
]

export const ADMIN_NAV: AdminEntry[] = ADMIN_MENU.filter((n) => !n.soon)
export const ADMIN_NAV_SOON: AdminEntry[] = ADMIN_MENU.filter((n) => n.soon)
/** 예전 이름 (시험 호환) */
export const ADMIN_NAV_NEXT: AdminEntry[] = []

/** 메뉴에는 없지만 화면이 있는 관리 주소 → 켜 둘 메뉴 (quality → dash 등) */
export const ADMIN_ALIAS: Record<string, string> = { quality: 'dash', memory: 'engines', skills: 'stdskills', 'approval-rules': 'approvals', announcements: 'notice' }

/** 플랫폼 설정 아래 하위 화면 (왼쪽 메뉴에서는 '기본값 · 기억'이 켜짐). */
export const ADMIN_SETTINGS_SUB: { id: string; label: string; to: string }[] = [
  { id: 'general', label: '기본값', to: '/admin/settings' },
  { id: 'menu', label: '메뉴', to: '/admin/menu' },
]

export function isAdminPath(pathname: string): boolean {
  return pathname === '/admin' || pathname.startsWith('/admin/')
}

/** /admin/<id>/… → 켜질 메뉴 id */
export function adminActive(pathname: string): string {
  const id = pathname.split('/')[2] || 'overview'
  return ADMIN_ALIAS[id] || id
}
