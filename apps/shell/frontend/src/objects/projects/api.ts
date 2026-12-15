// 과제 흐름 API (T190B) — 백엔드 /api/projects. 신원 판정은 셸 훅(useWho)을 이 파일에서만 다시 내보냄 → 바꿀 곳 한 곳.
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { Tone } from '../../shared/kit'

export { useWho } from '../../shared/role'
export type { Who } from '../../shared/role'

export type ReqState = 'waiting' | 'returned' | 'preparing' | 'done' | 'failed' | 'rejected' | 'canceled'
export type StepState = 'ok' | 'run' | 'wait' | 'fail' | 'todo' | 'no' | 'missing' | 'unknown'

export type Life = 'archived' | 'deleted' | null

/** 과제 종료 · 삭제 요청 (T190B3) — 과제 오너 → 관리자 작업함 → 처리. */
export interface LifeRequest {
  id: string; action: 'archive' | 'delete'; label: string; state: 'waiting' | 'approved' | 'rejected' | 'canceled'; state_label: string
  by?: string; at?: string; why: string; decided_by?: string | null; decided_at?: string | null; comment: string
}
/** 열린 요청 글자 (목업 '종료 요청됨 · 관리자 승인 대기' · '삭제 요청됨 · 관리자 승인 대기'). 없으면 null. */
export function lifeReqWaiting(r?: LifeRequest | null): string | null {
  if (!r || r.state !== 'waiting') return null
  return r.action === 'delete' ? '삭제 요청됨 · 관리자 승인 대기' : '종료 요청됨 · 관리자 승인 대기'
}

export interface ProjectView {
  life?: Life; life_detail?: { by?: string; at?: string; why?: string } | null; life_request?: LifeRequest | null
  key: string; name: string; purpose: string; owner_email: string; created_by: string; created_at: string
  status: string; data_class: string; sens_label: string; dept: string; budget_usd: number | null
  expected_users: string; invite: string[]; approval_values: Record<string, any>
  request: { state: ReqState; label: string; comment?: string | null; decided_by?: string | null; decided_at?: string | null; approval_id?: string; step?: number }
  job?: { id: string; state: string; run_id?: number; error?: string | null } | null
  roles: string[]; can_own: boolean; can_decide?: boolean; agents: number; schema: string
  /** 자기 신청 처리 방식: rule = 단독 관리자 규칙(사유 필수 · 감사 표시) · test = 시험 스위치 · blocked = 다른 관리자 */
  self_approve?: 'rule' | 'test' | 'blocked' | null
  agents_list?: { id: string; name: string; display_name: string; hub_status: string }[]
  log?: { at: string; by: string; action: string; text: string }[]
}

export interface StepItem { id: string; label: string; state: StepState; name?: string; link?: string | null; error?: string }
export interface StepsOut { items: StepItem[]; summary: string; done: number; total: number; status: string; job?: any; source: string }

export const SENS: [string, string, string][] = [
  ['public', '공개', '외부에 공개해도 되는 자료'], ['internal', '사내 한정', '사내 직원이 보는 자료'],
  ['confidential', '대외비', '정해진 사람만 — 문서 권한 필터 필수'], ['restricted', '개인정보 포함', '최소 인원 · 사외 전송 금지'],
]
export const USERS_OPTS = ['100명 이하', '1,000명 이하', '1,000명 넘음']
export const ROLE: Record<string, [string, string]> = {
  owners: ['과제 오너', '게시 승인 · 구성원 · 권한 바꾸기'], developers: ['만드는 사람', '만들기 · 시험 · 게시 요청'], users: ['쓰는 사람', '대화 · 피드백'],
}
export const REQ_TONE: Record<ReqState, Tone> = {
  waiting: 'warn', returned: 'warn', preparing: 'info', done: 'ok', failed: 'err', rejected: 'err', canceled: 'plain',
}
export const STEP_ST: Record<StepState, [Tone, string]> = {
  ok: ['ok', '끝남'], run: ['warn', '만드는 중'], wait: ['plain', '기다림'], fail: ['err', '실패'], todo: ['plain', '승인 뒤 만듦'],
  no: ['plain', '만들지 않음'], missing: ['err', '없음 — 다시 적용 필요'], unknown: ['plain', '확인 못 함'],
}
/** 과제 상태 → 목업 상태 글자 (목록 카드 · 머리 배지). */
export function statusText(p: Pick<ProjectView, 'status' | 'request'> & { life?: Life }): [string, Tone] {
  if (p.life === 'archived') return ['보관됨', 'plain']
  if (p.status === 'active') return ['사용 중', 'ok']
  if (p.request.state === 'waiting') return ['승인 대기', 'warn']
  if (p.request.state === 'returned') return ['보완 요청', 'warn']
  if (p.request.state === 'preparing') return ['준비 중', 'info']
  if (p.request.state === 'failed') return ['준비 실패', 'err']
  if (p.request.state === 'rejected') return ['반려', 'err']
  if (p.request.state === 'canceled') return ['취소', 'plain']
  return [p.request.label, 'plain']
}
export const usd = (v: number | null | undefined, digits = 0) =>
  v == null ? '—' : `$${Number(v).toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: 0 })}`
/** USD 기준 + 원화 참고 (사용자 결정 12-15): 관리자가 정한 환율이 있을 때만 "≈ ₩…" — 없으면 빈 글자(숨김). */
export function krwRef(v: number | null | undefined, fx: number | null | undefined): string {
  if (v == null || !fx || !Number.isFinite(Number(v))) return ''
  return `≈ ₩${Math.round(Number(v) * fx).toLocaleString()} 참고`
}
export const keyOk = (k: string) => /^[a-z][a-z0-9-]{1,30}[a-z0-9]$/.test(k)
export const schemaOf = (k: string) => `agt_${k.replace(/-/g, '_')}`

