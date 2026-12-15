// 사내 데이터 찾기 — 표 · 뷰 · 지표 · 볼륨 · 데이터 질문 에이전트를 이름 · 설명 · 열로 찾고, 내 권한 상태를 보고,
// 권한이 없으면 그 자리에서 요청합니다. 볼 권한(BROWSE)만 있는 자산도 결과에 나옵니다. 읽을 수 있으면 바로 연결로 이어집니다.
import { useState } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, EmptyState, ErrorState, Loading, Pagination, usePageParams } from '../../shared/kit'
import { AccessBadge, RequestAccessButton, canRequest, useAccess } from './access'

const KIND: Record<string, string> = { table: '표', view: '뷰', metric_view: '지표', volume: '문서 폴더', genie: '데이터 질문 에이전트', foreign: '외부 표' }

/** 옛 주소 /knowledge/find → 데이터 · 지식 › 찾기 탭 (검색어 · 종류 유지). */
export function FindPage() {
  const [sp] = useSearchParams()
  const n = new URLSearchParams(sp)
  n.set('v', 'find')
  return <Navigate to={`/knowledge?${n.toString()}`} replace />
}

export function FindTab() {
  const nav = useNavigate()
  const [sp, setSp] = useSearchParams()
  const term = sp.get('q') || ''
  const kind = sp.get('kind') || ''
  const [q, setQ] = useState(term)
  const pg = usePageParams(20)
  const r = useQuery({ queryKey: ['catalog', 'find', term, kind, pg.page, pg.size], enabled: term.length >= 2,
    queryFn: () => api<any>(`/api/catalog/find?q=${encodeURIComponent(term)}${kind ? `&kind=${kind}` : ''}&page=${pg.page}&size=${pg.size}`) })
  const items: any[] = r.data?.items || []
  const acc = useAccess(items.map((i) => ({ name: i.name, kind: i.kind })))
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); n.set('v', 'find'); if (v) n.set(k, v); else n.delete(k); n.delete('page'); setSp(n, { replace: true }) }
  const connect = (i: any) => i.kind === 'volume' ? nav(`/knowledge/new/docs?source=${encodeURIComponent('/Volumes/' + i.name.split('.').join('/'))}`)
    : i.kind === 'genie' ? nav('/knowledge/new/table?import=1')
    : nav(`/knowledge/new/table?${i.kind === 'metric_view' ? 'mvs' : 'tables'}=${encodeURIComponent(i.name)}`)
  return (
    <div>
      <div className="small muted mb8">회사 안의 표 · 문서 폴더 · 지표 · 데이터 질문 에이전트를 이름 · 설명 · 열로 찾습니다. 권한이 없는 것도 보이고, 그 자리에서 권한을 요청할 수 있습니다.</div>
      <form className="row nowrap mb16" onSubmit={(e) => { e.preventDefault(); set('q', q.trim()) }}>
        <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="예: 설비 정지, 불량률, line_id, 작업 표준서" aria-label="데이터 검색" />
        <Button type="submit" variant="primary" disabled={q.trim().length < 2}>찾기</Button>
      </form>
      {term && r.data && (
        <div className="chips mb16">
          <Chip size="sm" on={!kind} onClick={() => set('kind', '')}>전체</Chip>
          {Object.entries(r.data.counts || {}).map(([k, n]) => <Chip key={k} size="sm" on={kind === k} onClick={() => set('kind', k)}>{KIND[k] || k} <span className="faint">{n as number}</span></Chip>)}
        </div>
      )}
      {!term && <EmptyState icon="search" title="찾을 낱말을 적으세요">이름 · 설명 · 열 이름으로 찾습니다.</EmptyState>}
      {r.isLoading && <Loading rows={5} />}
      {r.error && <ErrorState error={r.error} onRetry={() => r.refetch()} />}
      {r.data && !items.length && <EmptyState icon="search" title="찾는 데이터가 없습니다">다른 낱말로 찾거나, 외부 원천으로 연결해 보세요.</EmptyState>}
      {!!items.length && (
        <>
          <Card pad={false}><table className="tbl"><thead><tr><th>이름</th><th>종류</th><th>위치</th><th>내 권한</th><th /></tr></thead>
            <tbody>{items.map((i) => {
              const a = acc.data?.[i.name]
              return (
                <tr key={i.name}>
                  <td style={{ maxWidth: 380 }}><div className="name">{i.short}</div><div className="desc ellipsis">{i.comment || (i.matched?.startsWith('column:') ? `열 ${i.matched.slice(7)} 에서 찾음` : '설명 없음')}</div></td>
                  <td><Badge tone="outline">{KIND[i.kind] || i.kind}</Badge></td>
                  <td className="xsmall muted">{i.kind === 'genie' ? '—' : i.name.split('.').slice(0, 2).join('.')}</td>
                  <td>{i.kind === 'genie' ? <Badge tone="plain">에이전트 권한</Badge> : <AccessBadge a={a} name={i.name} />}</td>
                  <td>{canRequest(a) ? <RequestAccessButton asset={{ name: i.name, kind: i.kind === 'view' || i.kind === 'metric_view' ? 'table' : i.kind, short: i.short }} />
                    : a?.can_read === false ? <span className="xsmall muted">이 작업 공간에서 쓸 수 없음</span>
                    : <Button size="sm" variant="ghost" onClick={() => connect(i)}>{i.kind === 'volume' ? '이 볼륨으로 지식 만들기' : i.kind === 'genie' ? '과제에 가져오기' : '이 표로 지식 만들기'}</Button>}</td>
                </tr>
              )
            })}</tbody></table></Card>
          <Pagination page={r.data.page} size={pg.size} total={r.data.total} onPage={pg.setPage} onSize={pg.setSize} />
        </>
      )}
    </div>
  )
}
