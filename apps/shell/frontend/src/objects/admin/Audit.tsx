// 관리 › 감사 (T190H) — 앱 이벤트(Lakebase 앱 감사 표) + 워크스페이스 감사(system.access.audit, 플랫폼 자원만).
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Loading, Modal, Pagination, usePageParams, type Tone } from '../../shared/kit'
import { AdminPage, SearchBox, Seg, when } from './ui'

const PERIODS: [string, string][] = [['1', '오늘'], ['7', '7일'], ['30', '30일'], ['90', '90일']]

/** 바뀐 값 한 줄 — detail 의 changes(from → to) 또는 짧은 키=값 */
export function changeText(d: any): string {
  if (!d || typeof d !== 'object') return '—'
  if (Array.isArray(d.changes) && d.changes.length) {
    return d.changes.slice(0, 3).map((c: any) => `${c.field}: ${short(c.from)} → ${short(c.to)}`).join(' · ') + (d.changes.length > 3 ? ` 외 ${d.changes.length - 3}` : '')
  }
  const kv = Object.entries(d).filter(([k]) => !['changes'].includes(k)).slice(0, 3)
  return kv.length ? kv.map(([k, v]) => `${k} ${short(v)}`).join(' · ') : '—'
}
function short(v: unknown): string {
  if (v == null || v === '') return '없음'
  const s = typeof v === 'string' ? v : JSON.stringify(v)
  return s.length > 40 ? s.slice(0, 40) + '…' : s
}

type Src = 'app' | 'guardrails' | 'workspace'

export function AdminAudit() {
  const nav = useNavigate()
  const { '*': rest } = useParams()
  const src: Src = rest === 'guardrails' ? 'guardrails' : rest === 'workspace' ? 'workspace' : 'app'
  return (
    <AdminPage title="감사">
      <div className="row mb12"><Seg value={src} onChange={(v) => nav(v === 'app' ? '/admin/audit' : `/admin/audit/${v}`)} items={[['app', '앱 이벤트'], ['guardrails', '가드레일 판정'], ['workspace', 'system.access.audit']]} /></div>
      {src === 'app' ? <AppEvents /> : src === 'guardrails' ? <GuardrailEvents /> : <WorkspaceEvents />}
    </AdminPage>
  )
}

/** 내보내기 = 보이는 조건 그대로 CSV (서버가 만들고 감사에 남김) */
export function exportHref(source: string, f: Record<string, string>): string {
  const qs = new URLSearchParams({ source, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) })
  return `/api/admin/audit/export?${qs.toString()}`
}

function useProjects() {
  return useQuery({ queryKey: ['console', 'projects'], staleTime: 120_000, queryFn: () => api<any>('/api/console/projects') })
}

