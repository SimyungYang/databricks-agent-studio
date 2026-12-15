// Tools module — local types and pure helpers (unit tested in util.test.ts).

export interface CatalogItem {
  kind: 'mcp_service' | 'uc_function'
  source: 'managed' | 'project'
  full_name: string
  name: string
  label: string
  description: string
  risk: string
  connection?: string | null
  user_login?: boolean
  login_url?: string
  params?: { name: string; type: string; comment?: string }[]
  returns?: string
  registered_by?: string | null
}

export interface ListedTool { name: string; description: string; selectable: boolean; reason?: string | null; default: boolean }

export const SQL_TYPES = ['STRING', 'INT', 'BIGINT', 'DOUBLE', 'DECIMAL(18,2)', 'BOOLEAN', 'DATE', 'TIMESTAMP']
export const IDENT_RE = /^[a-z][a-z0-9_]{1,40}$/

/** Catalog name → Spec tool id (lowercase, underscores, starts with a letter, 2–41 chars). */
export function toolIdFrom(name: string): string {
  let s = name.toLowerCase().split('.').pop()!.replace(/[^a-z0-9_]+/g, '_').replace(/_{2,}/g, '_').replace(/^_+|_+$/g, '')
  if (!/^[a-z]/.test(s)) s = `t_${s}`
  if (s.length < 2) s = `${s}_tool`
  return s.slice(0, 41)
}

export function groupCatalog(items: CatalogItem[]): { managed: CatalogItem[]; project: CatalogItem[]; functions: CatalogItem[] } {
  return {
    managed: items.filter((i) => i.kind === 'mcp_service' && i.source === 'managed'),
    project: items.filter((i) => i.kind === 'mcp_service' && i.source === 'project'),
    functions: items.filter((i) => i.kind === 'uc_function'),
  }
}

/** Default selection = what the server marks as default (Skills MCP → load_skill · get_skill_files). */
export function defaultSelection(tools: ListedTool[]): string[] {
  return tools.filter((t) => t.selectable && t.default).map((t) => t.name)
}

export function toggle(list: string[], name: string): string[] {
  return list.includes(name) ? list.filter((n) => n !== name) : [...list, name]
}

/** https only, host required (the server rejects the rest too). */
export function urlOk(u: string): boolean {
  try {
    const x = new URL(u)
    return x.protocol === 'https:' && !!x.hostname
  } catch {
    return false
  }
}
