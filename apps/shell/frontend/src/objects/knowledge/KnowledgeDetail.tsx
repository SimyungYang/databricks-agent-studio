// 데이터 · 지식 상세 — 머리(지금 갱신 · 에이전트에 붙이기 · 줄 메뉴) + 진행 띠 + 탭: 개요 · 원천 · 설정 · 시험 · 사용처 · 이력.
// 개요 = 종류별 KPI 4칸 (목업 KnowledgeDetail kpis): 문서 = 문서 · 조각 · 검색 방식 · 평가 점수 / 데이터 질문 = 표 · 지표 · 예시 질문 · 정답률
// (Genie 벤치마크 평가). 진행 · 실패 원인 · 다시 시도 = GET /api/data/connections/{id} 의 progress (T190G2).
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, DetailHead, DetailTabs, Details, EmptyState, ErrorState, Field, Kpi, Loading, Note,
  Pagination, Progress as Bar, StatusBadge, Toggle, fmtAgo, fmtTime, paginate, toast, usePageParams,
} from '../../shared/kit'
import type { TabDef } from '../define'
import { AttachModal } from './AttachModal'
import { ConnStatus, KIND_LABEL, METHOD_LABEL, METHOD_TONE, connSummary, type Conn } from './common'
import { detailKpis, elapsedText, progressTitle } from './detail'
import { HandoffCard } from './handoff'
import { KnowledgeMenu, useRetry } from './KnowledgeMenu'
import type { MenuState, Progress } from './ready'

export interface KCtx { d: any; c: Conn; refresh: () => void }
const STEP_LABEL: Record<string, string> = {
  files: '파일 확인', parse: '읽기', chunk: '조각 · 메타', acl: '문서 권한', index: '색인', evalset: '평가 질문',
  validate: '예제 SQL 점검', space: '데이터 질문 에이전트', grant: '그룹 권한', test: '시험 질문',
}
/** 종류 이름 — 준비된 지식 목록과 같은 말 (knowledge_hub KIND_LABEL) */
const DETAIL_KIND: Record<string, string> = { genie: '데이터 질문', search: '문서 검색', metric_view: '지표', terms: '업무 용어', external: '외부 원천' }
const RUN_LABEL: Record<string, string> = { genie_build: '데이터 질문 에이전트 만들기', rag_ingest: '문서 수집', rag_refresh: '문서 갱신' }

/** 상세 응답 → 줄 메뉴 판정 (목록 menuOf 와 같은 규칙). */
export function detailMenu(d: any): MenuState {
  const c = d.connection
  const lock = d.can_edit ? null : '과제의 만드는 사람 · 과제 오너만 고칩니다'
  const used = (d.used_by || []).length + (d.used_by_other || 0)
  const refreshable = ['genie', 'search'].includes(c.kind)
  const refresh = lock || (d.progress?.phase === 'running' ? '이미 갱신 중입니다' : c.status === 'archived' ? '보관한 지식은 되살린 뒤 갱신합니다' : null)
  const del = !d.can_delete ? '만든 사람 · 과제 오너 · 관리자만 지웁니다' : used ? `쓰는 에이전트 ${used}개 — 먼저 에이전트에서 떼세요` : null
  return { refreshable, edit: lock, refresh, archive: lock, del, why: [...new Set([lock, del].filter((w): w is string => !!w))] }
}

