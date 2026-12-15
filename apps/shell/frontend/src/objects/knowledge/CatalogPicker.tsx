// Unity Catalog 탐색기 — 왼쪽 트리 · 가운데 검색 · 결과 · 오른쪽 미리보기 · 위쪽 고른 표 칩 (spec 5.12 표 고르기).
// 모든 호출은 요청 사용자 권한(OBO) — 내가 볼 수 있는 것만 나옵니다.
import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, EmptyState, ErrorState, Loading, Note, Pagination, fmtAgo } from '../../shared/kit'
import { AccessBadge, RequestAccessButton, canRequest, useAccess } from './access'

export interface TableRef { name: string; kind: string; comment?: string | null }
const KIND_LABEL: Record<string, string> = { table: '표', view: '뷰', metric_view: '지표', foreign: '외부 표' }
export const MAX_TABLES = 50

export function CatalogPicker({ picked, onChange, project }: { picked: TableRef[]; onChange: (t: TableRef[]) => void; project: string }) {
  const [cat, setCat] = useState('')
  const [sch, setSch] = useState('')
  const [mode, setMode] = useState<'browse' | 'search' | 'ask'>('browse')
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const [task, setTask] = useState('')
  const [kind, setKind] = useState('')
  const [page, setPage] = useState(1)
  const [focus, setFocus] = useState<string | null>(null)
  const cats = useQuery({ queryKey: ['catalog', 'catalogs'], queryFn: () => api<any>('/api/catalog/catalogs?size=200') })
  const schemas = useQuery({ queryKey: ['catalog', 'schemas', cat], enabled: !!cat, queryFn: () => api<any>(`/api/catalog/schemas?catalog=${encodeURIComponent(cat)}`) })
  const tables = useQuery({ queryKey: ['catalog', 'tables', cat, sch, kind, page], enabled: mode === 'browse' && !!cat && !!sch,
    queryFn: () => api<any>(`/api/catalog/tables?catalog=${encodeURIComponent(cat)}&schema=${encodeURIComponent(sch)}${kind ? `&kind=${kind}` : ''}&page=${page}&size=20`) })
  const found = useQuery({ queryKey: ['catalog', 'search', term, cat, page], enabled: mode === 'search' && term.length >= 2,
    queryFn: () => api<any>(`/api/catalog/search?q=${encodeURIComponent(term)}${cat ? `&catalog=${encodeURIComponent(cat)}` : ''}&page=${page}&size=20`) })
  const rec = useMutation({ mutationFn: () => api<any>('/api/catalog/recommend', { method: 'POST', json: { task, project, catalog: cat || null } }) })
  const has = (n: string) => picked.some((p) => p.name === n)
  const toggle = (t: TableRef) => onChange(has(t.name) ? picked.filter((p) => p.name !== t.name) : picked.length >= MAX_TABLES ? picked : [...picked, t])
  const result = mode === 'browse' ? tables : found
  const items: any[] = mode === 'ask' ? rec.data?.items || [] : result.data?.items || []
  const acc = useAccess(items.map((t: any) => ({ name: t.name, kind: t.kind })))
  return (
    <div className="stack">
      <div className="between">
        <div className="chips">
          {picked.map((t) => <Chip key={t.name} size="sm" on onClick={() => toggle(t)}>{t.name.split('.').slice(1).join('.')} ×</Chip>)}
          {!picked.length && <span className="small muted">아직 고른 표가 없습니다 — 아래에서 찾아 고르세요</span>}
        </div>
        <span className="xsmall muted">{picked.length} / {MAX_TABLES}개</span>
      </div>
      <div className="chips">
        {([['browse', '카탈로그에서 고르기'], ['search', '이름 · 설명 · 열로 찾기'], ['ask', '질문으로 찾기']] as const).map(([m, l]) => (
          <Chip key={m} size="sm" on={mode === m} onClick={() => { setMode(m); setPage(1) }}>{l}</Chip>
        ))}
      </div>
      <div className="grid" style={{ gridTemplateColumns: '260px minmax(0, 1fr) 320px', alignItems: 'start' }}>
        <Card>
          <div className="xsmall muted mb8">카탈로그</div>
          {cats.isLoading && <Loading rows={3} />}
          {cats.error && <ErrorState error={cats.error} compact />}
          <div className="subnav" style={{ maxHeight: 420, overflow: 'auto' }}>
            {(cats.data?.items || []).filter((c: any) => c.name !== 'system').map((c: any) => (
              <div key={c.name}>
                <button type="button" title={c.name} className={`ellipsis ${cat === c.name && !sch ? 'on' : ''}`} style={{ display: 'block', width: '100%' }} onClick={() => { setCat(cat === c.name ? '' : c.name); setSch(''); setPage(1) }}>{c.name}</button>
                {cat === c.name && (schemas.data?.items || []).map((s: any) => (
                  <button key={s.name} type="button" title={s.name} className={`ellipsis ${sch === s.name ? 'on' : ''}`} style={{ paddingLeft: 26, display: 'block', width: '100%' }}
                    onClick={() => { setSch(s.name); setMode('browse'); setPage(1) }}>{s.name}</button>
                ))}
              </div>
            ))}
          </div>
        </Card>
        <Card>
          {mode === 'browse' && (
            <div className="row nowrap mb8">
              <span className="small strong grow ellipsis">{cat && sch ? `${cat}.${sch}` : '왼쪽에서 카탈로그 · 스키마를 고르세요'}</span>
              <select className="select" style={{ width: 120 }} value={kind} onChange={(e) => { setKind(e.target.value); setPage(1) }} aria-label="종류">
                <option value="">모든 종류</option><option value="table">표</option><option value="view">뷰</option><option value="metric_view">지표</option>
              </select>
            </div>
          )}
          {mode === 'search' && (
            <form className="row nowrap mb8" onSubmit={(e) => { e.preventDefault(); setTerm(q.trim()); setPage(1) }}>
              <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={`예: 설비, 불량, line_id${cat ? ` (${cat} 안에서)` : ''}`} />
              <Button type="submit" disabled={q.trim().length < 2}>찾기</Button>
            </form>
          )}
          {mode === 'ask' && (
            <div className="stack mb8">
              <textarea className="textarea" style={{ minHeight: 60 }} value={task} onChange={(e) => setTask(e.target.value)}
                placeholder="에이전트가 할 일을 적으세요 — 예: 설비별 불량률과 정지 시간을 월별로 보고 싶다" />
              <div className="row"><Button disabled={task.trim().length < 3 || !project || rec.isPending} onClick={() => rec.mutate()}>{rec.isPending ? '찾는 중…' : '표 추천 받기'}</Button>
                {!project && <span className="xsmall muted">과제를 먼저 고르세요</span>}</div>
              {rec.error && <ErrorState error={rec.error} compact />}
            </div>
          )}
          {mode !== 'ask' && result.isLoading && <Loading rows={4} />}
          {mode !== 'ask' && result.error && <ErrorState error={result.error} compact />}
          {((mode === 'browse' && tables.data) || (mode === 'search' && found.data) || (mode === 'ask' && rec.data)) && !items.length && (
            <EmptyState icon="search" title="볼 수 있는 표가 없습니다">권한이 없는 표는 보이지 않습니다.</EmptyState>
          )}
          <div className="stack tight">
            {items.map((t: any) => (
              <div key={t.name} className="row nowrap" style={{ padding: '7px 4px', borderBottom: '1px solid var(--c-line-soft)', background: focus === t.name ? 'var(--c-surface-2)' : undefined }}>
                <input type="checkbox" checked={has(t.name)} disabled={!has(t.name) && picked.length >= MAX_TABLES} onChange={() => toggle({ name: t.name, kind: t.kind, comment: t.comment })} aria-label={t.name} />
                <button type="button" className="grow" style={{ border: 0, background: 'none', textAlign: 'left', padding: 0 }} onClick={() => setFocus(t.name)}>
                  <div className="small strong ellipsis">{t.short || t.name.split('.').pop()} <span className="faint" style={{ fontWeight: 400 }}>{t.name.split('.').slice(0, 2).join('.')}</span></div>
                  <div className="xsmall muted ellipsis">{t.reason || t.comment || (t.matched ? `맞은 곳: ${t.matched}` : '설명 없음')}</div>
                </button>
                <Badge tone="outline">{KIND_LABEL[t.kind] || t.kind}</Badge>
                <AccessBadge a={acc.data?.[t.name]} name={t.name} />
                {canRequest(acc.data?.[t.name]) && <RequestAccessButton size="xs" asset={{ name: t.name, kind: t.kind, short: t.short }} />}
              </div>
            ))}
          </div>
          {mode !== 'ask' && result.data && result.data.total > 20 && <Pagination page={result.data.page} size={20} total={result.data.total} onPage={setPage} />}
        </Card>
        <TablePreview name={focus} picked={!!focus && has(focus)} onPick={(t) => toggle(t)} />
      </div>
    </div>
  )
}

