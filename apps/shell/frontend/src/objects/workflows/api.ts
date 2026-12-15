// /api/workflows — thin calls (backend/modules/workflows). The flow itself lives in the agent's Spec draft.
import { useQuery } from '@tanstack/react-query'
import { api, postSSE } from '../../api/client'
import type { Flow, FlowEdge, FlowNode, Issue } from './logic'

export interface FlowView {
  workflow: Flow | null; issues: Issue[]; ok: boolean
  agent?: { id: string; name: string; display_name: string; project_key: string }; job_name?: string
  validation?: { ok: boolean; errors: { rule: string; message: string }[]; warnings: { rule: string; message: string }[] }
}
export interface NodeKindInfo { kind: string; label: string; group: string; help: string }
export interface PatternInfo { id: string; label: string; summary: string; modes: string[]; slots: number }
export interface Candidate { source: 'hub' | 'genie' | 'code' | 'a2a'; ref: string; name: string; description?: string | null; project_key?: string; score?: number }
export interface JobInfo { exists: boolean; name: string; job_id?: number; url?: string; tasks?: number; schedule?: any; trigger?: any }
export interface RunRow { run_id: number; state: string; start_time?: number; end_time?: number; duration_ms?: number; trigger?: string; url?: string; message?: string }
export interface RunTask { task_key: string; node: string; state: string; duration_ms?: number; output?: string; error?: string; trace_id?: string; round?: number; role?: string; url?: string }
export interface RunDetail extends RunRow { tasks: RunTask[]; nodes: Record<string, { state: string; task_key: string; output?: string; error?: string; trace_id?: string; rounds?: number }> }
export interface HumanTask { agent_id: string; agent: string; run_id: number; task_key: string; node: string; name: string; task: string; choices: string[]; message: string; can_decide: boolean }

export interface CallPattern { id: string; label: string; pic: string; summary: string; modes: string[] }
export interface Member {
  id: string; source: 'hub' | 'genie' | 'code' | 'a2a'; ref: string; name: string; when: string; on: boolean; origin?: string
  kind_label?: string; status?: string; description?: string; tools?: string[]; model?: string; semver?: string; draft?: boolean; usable?: boolean; agent_id?: string
  published_at?: string | null
}
export interface MemberAlert { kind: 'new_version' | 'failure_rate' | 'draft'; member: string; name: string; text: string; semver?: string; rate?: number }
export interface MembersView {
  pattern: string | null; designed: boolean; rule: string; members: Member[]; has_flow: boolean; mode: string
  lead: { name: string; description: string; tools: string[]; model: string; published_at?: string | null }; call_patterns: CallPattern[]
  alerts?: MemberAlert[]
  workflow?: Flow | null; issues?: Issue[]
}
export interface ExportView { files: Record<string, string>; entry: string; lines: number; cli: string[] }
export interface ImportView { workflow: Flow; issues: Issue[]; ok: boolean; notes: string[]; lossless: boolean; summary: { nodes: number; edges: number; state: number; max_steps: number }; saved?: boolean }

export interface FlowDiff {
  added_nodes: { id: string; name: string; kind: string }[]; removed_nodes: { id: string; name: string; kind: string }[]
  changed_nodes: { id: string; name: string; fields: string[] }[]
  added_edges: { from: string; to: string; label?: string; from_name: string; to_name: string }[]; removed_edges: { from: string; to: string; from_name: string; to_name: string }[]
}
export interface NlEditView { ok: boolean; how: 'model' | 'rule'; summary: string; message?: string | null; note?: string | null; notes?: string[]; diff?: FlowDiff; workflow?: Flow; issues?: Issue[]; errors?: string[] }
export interface Part { id: string; name: string; description: string; by?: string; at?: string; nodes: FlowNode[]; edges: FlowEdge[] }
export interface MemberHealth { health: Record<string, { calls: number; errors: number; rate: number }>; source: string; alerts: MemberAlert[] }

const base = (id: string) => `/api/workflows/agents/${id}`

