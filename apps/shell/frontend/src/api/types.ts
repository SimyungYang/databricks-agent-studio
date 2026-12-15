export interface Me {
  email: string
  is_admin: boolean
  has_user_token: boolean
  groups: string[]
  projects: { key: string; name: string; status: string; roles: string[] }[]
}
export interface Issue { rule: string; message: string; loc: string }
export interface Validation { ok: boolean; errors: Issue[]; warnings: Issue[]; spec_hash: string | null; spec: any }
export interface JobRun { id: string; job_kind: string; state: string; run_id?: number; error?: string; result?: any }
export interface HubAgent {
  id: string; name: string; display_name: string; project_key: string; description?: string; semver: string
  hub_status: string; can_use: boolean; runtime: string; example_questions: string[]; authoring_mode?: string
  badges: { template_status?: string }
}
export interface HarnessPart {
  part: string; label: string; summary: string; values?: Record<string, any>; items?: any[]; phase?: number
  databricks: { feature: string; status: string; mode: string }[]
}
export interface HarnessField {
  key: string; label: string; type: 'int' | 'bool' | 'enum'; min?: number; max?: number; step?: number
  unit?: string; group: string; options?: string[]; phase?: number; help?: string
}
export interface HarnessProfile { id: string; label: string; description: string; values: Record<string, any>; used_by: number }
