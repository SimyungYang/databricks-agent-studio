// 스킬 목록 — 목업 SkillsList (T190E): 탭(스킬 · 묶음 · 인증 대기 · 새 버전) · 왼쪽 분류 · 찾기 · 위험도 · 표준/과제 · 정렬 · 카드/표 · 쪽 넘김.
import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, EmptyState, ErrorState, Loading, PageHead, Pagination, usePageParams } from '../../shared/kit'
import { BundlesView } from './Bundles'
import {
  DEFAULT_FILTERS, KIND_LABEL, RISK_LABEL, RISK_TONE, SKILL_STATUS, SORTS, TABS, browseQuery, filtersFrom, filtersTo, skillTitle,
  type BrowseFilters, type SkillRow,
} from './logic'
import '../connections/e.css'

export interface BrowseResult {
  items: (SkillRow & { title?: string | null })[]; total: number; page: number; size: number
  counts: Record<string, number>; categories: { id: string; count: number }[]; popular: SkillRow[]; tools: string[]
}

export function SkillStatusBadge({ value }: { value?: string | null }) {
  const [label, tone] = SKILL_STATUS[value || ''] || [value || '—', 'plain']
  return <Badge tone={tone}>{label}</Badge>
}

export function skillHref(s: SkillRow): string | null {
  return s.id ? `/skills/${s.id}/overview` : `/skills/std/${encodeURIComponent(s.name)}/overview`
}

function RiskB({ r }: { r: SkillRow['risk'] }) {
  return <Badge tone={RISK_TONE[r]}>{RISK_LABEL[r] || r}</Badge>
}