export function KnowledgeDetail() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const nav = useNavigate()
  const [pick, setPick] = useState(false)
  const d = useQuery({ queryKey: ['data', 'connection', id], queryFn: () => api<any>(`/api/data/connections/${id}`),
    refetchInterval: (q) => {
      const x = q.state.data as any
      return ['building', 'indexing'].includes(x?.connection?.status) || x?.progress?.phase === 'running' || x?.genie_eval?.running ? 8000 : false
    } })
  const retry = useRetry(id, d.data?.connection?.display_name || '')
  if (d.isLoading) return <div className="page"><Loading rows={6} /></div>
  if (d.error || !d.data) return <div className="page"><ErrorState error={d.error} onRetry={() => d.refetch()} /></div>
  const c: Conn = d.data.connection
  const pg: Progress | undefined = d.data.progress
  const ctx: KCtx = { d: d.data, c, refresh: () => qc.invalidateQueries({ queryKey: ['data'] }) }
  const gone = !!d.data.deleted
  const archived = c.status === 'archived' && !gone
  const attachable = ['genie', 'search'].includes(c.kind) && c.status === 'ready'
  const used = (d.data.used_by || []).length + (d.data.used_by_other || 0)
  return (
    <div className="page">
      <DetailHead crumb={[['데이터 · 지식', '/knowledge'], [c.display_name]]}
        title={c.display_name} badges={<><Badge tone="outline">{DETAIL_KIND[c.kind] || KIND_LABEL[c.kind]}</Badge><ConnStatus value={gone ? 'deleted' : c.status} /></>}
        meta={<span>{d.data.project_name || d.data.project_key} · {connSummary(c)} · 쓰는 에이전트 {used}개 · 마지막 갱신 {fmtAgo(c.updated_at)}</span>}
        actions={!gone && <>
          {d.data.can_edit && ['genie', 'search'].includes(c.kind) && !archived && (
            <Button className="kn-refresh" disabled={retry.isPending || pg?.phase === 'running'} onClick={() => retry.mutate()}>
              {pg?.phase === 'running' ? '갱신 중…' : pg?.phase === 'failed' ? '다시 시도' : '지금 갱신'}</Button>)}
          {['genie', 'search'].includes(c.kind) && !archived && (
            <Button variant="primary" className="kn-attach" disabled={!attachable} title={attachable ? '' : '사용 가능한 지식만 붙입니다'} onClick={() => setPick(true)}>에이전트에 붙이기</Button>)}
          <KnowledgeMenu t={{ id: c.id, name: c.display_name, kind: c.kind, archived, used_by: used, menu: detailMenu(d.data) }} onDeleted={() => nav('/knowledge')} />
        </>} />
      {gone && <Note tone="info">지운 지식입니다 — Databricks 에서 지운 것: {((c.config?.deleted?.results || []) as any[]).map((r) => r.label).join(' · ') || '없음'}</Note>}
      {archived && <Note tone="info">보관한 지식입니다 — 새로 붙이기 목록에서 빠집니다. 줄 메뉴의 "되살리기"로 되돌립니다.</Note>}
      {pg && pg.phase !== 'done' && !gone && <ProgressCard p={pg} kind={c.kind} canRetry={!!pg.can_retry} busy={retry.isPending} onRetry={() => retry.mutate()} />}
      <DetailTabs kind="knowledge" base={`/knowledge/${c.id}`} ctx={ctx} />
      {pick && <AttachModal item={c.id} name={c.display_name} onClose={() => setPick(false)} />}
    </div>
  )
}

/** 진행 띠 — 실행 중(지난 시간 ÷ 예상 · 첫 색인 약 25분) · 색인 채우는 중 · 실패(원인 · 할 일 · 다시 시도). */
export function ProgressCard({ p, kind, canRetry, busy, onRetry }: { p: Progress; kind: string; canRetry: boolean; busy?: boolean; onRetry: () => void }) {
  if (p.phase === 'failed') return (
    <Note tone="err" actions={canRetry && <Button size="sm" className="kn-retry" disabled={busy} onClick={onRetry}>{busy ? '시작하는 중…' : '다시 시도'}</Button>}>
      <b>{progressTitle(p, kind)}</b>{p.error?.step_label && <span> — {p.error.step_label} 단계에서 멈춤</span>}
      <div className="small mt4">{p.error?.hint}</div>
      {!!p.steps.length && <div className="chips mt8">{p.steps.map((s) => <Badge key={s.step} tone={s.status === 'succeeded' ? 'ok' : s.status === 'failed' ? 'err' : 'plain'}>{s.label}</Badge>)}</div>}
      <Details rows={[['오류', p.error?.detail || '—'], ...(p.run_url ? [['작업 실행', <a key="r" href={p.run_url} target="_blank" rel="noopener noreferrer">Databricks 에서 보기 ↗</a>] as [string, any]] : [])]} />
    </Note>
  )
  return (
    <Card className="kn-progress">
      <div className="between small"><b>{progressTitle(p, kind)}</b>
        <span className="muted">{p.phase === 'running' ? `${p.pct}% · ${p.eta || ''}` : p.index?.rows != null ? `조각 ${p.index.rows.toLocaleString()}개 반영` : ''}</span></div>
      <div className="mt8"><Bar value={p.pct} indeterminate={p.phase === 'indexing'} /></div>
      <div className="xsmall muted mt8">
        {p.phase === 'running' ? `${elapsedText(p.elapsed_s)} · ${(p.expected_s || 0) >= 1500 ? '첫 색인은 약 25분 걸립니다' : `보통 ${Math.round((p.expected_s || 600) / 60)}분 안에 끝납니다`} — 다른 작업을 하셔도 됩니다. 끝나면 이 화면이 저절로 바뀝니다`
          : p.eta}
      </div>
      {p.phase === 'running' && !!p.steps.length && <div className="xsmall muted mt4">순서: {p.steps.map((s) => s.label).join(' → ')}</div>}
      {p.run_url && <div className="xsmall mt4"><a href={p.run_url} target="_blank" rel="noopener noreferrer">작업 실행을 Databricks 에서 보기 ↗</a></div>}
    </Card>
  )
}

