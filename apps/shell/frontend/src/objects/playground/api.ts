// /api/playground — thin calls (backend/modules/playground.py).
import { ApiError, api, postSSE } from '../../api/client'
import type { Attachment, ModelItem, ToolPick, WsStatus } from './logic'

export interface SourceItem { kind: string; id: string; label: string; description?: string; path: string; detail?: string; owner?: string }
export interface SourceGroup { kind: string; label: string; items: SourceItem[]; error: string | null }
export interface McpTool { name: string; description?: string; input_schema?: any; selectable: boolean; reason?: string | null }
export interface Example { id: string; title: string; question: string; system: string; tools: Omit<ToolPick, 'source'>[] }

export const pgApi = {
  models: (project: string) => api<{ items: ModelItem[]; price_note: string }>(`/api/playground/models?project=${encodeURIComponent(project)}`),
  sources: (project: string, kind: string, q?: string) =>
    api<{ groups: SourceGroup[] }>(`/api/playground/sources?project=${encodeURIComponent(project)}&kind=${kind}${q ? `&q=${encodeURIComponent(q)}` : ''}`),
  tools: (path: string) => api<{ tools: McpTool[]; error: string | null; needs_login: boolean }>(`/api/playground/tools?path=${encodeURIComponent(path)}`),
  examples: () => api<{ items: Example[] }>('/api/playground/examples'),
  workspace: (project: string, session: string) =>
    api<WsStatus>(`/api/playground/workspace?project=${encodeURIComponent(project)}&session=${encodeURIComponent(session)}`),
  workspaceFileUrl: (project: string, session: string, path: string) =>
    `/api/playground/workspace/file?project=${encodeURIComponent(project)}&session=${encodeURIComponent(session)}&path=${encodeURIComponent(path)}`,
  workspaceEnd: (project: string, session: string) =>
    api<{ state: string }>('/api/playground/workspace/end', { method: 'POST', json: { project_key: project, session_id: session } }),
  chat: (body: unknown, onEvent: (e: string, d: any) => void, signal?: AbortSignal) => postSSE('/api/playground/chat', body, onEvent, signal),
  export: <T = any>(body: unknown) => api<T>('/api/playground/export', { method: 'POST', json: body }),
  async exportZip(body: unknown): Promise<Blob> {
    const res = await fetch('/api/playground/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), credentials: 'same-origin',
    })
    if (!res.ok) {
      const b = await res.json().catch(() => ({}))
      throw new ApiError(res.status, b.code || `HTTP_${res.status}`, b.title || res.statusText, b.detail)
    }
    return res.blob()
  },
  async attach(project: string, file: File): Promise<Attachment> {
    const fd = new FormData()
    fd.append('project_key', project)
    fd.append('file', file)
    const res = await fetch('/api/playground/attachments', { method: 'POST', body: fd, credentials: 'same-origin' })
    const b = await res.json().catch(() => ({}))
    if (!res.ok) throw new ApiError(res.status, b.code || `HTTP_${res.status}`, b.title || res.statusText, b.detail)
    return b as Attachment
  },
}

export function download(blob: Blob, name: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}
