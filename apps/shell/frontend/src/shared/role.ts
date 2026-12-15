// 누가 보고 있나 — 관리자 여부 · 과제별 역할 판정 (T190A, 규약 docs/impl-v3-a.md 2장).
// 원본 = GET /api/me (계정 그룹 agt-<과제>-owners|developers|users). 실제 권한은 백엔드가 다시 검사 — 여기는 보이기 · 잠금만.
import type { Me } from '../api/types'
import { PJ_ROLE_LABEL, useMe, type MeV3, type PjRole } from './me'

export type { PjRole } from './me'
export type LockAct = 'approve' | 'build' | 'admin'

export interface Who {
  ready: boolean
  me?: MeV3
  /** 플랫폼 관리자 */
  isAdmin: boolean
  /** 워크스페이스 관리자(admins 그룹) */
  isWorkspaceAdmin: boolean
  /** 사용 중인 과제 하나 이상의 과제 오너 — "내 과제 관리" 메뉴 조건 */
  ownsAny: boolean
  /** 과제 오너 · 만드는 사람인 과제가 하나 이상(또는 관리자) */
  isBuilder: boolean
  isDeveloper: boolean
  /** 과제 안 내 역할 (key 또는 id) — 관리자라도 구성원이 아니면 null */
  pjRole: (project?: string | null) => PjRole | null
  pjRoleLabel: (project?: string | null) => string
  /** 과제 오너 또는 관리자 */
  ownerOf: (project?: string | null) => boolean
  /** 만드는 사람 이상 또는 관리자 */
  builderOf: (project?: string | null) => boolean
  /** 잠김 이유(문장) · 열림이면 null — approve = 과제 오너 승인 · build = 만들기 · 고치기 · admin = 관리자 단계 */
  lockWhy: (project: string | null | undefined, act: LockAct) => string | null
  /** 요청한 사람이 나이면 이유 문장 (자기 승인 금지) */
  selfReqWhy: (by?: string | null) => string | null
  /** 자기 요청이 아니고 과제 오너 또는 관리자 — 단독 관리자 자기 승인이 켜져 있으면 관리자 본인 요청도 (사유 필수) */
  canApprove: (project: string | null | undefined, by?: string | null) => boolean
  /** 단독 관리자 자기 승인이 지금 허용되나 (서버 판정 요약) */
  selfApproveOn: boolean
  /** "자세히" 기본 펼침 — 만드는 사람 · 관리자 */
  detailsOpen: boolean
}

type MeLike = Me | MeV3

/** 과제 안 역할 — 서버가 준 role, 없으면 그룹 이름(owners · developers · users)에서. */
export function pjRoleOf(me: MeLike | undefined, project?: string | null): PjRole | null {
  if (!me || !project) return null
  const p = me.projects.find((x) => x.key === project || (x as { id?: string }).id === project)
  if (!p) return null
  const r = (p as { role?: PjRole | null }).role
  if (r !== undefined) return r ?? null
  return p.roles.includes('owners') ? 'owner' : p.roles.includes('developers') || p.roles.includes('builders') ? 'builder' : p.roles.includes('users') ? 'user' : null
}

export function whoOf(me?: MeLike): Who {
  const projects = me?.projects || []
  const isAdmin = !!me?.is_admin
  const m = me as MeV3 | undefined
  const email = (me?.email || '').toLowerCase()
  const role = (k?: string | null) => pjRoleOf(me, k)
  const isDeveloper = projects.some((p) => p.roles.includes('developers'))
  const isBuilder = isAdmin || projects.some((p) => p.roles.includes('owners') || p.roles.includes('developers'))
  const ownsAny = m?.owns_projects ?? projects.some((p) => p.status === 'active' && role(p.key) === 'owner')
  const ownerOf = (k?: string | null) => isAdmin || role(k) === 'owner'
  const builderOf = (k?: string | null) => isAdmin || role(k) === 'owner' || role(k) === 'builder'
  const pjRoleLabel = (k?: string | null) => { const r = role(k); return r ? PJ_ROLE_LABEL[r] : '역할 없음' }
  const selfOn = !!m?.self_approve?.allowed
  const isSelf = (by?: string | null) => !!(by && email && by.toLowerCase() === email)
  const selfReqWhy = (by?: string | null) => (!isSelf(by) ? null
    : selfOn ? `${m?.self_approve?.label || '자기 승인(단독 관리자)'} — 사유를 적어야 승인됩니다` : '자기 요청은 다른 과제 오너 · 관리자가 승인합니다')
  const lockWhy = (k: string | null | undefined, act: LockAct): string | null => {
    if (act === 'admin') return isAdmin ? null : '플랫폼 관리자만 합니다'
    const r = role(k)
    const mine = r ? ` — 이 과제에서 나는 ${PJ_ROLE_LABEL[r]}` : ' — 이 과제 구성원이 아님'
    if (act === 'approve') return ownerOf(k) ? null : `과제 오너가 승인합니다${mine}`
    return builderOf(k) ? null : `과제 오너 · 만드는 사람만 고칩니다${mine}`
  }
  return {
    ready: !!me, me: m, isAdmin, isWorkspaceAdmin: !!m?.is_workspace_admin, ownsAny, isBuilder, isDeveloper,
    pjRole: role, pjRoleLabel, ownerOf, builderOf, lockWhy, selfReqWhy,
    canApprove: (k, by) => (isSelf(by) ? selfOn && isAdmin : ownerOf(k)),
    selfApproveOn: selfOn,
    detailsOpen: isAdmin || isDeveloper,
  }
}

export function useWho(): Who {
  const me = useMe()
  return whoOf(me.data)
}

/** 한 줄 훅: 대상 과제에서 내 역할. */
export function usePjRole(project?: string | null): PjRole | null {
  return useWho().pjRole(project)
}

export type Audience = 'all' | 'builder' | 'admin'
export function visibleTo(aud: Audience | undefined, who: Who): boolean {
  const a = aud || 'all'
  return a === 'all' || (a === 'builder' && who.isBuilder) || (a === 'admin' && who.isAdmin)
}