/** Ontology Manager address: same host as the Genie link the detail API returns, else the workspace path. */
export function ontologyUrl(d: any): string {
  const g: string = d?.links?.genie || d?.links?.index || ''
  const host = g ? g.split('/').slice(0, 3).join('/') : ''
  return `${host}/genie/ontology`
}

function Overview({ ctx }: { ctx: KCtx }) {
  const { c, d } = ctx
  const cfg = c.config || {}
  const nav = useNavigate()
  const qc = useQueryClient()
  const st = useQuery({ queryKey: ['connectors', 'status', c.id], enabled: c.kind === 'external' && !!cfg.pipeline_id && c.status === 'building',
    queryFn: () => api<any>(`/api/connectors/setups/${c.id}/status`), refetchInterval: 15000 })
  if (st.data && st.data.status !== c.status) ctx.refresh()
  const bench = useMutation({ mutationFn: () => api<any>(`/api/data/genie/${c.id}/benchmark`, { method: 'POST' }),
    onSuccess: () => { toast('정답률 재기를 시작했습니다 — 벤치마크 질문마다 답을 정답 SQL 과 비교합니다'); qc.invalidateQueries({ queryKey: ['data', 'connection', c.id] }) },
    onError: (e: any) => toast(e?.message || '시작하지 못했습니다', 'err') })
  const kpis = detailKpis(c, d)
  const ev = d.genie_eval
  return (
    <div className="stack">
      {!!kpis.length && <div className="grid g4">{kpis.map((x) => <Kpi key={x.k} k={x.k} v={x.v} d={x.d} />)}</div>}
      {c.kind === 'genie' && c.resource_ref && d.can_edit && c.status !== 'deleted' && (
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <Button size="sm" className="kn-bench" disabled={bench.isPending || !!ev?.running || !(cfg.genie?.benchmarks || []).length} onClick={() => bench.mutate()}>
            {ev?.running ? '정답률 재는 중…' : '정답률 재기'}</Button>
          <span className="xsmall muted">Genie 벤치마크 — 질문마다 답을 정답 SQL 과 비교합니다{ev?.at ? ` · 마지막 ${fmtAgo(new Date(Number(ev.at)).toISOString())}` : ''}</span>
        </div>
      )}
      {c.kind === 'search' && !(d.evals || []).length && c.status === 'ready' && (
        <div className="row" style={{ gap: 8 }}><Button size="sm" onClick={() => nav(`/knowledge/${c.id}/settings`)}>평가 질문으로 비교</Button>
          <span className="xsmall muted">검색 조합마다 정답 문서가 몇 위 안에 나오는지 셉니다</span></div>
      )}
      {c.kind === 'genie' && !!(cfg.genie?.sample_questions || []).length && (
        <Card><b className="strong">예시 질문</b><div className="chips mt8">{cfg.genie.sample_questions.map((q: string) => <Chip key={q} size="sm" onClick={() => nav(`/knowledge/${c.id}/test?q=${encodeURIComponent(q)}`)}>{q}</Chip>)}</div></Card>
      )}
      {c.kind === 'terms' && (
        <Note tone="info" actions={<a className="btn sm" href="/api/semantics/ontology-link" onClick={(e) => { e.preventDefault(); window.open(ontologyUrl(d), '_blank') }}>Genie 온톨로지 열기</a>}>
          공식 뜻은 Unity Catalog 업무 용어 페이지에, Genie 가 표 · 쿼리 · 대시보드에서 자동으로 찾은 맥락은 온톨로지 화면에 있습니다. 에이전트는 Genie One 으로 둘 다 씁니다.</Note>
      )}
      {c.kind === 'external' && (
        <>
          <div className="grid g3">
            <Kpi k="원천" v={cfg.source_name || '—'} d={cfg.agent_use} />
            <Kpi k="연결 방식" v={<Badge tone={METHOD_TONE[cfg.method] || 'outline'}>{METHOD_LABEL[cfg.method] || '—'}</Badge>}
              d={cfg.method === 'replicate' ? '주기적으로 복사해 둠' : cfg.method === 'live' ? '원래 자리에서 바로 조회' : '에이전트가 기능을 부름'} />
            <Kpi k={cfg.method === 'tool' ? '기능' : '표'} v={`${(cfg.method === 'tool' ? cfg.tools : cfg.tables)?.length ?? (cfg.catalog ? cfg.check_tables ?? '—' : '—')}개`}
              d={cfg.method === 'replicate' ? (c.status === 'building' ? '첫 복사 중' : c.status === 'ready' ? '복사 완료' : '') : cfg.check_rows != null ? `첫 표 ${cfg.check_rows}행 조회됨` : ''} />
          </div>
          {cfg.handoff ? <HandoffCard h={cfg.handoff} /> : cfg.next && <Note tone="info">{cfg.next}</Note>}
        </>
      )}
      {c.description && <Card flat><div className="small">{c.description}</div></Card>}
      <Details rows={[['연결 이름', c.name], ['원본 위치', c.resource_ref || '—'], ...(cfg.connection ? [['계정 연결', cfg.connection] as [string, string]] : []),
        ...(cfg.pipeline_id ? [['수집 파이프라인', cfg.pipeline_id] as [string, string]] : []), ...(d.links?.genie ? [['데이터 질문 화면', <a key="g" className="link" href={d.links.genie} target="_blank" rel="noreferrer">열기</a>] as [string, any]] : []),
        ...(d.links?.index ? [['색인 화면', <a key="i" className="link" href={d.links.index} target="_blank" rel="noreferrer">열기</a>] as [string, any]] : []),
        ...(c.kind === 'search' ? [['볼 수 있는 사람', `${(cfg.ingest?.default_groups || []).length + Object.keys(cfg.ingest?.folder_groups || {}).length}그룹 — 질문한 사람 권한으로 거름`] as [string, string],
          ['갱신', cfg.schedule?.cron ? (cfg.schedule.cron === '0 0 3 * * ?' ? '매일 새벽 3시' : cfg.schedule.cron) : '수동'] as [string, string]] : [])]} />
    </div>
  )
}

