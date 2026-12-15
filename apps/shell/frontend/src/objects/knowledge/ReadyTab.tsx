// 준비된 지식 (기본 탭) — 과제가 만든 데이터 질문(Genie 에이전트) · 문서 검색 색인 · 지표(메트릭 뷰) · 업무 용어.
// 원본 = GET /api/knowledge/ready (내 권한으로 Databricks 상태를 읽음). 다른 과제의 것은 이름만 · 권한 없음.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, Details, EmptyState, ErrorState, Loading, Pagination, fmtAgo, paginate, usePageParams } from '../../shared/kit'
import { RequestAccessButton } from './access'
import { KnowledgeMenu } from './KnowledgeMenu'
import { STATUS_TONE, filterReady, kindsOfParam, menuOf, rowTarget, type ReadyItem, type ReadyKind } from './ready'

interface ReadyResp { items: ReadyItem[]; total: number; counts: Record<string, number>; kinds: { id: ReadyKind; label: string }[]; archived: number }

export function useReady(project?: string, archived = false) {
  const qs = new URLSearchParams()
  if (project) qs.set('project', project)
  if (archived) qs.set('archived', 'true')
  return useQuery({
    queryKey: ['knowledge', 'ready', project || '', archived ? 'archived' : ''],
    queryFn: () => api<ReadyResp>(`/api/knowledge/ready${qs.toString() ? `?${qs}` : ''}`),
    refetchInterval: (q) => ((q.state.data as ReadyResp | undefined)?.items || []).some((i) => i.status === 'preparing' || i.progress?.phase === 'running') ? 15000 : false,
  })
}

/** 상태 칸 아래 한 줄 — 진행 중이면 남은 시간, 실패면 원인. */
export function statusLine(i: ReadyItem): string | null {
  if (i.status === 'failed' && i.reason) return i.reason.title
  const p = i.progress
  if (p?.phase === 'running') return p.queued ? '작업 대기 중' : `${p.pct}% · ${p.eta || ''}`
  if (p?.phase === 'indexing') return '색인을 채우는 중'
  return null
}

export function ReadyStatusBadge({ i }: { i: Pick<ReadyItem, 'status' | 'status_label' | 'error'> }) {
  return <Badge tone={STATUS_TONE[i.status]} icon={i.status === 'locked' ? 'lock' : undefined} title={i.error || undefined}>
    {i.status === 'preparing' && <span className="dotc" />}{i.status_label}</Badge>
}