export function SkillsList() {
  const [sp, setSp] = useSearchParams()
  const nav = useNavigate()
  const f = filtersFrom(sp)
  const view = sp.get('view') === 'table' ? 'table' : 'card'
  const pg = usePageParams(view === 'card' ? 24 : 20)
  const [q, setQ] = useState(f.q)
  useEffect(() => setQ(f.q), [f.q])
  const set = (patch: Partial<BrowseFilters> & { view?: string }) => {
    const { view: v, ...rest } = patch
    const next = filtersTo({ ...f, ...rest }, sp)
    if (v) { if (v === 'card') next.delete('view'); else next.set('view', v) }
    next.delete('page')
    setSp(next, { replace: true })
  }
  useEffect(() => {
    if (q === f.q) return
    const t = setTimeout(() => set({ q }), 350)
    return () => clearTimeout(t)
  }, [q]) // eslint-disable-line react-hooks/exhaustive-deps
  const qs = browseQuery({ ...f, mine: false }, pg.page, pg.size) // 목업: 많이 쓰는 순 그대로 (내 과제 먼저 없음)
  const list = useQuery({ queryKey: ['skills', 'browse', qs], queryFn: () => api<BrowseResult>(`/api/skills/browse?${qs}`), placeholderData: (prev) => prev })
  // 분류 칸 수는 분류를 고르기 전 목록 기준 — 같은 탭 · 찾기 · 필터
  const catQs = browseQuery({ ...f, category: '', mine: false }, 1, 1)
  const cats = useQuery({ queryKey: ['skills', 'browse', 'cats', catQs], queryFn: () => api<BrowseResult>(`/api/skills/browse?${catQs}`), placeholderData: (prev) => prev })
  const d = list.data
  const c = d?.counts || {}
  const catTotal = (cats.data?.categories || []).reduce((n, x) => n + x.count, 0)
  return (
    <div className="page wide">
      <PageHead
        title={<>스킬 {d && <span className="muted" style={{ fontWeight: 600, fontSize: 15 }}>표준 {c.standard ?? 0} · 과제 {c.project ?? 0} · 묶음 {c.bundles ?? 0}</span>}</>}
        actions={<>
          <Button icon="upload" onClick={() => nav('/skills/import')}>스킬 가져오기</Button>
          <Button onClick={() => nav('/skills/new?start=extract')}>지시문에서 추출</Button>
          <Button variant="primary" icon="plus" onClick={() => nav('/skills/new')}>새 스킬</Button>
        </>}
      />
      <div className="tabs mb12" role="tablist">
        {TABS.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={f.tab === id} className={`tab${f.tab === id ? ' on' : ''}`} onClick={() => set({ tab: id, category: '' })}>
            {label}{id === 'review' && !!c.review && <span className="faint" style={{ marginLeft: 4 }}>{c.review}</span>}</button>
        ))}
      </div>
      {f.tab === 'bundles' ? <BundlesView /> : (
        <div className="sk-layout">
          <div className="sk-cats" role="list" aria-label="분류">
            <button type="button" className={`sk-cat${!f.category ? ' on' : ''}`} onClick={() => set({ category: '' })}>전체<span>{catTotal || d?.total || 0}</span></button>
            {(cats.data?.categories || []).map((x) => (
              <button key={x.id} type="button" className={`sk-cat${f.category === x.id ? ' on' : ''}`} onClick={() => set({ category: x.id })}>{x.id}<span>{x.count}</span></button>
            ))}
          </div>
          <div style={{ minWidth: 0 }}>
            <div className="row mb12" style={{ flexWrap: 'wrap', gap: 8 }}>
              <input className="input" style={{ flex: 1, minWidth: 240 }} aria-label="스킬 찾기" placeholder="이름 · 하는 일로 찾기 (예: 차트, 요약, 번역)" value={q} onChange={(e) => setQ(e.target.value)} />
              <select className="select" style={{ width: 118 }} aria-label="위험도" value={f.risk} onChange={(e) => set({ risk: e.target.value })}>
                <option value="">위험도 전부</option>{Object.entries(RISK_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
              <select className="select" style={{ width: 118 }} aria-label="표준 · 과제" value={f.kind} onChange={(e) => set({ kind: e.target.value })}>
                <option value="">표준 · 과제</option><option value="standard">표준</option><option value="project">과제</option></select>
              <select className="select" style={{ width: 128 }} aria-label="정렬" value={f.sort} onChange={(e) => set({ sort: e.target.value })}>
                {SORTS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
              <div className="seg" role="group" aria-label="보기">
                <button type="button" className={view === 'card' ? 'on' : ''} onClick={() => set({ view: 'card' })}>카드</button>
                <button type="button" className={view === 'table' ? 'on' : ''} onClick={() => set({ view: 'table' })}>표</button></div>
            </div>
            {list.isLoading && <Loading rows={6} />}
            {list.error && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
            {d && !d.items.length && (
              <EmptyState icon="search" title={f.q ? `"${f.q}" 와(과) 맞는 스킬이 없습니다` : f.tab === 'review' ? '인증 · 승인을 기다리는 스킬이 없습니다' : '조건에 맞는 스킬이 없습니다'}
                action={<><Button onClick={() => setSp(filtersTo(DEFAULT_FILTERS))}>조건 지우기</Button><Button variant="primary" onClick={() => nav('/skills/new')}>새 스킬</Button></>}>
                다른 낱말로 찾거나 필터를 풀어 보세요.</EmptyState>
            )}
            {d && !!d.items.length && (view === 'card' ? (
              <div className="sk-grid">{d.items.map((s) => {
                const href = skillHref(s)
                return (
                  <Card key={s.ref} className="sk-card" onClick={() => href && nav(href)}>
                    <div className="between"><b className="sk-n ellipsis">{skillTitle(s)}</b><RiskB r={s.risk} /></div>
                    <div className="small sk-d">{s.description || '설명 없음'}</div>
                    <div className="row sk-m small muted">
                      <span>{s.category || KIND_LABEL[s.kind]}</span><span className="grow" />
                      <span>에이전트 {s.used_by}개{s.quality != null ? ` · 시험 ${s.quality}%` : ''}</span>
                    </div>
                    {(s.status !== 'published' && s.status !== 'certified' || s.latest_status === 'in_review') &&
                      <div><SkillStatusBadge value={s.latest_status === 'in_review' ? 'in_review' : s.status} /></div>}
                  </Card>
                )
              })}</div>
            ) : (
              <Card pad={false}><table className="tbl">
                <thead><tr><th>이름</th><th>분류</th><th>위험도</th><th>종류</th><th>쓰는 에이전트</th><th>시험</th><th>상태</th></tr></thead>
                <tbody>{d.items.map((s) => {
                  const href = skillHref(s)
                  return (
                    <tr key={s.ref} className="click" onClick={() => href && nav(href)}>
                      <td style={{ maxWidth: 420 }}><div className="name">{skillTitle(s)}</div><div className="desc ellipsis">{s.description || '설명 없음'}</div></td>
                      <td className="small">{s.category || '—'}</td><td><RiskB r={s.risk} /></td>
                      <td><Badge tone="outline">{KIND_LABEL[s.kind]}</Badge></td><td className="small">{s.used_by}개</td>
                      <td className="small">{s.quality != null ? `${s.quality}%` : '—'}</td>
                      <td><SkillStatusBadge value={s.latest_status === 'in_review' ? 'in_review' : s.status} /></td>
                    </tr>
                  )
                })}</tbody>
              </table></Card>
            ))}
            {d && <Pagination page={d.page} size={pg.size} total={d.total} onPage={pg.setPage} onSize={pg.setSize} />}
          </div>
        </div>
      )}
    </div>
  )
}