function TablePreview({ name, picked, onPick }: { name: string | null; picked: boolean; onPick: (t: TableRef) => void }) {
  const d = useQuery({ queryKey: ['catalog', 'table', name], enabled: !!name, queryFn: () => api<any>(`/api/catalog/tables/${encodeURIComponent(name!)}`) })
  const acc = useQuery({ queryKey: ['catalog', 'access', name], enabled: !!name, queryFn: () => api<any>(`/api/catalog/tables/${encodeURIComponent(name!)}/access`) })
  const lin = useQuery({ queryKey: ['catalog', 'lineage', name], enabled: !!name, queryFn: () => api<any>(`/api/catalog/tables/${encodeURIComponent(name!)}/lineage`) })
  const [showSample, setShowSample] = useState(false)
  const smp = useQuery({ queryKey: ['catalog', 'sample', name], enabled: !!name && showSample && acc.data?.can_read, queryFn: () => api<any>(`/api/catalog/tables/${encodeURIComponent(name!)}/sample`) })
  if (!name) return <Card flat><div className="small muted">표를 누르면 열 · 설명 · 샘플 · 관련 표를 여기서 봅니다.</div></Card>
  return (
    <Card>
      {d.isLoading && <Loading rows={4} />}
      {d.error && <ErrorState error={d.error} compact />}
      {d.data && (
        <div className="stack">
          <div>
            <div className="strong">{d.data.short}</div>
            <div className="xsmall muted">{d.data.comment || '표 설명이 없습니다'}</div>
          </div>
          <div className="xsmall muted">열 {d.data.columns.length}개 · 설명 있는 열 {d.data.described}개{d.data.rows ? ` · 약 ${Number(d.data.rows).toLocaleString()}행` : ''} · 바뀐 때 {fmtAgo(d.data.updated_at ? new Date(d.data.updated_at).toISOString() : null)}</div>
          {acc.data && !acc.data.can_read && <Note tone="warn" actions={<RequestAccessButton asset={{ name: d.data.name, kind: d.data.kind === 'view' || d.data.kind === 'metric_view' ? 'table' : d.data.kind, short: d.data.short }} />}>읽을 권한이 없습니다 — 권한을 받기 전에는 답에 쓰이지 않습니다.</Note>}
          {!!d.data.pii.length && <Note tone="warn">개인정보로 보이는 열: {d.data.pii.join(', ')} — 지시문에서 이 열을 답에 그대로 쓰지 않게 하세요.</Note>}
          <div style={{ maxHeight: 200, overflow: 'auto' }}>
            <table className="tbl"><tbody>{d.data.columns.slice(0, 60).map((c: any) => (
              <tr key={c.name}><td className="xsmall" style={{ padding: '5px 8px' }}><b>{c.name}</b> <span className="faint">{c.type}</span><div className="muted">{c.comment || ''}</div></td></tr>
            ))}</tbody></table>
          </div>
          {!showSample ? <Button size="sm" variant="ghost" disabled={!acc.data?.can_read} onClick={() => setShowSample(true)}>샘플 5행 보기</Button> : (
            smp.isLoading ? <Loading rows={2} /> : smp.error ? <ErrorState error={smp.error} compact /> : smp.data && (
              <div style={{ overflow: 'auto', maxHeight: 180 }}>
                <table className="tbl"><thead><tr>{smp.data.columns.slice(0, 8).map((c: string) => <th key={c} style={{ padding: '5px 8px' }}>{c}</th>)}</tr></thead>
                  <tbody>{smp.data.rows.map((r: any[], i: number) => <tr key={i}>{r.slice(0, 8).map((v, j) => <td key={j} className="xsmall" style={{ padding: '5px 8px' }}>{String(v ?? '')}</td>)}</tr>)}</tbody></table>
              </div>
            ))}
          {!!(lin.data?.upstream?.length || lin.data?.downstream?.length) && (
            <div className="xsmall">
              <div className="muted mb8">관련 표 (계보)</div>
              <div className="chips">{[...(lin.data.upstream || []), ...(lin.data.downstream || [])].slice(0, 8).map((n: string) => (
                <Chip key={n} size="sm" onClick={() => onPick({ name: n, kind: 'table' })}>{n.split('.').pop()}</Chip>
              ))}</div>
            </div>
          )}
          <Button size="sm" variant={picked ? 'secondary' : 'primary'} onClick={() => onPick({ name: d.data.name, kind: d.data.kind, comment: d.data.comment })}>{picked ? '빼기' : '이 표 고르기'}</Button>
        </div>
      )}
    </Card>
  )
}