function Source({ ctx }: { ctx: KCtx }) {
  const { c } = ctx
  const cfg = c.config || {}
  const pg = usePageParams(20, 's')
  if (c.kind === 'genie') {
    const all = [...(cfg.genie?.tables || []).map((n: string) => ({ n, k: '표' })), ...(cfg.genie?.metric_views || []).map((n: string) => ({ n, k: '지표' }))]
    const { rows, total } = paginate(all, pg.page, pg.size)
    return !all.length ? <EmptyState title="표 목록을 읽을 수 없습니다">가져온 데이터 질문 에이전트는 Databricks 화면에서 표를 봅니다.</EmptyState> : (
      <><Card pad={false}><table className="tbl"><thead><tr><th>표 · 지표</th><th>종류</th></tr></thead>
        <tbody>{rows.map((r: any) => <tr key={r.n}><td className="name">{r.n.split('.').pop()}<div className="desc">{r.n.split('.').slice(0, 2).join('.')}</div></td><td><Badge tone="outline">{r.k}</Badge></td></tr>)}</tbody></table></Card>
        <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>
    )
  }
  if (c.kind === 'search') {
    const ing = cfg.ingest || {}
    return (
      <div className="stack">
        <Card><div className="small"><b>문서 폴더</b> — {String(ing.source || c.config?.source || '').split('/').slice(-2).join('/') || '—'}</div>
          <div className="xsmall muted mt8">읽기 {ing.parse_figures ? '그림 설명 포함' : '글 · 표'} · 조각 {ing.chunking === 'semantic' ? '의미 단위' : ing.chunking || '—'}</div></Card>
        <Card pad={false}><table className="tbl"><thead><tr><th>폴더</th><th>볼 수 있는 그룹</th></tr></thead>
          <tbody><tr><td className="small">모든 문서 (기본)</td><td className="small">{(ing.default_groups || []).join(', ') || '과제 사용자 그룹'}</td></tr>
            {Object.entries(ing.folder_groups || {}).map(([f, g]) => <tr key={f}><td className="small">{f}</td><td className="small">{(g as string[]).join(', ')}</td></tr>)}</tbody></table></Card>
        {!(ing.default_groups || []).length && <Note tone="warn">볼 수 있는 사람이 없으면 검색하지 않습니다.</Note>}
        <Details rows={[['원천 경로', ing.source || '—']]} />
      </div>
    )
  }
  if (c.kind === 'terms') {
    const items = (cfg.pages || cfg.items || []) as any[]
    const { rows, total } = paginate(items, pg.page, pg.size)
    return (
      <><Card pad={false}><table className="tbl"><thead><tr><th>용어</th><th>뜻 · 위치</th></tr></thead>
        <tbody>{rows.map((t: any, i: number) => <tr key={i}><td className="name">{t.term}</td><td className="small">{t.description || (t.page ? 'Unity Catalog 업무 용어 페이지' : t.table ? `${t.table}${t.column ? '.' + t.column : ''}` : '—')}</td></tr>)}</tbody></table></Card>
        <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>
    )
  }
  const tables: string[] = cfg.tables || []
  return (
    <div className="stack">
      {!!tables.length && <Card pad={false}><table className="tbl"><thead><tr><th>{cfg.method === 'replicate' ? '복사해 둔 표' : '조회용 표'}</th></tr></thead>
        <tbody>{tables.map((t) => <tr key={t}><td className="name">{t.split('.').pop()}<div className="desc">{t}</div></td></tr>)}</tbody></table></Card>}
      {cfg.catalog && <Card><div className="small">공유받은 데이터 — 표 {cfg.check_tables ?? '—'}개</div></Card>}
      {!!(cfg.tools || []).length && <Card><b className="strong">쓸 수 있는 기능</b><div className="chips mt8">{cfg.tools.map((t: string) => <Chip key={t} size="sm">{t}</Chip>)}</div></Card>}
      {cfg.tools_error && <Note tone="warn">서버가 아직 기능 목록을 주지 않습니다 — 잠시 뒤 다시 확인하세요.</Note>}
      <Details rows={(cfg.created || []).map((k: any) => [k.kind, k.name])} />
    </div>
  )
}

