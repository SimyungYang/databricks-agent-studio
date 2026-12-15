// 현재 사용자 — GET /api/me (T190A). 신원 · 관리자 여부 · 과제별 역할의 원본은 계정 그룹(agt-<과제>-owners|developers|users).
// 모든 화면이 이 훅 하나를 씀 (같은 queryKey ['me'] — 한 번만 불러옴). 역할 판정은 ./role 의 useWho · pjRole.
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { Me } from '../api/types'

/** 과제 안 역할 3개 (목업 PJ_ROLE). 관리자는 과제 역할과 따로(is_admin). */
export type PjRole = 'owner' | 'builder' | 'user'
export const PJ_ROLE_LABEL: Record<PjRole, string> = { owner: '과제 오너', builder: '만드는 사람', user: '쓰는 사람' }

export interface MeProject {
  id?: string
  key: string
  name: string
  status: string
  /** 그룹 이름 그대로: owners · developers · users */
  roles: string[]
  role?: PjRole | null
  role_label?: string | null
  department?: string | null
}

export interface MeV3 extends Me {
  display_name?: string
  user_id?: string | null
  /** 워크스페이스 관리자(admins 그룹) */
  is_workspace_admin?: boolean
  /** 화면 역할 요약 — 'user' 는 모두, 'owner' = 사용 중인 과제 하나 이상의 오너, 'admin' = 플랫폼 관리자 */
  roles?: ('user' | 'owner' | 'admin')[]
  owns_projects?: boolean
  owner_of?: string[]
  /** Databricks 워크스페이스 주소 (딥링크용, 끝 / 없음) */
  workspace_url?: string
  /** 단독 관리자 자기 승인 (관리 › 승인 규칙 single_admin_self_approve · 플랫폼 관리자 1명일 때만) */
  self_approve?: { rule_on: boolean; single_admin: boolean; allowed: boolean; label: string; admins?: number | null }
  projects: MeProject[]
}

export function useMe() {
  return useQuery({ queryKey: ['me'], queryFn: () => api<MeV3>('/api/me'), staleTime: 5 * 60_000 })
}