export const pjKeys = {
  list: ['projects', 'list'] as const,
  one: (k: string) => ['projects', 'one', k] as const,
  steps: (k: string) => ['projects', 'steps', k] as const,
  members: (k: string) => ['projects', 'members', k] as const,
  models: (k: string) => ['projects', 'models', k] as const,
  cost: (k: string, d: number) => ['projects', 'cost', k, d] as const,
  requests: ['projects', 'requests'] as const,
  costs: ['projects', 'costs'] as const,
  options: (k: string) => ['projects', 'approve-options', k] as const,
}

/** 이번 달 비용 (트랙 F 비용 계약 by_project) — 목록 카드 · 개요. 비용 원천이 없으면 state = pending. */
export interface MonthCosts { state: 'ready' | 'pending'; items: Record<string, { effective_usd: number | null; list_usd: number | null }>; note?: string | null; basis: string }
export function useMonthCosts(enabled = true) {
  return useQuery({ queryKey: pjKeys.costs, enabled, retry: false, staleTime: 5 * 60_000,
    queryFn: () => api<MonthCosts>('/api/projects/costs') })
}
export function monthCostText(c: MonthCosts | undefined, key: string): string {
  if (!c || c.state !== 'ready') return '집계 준비 중'
  const v = c.items[key]?.effective_usd
  return v == null ? '$0' : usd(v, 2)
}

// ── 승인 창 선택지 (T190B2) ──
export interface ApproveOptions {
  profiles: { ref: string; id: string; label: string; description: string; agents: number; limited: boolean }[]
  guard_sets: { id: string; label: string; desc: string }[]
  guard_state: { state: 'off' | 'partial' | 'on'; label: string; detail: string; schema: string }
  conditions: { id: string; label: string; how: string }[]
  defaults: { profile: string | null; guard_set: string; conditions: string[]; tier?: string; model?: string; budget_usd?: number; source?: string }
}
export const COND_LABEL: Record<string, string> = { budget_cap: '월 예산 상한', trial_90: '90일 시범', no_external: '외부 전송 도구 금지', pii_cols: '개인정보 열 가림' }
export const GSET_LABEL: Record<string, string> = { base: '기본', pii: '개인정보 강화', public: '대외 공개용' }

// ── 한도 규칙 표 (T190B2) — Unity AI Gateway 모델 서비스 config.rate_limits · routing.fallback ──
export type RuleScope = 'service' | 'user_default' | 'user' | 'group' | 'service_principal'
export interface Rule { scope: RuleScope; principal: string | null; period: 'minute' | 'hour'; requests: number | null; tokens: number | null }
export const SCOPE_LABEL: Record<RuleScope, string> = {
  service: '서비스 전체', user_default: '사람마다 기본', user: '사람 한 명', group: '그룹', service_principal: '서비스 주체',
}
export const needsPrincipal = (s: RuleScope) => s === 'user' || s === 'group' || s === 'service_principal'
/** 화면에서 고친 규칙 표 → 보낼 값 검사 (서버와 같은 규칙 — 대상 · 숫자 · 겹침 · 그룹 5개). 오류 글자 또는 null. */
export function ruleError(rules: Rule[], maxGroups = 5): string | null {
  const seen = new Set<string>()
  for (const r of rules) {
    const pr = (r.principal || '').trim()
    if (needsPrincipal(r.scope) && !pr) return `${SCOPE_LABEL[r.scope]} 규칙에 대상을 적으세요`
    if (!needsPrincipal(r.scope) && pr) return `${SCOPE_LABEL[r.scope]} 규칙에는 대상을 적지 않습니다`
    if (r.requests == null && r.tokens == null) return '요청 수나 토큰 수 중 하나는 적으세요'
    const k = `${r.scope}|${pr.toLowerCase()}|${r.period}`
    if (seen.has(k)) return '같은 대상 · 같은 주기의 규칙이 두 개 있습니다'
    seen.add(k)
  }
  if (rules.filter((r) => r.scope === 'group').length > maxGroups) return `그룹 규칙은 ${maxGroups}개까지입니다`
  return null
}
export function ruleText(r: Rule): string {
  const per = r.period === 'hour' ? '시간' : '분'
  return `${per}당 ` + [r.requests != null ? `요청 ${r.requests.toLocaleString()}회` : null, r.tokens != null ? `토큰 ${r.tokens.toLocaleString()}` : null]
    .filter(Boolean).join(' · ')
}

const preparing = (s?: string) => ['provisioning', 'approved'].includes(s || '')

export function useProjects() {
  return useQuery({ queryKey: pjKeys.list, queryFn: () => api<{ items: ProjectView[]; fx_krw_per_usd?: number | null }>('/api/projects'),
    refetchInterval: (q) => ((q.state.data as any)?.items?.some((p: ProjectView) => preparing(p.status)) ? 8000 : false) })
}
export function useProject(key: string) {
  return useQuery({ queryKey: pjKeys.one(key), queryFn: () => api<ProjectView>(`/api/projects/${key}`), enabled: !!key,
    refetchInterval: (q) => (preparing((q.state.data as ProjectView | undefined)?.status) ? 5000 : false) })
}
export function useSteps(key: string, status?: string) {
  return useQuery({ queryKey: pjKeys.steps(key), queryFn: () => api<StepsOut>(`/api/projects/${key}/steps`), enabled: !!key && !!status,
    refetchInterval: preparing(status) ? 5000 : false })
}