export const flowApi = {
  get: (id: string) => api<FlowView>(base(id)),
  save: (id: string, workflow: Flow | null) => api<FlowView>(base(id), { method: 'PUT', json: { workflow } }),
  catalog: () => api<{ patterns: PatternInfo[]; node_kinds: NodeKindInfo[]; call_patterns: CallPattern[] }>('/api/workflows/catalog'),
  pattern: (pattern: string, targets: Candidate[] = []) => api<FlowView>('/api/workflows/pattern', { method: 'POST', json: { pattern, targets } }),
  candidates: (agentId: string, q: string, source = '') =>
    api<{ items: Candidate[]; warnings: string[] }>(`/api/workflows/candidates?agent_id=${agentId}&q=${encodeURIComponent(q)}${source ? `&source=${source}` : ''}`),
  preview: (id: string, body: { input: string; params?: Record<string, string>; workflow?: Flow | null }, on: (e: string, d: any) => void, signal?: AbortSignal) =>
    postSSE(`${base(id)}/preview`, body, on, signal),
  job: (id: string) => api<JobInfo>(`${base(id)}/job`),
  upsertJob: (id: string) => api<{ job_id: number; created: boolean; url: string; tasks: number }>(`${base(id)}/job`, { method: 'POST', json: {} }),
  runNow: (id: string, input: string, params: Record<string, string>) => api<{ run_id: number }>(`${base(id)}/runs`, { method: 'POST', json: { input, params } }),
  runs: (id: string) => api<{ items: RunRow[]; job: { job_id: number; url: string } | null }>(`${base(id)}/runs`),
  run: (id: string, runId: string | number) => api<RunDetail>(`${base(id)}/runs/${runId}`),
  repair: (id: string, runId: number) => api<{ repair_id: number }>(`${base(id)}/runs/${runId}/repair`, { method: 'POST', json: { failed_only: true } }),
  cancel: (id: string, runId: number) => api<any>(`${base(id)}/runs/${runId}/cancel`, { method: 'POST' }),
  members: (id: string) => api<MembersView>(`${base(id)}/members`),
  saveMembers: (id: string, body: { pattern: string; members: Partial<Member>[]; rebuild?: boolean }) =>
    api<MembersView>(`${base(id)}/members`, { method: 'PUT', json: body }),
  exportCode: (id: string) => api<ExportView>(`${base(id)}/export`),
  exportZipUrl: (id: string) => `${base(id)}/export.zip`,
  importCode: (id: string, code: string, apply: boolean) => api<ImportView>(`${base(id)}/import`, { method: 'POST', json: { code, apply } }),
  previewStatus: (id: string) => api<{ state: string; synced: boolean; valid: boolean; supported: boolean; errors: { message: string }[] }>(`/api/builder/agents/${id}/preview`),
  previewSync: (id: string) => api<any>(`/api/builder/agents/${id}/preview`, { method: 'POST' }),
  nlEdit: (id: string, text: string, workflow: Flow) => api<NlEditView>(`${base(id)}/nl-edit`, { method: 'POST', json: { text, workflow } }),
  parts: (key: string) => api<{ items: Part[]; where: string }>(`/api/workflows/projects/${encodeURIComponent(key)}/parts`),
  savePart: (id: string, body: { name: string; description?: string; workflow: Flow; nodes: string[] }) => api<Part>(`${base(id)}/parts`, { method: 'POST', json: body }),
  deletePart: (key: string, partId: string) => api<{ ok: boolean }>(`/api/workflows/projects/${encodeURIComponent(key)}/parts/${partId}`, { method: 'DELETE' }),
  membersHealth: (id: string) => api<MemberHealth>(`${base(id)}/members/health`),
  previewTrace: (id: string, traceId: string) =>
    api<{ trace_id: string; members: Record<string, { calls: number; ms: number; errors: number; status: string }>; spans: number }>(`${base(id)}/preview-trace/${encodeURIComponent(traceId)}`),
  exportWorkspace: (id: string, path: string, overlay: boolean) =>
    api<{ path: string; written: string[]; changes: string[]; overlay: boolean; url: string }>(`${base(id)}/export/workspace`, { method: 'POST', json: { path, overlay } }),
  pickSkills: (project: string) => api<{ items: { ref: string; name: string; title?: string | null; description: string; kind: string }[] }>(`/api/pick/skills?project=${encodeURIComponent(project)}&size=20`),
  pickKnowledge: (project: string) => api<{ items: { id: string; kind: string; kind_label: string; name: string; description?: string; ref?: string; status: string }[] }>(`/api/pick/knowledge?project=${encodeURIComponent(project)}`),
  pickTools: (project: string, kind: string) => api<{ items: { kind: string; key?: string; name: string; description?: string; functions?: string[]; spec?: any }[] }>(`/api/pick/tools?project=${encodeURIComponent(project)}&kind=${kind}&size=50`),
  humanTasks: (id: string) => api<{ items: HumanTask[] }>(`${base(id)}/human-tasks`),
  decide: (id: string, runId: number, taskKey: string, body: { decision: 'approve' | 'reject'; value?: string; comment?: string }) =>
    api<any>(`${base(id)}/runs/${runId}/tasks/${taskKey}/decide`, { method: 'POST', json: body }),
}

export function useFlow(id: string) {
  return useQuery({ queryKey: ['workflows', id], queryFn: () => flowApi.get(id), enabled: !!id })
}
export function useMembers(id: string) {
  return useQuery({ queryKey: ['workflows', id, 'members'], queryFn: () => flowApi.members(id), enabled: !!id })
}
export function useCatalog() {
  return useQuery({ queryKey: ['workflows', 'catalog'], queryFn: flowApi.catalog, staleTime: 3600_000 })
}
