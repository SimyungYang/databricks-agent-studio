// 카탈로그 탭 — 카탈로그 → 스키마 → 표 · 뷰 · 지표 · 외부 표, 오른쪽에 표 상세(열 · 설명 · 담당 · 최신성).
// 모두 내 권한(OBO)으로 Unity Catalog 를 읽음 (/api/catalog/*). 빈 설명은 "설명 초안 만들기"로 검토 탭에 올림.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, EmptyState, ErrorState, Loading, Note, Pagination, fmtAgo, fmtTime, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { AccessBadge, RequestAccessButton, canRequest, useAccess } from './access'
import { rowStyle } from './ready'

const KIND: Record<string, string> = { table: '표', view: '뷰', metric_view: '지표', foreign: '외부 표' }

/** 과제 스키마 agt_<키> → 과제 키 (설명 초안을 어느 과제 검토로 보낼지 기본값). */
export function projectOfSchema(schema: string, keys: string[]): string | null {
  return keys.find((k) => `agt_${k.replace(/-/g, '_')}` === schema) || null
}

/** 설명 채운 정도 (열 설명 수 / 열 수, 0~100). */
export function describedPct(described: number, columns: number): number {
  return columns ? Math.round((100 * described) / columns) : 0
}

export function CatalogTab() {
  const [cat, setCat] = useState('')
  const [sch, setSch] = useState('')
  const [kind, setKind] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [sel, setSel] = useState<string | null>(null)
  const cats = useQuery({ queryKey: ['catalog', 'catalogs'], queryFn: () => api<any>('/api/catalog/catalogs?size=200') })
  const schemas = useQuery({ queryKey: ['catalog', 'schemas', cat], enabled: !!cat, queryFn: () => api<any>(`/api/catalog/schemas?catalog=${encodeURIComponent(cat)}&size=200`) })
  const tables = useQuery({ queryKey: ['catalog', 'tables', cat, sch, kind, q, page], enabled: !!cat && !!sch,
    queryFn: () => api<any>(`/api/catalog/tables?catalog=${encodeURIComponent(cat)}&schema=${encodeURIComponent(sch)}${kind ? `&kind=${kind}` : ''}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ''}&page=${page}&size=25`) })
  const items: any[] = (tables.data?.items || []).filter((t: any) => !String(t.short).startsWith('__'))
  return (
    <div className="grid" style={{ gridTemplateColumns: '240px minmax(0, 1fr) 380px', gap: 12, alignItems: 'start' }}>
      <Card pad={false}>
        <div className="small strong" style={{ padding: '10px 12px' }}>카탈로그</div>
        {cats.isLoading && <Loading rows={4} />}
        {cats.error && <ErrorState error={cats.error} onRetry={() => cats.refetch()} />}
        <div style={{ maxHeight: 560, overflow: 'auto' }}>
          {(cats.data?.items || []).map((c: any) => (
            <div key={c.name}>
              <button type="button" style={rowStyle(cat === c.name)}
                onClick={() => { setCat(cat === c.name ? '' : c.name); setSch(''); setSel(null); setPage(1) }}>
                <span className="mono small ellipsis">{c.name}</span>
              </button>
              {cat === c.name && (schemas.isLoading ? <div className="xsmall muted" style={{ padding: '4px 24px' }}>불러오는 중…</div>
                : (schemas.data?.items || []).filter((s: any) => s.name !== 'information_schema').map((s: any) => (
                  <button key={s.name} type="button" style={rowStyle(sch === s.name, 26)}
                    onClick={() => { setSch(s.name); setSel(null); setPage(1) }}>
                    <span className="mono xsmall ellipsis">{s.name}</span>
                  </button>
                )))}
            </div>
          ))}
        </div>
      </Card>
      <div className="stack">
        {!sch && <Card><EmptyState icon="table" title="왼쪽에서 카탈로그 · 스키마를 고르세요">내가 볼 수 있는 것만 나옵니다.</EmptyState></Card>}
        {sch && <>
          <div className="row" style={{ gap: 8 }}>
            <span className="mono small">{cat}.{sch}</span>
            <input className="input" style={{ maxWidth: 220 }} value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} placeholder="이 스키마에서 찾기" aria-label="표 찾기" />
            <div className="chips" style={{ marginLeft: 'auto' }}>
              {[['', '전체'], ['table', '표'], ['view', '뷰'], ['metric_view', '지표']].map(([k, l]) => <Chip key={k} size="sm" on={kind === k} onClick={() => { setKind(k); setPage(1) }}>{l}</Chip>)}
            </div>
          </div>
          <Card pad={false}>
            {tables.isLoading && <Loading rows={6} />}
            {tables.error && <ErrorState error={tables.error} onRetry={() => tables.refetch()} />}
            {tables.data && !items.length && <EmptyState icon="table" title="이 스키마에 맞는 표가 없습니다" />}
            {!!items.length && (
              <table className="tbl">
                <thead><tr><th>이름</th><th>종류</th><th>열</th><th>담당</th><th>바뀐 때</th></tr></thead>
                <tbody>{items.map((t: any) => (
                  <tr key={t.name} className={`click ${sel === t.name ? 'on' : ''}`} onClick={() => setSel(t.name)}>
                    <td style={{ maxWidth: 320 }}><div className="name mono">{t.short}</div><div className="desc ellipsis">{t.comment || '설명 없음'}</div></td>
                    <td><Badge tone="outline">{KIND[t.kind] || t.kind}</Badge></td>
                    <td className="small">{t.columns || '—'}</td>
                    <td className="xsmall muted ellipsis" style={{ maxWidth: 140 }}>{t.owner}</td>
                    <td className="small muted">{t.updated_at ? fmtAgo(t.updated_at) : '—'}</td>
                  </tr>
                ))}</tbody>
              </table>
            )}
            {tables.data && <Pagination page={tables.data.page} size={25} total={tables.data.total} onPage={setPage} onSize={() => null} />}
          </Card>
        </>}
      </div>
      {sel ? <TableDetail full={sel} /> : <Card><div className="small muted">표를 고르면 열 · 설명 · 담당 · 최신성이 여기 나옵니다.</div></Card>}
    </div>
  )
}