const COMBOS: { label: string; r: any }[] = [
  { label: '벡터', r: { mode: 'ann', code_match: false, query_rewrite: 'none' } },
  { label: '하이브리드', r: { mode: 'hybrid', code_match: false, query_rewrite: 'none' } },
  { label: '하이브리드 + 코드 일치', r: { mode: 'hybrid', code_match: true, query_rewrite: 'none' } },
  { label: '하이브리드 + 리랭커 + 코드 일치', r: { mode: 'hybrid', rerank: true, code_match: true, query_rewrite: 'none' } },
  { label: '하이브리드 + 질의 재작성', r: { mode: 'hybrid', code_match: true, query_rewrite: 'rewrite' } },
]

function Settings({ ctx }: { ctx: KCtx }) {
  const { c, d } = ctx
  const qc = useQueryClient()
  const [ins, setIns] = useState<string>(c.config?.genie?.instructions || '')
  const r0 = { mode: 'hybrid', rerank: false, code_match: true, query_rewrite: 'rewrite', top_k: 8, ...(c.retrieval || {}) }
  const [r, setR] = useState<any>(r0)
  const rebuild = useMutation({ mutationFn: () => api(`/api/data/genie/${c.id}/rebuild`, { method: 'POST', json: { instructions: ins } }), onSuccess: () => { toast('지시문 반영을 시작했습니다'); ctx.refresh() } })
  const save = useMutation({ mutationFn: () => api(`/api/data/documents/${c.id}/retrieval`, { method: 'PUT', json: { retrieval: r } }), onSuccess: () => { toast('검색 설정을 저장했습니다'); ctx.refresh() } })
  const evalRun = useMutation({ mutationFn: () => api(`/api/data/documents/${c.id}/evals`, { method: 'POST', json: { k: 5, combos: COMBOS.map((x) => ({ label: x.label, retrieval: x.r })) } }),
    onSuccess: () => { toast('비교를 시작했습니다 — 보통 1~3분'); ctx.refresh() } })
  const choose = useMutation({ mutationFn: ({ eid, i }: { eid: string; i: number }) => api(`/api/data/documents/${c.id}/evals/${eid}/choose`, { method: 'POST', json: { combo: i } }),
    onSuccess: () => { toast('이 설정을 쓰기로 했습니다'); qc.invalidateQueries({ queryKey: ['data'] }) } })
  if (c.kind === 'genie') return (
    <Card>
      <Field label="지시문" hint="이 데이터로 답할 때 지킬 규칙 — 바꾸면 같은 데이터 질문 에이전트를 갱신합니다">
        <textarea className="textarea" style={{ minHeight: 200 }} value={ins} disabled={!d.can_edit} onChange={(e) => setIns(e.target.value)} />
      </Field>
      {d.can_edit && <Button variant="primary" disabled={rebuild.isPending} onClick={() => rebuild.mutate()}>지시문 반영</Button>}
      {rebuild.error && <ErrorState error={rebuild.error} />}
    </Card>
  )
  if (c.kind !== 'search') return <EmptyState title="바꿀 설정이 없습니다">{c.kind === 'external' ? '계정 · 범위는 Databricks 화면에서 바꿉니다.' : '업무 의미는 Unity Catalog 페이지에서 고칩니다.'}</EmptyState>
  const latest = (d.evals || [])[0]
  return (
    <div className="stack">
      <Card>
        <b className="strong">검색 방식</b>
        <div className="grid g2 mt8">
          <Field label="찾는 방식"><select className="select" value={r.mode} onChange={(e) => setR({ ...r, mode: e.target.value })}>
            <option value="hybrid">하이브리드 (뜻 + 낱말)</option><option value="ann">벡터 (뜻)</option><option value="full_text">낱말</option></select></Field>
          <Field label="결과 수"><input className="input" type="number" min={1} max={50} value={r.top_k} onChange={(e) => setR({ ...r, top_k: +e.target.value })} /></Field>
        </div>
        <label className="row nowrap small mb8"><Toggle on={!!r.rerank} onChange={(v) => setR({ ...r, rerank: v })} label="리랭커" />리랭커 — 찾은 결과를 질문과 다시 비교해 순서를 정함</label>
        <label className="row nowrap small mb8"><Toggle on={r.code_match !== false} onChange={(v) => setR({ ...r, code_match: v })} label="코드 일치" />문서 코드 정확 일치를 먼저</label>
        <label className="row nowrap small"><Toggle on={r.query_rewrite !== 'none'} onChange={(v) => setR({ ...r, query_rewrite: v ? 'rewrite' : 'none' })} label="질의 다듬기" />질문을 검색하기 좋게 다듬기</label>
        {d.can_edit && <Button variant="primary" className="mt12" disabled={save.isPending} onClick={() => save.mutate()}>저장</Button>}
        {save.error && <ErrorState error={save.error} />}
      </Card>
      <Card>
        <div className="between"><b className="strong">검색 옵션 비교</b>
          {d.can_edit && <Button size="sm" disabled={evalRun.isPending} onClick={() => evalRun.mutate()}>평가 질문으로 비교</Button>}</div>
        <p className="xsmall muted">같은 평가 질문을 조합마다 실제 색인에 검색해, 정답 문서가 몇 위 안에 나오는지 셉니다.</p>
        {!latest && <div className="small muted">아직 비교한 적이 없습니다.</div>}
        {latest?.status && !latest.results?.combos && <Note tone="info">비교 {latest.status === 'failed' ? '실패 — 다시 실행하세요' : '진행 중'}</Note>}
        {latest?.results?.combos && (
          <table className="tbl"><thead><tr><th>조합</th><th>1위 적중</th><th>상위 {latest.results.k} 적중</th><th>지연</th><th /></tr></thead>
            <tbody>{latest.results.combos.map((cb: any, i: number) => (
              <tr key={i}><td className={i === latest.results.best ? 'name' : 'small'}>{cb.label}{i === latest.results.best && <Badge tone="ok">가장 좋음</Badge>}</td>
                <td className="small">{Math.round((cb.metrics['recall@1'] || 0) * 100)}%</td><td className="small">{Math.round((cb.metrics[`recall@${latest.results.k}`] || 0) * 100)}%</td>
                <td className="small">{cb.metrics.latency_ms}ms</td>
                <td>{d.can_edit && <Button size="xs" variant="ghost" onClick={() => choose.mutate({ eid: latest.id, i })}>이 설정 쓰기</Button>}</td></tr>
            ))}</tbody></table>
        )}
      </Card>
    </div>
  )
}

