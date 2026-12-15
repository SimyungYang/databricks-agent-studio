// 작업 공간(Spec 도구 kind "sandbox") — 구성 탭 켜기 · 끄기와 미리보기 서랍의 순수 규칙. 화면은 WorkspaceDrawer.tsx.
// 실행은 Databricks Sandbox(system.ai.sandbox), 파일은 과제 볼륨의 대화별 폴더(harness.workspace_runtime).

/** 플레이그라운드 "에이전트로 저장"(backend playground.WORKSPACE_TOOL)과 같은 도구 한 줄. R06 이 approval 을 ask 로 바꾼다. */
export const WORKSPACE_TOOL = {
  kind: 'sandbox', id: 'workspace', auth: 'user', risk: 'write', approval: 'none',
  description: '대화마다 격리된 실행 환경 · 파일 폴더(작업 공간)에서 코드 · 셸을 실행하고 파일을 남긴다',
} as const

export function hasWorkspace(spec: any): boolean {
  return (spec?.tools || []).some((t: any) => t?.kind === 'sandbox')
}

/** 초안 전체(draft_spec)를 받아 작업 공간 도구를 켜거나 끈 사본. 다른 도구 · 순서는 그대로. */
export function withWorkspace(draft: any, on: boolean): any {
  const next = JSON.parse(JSON.stringify(draft || {}))
  next.spec = next.spec || {}
  const tools: any[] = (next.spec.tools || []).filter((t: any) => t?.kind !== 'sandbox')
  next.spec.tools = on ? [...tools, { ...WORKSPACE_TOOL }] : tools
  return next
}

/** 서랍을 열 수 있는 대화 id — 셸 작업 공간 API 의 형식(^[A-Za-z0-9_-]{4,80}$)과 같아야 같은 폴더를 읽는다. */
export function drawerSession(sessionId: string | null | undefined): string | null {
  return sessionId && /^[A-Za-z0-9_-]{4,80}$/.test(sessionId) ? sessionId : null
}
