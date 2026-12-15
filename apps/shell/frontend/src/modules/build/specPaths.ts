// Form ↔ Agent Spec serialization helpers (harness spec 5.4, rules S1–S13). Pure functions → unit-tested.

export function getPath(obj: any, path: string): any {
  return path.split('.').reduce((o, k) => (o == null ? undefined : o[k]), obj)
}

/** Immutable set (S1: the form is a window onto one Spec JSON; unknown keys survive — S12). */
export function setPath<T>(obj: T, path: string, value: unknown): T {
  const keys = path.split('.')
  const clone: any = Array.isArray(obj) ? [...(obj as any)] : { ...(obj as any) }
  let cur = clone
  for (let i = 0; i < keys.length - 1; i++) {
    const k = keys[i]
    const next = cur[k]
    cur[k] = Array.isArray(next) ? [...next] : { ...(next ?? {}) }
    cur = cur[k]
  }
  cur[keys[keys.length - 1]] = value
  return clone
}

/** S4: overrides keep only keys whose value differs from the profile. */
export function diffOverrides(profile: Record<string, any>, values: Record<string, any>): Record<string, any> {
  const out: Record<string, any> = {}
  for (const [k, v] of Object.entries(values)) {
    if (k in profile && profile[k] !== v) out[k] = v
  }
  return out
}

/** S6: switching profile drops overrides the new profile does not know; returns the dropped keys. */
export function pruneOverrides(newProfile: Record<string, any>, overrides: Record<string, any>) {
  const kept: Record<string, any> = {}
  const dropped: string[] = []
  for (const [k, v] of Object.entries(overrides || {})) {
    if (k in newProfile) kept[k] = v
    else dropped.push(k)
  }
  return { kept, dropped }
}

/** S9: write / external tools always ask for approval. */
export function normalizeTool(t: any): any {
  if (t.risk && t.risk !== 'read') return { ...t, approval: 'ask' }
  return t
}

/** S2: identity fields are pinned to the server's values before sending. */
export function pinIdentity(spec: any, original: any): any {
  return setPath(setPath(spec, 'metadata.name', original.metadata.name), 'metadata.project', original.metadata.project)
}

/** S13: map a validation issue to a form section. */
export function sectionOf(issue: { rule: string; loc: string; message: string }): string {
  const byRule: Record<string, string> = {
    R01: 'runtime', R02: 'runtime', R14: 'runtime', R03: 'tools', R06: 'tools', R07: 'tools',
    R04: 'channels', R05: 'channels', R11: 'memory', R15: 'harness',
  }
  if (byRule[issue.rule]) return byRule[issue.rule]
  const m = /^spec\.(\w+)/.exec(issue.loc || '')
  if (m) return ({ instructions: 'instructions', model: 'model', skills: 'skills', tools: 'tools', knowledge: 'knowledge',
    memory: 'memory', harness: 'harness', policy: 'policy', evaluation: 'evaluation', channels: 'channels',
    runtime: 'runtime' } as Record<string, string>)[m[1]] || 'instructions'
  if ((issue.loc || '').startsWith('metadata')) return 'instructions'
  return 'instructions'
}

/** Text area (one item per line) ↔ string list. */
export function linesToList(s: string): string[] {
  return s.split('\n').map((x) => x.trim()).filter(Boolean)
}