export function TableDetail({ full }: { full: string }) {
  const nav = useNavigate()
  const me = useMe()
  const d = useQuery({ queryKey: ['catalog', 'table', full], queryFn: () => api<any>(`/api/catalog/tables/${encodeURIComponent(full)}`), retry: false })
  const acc = useAccess([{ name: full, kind: 'table' }])
  const keys = (me.data?.projects || []).filter((p) => p.status === 'active' && (p.role || p.roles?.length)).map((p) => p.key)
  const [, schema] = full.split('.')
  const [project, setProject] = useState<string>(projectOfSchema(schema, keys) || keys[0] || '')
  const draft = useMutation({
    mutationFn: () => api<any>('/api/knowledge/review/drafts', { method: 'POST', json: { project, table: full } }),
    onSuccess: (r) => {
      if (r.skipped) toast(r.skipped)
      else { toast(`설명 초안 ${r.created.length}건을 검토 대기에 올렸습니다`); nav('/knowledge?v=review') }
    },
    onError: (e: any) => toast(e.message || '초안을 만들지 못했습니다', 'err'),
  })
  if (d.isLoading) return <Card><Loading rows={6} /></Card>
  if (d.error) return <Card><ErrorState error={d.error} onRetry={() => d.refetch()} /></Card>
  const t = d.data
  const a = acc.data?.[full]
  const pct = describedPct(t.described || 0, (t.columns || []).length)
  const empty = (t.columns || []).length - (t.described || 0) + (t.comment ? 0 : 1)
  return (
    <Card className="kn-table-detail">
      <div className="between"><b className="strong mono ellipsis">{t.short}</b><AccessBadge a={a} name={full} /></div>
      <div className="xsmall muted mono mt4" style={{ wordBreak: 'break-all' }}>{t.name}</div>
      <div className="small mt8">{t.comment || <span className="muted">표 설명 없음</span>}</div>
      <div className="mt12 small" style={{ display: 'grid', gridTemplateColumns: '96px 1fr', gap: '4px 10px' }}>
        <div>종류</div><div>{KIND[t.kind] || t.kind}</div>
        <div>담당</div><div className="ellipsis">{t.owner || '—'}</div>
        <div>최신성</div><div>{t.updated_at ? `${fmtAgo(t.updated_at)} (${fmtTime(t.updated_at)})` : '—'}</div>
        <div>행</div><div>{t.rows ? Number(t.rows).toLocaleString() : '—'}</div>
        <div>설명 채운 정도</div><div>열 {t.described || 0} / {(t.columns || []).length} · {pct}%</div>
      </div>
      {!!(t.pii || []).length && <Note tone="warn">개인정보로 보이는 열: {t.pii.join(' · ')}</Note>}
      <div className="row mt12" style={{ gap: 6, flexWrap: 'wrap' }}>
        {canRequest(a) ? <RequestAccessButton asset={{ name: full, kind: 'table', short: t.short }} />
          : <Button size="sm" variant="primary" onClick={() => nav(`/knowledge/new/table?${t.kind === 'metric_view' ? 'mvs' : 'tables'}=${encodeURIComponent(full)}`)}>이 표로 지식 만들기</Button>}
        {t.link && <a className="btn sm ghost" href={t.link} target="_blank" rel="noopener noreferrer">Databricks 에서 열기 ↗</a>}
      </div>
      {empty > 0 && t.kind !== 'metric_view' && (
        <div className="mt12" style={{ borderTop: '1px solid var(--c-line-soft)', paddingTop: 10 }}>
          <div className="small">빈 설명 {empty}곳 — 과제 모델로 초안을 만들어 검토 대기에 올립니다 (UC 에는 과제 오너가 확인한 뒤 저장).</div>
          <div className="row mt8" style={{ gap: 6 }}>
            <select className="select" style={{ maxWidth: 200 }} value={project} onChange={(e) => setProject(e.target.value)} aria-label="검토할 과제">
              {!keys.length && <option value="">과제 없음</option>}
              {keys.map((k) => <option key={k} value={k}>{(me.data?.projects || []).find((p) => p.key === k)?.name || k}</option>)}
            </select>
            <Button size="sm" disabled={!project || draft.isPending} onClick={() => draft.mutate()}>{draft.isPending ? '초안 만드는 중…' : '설명 초안 만들기'}</Button>
          </div>
        </div>
      )}
      <table className="tbl mt12">
        <thead><tr><th>열</th><th>형식</th><th>설명</th></tr></thead>
        <tbody>{(t.columns || []).map((c: any) => (
          <tr key={c.name}><td className="mono xsmall">{c.name}</td><td className="xsmall muted">{c.type}</td>
            <td className="xsmall">{c.comment || <span className="muted">—</span>}{Object.keys(c.tags || {}).length > 0 && <div className="faint">{Object.entries(c.tags).map(([k, v]) => `${k}=${v}`).join(' · ')}</div>}</td></tr>
        ))}</tbody>
      </table>
    </Card>
  )
}