export function ReadyTab({ onNew }: { onNew: () => void }) {
  const nav = useNavigate()
  const [sp, setSp] = useSearchParams()
  const [q, setQ] = useState('')
  const [st, setSt] = useState('')
  const [arch, setArch] = useState(false)
  const kinds = kindsOfParam(sp.get('kind'))
  const pg = usePageParams(20)
  const r = useReady(undefined, arch)
  const all = r.data?.items || []
  const list = filterReady(all, kinds, st, q)
  const { rows, total } = paginate(list, pg.page, pg.size)
  const setKind = (k: string) => { const n = new URLSearchParams(sp); if (k) n.set('kind', k); else n.delete('kind'); n.delete('page'); setSp(n, { replace: true }) }
  const open = (i: ReadyItem) => { const t = rowTarget(i); if (t.to) nav(t.to); else if (t.href) window.open(t.href, '_blank', 'noopener') }
  if (r.isLoading) return <Card><Loading rows={6} /></Card>
  if (r.error) return <Card><ErrorState error={r.error} onRetry={() => r.refetch()} /></Card>
  if (!all.length && !arch) return (
    <Card><EmptyState icon="knowledge" title="아직 준비된 지식이 없습니다" action={<Button variant="primary" onClick={onNew}>새 지식 만들기</Button>}>
      문서 · 표를 골라 에이전트가 쓸 지식을 만드세요</EmptyState></Card>
  )
  return (
    <div className="stack">
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <input className="input" style={{ maxWidth: 280 }} placeholder="이름 · 원본으로 찾기" value={q} onChange={(e) => { setQ(e.target.value); pg.setPage(1) }} aria-label="준비된 지식 찾기" />
        <div className="chips">
          <Chip size="sm" on={!kinds.length} onClick={() => setKind('')}>전체 <span className="faint">{r.data?.total}</span></Chip>
          {(r.data?.kinds || []).map((k) => <Chip key={k.id} size="sm" on={kinds.length === 1 && kinds[0] === k.id} onClick={() => setKind(k.id)}>{k.label} <span className="faint">{r.data?.counts[k.id] || 0}</span></Chip>)}
        </div>
        <Chip size="sm" on={arch} onClick={() => { setArch(!arch); pg.setPage(1) }}>보관됨 {arch ? total : r.data?.archived ?? 0}</Chip>
        <select className="select" style={{ width: 140, marginLeft: 'auto' }} value={st} onChange={(e) => { setSt(e.target.value); pg.setPage(1) }} aria-label="상태">
          <option value="">상태 전부</option><option value="ready">사용 가능</option><option value="preparing">준비 중</option>
          <option value="failed">갱신 실패</option><option value="locked">권한 없음</option>
        </select>
      </div>
      <Card pad={false}>
        <table className="tbl">
          <thead><tr><th>이름</th><th>종류</th><th>원본</th><th>상태</th><th>마지막 갱신</th><th>쓰는 에이전트</th><th /></tr></thead>
          <tbody>
            {rows.map((i) => {
              const t = rowTarget(i)
              return (
                <tr key={i.id} className={t.to || t.href ? 'click' : ''} onClick={() => open(i)} style={i.status === 'locked' ? { opacity: 0.75 } : undefined}>
                  <td><div className="name">{i.name}</div><div className="desc">{i.project_name || i.project_key}</div></td>
                  <td className="small">{i.kind_label}</td>
                  <td style={{ maxWidth: 360 }}><div className="small ellipsis">{i.source}</div>{i.detail && <div className="xsmall muted">{i.detail}</div>}</td>
                  <td><ReadyStatusBadge i={i} />{statusLine(i) && <div className={`xsmall mt4 ${i.status === 'failed' ? '' : 'muted'}`} style={i.status === 'failed' ? { color: 'var(--c-err)' } : undefined}>{statusLine(i)}</div>}</td>
                  <td className="small muted">{i.updated_at ? fmtAgo(i.updated_at) : '—'}</td>
                  <td className="small">{i.used_by}개</td>
                  <td onClick={(e) => e.stopPropagation()}>
                    {i.status === 'locked' && i.ref && i.kind !== 'genie' && i.kind !== 'terms'
                      ? <RequestAccessButton size="xs" asset={{ name: i.ref, kind: 'table', short: i.name }} />
                      : i.status === 'locked' ? <span className="xsmall muted">담당 과제에 요청</span>
                      : !i.connection_id && i.link ? <a className="xsmall" href={i.link} target="_blank" rel="noopener noreferrer">Databricks 에서 열기 ↗</a>
                      : i.connection_id ? <KnowledgeMenu t={{ id: i.connection_id, name: i.name, kind: i.kind, archived: !!i.archived, used_by: i.used_by, menu: menuOf(i) }} /> : null}
                  </td>
                </tr>
              )
            })}
            {!rows.length && <tr><td colSpan={7}><div className="empty small" style={{ padding: 20 }}>{arch ? '보관한 지식이 없습니다' : '맞는 지식이 없습니다'}</div></td></tr>}
          </tbody>
        </table>
        <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />
      </Card>
      <Details rows={[['원본', 'Genie 에이전트 목록 · Vector Search 색인 상태 · UC 메트릭 뷰 — 열 때마다 내 권한으로 읽음'],
        ['과제 연결', 'Agent Studio 로 만든 지식은 과제에 묶여 상세 화면이 있고, 과제 스키마에서 찾은 것은 Databricks 화면으로 엽니다'],
        ['권한 없음', '다른 과제의 지식은 이름만 보입니다 — 표 · 색인 · 지표는 Unity Catalog 접근 요청으로'],
        ['보관 · 삭제', '보관은 앱 목록 상태만 바꿉니다 · 삭제는 Genie 공간 · 검색 색인 · 만든 표를 실제로 지웁니다 (만든 사람 · 과제 오너 · 관리자)']]} />
    </div>
  )
}
