// 고르기 · 연결 API (T190E) — 계약 docs/impl-v3-e.md 3장. 다른 트랙(C 구성 · I 플레이그라운드 · J 흐름 · K 코딩)도 이 파일을 import 합니다.
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'

export type ToolKind = 'fn' | 'http' | 'mcp' | 'agent'
export type RiskWord = 'read' | 'write' | 'external'
export const RISK_WORD: Record<RiskWord, string> = { read: '조회', write: '쓰기', external: '외부 전송' }
export const RISK_TONE: Record<RiskWord, 'neutral' | 'warn' | 'err'> = { read: 'neutral', write: 'warn', external: 'err' }
export const TOOL_TABS: [ToolKind, string][] = [['fn', 'UC 함수'], ['http', 'HTTP 연결'], ['mcp', 'MCP 서버'], ['agent', '에이전트']]

export interface AttachRule { attach: 'now'; confirm_by: string | null; approval: 'none' | 'ask'; publish_approval: string | null; text: string }
/** One row of GET /api/pick/tools. ``spec`` = Agent Spec ``spec.tools[]`` entry (null for an HTTP connection not wrapped yet). */
export interface ToolItem {
  kind: ToolKind; kind_label: string; key: string; name: string; description: string; project_key?: string | null
  risk: RiskWord | null; risk_label?: string; rule?: AttachRule; spec: Record<string, any> | null
  source?: string; source_label?: string; user_login?: boolean; login_url?: string | null; tools_url?: string
  params?: { name: string; type: string; comment?: string }[]; functions?: string[]; host?: string; auth_label?: string
  make_url?: string; hint?: string; owner?: string; external?: boolean
}
export interface ToolPick { items: ToolItem[]; total: number; counts: Record<ToolKind, number>; project: string | null; my_role: string | null; rule_text: string }
export interface SkillPickItem {
  ref: string; name: string; title: string | null; description: string; kind: 'standard' | 'project'; project_key: string | null
  category: string | null; risk: RiskWord; risk_label: string; version: string | null; certified: boolean; used_by: number
  requires_tools: string[]; id: string | null; spec: { ref: string }
}
export interface McpTool { name: string; description: string; selectable: boolean; reason: string | null; default: boolean; input_schema?: any }
export interface Connection {
  name: string; display_name: string; kind: 'mcp' | 'http'; kind_label: string; host: string | null; base_path: string
  auth: string; auth_label: string; user_login: boolean; owner: string; project_key: string | null; comment: string
  mcp_service: string | null; functions: string[]; used_by: { agent_id: string; name: string; project_key: string }[]
  login_url: string | null; uc_url: string; created_at?: number; risk?: RiskWord | null; scope?: string | null
  audit?: { at: string; actor: string; action: string; detail: any }[]
  /** T190E2 — 지금 전사 공개 상태 · Gateway 경유 여부 */
  public?: { request_id: string; kind: string; principal: string; approved_by: string; approved_at: string; grants: { sec: string; full: string; priv: string; added?: boolean }[] } | null
  gateway?: { via: boolean; label: string; reason?: string | null } | null
}
export interface ProbeResult { ok: boolean; code: number | null; ms: number; reason?: string; request?: string; response?: string; tools?: (McpTool & { risk: RiskWord; risk_label: string; blocked?: string | null })[] }

export const usePickTools = (project: string | null | undefined, kind: ToolKind | 'all' = 'all', agent?: string | null) =>
  useQuery({
    queryKey: ['pick', 'tools', project || '', kind, agent || ''],
    queryFn: () => api<ToolPick>(`/api/pick/tools?${new URLSearchParams({ ...(project ? { project } : {}), kind, size: '200', ...(agent ? { agent } : {}) })}`),
    staleTime: 60_000,
  })
export const usePickSkills = (project: string | null | undefined, q = '') =>
  useQuery({
    queryKey: ['pick', 'skills', project || '', q],
    queryFn: () => api<{ items: SkillPickItem[]; total: number; categories: { id: string; count: number }[] }>(
      `/api/pick/skills?${new URLSearchParams({ ...(project ? { project } : {}), ...(q ? { q } : {}), size: '200' })}`),
    staleTime: 60_000,
  })
export const useMcpTools = (url: string | null | undefined) =>
  useQuery({ queryKey: ['pick', 'mcp-tools', url], enabled: !!url, retry: 0,
    queryFn: () => api<{ tools: McpTool[]; needs_login: boolean; login_url?: string; message?: string }>(url as string) })
export const useConnections = (project?: string | null) =>
  useQuery({ queryKey: ['tools', 'connections', project || ''], queryFn: () => api<{ items: Connection[] }>(`/api/tools/connections${project ? `?project=${project}` : ''}`) })

/** 위험도가 조회가 아닌 MCP 기능은 기본으로 끔 — 고른 것만 허용 목록(include_tools)에 들어감. */
export function defaultPicked(tools: McpTool[], riskOf: (n: string, d: string) => RiskWord): string[] {
  return tools.filter((t) => t.selectable && riskOf(t.name, t.description) === 'read').map((t) => t.name)
}

const WRITE_VERB = /(^|[_\-\s.])(create|update|delete|remove|insert|upsert|post|send|write|set|add|upload|put|patch|merge|drop|edit|comment|reply|publish|move|archive|assign|close|approve|reject|cancel|invite|share|run|execute|trigger|submit|book|order|pay|transfer)([_\-\s.]|$)/i
/** 서버 tools.infer_tool_risk 와 같은 규칙 (화면에서 기능 하나하나 표시용). */
export function inferRisk(name: string, description = '', external = false): RiskWord {
  const w = WRITE_VERB.test(name) || WRITE_VERB.test(description.slice(0, 120))
  return w ? (external ? 'external' : 'write') : 'read'
}
/** 기능 여러 개 → 가장 높은 위험도. */
export function maxRisk(rs: RiskWord[]): RiskWord {
  return rs.includes('external') ? 'external' : rs.includes('write') ? 'write' : 'read'
}
/** 화면 검색어 매칭 (이름 · 설명 · 키). */
export function matchQ(q: string, ...t: (string | null | undefined)[]): boolean {
  const s = q.trim().toLowerCase()
  return !s || t.some((x) => (x || '').toLowerCase().includes(s))
}
