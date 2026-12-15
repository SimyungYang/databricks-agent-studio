// Data hooks of the agent object (builder · quality · preview). Pure helpers are unit-tested in agents.test.ts.
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import type { Validation } from '../../api/types'

export interface AgentRow {
  id: string; name: string; display_name: string; project_key: string; hub_status: string; experiment_id?: string | null
  template_id?: string | null; created_at?: string; authoring_mode?: string
}
export interface AgentVersion { id: string; semver: string; status: string; spec_hash: string; created_at: string; compiled?: any; job?: string | null; job_state?: string | null }
export interface BuilderAgent {
  agent: AgentRow & { description?: string | null; draft_spec: any; draft_updated_at?: string | null; created_by: string }
  validation: Validation; placement: any; versions: AgentVersion[]
}
export interface PreviewStatus {
  state: 'none' | 'syncing' | 'stale_syncing' | 'ready' | 'stale' | 'failed'; synced: boolean; job_run: string | null
  agent_ref: string; valid: boolean; supported: boolean; errors: { rule: string; message: string; loc: string }[]
  experiment_id?: string; error?: string
}
export interface Gate { evaluated: boolean; passed: boolean; reason?: string; rules?: any; checks?: any[]; eval_id?: string | null; [k: string]: any }

export function useBuilderAgent(id: string) {
  return useQuery({ queryKey: ['builder', 'agent', id], queryFn: () => api<BuilderAgent>(`/api/builder/agents/${id}`), enabled: !!id })
}
export function usePreview(id: string) {
  return useQuery({
    queryKey: ['builder', 'preview', id], queryFn: () => api<PreviewStatus>(`/api/builder/agents/${id}/preview`), enabled: !!id,
    refetchInterval: (q) => (['syncing', 'stale_syncing'].includes((q.state.data as PreviewStatus | undefined)?.state || '') ? 4000 : false),
  })
}
export function useGate(id: string) {
  return useQuery({ queryKey: ['quality', 'gate', id], queryFn: () => api<Gate>(`/api/quality/agents/${id}/gate`), enabled: !!id, retry: 0 })
}

/** Lifecycle shown in the detail head (spec 4.4: 초안 · 검토 중 · 게시됨). */
export function lifecycleOf(versions: AgentVersion[], hubStatus?: string): { code: string; label: string } {
  if (hubStatus === 'retired') return { code: 'retired', label: '보관' }
  if (versions.some((v) => v.status === 'publishing')) return { code: 'publishing', label: '게시 중' }
  if (versions.some((v) => v.status === 'published')) return { code: 'published', label: '게시됨' }
  return { code: 'draft', label: '초안' }
}

export function spec(a?: BuilderAgent | null): any { return a?.agent.draft_spec?.spec || {} }
export function instructionsOf(a?: BuilderAgent | null): string { return spec(a).instructions?.text || '' }
export function skillRefsOf(a?: BuilderAgent | null): string[] { return (spec(a).skills || []).map((s: any) => s.ref) }
export function leaf(ref: string): string { return ref.split('.').pop() || ref }

export interface CheckItem { id: string; label: string; detail: string; state: 'ok' | 'warn' | 'todo'; go?: string }

/** 게시 준비 점검 (spec 5.6 오른쪽). Pure — the panel renders it. */
export function readiness(a: BuilderAgent, opts: { previewReady: boolean; previewTurns: number; gate?: Gate | null; knowledgeCount: number }): CheckItem[] {
  const s = spec(a)
  const text = (s.instructions?.text || '').trim()
  const pinned = (s.skills || []).length
  const auto = !!s.skills_auto_discover?.enabled
  const base = `/agents/${a.agent.id}`
  const published = a.versions.some((v) => v.status === 'published')
  return [
    { id: 'instructions', label: '지침 작성', detail: text ? `${text.length}자` : '무엇을 · 어떤 말투로 · 어디까지 할지 적어 주세요', state: text ? 'ok' : 'todo', go: `${base}/build` },
    { id: 'skills', label: pinned || auto ? `고정 스킬 ${pinned}개${auto ? ' · 자동 찾기 켬' : ''}` : '스킬 연결',
      detail: pinned || auto ? '업무 요령이 연결됨' : '스킬이 없어도 되지만, 스킬을 붙이면 답이 일정해집니다', state: pinned || auto ? 'ok' : 'warn', go: `${base}/build` },
    { id: 'knowledge', label: '데이터 · 지식 연결', detail: opts.knowledgeCount ? `${opts.knowledgeCount}개 연결` : '필요하면 더하기에서 연결', state: opts.knowledgeCount ? 'ok' : 'todo' },
    { id: 'preview', label: '미리보기 대화', detail: opts.previewTurns ? `${opts.previewTurns}회` : opts.previewReady ? '가운데 창에서 물어보세요' : '초안을 미리보기에 반영하면 대화할 수 있습니다',
      state: opts.previewTurns ? 'ok' : 'todo' },
    { id: 'quality', label: '품질 평가', detail: opts.gate?.evaluated ? (opts.gate.passed ? '게시 기준 통과' : (opts.gate.reason || '기준 미달')) : '게시 후 시험 문제로 채점',
      state: opts.gate?.evaluated ? (opts.gate.passed ? 'ok' : 'warn') : 'todo', go: `${base}/quality` },
    { id: 'publish', label: '게시', detail: published ? '허브에 게시됨' : '버전을 만들고 게시하기', state: published ? 'ok' : 'todo', go: `${base}/publish` },
  ]
}
