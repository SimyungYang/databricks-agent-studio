// 게시 · 공유 · 사용량 탭 (트랙 D) — /api/release 게시 요청 · 허브 공식 · 에이전트 앱 상태. Pure helpers are unit-tested.
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'

export type Scope = 'private' | 'team' | 'official'
export interface Check { id: string; label: string; detail: string; ok: boolean }
export interface PubReq {
  id: string; agent_id: string; project_key: string; kind: 'publish' | 'official'; version_id?: string | null; semver?: string | null
  requester: string; memo?: string | null; status: 'pending_owner' | 'pending_admin' | 'approved' | 'rejected' | 'cancelled'
  status_label: string; checks: Check[]; meta: Record<string, any>; owner_by?: string | null; owner_at?: string | null
  admin_by?: string | null; admin_at?: string | null; decided_by?: string | null; decided_at?: string | null; comment?: string | null
  job_run_id?: string | null; created_at: string; block?: string | null; can_cancel?: boolean; self_approve?: boolean
  job?: { id: string; state: string; run_id?: number | null; error?: string | null; run_url?: string | null } | null
}
export interface AppState {
  name: string; url?: string | null; state: 'ready' | 'waking' | 'stopped' | 'error' | 'unknown'; down: boolean; detail?: string | null
  size?: string | null; instances?: number | null; sp_name?: string | null; sp_client_id?: string | null; scopes?: string[]
  deployment?: { id: string; state?: string; created_at?: string } | null; links?: { app: string; logs: string }
}
export interface Official { agent_id: string; status: string; team: string; contact?: string | null; since?: string; until?: string | null; approved_by?: string | null }
export interface PublishState {
  agent_id: string; project_key: string; scope: Scope
  published: { version_id: string; semver: string; at?: string; compiled: { app_name?: string; app_url?: string; runtime_kind?: string; experiment_id?: string } } | null
  official: Official | null; open_publish: PubReq | null; open_official: PubReq | null; requests: PubReq[]
  criteria: Record<string, any>; checks: Check[]; score: number | null; gate: any; approver: string; my_role: string[]
  can: { request_publish: string | null; request_official: string | null; retire_official: string | null }
  app: AppState | null; app_acl: { group_name?: string; user_name?: string; service_principal_name?: string; levels: string[] }[]
}

export function usePublishState(id: string) {
  return useQuery({
    queryKey: ['release', 'state', id], queryFn: () => api<PublishState>(`/api/release/agents/${id}/publish-state`), enabled: !!id, retry: 0,
    refetchInterval: (q) => {
      const d = q.state.data as PublishState | undefined
      return d?.requests?.some((r) => r.job && ['queued', 'running'].includes(r.job.state)) ? 8000 : false
    },
  })
}

export const SCOPE_LABEL: Record<Scope, string> = { private: '나만', team: '과제 · 팀', official: '허브 공식' }
export const SCOPE_STEPS: [Scope, string, string][] = [
  ['private', '나만', '초안 · 시험용'], ['team', '과제 · 팀', '과제 그룹이 함께 씀'], ['official', '허브 공식', '기준 점검 + 승인'],
]

/** 공식 승인 단계 (목업 OFF_STEPS): 점검 → 과제 오너 → 관리자 → 공식 배지. Returns [label, state, sub] per step. */
export function officialSteps(r: PubReq | null, isOfficial: boolean): [string, 'ok' | 'warn' | 'todo', string][] {
  const done = isOfficial || r?.status === 'approved'
  const st = r?.status
  const okN = (r?.checks || []).filter((c) => c.ok).length
  return [
    ['공식 기준 자동 점검', r || done ? 'ok' : 'todo', r ? `${okN}/${r.checks.length} 통과${r.semver ? ` · ${r.semver}` : ''}` : done ? '통과' : '대기'],
    ['과제 오너 승인', done || st === 'pending_admin' ? 'ok' : st === 'pending_owner' ? 'warn' : 'todo',
      r?.owner_by ? `${r.owner_by}` : st === 'pending_owner' ? '승인 대기' : done ? '승인됨' : '대기'],
    ['관리자 승인', done ? 'ok' : st === 'pending_admin' ? 'warn' : 'todo', r?.admin_by ? `${r.admin_by}` : st === 'pending_admin' ? '승인 대기' : done ? '승인됨' : '대기'],
    ['허브에 공식 배지', done ? 'ok' : 'todo', done ? '허브에 보임' : '대기'],
  ]
}

