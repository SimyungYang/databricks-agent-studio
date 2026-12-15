// Local helpers of the data-connection module (no shared types are changed).

export interface Connection {
  id: string
  project_id: string
  project_key?: string
  kind: 'genie' | 'search' | 'terms' | 'metric_view' | 'external'
  name: string
  display_name: string
  description?: string
  status: string
  resource_ref?: string | null
  config?: any
  retrieval?: Retrieval | null
  created_by?: string
  updated_at?: string
  used_by?: number
}

export interface Retrieval {
  mode: 'hybrid' | 'ann' | 'full_text'
  rerank: boolean
  rerank_columns?: string[]
  top_k: number
  candidates: number
  score_threshold?: number | null
  static_filters: Record<string, string | string[]>
  query_rewrite: 'none' | 'rewrite' | 'hyde' | 'multi_query'
  multi_query_n?: number
  synonyms_block?: string | null
  expand?: 'none' | 'neighbors' | 'parent_doc'
  expand_n?: number
  max_chunks_per_doc: number
  code_match: boolean
  code_pattern?: string
}

export const DEFAULT_RETRIEVAL: Retrieval = {
  mode: 'hybrid', rerank: false, rerank_columns: ['chunk_to_retrieve', 'doc_title'], top_k: 8, candidates: 50,
  score_threshold: null, static_filters: {}, query_rewrite: 'rewrite', multi_query_n: 3, synonyms_block: null,
  expand: 'neighbors', expand_n: 1, max_chunks_per_doc: 3, code_match: true,
}

export const KIND_LABEL: Record<string, string> = {
  genie: '정형 데이터', search: '문서', terms: '업무 용어', metric_view: '지표 정의', external: '외부 원천',
}

export const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: '초안', tone: 'info' },
  building: { label: '만드는 중', tone: 'warn' },
  indexing: { label: '색인 중', tone: 'warn' },
  ready: { label: '사용 가능', tone: 'ok' },
  failed: { label: '실패', tone: 'err' },
  archived: { label: '보관됨', tone: 'info' },
}

export const MODE_LABEL: Record<string, string> = { hybrid: '하이브리드 (의미 + 키워드)', ann: '벡터 (의미)', full_text: '키워드' }
export const REWRITE_LABEL: Record<string, string> = {
  none: '쓰지 않음', rewrite: '질의 재작성', hyde: '가상 답변으로 검색', multi_query: '여러 표현으로 검색',
}
export const CHUNKING_LABEL: Record<string, string> = {
  semantic: '의미 단위 (권장)', fixed_256: '고정 256자', fixed_512: '고정 512자', fixed_1024: '고정 1024자',
}
export const STEP_LABEL: Record<string, string> = {
  files: '파일 확인', parse: '파싱', chunk: '청킹 · 메타', acl: '문서 권한', index: '색인', evalset: '평가셋',
  validate: '예제 SQL 점검', space: 'Genie Agent', grant: '그룹 권한', test: '시험 질문',
}

export function retrievalLabel(r: Partial<Retrieval>): string {
  const parts = [({ hybrid: '하이브리드', ann: '벡터', full_text: '키워드' } as any)[r.mode || 'hybrid'] || '하이브리드']
  if (r.rerank) parts.push('리랭커')
  if (r.code_match !== false) parts.push('코드 일치')
  const rw = r.query_rewrite || 'none'
  if (rw !== 'none') parts.push(({ rewrite: '질의 재작성', hyde: '가상 답변', multi_query: '다중 질의' } as any)[rw] || rw)
  if (r.synonyms_block) parts.push('동의어')
  return parts.join(' + ')
}

/** `key=value` lines → static filter object (`a,b` → list). */
export function parseFilters(text: string): Record<string, string | string[]> {
  const out: Record<string, string | string[]> = {}
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line || !line.includes('=')) continue
    const [k, ...rest] = line.split('=')
    const v = rest.join('=').trim()
    const key = k.trim()
    if (!key || !v) continue
    out[key] = v.includes(',') ? v.split(',').map((s) => s.trim()).filter(Boolean) : v
  }
  return out
}

export function filtersText(f: Record<string, string | string[]> | undefined): string {
  return Object.entries(f || {}).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(',') : v}`).join('\n')
}

/** Folder → groups text (`hr=grp-a,grp-b` per line). */
export function parseFolderGroups(text: string): Record<string, string[]> {
  const out: Record<string, string[]> = {}
  for (const [k, v] of Object.entries(parseFilters(text))) out[k] = Array.isArray(v) ? v : [v]
  return out
}

export interface SpecFragment { tools: any[]; knowledge: any[]; instructions_hint: string }

/** Merge a combined preset into an agent draft (dedupe tools by id, knowledge by block, append the hint once). */
export function mergeFragment(spec: any, frag: SpecFragment): any {
  const out = JSON.parse(JSON.stringify(spec || {}))
  const s = (out.spec = out.spec || {})
  const tools: any[] = s.tools || []
  for (const t of frag.tools) if (!tools.some((x) => x.id === t.id)) tools.push(t)
  s.tools = tools
  const kn: any[] = s.knowledge || []
  for (const k of frag.knowledge) {
    const i = kn.findIndex((x) => x.block === k.block)
    if (i >= 0) kn[i] = { ...kn[i], ...k }
    else kn.push(k)
  }
  s.knowledge = kn
  if (frag.instructions_hint) {
    const ins = (s.instructions = s.instructions || {})
    const text: string = ins.text || ''
    if (!text.includes(frag.instructions_hint)) ins.text = (text ? text.trimEnd() + '\n\n' : '') + '## 데이터 사용 규칙\n' + frag.instructions_hint
  }
  if (s.harness?.mode === 'passthrough' && (s.tools.length !== 1 || s.knowledge.length)) s.harness = { ...s.harness, mode: 'agent' }
  return out
}

export function toSlug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').replace(/^[^a-z]+/, '').slice(0, 48)
}

export function fmtPct(v?: number | null) {
  return v === undefined || v === null ? '—' : `${Math.round(v * 100)}%`
}
