// 데이터 · 지식 — local helpers. Kit promotion candidates: Wizard (left steps + body + 이전/다음), ProjectSelect.
import type { ReactNode } from 'react'
import { Badge, Button, Card, StatusBadge, type Tone } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { useWho } from '../../shared/role'
import { useProject } from '../../shared/store'

/** Block kinds as people read them. 'external' = 외부 원천 (connector gallery). */
export const KINDS: { id: string; label: string; hint: string; api: string[] }[] = [
  { id: 'docs', label: '문서', hint: '규정 · 매뉴얼 · 보고서 폴더를 검색할 수 있게', api: ['search'] },
  { id: 'table', label: '정형 데이터', hint: '표 · 지표로 데이터 질문에 답하게', api: ['genie', 'metric_view'] },
  { id: 'terms', label: '업무 의미', hint: '사내 용어 · 지표 뜻을 데이터와 연결', api: ['terms'] },
  { id: 'external', label: '외부 원천', hint: '사내 다른 시스템 · 외부 DB · 메시지 도구', api: ['external'] },
]
export const KIND_OF_API: Record<string, string> = { search: 'docs', genie: 'table', metric_view: 'table', terms: 'terms', external: 'external' }
export const KIND_LABEL: Record<string, string> = { search: '문서', genie: '정형 데이터', metric_view: '지표 정의', terms: '업무 의미', external: '외부 원천' }

export interface Conn {
  id: string; project_id: string; project_key?: string; kind: string; name: string; display_name: string
  description?: string; status: string; resource_ref?: string | null; config?: any; retrieval?: any
  created_by?: string; updated_at?: string; used_by?: number
}

const CONN_STATUS: Record<string, [string, Tone]> = {
  draft: ['초안', 'neutral'], building: ['만드는 중', 'info'], indexing: ['색인 중', 'info'], ready: ['사용 가능', 'ok'],
  failed: ['실패', 'err'], archived: ['보관됨', 'plain'], deleted: ['삭제됨', 'plain'],
}
export function ConnStatus({ value }: { value?: string | null }) {
  const s = CONN_STATUS[value || '']
  if (!s) return <StatusBadge value={value} />
  return <Badge tone={s[1]}>{s[1] === 'info' && <span className="dotc" />}{s[0]}</Badge>
}

/** One-line summary under the name (문서 1,284건 · 조각 18,920 / 표 3개 · 지표 4개 / 용어 132개 / 원천 · 방식). */
export function connSummary(c: Conn): string {
  const cfg = c.config || {}
  if (c.kind === 'search') {
    const parts = [cfg.documents != null ? `문서 ${Number(cfg.documents).toLocaleString()}건` : null,
      cfg.chunks != null ? `조각 ${Number(cfg.chunks).toLocaleString()}개` : null]
    return parts.filter(Boolean).join(' · ') || (c.status === 'indexing' ? '색인 중' : '문서')
  }
  if (c.kind === 'genie') {
    const g = cfg.genie || {}
    return `표 ${(g.tables || []).length}개${(g.metric_views || []).length ? ` · 지표 ${(g.metric_views || []).length}개` : ''}`
  }
  if (c.kind === 'metric_view') return '지표 정의'
  if (c.kind === 'terms') return `용어 ${(cfg.items || []).length}개`
  if (c.kind === 'external') return [cfg.source_name, METHOD_LABEL[cfg.method] || null].filter(Boolean).join(' · ') || '외부 원천'
  return ''
}
export const METHOD_LABEL: Record<string, string> = { replicate: '복제 적재', live: '실시간 조회', tool: '도구로 호출' }
// 분류 배지는 색 없이 (디자인 규칙: 노코드 · 복제 적재 같은 분류는 중립 외곽선)
export const METHOD_TONE: Record<string, Tone> = { replicate: 'outline', live: 'outline', tool: 'outline' }

/** Projects where the caller can build (owners · developers · admin). */
export function useBuilderProjects() {
  const me = useMe()
  const who = useWho()
  return (me.data?.projects || []).filter((p) => p.status === 'active' && (who.isAdmin || p.roles.includes('owners') || p.roles.includes('developers')))
}

export function ProjectSelect({ value, onChange }: { value: string; onChange: (k: string) => void }) {
  const items = useBuilderProjects()
  const store = useProject()
  return (
    <select className="select" value={value} onChange={(e) => { onChange(e.target.value); store.set(e.target.value || null) }} aria-label="과제">
      <option value="">과제 고르기</option>
      {items.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
    </select>
  )
}

/** Wizard frame: numbered steps on the left, one card on the right with 이전 · 다음 (spec 5.12 마법사). */
export function Wizard({ steps, at, onPick, children, canNext, onNext, nextLabel, onPrev, busy, footer }: {
  steps: string[]; at: number; onPick?: (i: number) => void; children: ReactNode; canNext: boolean
  onNext?: () => void; nextLabel?: string; onPrev?: () => void; busy?: boolean; footer?: ReactNode
}) {
  return (
    <div className="wizard">
      <div className="wsteps">
        {steps.map((s, i) => (
          <button key={s} type="button" className={`wstep ${i === at ? 'on' : i < at ? 'done' : ''}`} disabled={i > at} onClick={() => i < at && onPick?.(i)}>
            <span className="n">{i + 1}</span>{s}
          </button>
        ))}
      </div>
      <Card>
        <h3 className="strong" style={{ fontSize: 'var(--fs-lg)', margin: '0 0 14px' }}>{at + 1}. {steps[at]}</h3>
        {children}
        <div className="between mt20" style={{ borderTop: '1px solid var(--c-line-soft)', paddingTop: 14 }}>
          <Button variant="ghost" disabled={at === 0 && !onPrev} onClick={onPrev}>이전</Button>
          {footer ?? (onNext && <Button variant="primary" disabled={!canNext || busy} onClick={onNext}>{nextLabel || '다음'}</Button>)}
        </div>
      </Card>
    </div>
  )
}

export function fmtBytes(n?: number | null): string {
  if (n == null) return '—'
  if (n < 1024) return `${n}B`
  if (n < 1024 ** 2) return `${Math.round(n / 1024)}KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)}MB`
  return `${(n / 1024 ** 3).toFixed(1)}GB`
}

/** Display name → block name the server accepts (lowercase · digits · underscore, 3~48, starts with a letter). */
export function toSlug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').replace(/^[^a-z]+/, '').slice(0, 48).replace(/_+$/, '')
}

/** Block name: the slug when the display name is latin, else a stable fallback (kind + time). */
export function blockName(display: string, prefix: string, now = Date.now()): string {
  const s = toSlug(display)
  return s.length >= 3 ? s : `${prefix}_${(now % 1_000_000).toString(36)}`
}