function AppEvents() {
  const [q, setQ] = useState('')
  const [days, setDays] = useState('7')
  const [actor, setActor] = useState('')
  const [kind, setKind] = useState('')
  const [project, setProject] = useState('')
  const [raw, setRaw] = useState<any>(null)
  const pg = usePageParams(50, 'a')
  const pj = useProjects()
  const r = useQuery({ queryKey: ['admin', 'audit', q, days, actor, kind, project, pg.page, pg.size],
    queryFn: () => api<any>(`/api/admin/audit?days=${days}&q=${encodeURIComponent(q)}&actor=${encodeURIComponent(actor)}&kind=${encodeURIComponent(kind)}&project=${encodeURIComponent(project)}&page=${pg.page}&size=${pg.size}`) })
  const items: any[] = r.data?.items || []
  const reset = (f: () => void) => { f(); pg.setPage(1) }
  return <>
    <div className="row mb12" style={{ gap: 8, flexWrap: 'wrap' }}>
      <SearchBox value={q} onChange={(v) => reset(() => setQ(v))} placeholder="대상 · 값으로 찾기" width={240} />
      <select className="select ae-sel" style={{ width: "auto" }} aria-label="기간" value={days} onChange={(e) => reset(() => setDays(e.target.value))}>{PERIODS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <select className="select ae-sel" style={{ width: "auto" }} aria-label="사람" value={actor} onChange={(e) => reset(() => setActor(e.target.value))}>
        <option value="">전체 사람</option>{(r.data?.actors || []).map((a: string) => <option key={a} value={a}>{a}</option>)}</select>
      <select className="select ae-sel" style={{ width: "auto" }} aria-label="종류" value={kind} onChange={(e) => reset(() => setKind(e.target.value))}>
        <option value="">전체 종류</option>{(r.data?.kinds || []).map((k: string) => <option key={k} value={k}>{k}</option>)}</select>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="과제" value={project} onChange={(e) => reset(() => setProject(e.target.value))}>
        <option value="">전체 과제</option>{((pj.data?.items || []) as any[]).filter((p) => p.status === 'active').map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select>
      <a className="btn sm" href={exportHref('app', { days, actor, kind, project, q })} download>내보내기 (CSV)</a>
    </div>
    {r.isLoading && <Loading rows={5} />}
    {r.error && <ErrorState error={r.error} onRetry={() => r.refetch()} />}
    {r.data && <Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>누가</th><th>무엇을</th><th>대상</th><th>이전 값 · 새 값</th><th>원본</th><th /></tr></thead>
      <tbody>
        {items.map((e) => <tr key={e.id}><td className="small muted" style={{ whiteSpace: 'nowrap' }}>{when(e.at)}</td><td className="small">{e.actor}</td><td className="name">{e.kind}</td>
          <td className="small">{e.project_name ? `${e.project_name} › ` : ''}{e.target}</td><td className="small" style={{ maxWidth: 320 }}>{changeText(e.detail)}</td>
          <td><Badge tone="outline">앱 이벤트</Badge></td><td><Button size="xs" onClick={() => setRaw(e)}>자세히</Button></td></tr>)}
        {!items.length && <tr><td colSpan={7}><EmptyState title="조건에 맞는 기록이 없습니다">기간 · 사람 · 종류를 넓혀 보세요.</EmptyState></td></tr>}
      </tbody></table></Card>}
    {!!items.length && <Pagination page={pg.page} size={pg.size} total={r.data?.total || 0} onPage={pg.setPage} onSize={pg.setSize} />}
    {raw && <Modal title="감사 기록" onClose={() => setRaw(null)} wide>
      <div className="kv-row"><span className="k">언제</span><span className="v">{when(raw.at)}</span></div>
      <div className="kv-row"><span className="k">누가</span><span className="v">{raw.actor}</span></div>
      <div className="kv-row"><span className="k">무엇을</span><span className="v">{raw.kind}</span></div>
      <pre className="mono small mt12" style={{ whiteSpace: 'pre-wrap', background: 'var(--c-surface-2)', padding: 12, borderRadius: 8 }}>{JSON.stringify({ table: 'core.audit_events', id: raw.id, action: raw.action, target_type: raw.target_type, target: raw.target, project: raw.project_key, detail: raw.detail }, null, 2)}</pre>
    </Modal>}
    <Details rows={[['앱 이벤트', '셸 감사 표 — 설정 게시 · 승인 · 인증 · 정책 변경 · 앱 시작 · 중지'], ['워크스페이스 감사', 'system.access.audit — 권한 · 앱 배포 · 그룹 (Databricks 가 남김)']]} />
  </>
}

function WorkspaceEvents() {
  const [days, setDays] = useState('1')
  const r = useQuery({ queryKey: ['admin', 'audit', 'ws', days], retry: false, staleTime: 120_000,
    queryFn: () => api<any>(`/api/admin/audit/workspace?days=${days}`) })
  const items: any[] = r.data?.items || []
  return <>
    <div className="row mb12" style={{ gap: 8 }}>
      <select className="select ae-sel" style={{ width: "auto" }} aria-label="기간" value={days} onChange={(e) => setDays(e.target.value)}>{[['1', '오늘'], ['3', '3일'], ['7', '7일']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <span className="small muted">1일 조회 약 20초 · 최대 7일</span>
    </div>
    {r.isLoading && <Loading rows={5} />}
    {r.error && <ErrorState error={r.error} onRetry={() => r.refetch()} />}
    {r.data && <Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>누가</th><th>서비스</th><th>동작</th><th>결과</th><th>원본</th></tr></thead>
      <tbody>
        {items.map((e, i) => <tr key={i}><td className="small muted" style={{ whiteSpace: 'nowrap' }}>{when(e.event_time)}</td><td className="small">{e.actor || '—'}</td>
          <td className="small">{e.service_name}</td><td className="name small" title={e.params}>{e.action_name}</td>
          <td><Badge tone={String(e.status_code) === '200' ? 'ok' : 'warn'}>{e.status_code ?? '—'}</Badge></td><td><Badge tone="outline">system.access.audit</Badge></td></tr>)}
        {!items.length && <tr><td colSpan={6}><EmptyState title="이 기간에 플랫폼 자원 변경 기록이 없습니다" /></td></tr>}
      </tbody></table></Card>}
    {r.data && <div className="xsmall muted mt8">{r.data.source}</div>}
  </>
}

const DEC_TONE: Record<string, Tone> = { allow: 'ok', deny: 'err', block: 'err', mask: 'warn', log: 'info', flag: 'info' }

/** 가드레일 판정 — Unity AI Gateway 가 요청 · 답변마다 남기는 서비스 정책 결과 (과제 모델 서비스만) */
function GuardrailEvents() {
  const [days, setDays] = useState('7')
  const [decision, setDecision] = useState('not_allow')
  const [project, setProject] = useState('')
  const pj = useProjects()
  const r = useQuery({ queryKey: ['admin', 'audit', 'guard', days, decision, project], retry: false, staleTime: 120_000,
    queryFn: () => api<any>(`/api/admin/audit/guardrails?days=${days}&decision=${decision}&project=${encodeURIComponent(project)}`) })
  const items: any[] = r.data?.items || []
  return <>
    <div className="row mb12" style={{ gap: 8, flexWrap: 'wrap' }}>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="기간" value={days} onChange={(e) => setDays(e.target.value)}>{[['1', '오늘'], ['7', '7일'], ['30', '30일']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="판정" value={decision} onChange={(e) => setDecision(e.target.value)}>
        {[['not_allow', '걸린 것만 (막음 · 가림)'], ['', '모든 판정'], ['allow', '통과']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <select className="select ae-sel" style={{ width: 'auto' }} aria-label="과제" value={project} onChange={(e) => setProject(e.target.value)}>
        <option value="">전체 과제</option>{((pj.data?.items || []) as any[]).filter((p) => p.status === 'active').map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select>
      <a className="btn sm" href={exportHref('guardrails', { days, decision, project })} download>내보내기 (CSV)</a>
      <span className="small muted">{r.data?.note || '시스템 표 조회 — 수십 초 걸릴 수 있습니다'}</span>
    </div>
    {r.isLoading && <Loading rows={5} />}
    {r.error && <ErrorState error={r.error} onRetry={() => r.refetch()} />}
    {r.data && <Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>누가</th><th>과제 › 모델 서비스</th><th>정책</th><th>검사 위치</th><th>판정</th><th>이유</th></tr></thead>
      <tbody>
        {items.map((e, i) => <tr key={i}><td className="small muted" style={{ whiteSpace: 'nowrap' }}>{when(e.at)}</td><td className="small">{e.requester || '—'}</td>
          <td className="small">{e.project_name || e.project_schema || '—'} › <span className="mono">{(e.service || '').split('.').pop()}</span>{e.agent && <div className="desc">{e.agent}</div>}</td>
          <td className="small mono">{e.policy}</td><td className="small">{e.phase_label}</td>
          <td><Badge tone={DEC_TONE[e.decision] || 'plain'}>{e.decision_label}</Badge></td><td className="small" style={{ maxWidth: 260 }}>{e.reason || '—'}</td></tr>)}
        {!items.length && <tr><td colSpan={7}><EmptyState title={decision === 'not_allow' ? '이 기간에 걸린 요청이 없습니다' : '이 기간에 판정 기록이 없습니다'}>가드레일 세트가 걸린 과제의 모델 호출만 기록됩니다.</EmptyState></td></tr>}
      </tbody></table></Card>}
    <Details rows={[['원본', r.data?.source || 'system.ai_gateway.usage'], ['판정', '통과 · 막음 · 가림 · 기록만 — 세트의 "걸리면" 값'], ['세트 고치기', '관리 › 정책 › 가드레일 세트']]} />
  </>
}
