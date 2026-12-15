// 메뉴 설정 읽기 · 쓰기 (/api/menu — 개인 = 워크스페이스 홈 파일, 관리자 = UC 볼륨). 사이드바 · 메뉴 편집 · 홈 시작 안내가 같이 쓴다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import { OBJECT_ROUTES, claimedTops } from '../objects/registry'
import { useWho } from '../shared/role'
import { FALLBACKS } from './fallbacks'
import { resolveMenu, rolesOf, type MenuResp, type ResolvedGroup, type RoleId, type UserMenu } from './nav'

export const MENU_KEY = ['menu'] as const

export function useMenuSettings() {
  return useQuery({ queryKey: MENU_KEY, queryFn: () => api<MenuResp>('/api/menu'), staleTime: 30_000, retry: 1 })
}

/** 개인 설정 저장 — 화면은 바로 바뀌고(낙관적), 실패하면 되돌린다. */
export function useSaveMyMenu() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (config: UserMenu) => api<{ config: UserMenu }>('/api/menu/me', { method: 'PUT', json: config }),
    onMutate: async (config) => {
      await qc.cancelQueries({ queryKey: MENU_KEY })
      const prev = qc.getQueryData<MenuResp>(MENU_KEY)
      qc.setQueryData<MenuResp>(MENU_KEY, (d) => ({ platform: d?.platform ?? null, warnings: d?.warnings ?? [], me: { config } }))
      return { prev }
    },
    onError: (_e, _v, c) => { if (c?.prev) qc.setQueryData(MENU_KEY, c.prev) },
  })
}

// a menu entry shows only when some screen serves its first path segment (object folder or shell interim screen)
let SERVED: Set<string> | null = null
/** 셸이 직접 그리는 첫 칸 (App.tsx SHELL_ROUTES) */
export const SHELL_TOPS = ['inbox', 'me']
export const served = (top: string) => (SERVED ??= new Set([...claimedTops(OBJECT_ROUTES), ...Object.keys(FALLBACKS), ...SHELL_TOPS])).has(top)

/** 지금 사람의 메뉴 (설정 읽기 전 · 실패 시 역할 기본값). */
export function useMyMenu(asRole?: RoleId): { groups: ResolvedGroup[]; q: ReturnType<typeof useMenuSettings>; me: UserMenu; roles: RoleId[] } {
  const who = useWho()
  const q = useMenuSettings()
  const roles = asRole ? (['user', asRole] as RoleId[]) : rolesOf(who)
  const me = q.data?.me?.config || {}
  const groups = resolveMenu({ roles, platform: q.data?.platform?.config, me, served, who })
  return { groups, q, me, roles }
}