function Test({ ctx }: { ctx: KCtx }) {
  const { c } = ctx
  const cfg = c.config || {}
  const [q, setQ] = useState(new URLSearchParams(window.location.search).get('q') || '')
  const [conv, setConv] = useState<string | null>(null)
  const [answers, setAnswers] = useState<any[]>([])
  const ev = useQuery({ queryKey: ['data', 'evalset', c.id], enabled: c.kind === 'search' && c.status === 'ready',
    queryFn: () => api<any>(`/api/data/documents/${c.id}/evalset`) })
  const ask = useMutation({
    mutationFn: (question: string) => c.kind === 'genie'
      ? api<any>(`/api/data/genie/${c.id}/ask`, { method: 'POST', json: { question, conversation_id: conv } })
      : api<any>(`/api/data/documents/${c.id}/search`, { method: 'POST', json: { question } }),
    onSuccess: (r, question) => { if (r.conversation_id) setConv(r.conversation_id); setAnswers([{ q: question, ...r }, ...answers]); setQ('') },
  })
  if (!['genie', 'search'].includes(c.kind)) return <EmptyState title="이 종류는 여기서 시험하지 않습니다">에이전트 구성의 미리보기 대화에서 확인하세요.</EmptyState>
  // 시험 질문 = 만들 때 돌린 시험 질문(데이터 질문) · 예시 질문 · 평가 질문(문서 검색) — 눌러서 바로 묻기
  const saved: { q: string; sub: string }[] = c.kind === 'genie'
    ? [...(cfg.tests || []).map((t: any) => ({ q: t.question, sub: t.status === 'COMPLETED' ? `만들 때 답함 · ${t.seconds}초` : `만들 때 ${t.status}` })),
      ...((cfg.genie?.sample_questions || []) as string[]).map((x) => ({ q: x, sub: '예시 질문' }))]
    : ((ev.data?.items || []) as any[]).slice(0, 8).map((x) => ({ q: x.question, sub: `평가 질문 · 정답 ${String(x.expected_doc || '').split('/').pop()}` }))
  const seen = new Set<string>()
  const chips = saved.filter((x) => x.q && !seen.has(x.q) && seen.add(x.q))
  const run = (question: string) => { if (question.trim() && !ask.isPending) ask.mutate(question.trim()) }
  return (
    <div className="stack">
      <Card>
        <div className="row nowrap">
          <input className="input" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && run(q)} aria-label="시험 질문"
            placeholder={c.kind === 'genie' ? '예: 지난달 라인별 불량률은?' : '예: 프레스 금형 교체 전 점검 항목은?'} />
          <Button variant="primary" disabled={!q.trim() || ask.isPending || !c.resource_ref} onClick={() => run(q)}>{ask.isPending ? '찾는 중…' : c.kind === 'genie' ? '묻기' : '검색'}</Button>
        </div>
        <div className="xsmall muted mt8">내 권한으로 조회합니다 — 에이전트가 이 질문을 받으면 같은 근거를 씁니다.</div>
        {!!chips.length && (
          <div className="mt12"><div className="small strong">시험 질문</div>
            <div className="chips mt8">{chips.slice(0, 10).map((x) => <span key={x.q} title={x.sub}><Chip size="sm" onClick={() => run(x.q)}>{x.q}</Chip></span>)}</div></div>
        )}
        {ask.error && <ErrorState error={ask.error} />}
      </Card>
      {answers.map((a, i) => (
        <Card key={i}>
          <b className="strong">{a.q}</b>
          {c.kind === 'genie' ? (
            <div className="stack mt8">
              <div className="xsmall muted">{a.status === 'COMPLETED' ? `답함 · ${a.seconds}초` : `상태 ${a.status}`}</div>
              {a.text && <div className="small" style={{ whiteSpace: 'pre-wrap' }}>{a.text}</div>}
              {!!a.rows?.length && <div style={{ overflow: 'auto' }}><table className="tbl"><thead><tr>{(a.columns || []).map((h: string) => <th key={h}>{h}</th>)}</tr></thead>
                <tbody>{a.rows.slice(0, 10).map((r: any[], j: number) => <tr key={j}>{r.map((v, k) => <td key={k} className="small">{String(v ?? '')}</td>)}</tr>)}</tbody></table></div>}
              {a.sql && <Details title="만든 SQL" rows={[['SQL', <code key="s" className="xsmall" style={{ whiteSpace: 'pre-wrap' }}>{a.sql}</code>]]} />}
            </div>
          ) : (
            <div className="stack tight mt8">
              <div className="xsmall muted">{a.ms}ms · {a.skipped ? '볼 수 있는 그룹이 없어 검색하지 않음' : `${a.hits.length}건`}</div>
              {a.hits.map((h: any, j: number) => <div key={h.chunk_id || j} className="small" style={{ borderBottom: '1px solid var(--c-line-soft)', padding: '6px 0' }}>
                <b>{j + 1}. {h.doc_title}</b> <span className="muted xsmall">{({ code_match: '코드 일치', search: '검색', neighbor: '앞뒤 문맥' } as any)[h.via] || ''}</span><div className="muted">{String(h.text).slice(0, 280)}</div></div>)}
            </div>
          )}
        </Card>
      ))}
    </div>
  )
}