/** 배포 상태 한 줄: 진행 중 Job → 그 상태, 없으면 앱 상태. */
export function deployLine(s: PublishState | undefined): { label: string; tone: 'ok' | 'warn' | 'err' | 'info' | 'plain' } {
  const job = s?.requests?.find((r) => r.job)?.job
  if (job && ['queued', 'running'].includes(job.state)) return { label: '배포 중', tone: 'info' }
  if (!s?.published) return job?.state === 'failed' ? { label: '배포 실패', tone: 'err' } : { label: '게시 전', tone: 'plain' }
  const a = s.app
  if (!a) return { label: '공용 실행 서버', tone: 'plain' }
  return a.state === 'ready' ? { label: '실행 중', tone: 'ok' } : a.state === 'waking' ? { label: '시작 중', tone: 'info' }
    : a.state === 'stopped' ? { label: '중지됨', tone: 'warn' } : a.state === 'error' ? { label: '오류', tone: 'err' } : { label: '상태 모름', tone: 'plain' }
}

/** 버전 줄 동작 (목업 Publish act): 열린 요청이면 승인 · 취소, 새 버전이면 게시 요청, 지난 버전이면 다시 게시 요청. */
export function versionAction(v: { id: string; status: string }, i: number, s: PublishState | undefined):
  'request' | 'open' | 'revert' | null {
  if (!s) return null
  if (s.open_publish && s.open_publish.version_id === v.id) return 'open'
  if (v.status === 'published' || v.status === 'publishing') return null
  if (i === 0 && ['validated', 'draft', 'failed'].includes(v.status)) return s.open_publish ? null : 'request'
  if (v.status === 'superseded') return s.open_publish ? null : 'revert'
  return null
}

export const SCOPE_TEXT: Record<string, string> = {
  sql: 'SQL 웨어하우스로 표 · 지표 조회', 'ai-gateway': '과제 모델 서비스 호출', 'serving.serving-endpoints': '모델 서빙 엔드포인트 호출',
  'vectorsearch.vector-search-indexes': '문서 검색 색인 조회', 'mcp.functions': 'UC 함수 도구 실행 (함수 MCP)', genie: 'Genie 에이전트 데이터 질문',
  'catalog.connections': 'UC 연결로 외부 API 호출', 'files.files': '볼륨 파일 읽기 · 쓰기', 'dashboards.genie': 'Genie 에이전트 데이터 질문',
}

/** 요약 숫자 = 대화 기록 표와 같은 원본(UC 트레이스 표 / MLflow 실험, 최근 7일 · 100건) — 화면 사이 숫자가 같게. */
export function usageOf(items: any[], total: number) {
  const by = new Map<string, number>()
  for (const x of items) { if (x.time_ms) { const k = new Date(x.time_ms).toISOString().slice(0, 10); by.set(k, (by.get(k) || 0) + 1) } }
  const ms = items.map((x) => x.ms).filter((v) => typeof v === 'number')
  return {
    traces: total || items.length, sessions: new Set(items.map((x) => x.session).filter(Boolean)).size, users: new Set(items.map((x) => x.user).filter(Boolean)).size,
    up: items.filter((x) => x.feedback === true).length, down: items.filter((x) => x.feedback === false).length,
    avg_ms: ms.length ? ms.reduce((a, b) => a + b, 0) / ms.length : null, truncated: total > items.length,
    by_day: [...by.entries()].sort().map(([day, traces]) => ({ day, traces })),
  }
}
