// 준비된 지식 · 고르기 — 계약 타입과 작은 도움 함수 (계약 원본: docs/impl-v3-g.md 3장).
import type { Tone } from '../../shared/kit'

export type ReadyKind = 'genie' | 'search' | 'metric_view' | 'terms'
export type ReadyStatus = 'ready' | 'preparing' | 'failed' | 'locked'

/** GET /api/knowledge/ready → items[] */
export interface ReadyItem {
  id: string
  connection_id: string | null
  kind: ReadyKind
  kind_label: string
  name: string
  description?: string
  project_key: string
  project_name?: string
  member: boolean
  source: string
  detail: string
  status: ReadyStatus
  status_label: string
  updated_at?: string | null
  used_by: number
  ref: string | null
  registered: boolean
  link: string | null
  error?: string | null
  /** 줄 메뉴 (T190G2) — 셸이 만든 지식만. 보관은 앱 상태, 삭제는 실제 Genie 공간 · 색인을 지움 */
  archived?: boolean
  created_by?: string | null
  can_edit?: boolean
  can_refresh?: boolean
  can_archive?: boolean
  can_delete?: boolean
  lock?: string | null
  progress?: { phase: string; pct: number; eta: string | null; queued?: boolean | null; error?: string | null } | null
  reason?: FailReason | null
}

/** 작업 실패 원인 (백엔드 data_connect.failure_reason) */
export interface FailReason { title: string; hint: string; step: string | null; step_label: string | null; detail: string }

/** GET /api/data/connections/{id} → progress */
export interface Progress {
  phase: 'running' | 'indexing' | 'failed' | 'done'
  kind: string | null
  run_url: string | null
  steps: { step: string; label: string; status: string; seconds: number | null }[]
  pct: number
  eta: string | null
  error: FailReason | null
  can_retry: boolean
  elapsed_s?: number
  expected_s?: number
  queued?: boolean
  index?: { state: string | null; rows: number | null }
}

/** GET /api/pick/knowledge → items[] (쓸 수 있는 것만) */
export interface PickItem extends Pick<ReadyItem, 'id' | 'connection_id' | 'kind' | 'kind_label' | 'name' | 'description'
  | 'project_key' | 'project_name' | 'source' | 'detail' | 'status' | 'status_label' | 'used_by' | 'ref' | 'link'> {
  same_project: boolean
  can_test: boolean
  attach: { tools: any[]; knowledge: any[]; genie_sources?: string[] }
}

export const STATUS_TONE: Record<ReadyStatus, Tone> = { ready: 'ok', preparing: 'info', failed: 'err', locked: 'plain' }

/** 옛 메뉴 주소 ?kind=table|docs|terms 와 새 종류 id 둘 다 받음. */
export function kindsOfParam(k: string | null): ReadyKind[] {
  if (!k) return []
  if (k === 'table') return ['genie', 'metric_view']
  if (k === 'docs') return ['search']
  if (k === 'terms') return ['terms']
  return (['genie', 'search', 'metric_view', 'terms'] as ReadyKind[]).filter((x) => x === k)
}

export function filterReady(items: ReadyItem[], kinds: ReadyKind[], status: string, q: string): ReadyItem[] {
  const t = q.trim().toLowerCase()
  return items.filter((i) => (!kinds.length || kinds.includes(i.kind)) && (!status || i.status === status)
    && (!t || `${i.name} ${i.source} ${i.project_name || ''} ${i.project_key} ${i.ref || ''}`.toLowerCase().includes(t)))
}

/** 줄을 누르면: 셸에 등록된 블록 → 지식 상세, Databricks 에서 찾은 것 → 그 화면(새 탭). 잠김 → 없음. */
export function rowTarget(i: ReadyItem): { to?: string; href?: string } {
  if (i.status === 'locked') return {}
  if (i.connection_id) return { to: `/knowledge/${i.connection_id}/overview` }
  return i.link ? { href: i.link } : {}
}

/** 목록 줄 (트리 · 검토 대기열) — 고른 줄은 옅은 강조색. */
export function rowStyle(on: boolean, indent = 12): Record<string, string | number> {
  return { display: 'flex', gap: 8, alignItems: 'flex-start', width: '100%', textAlign: 'left', padding: `7px 12px 7px ${indent}px`,
    border: 0, borderBottom: '1px solid var(--c-line-soft)', background: on ? 'var(--c-brand-soft, #FFF1EE)' : 'transparent', cursor: 'pointer' }
}

/** 줄 메뉴 항목과 막힌 이유 (화면 판정 — 서버가 다시 확인). 값 = 막힌 이유, null = 누를 수 있음. */
export interface MenuState { refreshable: boolean; edit: string | null; refresh: string | null; archive: string | null; del: string | null; why: string[] }
export function menuOf(i: ReadyItem): MenuState {
  const lock = i.lock || '과제의 만드는 사람 · 과제 오너만 고칩니다'
  const refreshable = i.kind === 'genie' || i.kind === 'search'
  const edit = i.can_edit ? null : lock
  const refresh = !i.can_refresh ? lock : i.progress?.phase === 'running' ? '이미 갱신 중입니다' : i.archived ? '보관한 지식은 되살린 뒤 갱신합니다' : null
  const archive = i.can_archive ? null : lock
  const del = !i.can_delete ? '만든 사람 · 과제 오너 · 관리자만 지웁니다' : i.used_by > 0 ? `쓰는 에이전트 ${i.used_by}개 — 먼저 에이전트에서 떼세요` : null
  const why = [...new Set([refreshable ? refresh : null, archive, del].filter((w): w is string => !!w && w !== '이미 갱신 중입니다'))]
  return { refreshable, edit, refresh, archive, del, why }
}

/** 붙이기 — 초안 Spec 에 지식 조각을 합침 (트랙 C 구성 API PUT /api/builder/agents/{id}/draft 로 저장).
 *  같은 Genie 공간 · 같은 색인 블록은 한 번만, 도구 id 가 겹치면 뒤에 번호. */
export function mergeAttach(draft: any, attach: { tools?: any[]; knowledge?: any[] }): { spec: any; added: number } {
  const n = JSON.parse(JSON.stringify(draft || {}))
  n.spec = n.spec || {}
  const tools: any[] = n.spec.tools || []
  const kn: any[] = n.spec.knowledge || []
  let added = 0
  for (const t of attach.tools || []) {
    if (t.kind === 'genie_agent' && tools.some((x) => x.kind === 'genie_agent' && x.space_id === t.space_id)) continue
    let id = t.id, k = 2
    while (tools.some((x) => x.id === id)) id = `${t.id}_${k++}`
    tools.push({ ...t, id }); added += 1
  }
  for (const b of attach.knowledge || []) {
    if (kn.some((x) => x.block === b.block)) continue
    kn.push(b); added += 1
  }
  if (tools.length) n.spec.tools = tools
  if (kn.length) n.spec.knowledge = kn
  return { spec: n, added }
}

/** 붙일 에이전트 목록 거르기 — 찾을 말 · 같은 과제만 · 내 것만. */
export interface AttachTarget { id: string; name: string; display_name: string; project_key: string; project_name?: string; same_project: boolean
  visibility: string; hub_status: string; authoring_mode: string; attached: boolean; can_attach: boolean; why: string | null; updated_at?: string | null }
export function filterTargets(rows: AttachTarget[], q: string, scope: 'all' | 'same'): AttachTarget[] {
  const t = q.trim().toLowerCase()
  return rows.filter((r) => (scope === 'all' || r.same_project) && (!t || `${r.display_name} ${r.name} ${r.project_name || ''} ${r.project_key}`.toLowerCase().includes(t)))
}