function Usage({ ctx }: { ctx: KCtx }) {
  const nav = useNavigate()
  const used: any[] = ctx.d.used_by || []
  const other: number = ctx.d.used_by_other || 0
  if (!used.length && !other) return <EmptyState title="아직 이 지식을 쓰는 에이전트가 없습니다">머리의 "에이전트에 붙이기"로 내가 고칠 수 있는 에이전트 초안에 붙입니다.</EmptyState>
  return (
    <div className="stack">
      <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>과제</th><th>상태</th></tr></thead>
        <tbody>{used.map((a) => (
          <tr key={a.id} className="click" onClick={() => nav(`/agents/${a.id}/build`)}>
            <td className="name">{a.display_name}</td>
            <td className="small">{a.project_name || a.project_key}{!a.same_project && <> <Badge tone="outline">다른 과제</Badge></>}</td>
            <td><StatusBadge value={a.hub_status} /></td>
          </tr>))}</tbody></table></Card>
      {!!other && <div className="xsmall muted">내가 구성원이 아닌 과제의 에이전트 {other}개도 이 지식을 씁니다 (이름은 보이지 않음)</div>}
      <div className="xsmall muted">초안 기준 — 붙이거나 뗀 뒤 다음 게시 때 게시본에 반영됩니다</div>
    </div>
  )
}

