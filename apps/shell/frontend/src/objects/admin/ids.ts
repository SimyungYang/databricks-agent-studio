// 관리 콘솔 화면 id — 셸 adminNav 의 id 가 모두 여기 있어야 함(projects.test.ts 가 확인).
// 목업 id(api · coding · official · assistant · channels · retention · dash · alerts · menu 등 아직 없는 것)는 셸 준비 화면.
export const ADMIN_PAGE_IDS = ['overview', 'projects', 'users', 'groups', 'models', 'coding', 'runtime', 'profiles', 'engines',
  'templates', 'stdskills', 'skills', 'tools', 'connectors', 'policy', 'approvals', 'approval-rules', 'audit', 'cost', 'deploy',
  'quality', 'memory', 'settings', 'notice', 'announcements', 'previews', 'api']

/** 하위 주소(목록 → 상세 · 탭)가 있는 화면 */
export const NESTED = ['users', 'groups', 'models', 'approvals', 'approval-rules', 'settings', 'notice', 'announcements', 'policy', 'runtime', 'api', 'audit']
