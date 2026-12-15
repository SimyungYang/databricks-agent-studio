// /api/quality — test center calls (backend/modules/quality.py).
import { api } from '../../api/client'
import type { SimCase } from './logic'

export interface QAgent { id: string; name: string; display_name?: string; project_key?: string; experiment_id?: string | null }
export interface EvalItem { id: string; version_label: string; status: string; created_at: string; run_url?: string | null; pass_rates: Record<string, { rate: number | null }> }
export interface CenterRun { eval_id: string; agent: string; version: string; overall: number | null; run_url?: string | null; pass_rates: Record<string, { rate: number | null }> }
export interface CenterMatrix { scorers: string[]; runs: CenterRun[]; rows: { question: string; cells: Record<string, boolean | null> }[]; same_dataset: boolean; best: CenterRun | null }
export interface JobView { state: string; kind: string; error?: string | null; result: any; run_url?: string | null }
export interface AbSide { version: string; traces: number; feedback_n: number; thumbs_up_rate: number | null; p50_ms: number | null; scorers: Record<string, number> }

export const qcApi = {
  agents: () => api<{ items: QAgent[] }>('/api/quality/agents'),
  evals: (agent: string) => api<{ items: EvalItem[] }>(`/api/quality/agents/${agent}/evals`),
  compare: (ids: string[]) => api<CenterMatrix>(`/api/quality/center/compare?evals=${ids.map(encodeURIComponent).join(',')}`),
  simulate: (agent: string, cases: SimCase[], maxTurns: number) =>
    api<{ job_run: string; notice?: string }>(`/api/quality/agents/${agent}/simulate`, { method: 'POST', json: { cases, max_turns: maxTurns } }),
  optimize: (agent: string, promptVersion?: string) =>
    api<{ job_run: string; notice?: string; prompt: string }>(`/api/quality/agents/${agent}/optimize`, { method: 'POST', json: { prompt_version: promptVersion || null } }),
  job: (id: string) => api<JobView>(`/api/quality/center/jobs/${id}`),
  ab: (agent: string, a: string, b: string, days: number) =>
    api<{ a: AbSide; b: AbSide; links: { traces?: string } }>(`/api/quality/agents/${agent}/ab?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}&days=${days}`),
}