function History({ ctx }: { ctx: KCtx }) {
  const runs = ctx.d.runs || []
  const events: any[] = ctx.d.history || []
  const [open, setOpen] = useState<string | null>(runs[0]?.id || null)
  if (!runs.length && !events.length) return <EmptyState title="아직 갱신 이력이 없습니다" />
  return (
    <div className="stack">
      {!!events.length && (
        <Card><b className="strong">갱신 이력</b>
          <div className="stack tight mt8">{events.map((e, i) => (
            <div key={i} className="between small" style={{ borderBottom: '1px solid var(--c-line-soft)', padding: '6px 0' }}>
              <span>{e.what}{e.memo ? <span className="muted"> — {e.memo}</span> : null}<span className="xsmall muted"> · {e.by}</span></span>
              <span className="xsmall muted" title={fmtTime(e.at)}>{fmtAgo(e.at)}</span>
            </div>))}</div>
        </Card>
      )}
      {runs.map((r: any) => (
        <Card key={r.id}>
          <button type="button" className="between w100" style={{ border: 0, background: 'none', padding: 0 }} onClick={() => setOpen(open === r.id ? null : r.id)}>
            <span className="small strong">{RUN_LABEL[r.kind] || r.kind} · {fmtTime(r.started_at)}</span>
            <ConnStatus value={r.status === 'succeeded' ? 'ready' : r.status === 'failed' ? 'failed' : 'building'} />
          </button>
          {open === r.id && (
            <div className="stack tight mt8">
              {(r.steps || []).map((s: any, i: number) => (
                <div key={i} className="row nowrap small"><Badge tone={s.status === 'succeeded' ? 'ok' : 'err'}>{s.status === 'succeeded' ? '완료' : '실패'}</Badge>
                  <span>{STEP_LABEL[s.step] || s.step}</span><span className="muted xsmall">{s.seconds}초</span></div>
              ))}
              {r.result?.error && <Note tone="err">작업이 끝나지 못했습니다 — 머리의 "다시 시도"로 다시 시작합니다.</Note>}
              {r.result?.error && <Details rows={[['오류', String(r.result.error).slice(0, 400)]]} />}
            </div>
          )}
        </Card>
      ))}
    </div>
  )
}

export const KNOWLEDGE_TABS: TabDef<KCtx>[] = [
  { kind: 'knowledge', id: 'overview', label: '개요', order: 10, render: (c) => <Overview ctx={c} /> },
  { kind: 'knowledge', id: 'source', label: '원천', order: 20, render: (c) => <Source ctx={c} /> },
  { kind: 'knowledge', id: 'settings', label: '설정', order: 30, render: (c) => <Settings ctx={c} /> },
  { kind: 'knowledge', id: 'test', label: '시험', order: 40, render: (c) => <Test ctx={c} />, visible: (c) => ['genie', 'search'].includes(c.c.kind) },
  { kind: 'knowledge', id: 'usage', label: '사용처', order: 50, render: (c) => <Usage ctx={c} />, count: (c) => (c.d.used_by || []).length + (c.d.used_by_other || 0) },
  { kind: 'knowledge', id: 'history', label: '이력', order: 60, render: (c) => <History ctx={c} />, count: (c) => (c.d.history || []).length || (c.d.runs || []).length || null },
]
