// 에이전트 › 품질 탭 (구현 3차, 목업 Quality 기준) — 추적 → 문제함 → 정답 · 시험 문제 → 채점 기준 → 수정 → 평가 실행 → 운영 모니터링.
// 원본은 모두 MLflow on Databricks (실험 · 트레이스 · 데이터셋 · 등록 스코어러 · Prompt Registry · Issues). 이 화면은 /api/quality · /api/observe 만 부른다.
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api } from '../../../api/client'
import { Badge, Button, Card, Drawer, EmptyState, ErrorState, Field, Loading, Modal, Note, Toggle, fmtTime, toast } from '../../../shared/kit'
import type { AgentCtx } from '../AgentDetail'
import { TraceDrawer } from './TraceDrawer'
import { AlertsCard, AlignModal, GuardCard, GuardModal, ReviewModal, ScheduleModal, SynthModal, useGuard } from './F2'
import {
  CHANGE, DB_TAB, ISSUE_ST, KIND, NEEDS, SEV, SOURCE, STEPS, canSave, chName, delta, draftOf, expLink, filterTraces, lines, noCount,
  isLegacyRow, pct, recordOf, stepOf, valText, valTone, type RowDraft,
} from './logic'
import { compactNum, secs } from '../../../modules/observe/util'

const Q = (id: string) => `/api/quality/agents/${id}`
const enc = encodeURIComponent

export function QualityTab({ c }: { c: AgentCtx }) {
  const id = c.id
  const [sp, setSp] = useSearchParams()
  const s = stepOf(sp.get('s'))
  const tr = sp.get('tr')
  const go = (n: number, extra: Record<string, string> = {}) => setSp({ s: String(n), ...extra })
  const openTr = (t: string) => setSp({ ...Object.fromEntries(sp), tr: t })
  const closeTr = () => { const n = Object.fromEntries(sp); delete n.tr; setSp(n) }

  const ov = useQuery({ queryKey: ['quality', 'overview', id], queryFn: () => api<any>(`${Q(id)}/overview`), retry: 0 })
  const tracing = useQuery({ queryKey: ['quality', 'tracing', id], queryFn: () => api<any>(`${Q(id)}/tracing`), retry: 0, enabled: !!ov.data })
  const native = useQuery({ queryKey: ['quality', 'native', id], queryFn: () => api<any>(`${Q(id)}/issues/native?status=PENDING`), retry: 0, enabled: !!ov.data })
  const mon = useQuery({ queryKey: ['quality', 'monitor', id], queryFn: () => api<any>(`${Q(id)}/monitor`), retry: 0, enabled: !!ov.data })
  const gate = useQuery({ queryKey: ['quality', 'gate', id], queryFn: () => api<any>(`${Q(id)}/gate`), retry: 0, enabled: !!ov.data })
  const guard = useGuard(ov.data?.agent?.project_key, ov.data?.agent?.name)
  const [guardOpen, setGuardOpen] = useState(false)

  if (ov.isLoading) return <Loading rows={4} />
  if (ov.error) {
    const notPub = !c.data.versions.some((v) => v.status === 'published')
    return notPub
      ? <Card><EmptyState title="게시한 뒤 품질 고리가 시작됩니다">미리보기 대화는 구성 탭에서 바로 해 볼 수 있습니다.</EmptyState></Card>
      : <ErrorState error={ov.error} onRetry={() => ov.refetch()} />
  }
  const st = ov.data.steps || {}
  const exp: string | null = ov.data.agent.experiment_id
  const host = (tracing.data?.experiment_url || '').split('/ml/')[0]
  const appOpen = Number(st.issues?.open || 0) + Number(st.issues?.labeled || 0)
  const nativeOpen = native.data?.available ? (native.data.items || []).length : 0
  const openN = appOpen + nativeOpen
  const monN = (mon.data?.items || []).filter((x: any) => x.monitor_state === 'active').length
  const monFail = (mon.data?.items || []).filter((x: any) => x.monitor_state === 'failed').length
  const evals = st.evals || []
  const lastEval = evals[0]
  const stepSub = [
    tracing.data ? `최근 7일 ${tracing.data.traces_7d ?? 0}건` : '—', `미해결 문제 ${openN}건`, `시험 문제 ${st.dataset_rows ?? 0}개`,
    `채점 기준 ${st.scorers || 0}개 · 운영 ${monN}`, '지침 새 버전', evals.length > 1 ? `${evals[1].version_label} ↔ ${evals[0].version_label} 비교` : `평가 ${evals.length}회`,
    `운영 채점 ${monN}개`,
  ]
  const flag = [null, openN ? 'alert' : 'ok', (st.dataset_rows || 0) > 0 ? 'ok' : null, st.scorers ? 'ok' : null, null,
    lastEval?.status === 'succeeded' ? 'ok' : null, monN ? 'ok' : null]
  const db = expLink(host, exp, s)
  return (
    <div>
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <SumCard title={`미해결 문제 ${openN}건`} sub={nativeOpen ? `문제 찾기 ${nativeOpen} · 앱 규칙 ${appOpen}` : appOpen ? '앱 규칙으로 찾은 문제' : '열린 문제 없음'} onClick={() => go(2)} />
        <SumCard title={lastEval ? `${lastEval.version_label} 평가 · ${gate.data?.evaluated ? (gate.data.passed ? '게시 기준 통과' : '게시 기준 미달') : '판정 전'}` : '평가 기록 없음'}
          sub={lastEval ? `${fmtTime(lastEval.created_at)} · ${statusKo(lastEval.status)}` : '시험 문제를 만든 뒤 평가를 돌리세요'} onClick={() => go(6)} />
        <SumCard title={`운영 채점 ${monN}개${monFail ? ` · 실패 ${monFail}` : ''}`} sub={mon.data?.beta_approved === false ? '등록 스코어러 기능이 꺼져 있습니다' : monN ? '운영 트레이스 표본을 계속 채점' : '운영 채점 꺼짐'} onClick={() => go(7)} />
        <GuardCard q={guard} onClick={() => setGuardOpen(true)} />
      </div>
      <div className="stepper" style={{ ['--steps' as any]: 7 }}>
        {STEPS.map((nm, i) => (
          <button key={nm} type="button" className={`stp ${s === i + 1 ? 'on' : ''}`} onClick={() => go(i + 1)}>
            <div className="no">{i + 1}</div><div className="nm">{nm}</div><div className="sv">{stepSub[i]}</div>
            <span className="flag">{flag[i] === 'alert' ? <Badge tone="err">{openN}</Badge> : flag[i] === 'ok' ? <Badge tone="ok">완료</Badge> : null}</span>
          </button>
        ))}
      </div>
      <div className="between mb8">
        <b>{s}. {STEPS[s - 1]}</b>
        <div className="row" style={{ gap: 12 }}>
          <span className="small muted" title={`트레이스 UC 위치 ${tracing.data?.uc_location || '—'} · 모니터링 웨어하우스 ${tracing.data?.monitoring_warehouse || '—'}`}>
            기록: {tracing.data?.experiment_name || `${ov.data.agent.name} 실험`}</span>
          {db && <a className="link small" href={db} target="_blank" rel="noreferrer">Databricks 에서 열기 {DB_TAB[s].label}</a>}
        </div>
      </div>
      {s === 1 && <StepTraces id={id} openTr={openTr} />}
      {s === 2 && <StepIssues id={id} openTr={openTr} native={native.data} goFix={(t) => go(5, t ? { trace: t } : {})} />}
      {s === 3 && <StepDataset id={id} openTr={openTr} agentName={ov.data.agent.display_name || ov.data.agent.name} native={native.data} />}
      {s === 4 && <StepScorers id={id} />}
      {s === 5 && <StepFix id={id} trace={sp.get('trace')} goEval={() => go(6)} openTr={openTr} />}
      {s === 6 && <StepEvals id={id} openTr={openTr} />}
      {s === 7 && <StepMonitor id={id} data={mon.data} refetch={() => mon.refetch()} goIssues={() => go(2)} />}
      {tr && <TraceDrawer traceId={tr} agentId={id} onClose={closeTr} />}
      {guardOpen && <GuardModal q={guard} onClose={() => setGuardOpen(false)} />}
    </div>
  )
}

const statusKo = (v?: string) => ({ succeeded: '완료', failed: '실패', running: '진행 중', queued: '대기', replaying: '답변 만드는 중' } as Record<string, string>)[v || ''] || v || '—'

function SumCard({ title, sub, onClick }: { title: string; sub: string; onClick: () => void }) {
  return <Card onClick={onClick}><b>{title}</b><div className="small muted mt8">{sub}</div></Card>
}

function Seg({ opts, v, set }: { opts: [string, string][]; v: string; set: (v: string) => void }) {
  return <div className="seg">{opts.map(([k, l]) => <button key={k} type="button" className={v === k ? 'on' : ''} onClick={() => set(k)}>{l}</button>)}</div>
}

// ── 1 추적 ───────────────────────────────────────────────────────────────────────────
function StepTraces({ id, openTr }: { id: string; openTr: (t: string) => void }) {
  const [days, setDays] = useState('7')
  const [f, setF] = useState({ q: '', state: 'all', no: false, ch: 'live' })
  const q = useQuery({ queryKey: ['observe', 'traces', id, days], queryFn: () => api<any>(`/api/observe/agents/${id}/traces?since_h=${Number(days) * 24}&include_eval=true&limit=200`) })
  const rows = useMemo(() => filterTraces(q.data?.items || [], f), [q.data, f])
  return (
    <Card pad={false}>
      <div className="row" style={{ padding: '12px 16px', gap: 8, flexWrap: 'wrap' }}>
        <input className="input" style={{ width: 220 }} placeholder="요청 · 답 내용으로 찾기" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
        <Seg opts={[['all', '전체'], ['ok', '정상'], ['error', '오류']]} v={f.state} set={(v) => setF({ ...f, state: v })} />
        <button type="button" className={`chip ${f.no ? 'on' : ''}`} onClick={() => setF({ ...f, no: !f.no })}>"아니오" 평가 있음</button>
        <span className="small muted">어디서</span>
        <Seg opts={[['live', '운영'], ['hub-chat', '허브'], ['api', 'API'], ['a2a', 'A2A'], ['eval', '평가'], ['all', '전체']]} v={f.ch} set={(v) => setF({ ...f, ch: v })} />
        <Seg opts={[['1', '오늘'], ['7', '7일'], ['30', '30일']]} v={days} set={setDays} />
        <span className="small muted" style={{ marginLeft: 'auto' }}>{q.data ? `${rows.length}건 / 최근 ${days}일 ${q.data.items.length}건` : ''}</span>
      </div>
      {q.isLoading ? <div style={{ padding: 16 }}><Loading rows={4} /></div> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : !rows.length
        ? <EmptyState title="이 조건에 맞는 기록이 없습니다">기간을 늘리거나 거르기를 풀어 보세요.</EmptyState> : (
          <table className="tbl">
            <thead><tr><th>요청</th><th>어디서</th><th>응답 앞부분</th><th>상태</th><th>지연</th><th>토큰</th><th>평가 값</th><th>시간</th></tr></thead>
            <tbody>{rows.map((r: any) => (
              <tr key={r.trace_id} className="click" onClick={() => openTr(r.trace_id)}>
                <td className="name" style={{ maxWidth: 260 }}>{(r.question || '').slice(0, 80)}</td>
                <td><Badge tone={r.channel === 'eval' ? 'neutral' : 'ok'}>{chName(r.channel)}</Badge></td>
                <td className="small muted" style={{ maxWidth: 300 }}>{(r.answer || '').slice(0, 70)}</td>
                <td><Badge tone={r.state === 'ERROR' ? 'err' : 'ok'}>{r.state === 'ERROR' ? '오류' : '정상'}</Badge></td>
                <td className="small">{secs(r.ms)}</td>
                <td className="small">{compactNum(r.tokens?.total_tokens)}</td>
                <td className="small">{r.feedback && <Badge tone={valTone(r.feedback.value)}>사용자 {valText(r.feedback.value)}</Badge>}{' '}
                  {Object.entries(r.scores || {}).slice(0, 2).map(([k, v]) => <Badge key={k} tone={valTone(v)}>{k} {valText(v)}</Badge>)}
                  {!r.feedback && !Object.keys(r.scores || {}).length && '—'}{noCount(r) > 2 && <span className="muted"> …</span>}</td>
                <td className="small muted">{fmtTime(new Date(r.time_ms).toISOString())}</td>
              </tr>))}</tbody>
          </table>)}
    </Card>
  )
}

// ── 2 문제함 ─────────────────────────────────────────────────────────────────────────
function StepIssues({ id, openTr, native, goFix }: { id: string; openTr: (t: string) => void; native: any; goFix: (trace?: string) => void }) {
  const qc = useQueryClient()
  const [stat, setStat] = useState('open')
  const [sel, setSel] = useState<any>(null)
  const [sched, setSched] = useState(false)
  const status = { open: 'open,labeled', done: 'fixed', dismissed: 'dismissed', all: '' }[stat] ?? ''
  const nst = { open: 'PENDING', done: 'RESOLVED', dismissed: 'NOT_AN_ISSUE', all: '' }[stat] ?? ''
  const app = useQuery({ queryKey: ['quality', 'issues', id, status], queryFn: () => api<any>(`${Q(id)}/issues${status ? `?status=${status}` : ''}`),
    refetchInterval: (qq) => (['running', 'queued'].includes((qq.state.data as any)?.last_scan?.status) ? 10_000 : false) })
  const nat = useQuery({ queryKey: ['quality', 'native', id, nst], queryFn: () => api<any>(`${Q(id)}/issues/native${nst ? `?status=${nst}` : ''}`), initialData: nst === 'PENDING' ? native : undefined })
  const inv = () => { qc.invalidateQueries({ queryKey: ['quality', 'issues', id] }); qc.invalidateQueries({ queryKey: ['quality', 'native', id] }); qc.invalidateQueries({ queryKey: ['quality', 'overview', id] }) }
  const scan = useMutation({ mutationFn: () => api<any>(`${Q(id)}/issues/scan`, { method: 'POST', json: { since_h: 168 } }), onSuccess: () => { toast('앱 규칙으로 최근 7일 기록을 살펴봅니다 — 1~3분 걸립니다'); inv() } })
  const setApp = useMutation({ mutationFn: (v: { id: string; status: string }) => api(`/api/quality/issues/${v.id}`, { method: 'PUT', json: { status: v.status } }), onSuccess: () => { toast('상태를 바꿨습니다'); inv() } })
  const setNat = useMutation({ mutationFn: (v: { id: string; status: string }) => api(`${Q(id)}/issues/native/${v.id}`, { method: 'PATCH', json: { status: v.status } }), onSuccess: () => { toast('상태를 바꿨습니다 — Databricks 문제함에도 반영됩니다'); inv() } })
  const toDs = useMutation({ mutationFn: (t: string) => api<any>(`${Q(id)}/dataset/from-traces`, { method: 'POST', json: { trace_ids: [t] } }), onSuccess: (r) => { toast(`시험 문제에 넣었습니다 — 지금 ${r.rows}개`); inv() } })
  const scanning = ['running', 'queued'].includes(app.data?.last_scan?.status)
  const nItems: any[] = nat.data?.available ? nat.data.items || [] : []
  const aItems: any[] = app.data?.items || []
  const rows = [
    ...nItems.map((i) => ({ key: 'n' + i.id, kind: 'native', title: i.title, sub: i.category || '문제 찾기', sev: i.severity, n: i.trace_count, last: i.last_seen, st: i.status, raw: i })),
    ...aItems.map((i) => ({ key: 'a' + i.id, kind: 'app', title: (i.detail?.question || '').slice(0, 60) || app.data?.kinds?.[i.kind], sub: `${app.data?.kinds?.[i.kind] || i.kind}${i.cause_label ? ' · ' + (app.data?.causes?.[i.cause_label] || i.cause_label) : ''}`, sev: i.kind === 'error' || i.kind === 'dislike' ? 'MEDIUM' : 'LOW', n: 1, last: i.last_seen || i.trace_time, st: i.status, raw: i })),
  ]
  const cur = sel && rows.find((r) => r.key === sel)
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.5fr) minmax(0, 1fr)', alignItems: 'start' }}>
      <Card pad={false}>
        <div className="between" style={{ padding: '12px 16px' }}>
          <Seg opts={[['open', '미해결'], ['done', '해결됨'], ['dismissed', '제외'], ['all', '전체']]} v={stat} set={setStat} />
          <div className="row">
            <Button size="sm" onClick={() => setSched(true)}>예약</Button>
            {nat.data?.link && <a className="btn sm" href={nat.data.link} target="_blank" rel="noreferrer">문제 찾기 실행 ↗</a>}
            <Button size="sm" disabled={scan.isPending || scanning} onClick={() => scan.mutate()}>{scanning ? '찾는 중…' : '앱 규칙으로 찾기'}</Button>
          </div>
        </div>
        {nat.data && !nat.data.available && <div style={{ padding: '0 16px 10px' }}><Note tone="warn">문제 찾기(Issue Detection)를 읽지 못했습니다 — 앱 규칙으로 찾은 문제만 보입니다.</Note></div>}
        {nat.data?.available && !nItems.length && stat === 'open' && <div style={{ padding: '0 16px 10px' }}><Note>문제 찾기를 아직 돌리지 않았습니다. "문제 찾기 실행"은 Databricks 실험 › Issues 에서 시작하며 5~30분 걸립니다.</Note></div>}
        {app.isLoading ? <div style={{ padding: 16 }}><Loading /></div> : !rows.length ? <EmptyState title="이 상태의 문제가 없습니다" /> : (
          <table className="tbl">
            <thead><tr><th>문제</th><th>심각도</th><th>근거 트레이스</th><th>마지막</th><th>처리 상태</th></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.key} className={`click ${sel === r.key ? 'on' : ''}`} onClick={() => setSel(r.key)}>
                <td className="name">{r.title}<div className="small muted">{r.sub}</div></td>
                <td>{r.sev ? <Badge tone={SEV[r.sev]?.[1] || 'outline'}>{SEV[r.sev]?.[0] || r.sev}</Badge> : '—'}</td>
                <td className="small">{r.n}건</td>
                <td className="small muted">{fmtTime(r.last)}</td>
                <td onClick={(e) => e.stopPropagation()}>
                  {r.kind === 'native'
                    ? <select className="select" value={r.st} onChange={(e) => setNat.mutate({ id: r.raw.id, status: e.target.value })}>
                      <option value="PENDING">미해결</option><option value="RESOLVED">해결됨</option><option value="NOT_AN_ISSUE">문제 아님</option></select>
                    : <select className="select" value={r.st} onChange={(e) => setApp.mutate({ id: r.raw.id, status: e.target.value })}>
                      {Object.entries(ISSUE_ST).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}
                </td>
              </tr>))}</tbody>
          </table>)}
      </Card>
      <Card>
        {!cur ? <div className="small muted">왼쪽에서 문제를 고르면 근거 트레이스와 고치기 안내가 보입니다.</div> : (
          <div className="stack">
            <div className="between"><b>{cur.title}</b>{cur.kind === 'native' && cur.raw.url && <a className="link small" href={cur.raw.url} target="_blank" rel="noreferrer">Databricks 에서 보기</a>}</div>
            <div className="small muted">{cur.raw.description || cur.raw.cause_rationale || cur.sub}</div>
            {cur.raw.suggested_fix && <Note actions={<Button size="sm" onClick={() => goFix()}>이 문제로 고치기</Button>}>{cur.raw.suggested_fix}</Note>}
            <b className="small">근거 트레이스 {cur.kind === 'native' ? cur.raw.trace_ids.length : 1}건</b>
            {(cur.kind === 'native' ? cur.raw.trace_ids : [cur.raw.trace_id]).slice(0, 10).map((t: string) => (
              <div key={t} className="card flat pad" style={{ padding: 10 }}>
                <div className="small mono muted">{t}</div>
                {cur.kind === 'app' && cur.raw.detail?.question && <div className="small mt8">{cur.raw.detail.question}</div>}
                <div className="row mt8" style={{ gap: 6 }}>
                  <Button size="xs" onClick={() => openTr(t)}>정답 달기 · 피드백</Button>
                  <Button size="xs" disabled={toDs.isPending} onClick={() => toDs.mutate(t)}>시험 문제로</Button>
                  <Button size="xs" variant="ghost" onClick={() => goFix(t)}>고치기</Button>
                  <Button size="xs" variant="ghost" onClick={() => openTr(t)}>트레이스 보기</Button>
                </div>
              </div>))}
          </div>)}
      </Card>
      {sched && <ScheduleModal id={id} nativeLink={nat.data?.link} onClose={() => setSched(false)} />}
    </div>
  )
}

// ── 3 정답 · 시험 문제 ────────────────────────────────────────────────────────────────
function StepDataset({ id, openTr, agentName, native }: { id: string; openTr: (t: string) => void; agentName: string; native: any }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'dataset', id], queryFn: () => api<any>(`${Q(id)}/dataset`) })
  const iss = useQuery({ queryKey: ['quality', 'issues', id, 'open,labeled'], queryFn: () => api<any>(`${Q(id)}/issues?status=open,labeled`) })
  const [ed, setEd] = useState<{ row: any | null } | null>(null)
  const [vers, setVers] = useState(false)
  const [m, setM] = useState<'' | 'synth' | 'review'>('')
  const reviewTraces = Array.from(new Set([...(iss.data?.items || []).map((i: any) => i.trace_id),
    ...((native?.available ? native.items : []) || []).flatMap((i: any) => i.trace_ids || [])].filter(Boolean))) as string[]
  const inv = () => { qc.invalidateQueries({ queryKey: ['quality', 'dataset', id] }); qc.invalidateQueries({ queryKey: ['quality', 'overview', id] }) }
  const del = useMutation({ mutationFn: (ids: string[]) => api(`${Q(id)}/dataset/delete`, { method: 'POST', json: { ids } }), onSuccess: () => { toast('행을 뺐습니다'); setEd(null); inv() } })
  const rows: any[] = q.data?.rows || []
  const legacy = rows.filter(isLegacyRow).length
  if (q.isLoading) return <Loading rows={3} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  return (
    <Card pad={false}>
      <div className="between" style={{ padding: '12px 16px' }}>
        <div className="row"><b>시험지</b><span className="small mono muted">{q.data.uc_name}</span>
          <Badge tone="outline">{(q.data.versions || []).length ? `v${q.data.versions[0].version} · ` : ''}{rows.length}행</Badge>
          {legacy > 0 && <Badge tone="neutral" title="질문만 있는 옛 모양 행 — 옮기지 않고 그대로 읽습니다">옛 형식 {legacy}행</Badge>}</div>
        <div className="row">
          <Button size="sm" onClick={() => setVers(true)}>버전 목록</Button>
          <Button size="sm" onClick={() => setM('review')}>전문가 검토 요청</Button>
          <Button size="sm" onClick={() => setM('synth')}>문서로 만들기</Button>
          <Button size="sm" variant="dark" onClick={() => setEd({ row: null })}>행 추가</Button>
        </div>
      </div>
      {!q.data.exists || !rows.length ? <EmptyState title="아직 시험 문제가 없습니다">문제함 · 추적의 트레이스에서 "시험 문제로"를 누르거나 행을 직접 추가하세요.</EmptyState> : (
        <table className="tbl">
          <thead><tr><th>입력</th><th>기대하는 답</th><th>꼭 들어갈 사실</th><th>지켜야 할 지침</th><th>태그</th><th>출처</th><th /></tr></thead>
          <tbody>{rows.map((r) => {
            const e = r.expectations || {}
            const n = (v: any) => (Array.isArray(v) ? v.length : v ? 1 : 0)
            return (
              <tr key={r.id}>
                <td className="name" style={{ maxWidth: 280 }}>{r.question}{r.history?.length ? <div className="small muted">앞선 대화 {r.history.length}턴</div> : null}
                  {isLegacyRow(r) && <div><Badge tone="neutral" title="질문만 있는 옛 모양 — 고쳐 저장하면 새 모양(messages)으로 바뀝니다">옛 형식</Badge></div>}</td>
                <td className="small" style={{ maxWidth: 240 }}>{(e.expected_response || '—').slice(0, 80)}</td>
                <td className="small">{n(e.expected_facts) ? `${n(e.expected_facts)}개` : '—'}</td>
                <td className="small">{n(e.guidelines) ? `${n(e.guidelines)}개` : '—'}</td>
                <td className="small muted">{Object.entries(r.tags || {}).map(([k, v]) => `${k} ${v}`).join(' · ') || '—'}</td>
                <td className="small"><Badge tone="outline">{SOURCE[r.source] || r.source}</Badge>{r.trace_id && <a className="link small" style={{ marginLeft: 6 }} onClick={() => openTr(r.trace_id)}>{r.trace_id.slice(-4)}</a>}</td>
                <td><Button size="xs" variant="ghost" onClick={() => setEd({ row: r })}>편집</Button></td>
              </tr>)
          })}</tbody>
        </table>)}
      {ed && <RowDrawer id={id} row={ed.row} onClose={() => setEd(null)} onSaved={() => { setEd(null); inv() }} onDelete={ed.row ? () => del.mutate([ed.row.id]) : undefined} />}
      {m === 'synth' && <SynthModal id={id} onClose={() => setM('')} onDone={() => { setM(''); inv() }} />}
      {m === 'review' && <ReviewModal id={id} agentName={agentName} traceIds={reviewTraces} rows={rows.length} onClose={() => setM('')} />}
      {vers && <Modal title="시험지 버전" onClose={() => setVers(false)}>
        {q.data.versions_note ? <Note tone="warn">{q.data.versions_note}</Note> : !(q.data.versions || []).length ? <div className="small muted">아직 버전이 없습니다.</div> : (
          <table className="tbl"><thead><tr><th>버전</th><th>만든 때</th><th>만든 사람</th><th>변경</th></tr></thead>
            <tbody>{q.data.versions.map((v: any) => <tr key={v.version}><td>v{v.version}</td><td className="small">{fmtTime(v.created_at)}</td><td className="small">{v.created_by || '—'}</td><td className="small">{v.operation || '—'}</td></tr>)}</tbody></table>)}
      </Modal>}
    </Card>
  )
}

function RowDrawer({ id, row, onClose, onSaved, onDelete }: { id: string; row: any | null; onClose: () => void; onSaved: () => void; onDelete?: () => void }) {
  const [d, setD] = useState<RowDraft>(() => draftOf(row))
  const save = useMutation({
    mutationFn: async () => {
      if (row && row.question !== d.question.trim()) await api(`${Q(id)}/dataset/delete`, { method: 'POST', json: { ids: [row.id] } })
      return api<any>(`${Q(id)}/dataset/records`, { method: 'POST', json: { records: [{ ...recordOf(d), source: row?.source || 'human' }] } })
    },
    onSuccess: (r) => { toast(row ? '시험 문제를 고쳤습니다' : `시험 문제에 1행을 넣었습니다 — 지금 ${r.rows}개`); onSaved() },
  })
  const set = (k: keyof RowDraft) => (e: any) => setD({ ...d, [k]: e.target.value })
  return (
    <Drawer title={row ? '시험 문제 고치기' : '시험 문제 행 추가'} onClose={onClose} wide>
      <div className="stack">
        <Field label="질문" hint="에이전트가 받는 마지막 사용자 말 — 저장 모양은 에이전트 요청 그대로(messages)"><textarea className="textarea" rows={2} value={d.question} onChange={set('question')} /></Field>
        <Field label="앞선 대화" hint="여러 턴 시험일 때만">
          <div className="stack">{d.history.map((m, i) => (
            <div key={i} className="row">
              <select className="select" value={m.role} onChange={(e) => setD({ ...d, history: d.history.map((x, j) => j === i ? { ...x, role: e.target.value as any } : x) })}><option value="user">사용자</option><option value="assistant">에이전트</option></select>
              <input className="input grow" value={m.content} onChange={(e) => setD({ ...d, history: d.history.map((x, j) => j === i ? { ...x, content: e.target.value } : x) })} />
              <Button size="xs" variant="ghost" onClick={() => setD({ ...d, history: d.history.filter((_, j) => j !== i) })}>빼기</Button>
            </div>))}
            <Button size="xs" onClick={() => setD({ ...d, history: [...d.history, { role: d.history.length % 2 ? 'assistant' : 'user', content: '' }] })}>한 턴 더하기</Button></div>
        </Field>
        <Field label="기대하는 답"><textarea className="textarea" rows={3} value={d.expected_response} onChange={set('expected_response')} /></Field>
        <Field label="꼭 들어갈 사실" hint="한 줄 = 사실 1개"><textarea className="textarea" rows={3} value={d.facts} onChange={set('facts')} /></Field>
        <Field label="지켜야 할 지침" hint="한 줄 = 규칙 1개"><textarea className="textarea" rows={2} value={d.guidelines} onChange={set('guidelines')} /></Field>
        <Field label="태그" hint="키=값, 쉼표로 나눔 (예: topic=출장, difficulty=hard)"><input className="input" value={d.tags} onChange={set('tags')} /></Field>
        <div className="row">
          <Button variant="primary" disabled={!canSave(d) || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : '저장'}</Button>
          {onDelete && <Button variant="danger" onClick={onDelete}>이 행 빼기</Button>}
        </div>
        {save.error && <ErrorState error={save.error} compact />}
      </div>
    </Drawer>
  )
}

// ── 4 채점 기준 ──────────────────────────────────────────────────────────────────────
function StepScorers({ id }: { id: string }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'scorers', id], queryFn: () => api<any>(`${Q(id)}/scorers`) })
  const cat = useQuery({ queryKey: ['quality', 'catalog'], queryFn: () => api<any>('/api/quality/catalog'), staleTime: 3600_000 })
  const [add, setAdd] = useState(false)
  const [al, setAl] = useState<string | null>(null)
  const inv = () => { qc.invalidateQueries({ queryKey: ['quality', 'scorers', id] }); qc.invalidateQueries({ queryKey: ['quality', 'monitor', id] }); qc.invalidateQueries({ queryKey: ['quality', 'overview', id] }) }
  const patch = useMutation({ mutationFn: (v: { name: string; body: any }) => api(`${Q(id)}/scorers/${v.name}`, { method: 'PATCH', json: v.body }), onSuccess: inv })
  const del = useMutation({ mutationFn: (n: string) => api(`${Q(id)}/scorers/${n}`, { method: 'DELETE' }), onSuccess: () => { toast('채점 기준을 뺐습니다'); inv() } })
  const mon = useMutation({ mutationFn: (v: { name: string; on: boolean; rate: number }) => api(`${Q(id)}/monitor`, { method: 'POST', json: { actions: [v.on ? { name: v.name, op: 'start', sample_rate: v.rate } : { name: v.name, op: 'stop' }] } }),
    onSuccess: (_r, v) => { toast(v.on ? '운영 감시를 켭니다 — 등록 Job 이 돕니다(1~3분), 첫 결과는 15~20분 뒤' : '운영 감시를 멈춥니다'); inv() } })
  const items: any[] = q.data?.items || []
  return (
    <Card pad={false}>
      <div className="between" style={{ padding: '12px 16px' }}>
        <div className="row"><b>채점 기준 {items.length}개</b><span className="small muted">필수 {items.filter((s) => s.required).length} · 운영 감시 {items.filter((s) => s.monitor_state === 'active').length}</span></div>
        <Button size="sm" variant="dark" onClick={() => setAdd(true)}>채점 기준 추가</Button>
      </div>
      {q.isLoading ? <div style={{ padding: 16 }}><Loading /></div> : !items.length ? <EmptyState title="채점 기준이 없습니다">"채점 기준 추가"에서 기본 제공 판정 · 말로 규칙 · 코드 검사를 고르세요.</EmptyState> : (
        <table className="tbl">
          <thead><tr><th>이름</th><th>종류</th><th>판정 모델</th><th>필요한 값</th><th>게시 기준</th><th>운영 감시</th><th /></tr></thead>
          <tbody>{items.map((s) => {
            const cfg = s.config || {}
            const needs: string[] = cfg.builtin ? (cat.data?.builtins || []).find((b: any) => b.id === cfg.builtin)?.needs || [] : cfg.kind === 'judge' && /expectations/.test(cfg.instructions || '') ? ['expectations'] : []
            const label = cfg.builtin ? (cat.data?.builtins || []).find((b: any) => b.id === cfg.builtin)?.label : null
            return (
              <tr key={s.name}>
                <td className="name">{label || s.name}<div className="small mono muted">{s.name}{cfg.version > 1 ? ` · v${cfg.version}` : ''}</div>{cfg.guidelines && <div className="small muted">지침 {cfg.guidelines.length}줄</div>}
                  {cfg.align?.state && !cfg.align.applied && <div className="small muted">사람 판단에 맞추는 중</div>}</td>
                <td className="small">{KIND[s.kind] || s.kind}</td>
                <td className="small">{s.kind === 'code' ? '—' : cfg.model ? cfg.model.replace('databricks:/', '') : '플랫폼 기본'}</td>
                <td>{needs.length ? needs.map((n) => <Badge key={n} tone="outline">{NEEDS[n] || n}</Badge>) : '—'}</td>
                <td className="small"><div className="row" style={{ gap: 4, flexWrap: 'nowrap' }}>
                  <select className="select" style={{ width: 76 }} value={s.required ? 'req' : 'ref'} onChange={(e) => patch.mutate({ name: s.name, body: { required: e.target.value === 'req' } })}><option value="req">필수</option><option value="ref">참고</option></select>
                  {' '}{s.required && <input className="input" type="number" min={0} max={100} style={{ width: 64 }} defaultValue={Math.round((s.threshold ?? 0.8) * 100)} onBlur={(e) => patch.mutate({ name: s.name, body: { threshold: Number(e.target.value) / 100 } })} />}{s.required && '%'}
                </div></td>
                <td>{s.monitorable === false ? <span className="small muted" title={s.monitor_block}>못 씀</span>
                  : <Toggle on={s.monitor_state === 'active' || s.monitor_state === 'pending'} disabled={mon.isPending || s.monitor_state === 'pending'} label="운영 감시" onChange={(on) => mon.mutate({ name: s.name, on, rate: s.default_rate || 0.2 })} />}
                  {s.monitor_state === 'pending' && <span className="small muted"> 등록 중</span>}{s.monitor_state === 'failed' && <Badge tone="err">실패</Badge>}</td>
                <td><div className="row" style={{ gap: 4, flexWrap: 'nowrap' }}>
                  {(s.kind === 'judge' || s.kind === 'guidelines') && <Button size="xs" onClick={() => setAl(s.name)}>사람 판단에 맞추기</Button>}
                  <Button size="xs" variant="ghost" onClick={() => { if (confirm(`${s.name} 채점 기준을 뺄까요?`)) del.mutate(s.name) }}>빼기</Button></div></td>
              </tr>)
          })}</tbody>
        </table>)}
      <div className="small muted" style={{ padding: '8px 16px 12px' }}>판정 이유: 말로 규칙 · 맞춤 판정기는 한국어로 씁니다 · 기본 제공 판정은 판정 지시를 바꿀 수 없어 영어로 나옵니다</div>
      {al && <AlignModal id={id} name={al} onClose={() => { setAl(null); inv() }} />}
      {add && cat.data && <ScorerModal id={id} cat={cat.data} have={new Set(items.map((s) => s.config?.builtin).filter(Boolean))} onClose={() => setAdd(false)} onDone={() => { setAdd(false); inv() }} />}
    </Card>
  )
}

function ScorerModal({ id, cat, have, onClose, onDone }: { id: string; cat: any; have: Set<string>; onClose: () => void; onDone: () => void }) {
  const [kind, setKind] = useState('builtin')
  const [pick, setPick] = useState<string[]>([])
  const [name, setName] = useState('')
  const [gl, setGl] = useState('')
  const [ins, setIns] = useState('')
  const [tpl, setTpl] = useState('response_length')
  const std = useMutation({ mutationFn: () => api<any>(`${Q(id)}/scorers/standard-set`, { method: 'POST', json: { names: pick } }), onSuccess: () => { toast(`채점 기준 ${pick.length}개를 붙였습니다`); onDone() } })
  const one = useMutation({
    mutationFn: () => api(`${Q(id)}/scorers`, { method: 'POST', json: kind === 'guidelines' ? { kind, name, guidelines: lines(gl) } : kind === 'judge' ? { kind, name, instructions: ins } : { kind: 'code', name, template: tpl } }),
    onSuccess: () => { toast('채점 기준을 붙였습니다'); onDone() },
  })
  const nameOk = /^[a-z][a-z0-9_]{1,39}$/.test(name)
  return (
    <Modal title="채점 기준 추가" wide onClose={onClose} footer={kind === 'builtin'
      ? <Button variant="primary" disabled={!pick.length || std.isPending} onClick={() => std.mutate()}>{pick.length}개 붙이기</Button>
      : <Button variant="primary" disabled={!nameOk || one.isPending || (kind === 'guidelines' && !lines(gl).length) || (kind === 'judge' && !ins.trim())} onClick={() => one.mutate()}>붙이기</Button>}>
      <div className="stack">
        <Seg opts={[['builtin', '기본 제공 판정'], ['guidelines', '말로 규칙'], ['judge', '맞춤 판정기'], ['code', '코드 검사']]} v={kind} set={setKind} />
        {kind === 'builtin' && <div className="grid g2">{cat.builtins.map((b: any) => (
          <label key={b.id} className={`card flat pad ${have.has(b.id) ? 'muted' : ''}`} style={{ padding: 10, display: 'flex', gap: 8 }}>
            <input type="checkbox" disabled={have.has(b.id)} checked={pick.includes(b.id) || have.has(b.id)} onChange={(e) => setPick(e.target.checked ? [...pick, b.id] : pick.filter((x) => x !== b.id))} />
            <div><b className="small">{b.label}</b><div className="small muted">{b.help}</div>{b.needs.map((n: string) => <Badge key={n} tone="outline">{NEEDS[n] || n}</Badge>)}</div>
          </label>))}</div>}
        {kind !== 'builtin' && <Field label="이름" hint="소문자 · 숫자 · 밑줄 2~40자 (MLflow 결과 열 이름)" error={name && !nameOk ? '소문자로 시작, 소문자 · 숫자 · 밑줄만' : null}><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="예: cite_clause" /></Field>}
        {kind === 'guidelines' && <Field label="지침 문장" hint="한 줄 = 규칙 1개 — 판정 모델이 답이 규칙을 지켰는지 예/아니오로 판정"><textarea className="textarea" rows={4} value={gl} onChange={(e) => setGl(e.target.value)} placeholder="근거 문서에 없는 금액 · 일수는 말하지 않는다" /></Field>}
        {kind === 'judge' && <Field label="채점 지시문" hint="변수 {{ inputs }} {{ outputs }} {{ expectations }} {{ trace }} 를 쓸 수 있습니다"><textarea className="textarea" rows={5} value={ins} onChange={(e) => setIns(e.target.value)} /></Field>}
        {kind === 'code' && <Field label="검사 종류"><select className="select" value={tpl} onChange={(e) => setTpl(e.target.value)}>{cat.code_templates.map((t: any) => <option key={t.id} value={t.id}>{t.label} — {t.help}</option>)}</select></Field>}
        {(std.error || one.error) && <ErrorState error={std.error || one.error} compact />}
      </div>
    </Modal>
  )
}

// ── 5 수정 ───────────────────────────────────────────────────────────────────────────
function StepFix({ id, trace, goEval, openTr }: { id: string; trace: string | null; goEval: () => void; openTr: (t: string) => void }) {
  const q = useQuery({ queryKey: ['quality', 'fix', id, trace], queryFn: () => api<any>(`${Q(id)}/fix${trace ? `?trace_id=${enc(trace)}` : ''}`) })
  const [text, setText] = useState<string | null>(null)
  const [msg, setMsg] = useState('')
  const save = useMutation({ mutationFn: () => api<any>(`${Q(id)}/prompt-versions`, { method: 'POST', json: { text: text ?? q.data?.text ?? '', commit_message: msg || '품질 개선', alias: 'staging' } }),
    onSuccess: (r) => toast(`지침 v${r.version} 을 등록했습니다 (staging) — 평가 실행으로 확인하세요`) })
  if (q.isLoading) return <Loading rows={3} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const cur = text ?? d.text ?? ''
  return (
    <div className="grid" style={{ gridTemplateColumns: d.trace ? 'minmax(0, 1.4fr) minmax(0, 1fr)' : '1fr', alignItems: 'start' }}>
      <Card>
        <div className="between"><b>지침</b><span className="small muted">{d.prompt?.name ? `${d.prompt.name} · v${d.prompt.version}${(d.prompt.aliases || []).length ? ' · ' + d.prompt.aliases.join(' · ') : ''}` : '지침 원본(Prompt Registry) 정보 없음'} · 게시본 {d.version || '—'}</span></div>
        {d.prompt_error && <Note tone="warn">지침 원본을 읽지 못했습니다 — {d.prompt_error}</Note>}
        <textarea className="textarea mt8" rows={14} value={cur} onChange={(e) => setText(e.target.value)} />
        <Field label="바꾼 이유"><input className="input" value={msg} onChange={(e) => setMsg(e.target.value)} placeholder="예: 근거 없는 금액 답 막기" /></Field>
        <div className="row">
          <Button variant="primary" disabled={!d.prompt?.name || !cur.trim() || cur === (d.text || '') || save.isPending} onClick={() => save.mutate()}>지침 새 버전 저장</Button>
          {save.data && <Button onClick={goEval}>평가 실행으로</Button>}
          <span className="small muted">새 버전은 staging 별칭 — 게시는 평가 통과 뒤 게시 탭에서</span>
        </div>
        {save.error && <ErrorState error={save.error} compact />}
      </Card>
      {d.trace && <Card>
        <b>고칠 근거</b>
        <div className="small mt8">{d.trace.question}</div>
        <div className="small muted mt8" style={{ whiteSpace: 'pre-wrap' }}>{(d.trace.answer || '').slice(0, 600)}</div>
        <div className="row mt8">{(d.trace.assessments || []).slice(0, 4).map((a: any) => <Badge key={a.id} tone={valTone(a.value)}>{a.name} {valText(a.value)}</Badge>)}</div>
        <Button size="sm" className="mt8" onClick={() => openTr(d.trace.trace_id)}>트레이스 보기</Button>
      </Card>}
    </div>
  )
}

// ── 6 평가 실행 ──────────────────────────────────────────────────────────────────────
function StepEvals({ id, openTr }: { id: string; openTr: (t: string) => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'evals', id], queryFn: () => api<any>(`${Q(id)}/evals`),
    refetchInterval: (qq) => ((qq.state.data as any)?.items?.some((e: any) => ['queued', 'running', 'replaying'].includes(e.status)) ? 8000 : false) })
  const sc = useQuery({ queryKey: ['quality', 'scorers', id], queryFn: () => api<any>(`${Q(id)}/scorers`) })
  const gate = useQuery({ queryKey: ['quality', 'gate', id], queryFn: () => api<any>(`${Q(id)}/gate`) })
  const [ab, setAb] = useState<string[]>([])
  const [runOpen, setRunOpen] = useState(false)
  const [detail, setDetail] = useState<string | null>(null)
  const items: any[] = q.data?.items || []
  const pair = items.filter((e) => ab.includes(e.id)).sort((x, y) => Date.parse(x.created_at) - Date.parse(y.created_at))
  const cmp = useQuery({ queryKey: ['quality', 'compare', pair.map((p) => p.id).join(',')], enabled: pair.length === 2,
    queryFn: () => api<any>(`${Q(id)}/compare?a=${pair[0].id}&b=${pair[1].id}`) })
  const names: string[] = Array.from(new Set(items.flatMap((e) => Object.keys(e.pass_rates || {}))))
  const overall = (e: any) => { const v = Object.values(e.pass_rates || {}).map((r: any) => r.rate).filter((r) => r != null) as number[]; return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null }
  return (
    <div className="stack">
      <Card pad={false}>
        <div className="between" style={{ padding: '12px 16px' }}>
          <b>평가 기록</b>
          <div className="row">{q.data?.links?.evaluation_runs && <a className="btn sm" href={q.data.links.evaluation_runs} target="_blank" rel="noreferrer">실행 화면 ↗</a>}
            <Button size="sm" variant="dark" disabled={!(sc.data?.items || []).length} onClick={() => setRunOpen(true)}>평가 실행</Button></div>
        </div>
        {gate.data?.evaluated && <div style={{ padding: '0 16px 10px' }}><Note tone={gate.data.passed ? 'ok' : 'warn'}>게시 기준 — {gate.data.passed ? '통과' : '미달'} ({gate.data.version_label}) · {(gate.data.checks || []).map((c: any) => `${c.check.replace('scorer:', '')} ${c.ok ? '통과' : '미달'}`).join(' · ')}</Note></div>}
        {q.isLoading ? <div style={{ padding: 16 }}><Loading /></div> : !items.length ? <EmptyState title="평가 기록이 없습니다">시험 문제와 채점 기준을 준비한 뒤 "평가 실행"을 누르세요.</EmptyState> : (
          <table className="tbl">
            <thead><tr><th>비교</th><th>실행</th><th>시험 문제</th><th>기준</th><th>품질</th><th>필수 기준</th><th>상태</th></tr></thead>
            <tbody>{items.map((e) => (
              <tr key={e.id} className="click" onClick={() => setDetail(e.id)}>
                <td onClick={(x) => x.stopPropagation()}><input type="checkbox" checked={ab.includes(e.id)} disabled={!ab.includes(e.id) && ab.length >= 2} onChange={(x) => setAb(x.target.checked ? [...ab, e.id] : ab.filter((y) => y !== e.id))} /></td>
                <td className="name">{e.version_label} · {fmtTime(e.created_at)}</td>
                <td className="small">{e.row_count || '—'}행</td>
                <td className="small">{(e.scorer_names || []).length}개</td>
                <td className="small">{overall(e) == null ? '—' : `${Math.round(overall(e)! * 100)}점`}</td>
                <td>{e.gate ? <Badge tone={e.gate.passed ? 'ok' : 'warn'}>{e.gate.passed ? '통과' : `미달 ${(e.gate.checks || []).filter((c: any) => !c.ok).length}`}</Badge> : '—'}</td>
                <td><Badge tone={e.status === 'succeeded' ? 'ok' : e.status === 'failed' ? 'err' : 'info'}>{statusKo(e.status)}{e.metrics?.stage === 'replay' ? ` ${e.metrics.done}/${e.metrics.total}` : ''}</Badge></td>
              </tr>))}</tbody>
          </table>)}
      </Card>
      {pair.length === 2 && <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.6fr) minmax(0, 1fr)', alignItems: 'start' }}>
        <Card pad={false}>
          <div style={{ padding: '12px 16px' }}><b>{pair[0].version_label} ↔ {pair[1].version_label} 나란히</b><div className="small muted">{pair[0].version_label} = 비교 기준 · 나빠진 행 {cmp.data?.regressions ?? '—'} · 좋아진 행 {cmp.data?.fixes ?? '—'}</div></div>
          {cmp.isLoading ? <div style={{ padding: 16 }}><Loading /></div> : cmp.error ? <ErrorState error={cmp.error} /> : (
            <table className="tbl"><thead><tr><th>질문</th>{(cmp.data?.scorers || []).map((s: any) => <th key={s.name}>{s.name}</th>)}<th>변화</th><th /></tr></thead>
              <tbody>{(cmp.data?.rows || []).map((r: any, i: number) => {
                const states = Object.values(r.cells || {}).map((c: any) => c.state)
                const ch = states.includes('regression') ? 'regressed' : states.includes('fixed') ? 'improved' : 'same'
                return <tr key={i}><td className="small" style={{ maxWidth: 260 }}>{r.question}</td>
                  {(cmp.data?.scorers || []).map((s: any) => { const c = r.cells?.[s.name] || {}; return <td key={s.name} className="small">{valText(c.before)} → <b>{valText(c.after)}</b></td> })}
                  <td><Badge tone={ch === 'regressed' ? 'err' : ch === 'improved' ? 'ok' : 'outline'}>{CHANGE[ch]}</Badge></td>
                  <td>{r.trace_after && <a className="link small" onClick={() => openTr(r.trace_after)}>근거</a>}</td></tr>
              })}</tbody></table>)}
        </Card>
        <Card pad={false}>
          <div style={{ padding: '12px 16px' }}><b>기준별 통과율</b></div>
          <table className="tbl"><thead><tr><th>기준</th><th>{pair[0].version_label}</th><th>{pair[1].version_label}</th><th>변화</th></tr></thead>
            <tbody>{names.map((n) => { const a = pair[0].pass_rates?.[n]?.rate, b = pair[1].pass_rates?.[n]?.rate; return <tr key={n}><td className="small">{n}</td><td className="small">{pct(a)}</td><td className="small"><b>{pct(b)}</b></td><td className="small">{delta(a, b)}</td></tr> })}</tbody></table>
        </Card>
      </div>}
      {runOpen && <RunModal id={id} scorers={sc.data?.items || []} onClose={() => setRunOpen(false)} onDone={() => { setRunOpen(false); qc.invalidateQueries({ queryKey: ['quality', 'evals', id] }) }} />}
      {detail && <EvalDrawer evalId={detail} onClose={() => setDetail(null)} openTr={openTr} />}
    </div>
  )
}

function RunModal({ id, scorers, onClose, onDone }: { id: string; scorers: any[]; onClose: () => void; onDone: () => void }) {
  const [pick, setPick] = useState<string[]>(scorers.map((s) => s.name))
  const [label, setLabel] = useState('')
  const [max, setMax] = useState(20)
  const run = useMutation({ mutationFn: () => api<any>(`${Q(id)}/evals`, { method: 'POST', json: { scorer_names: pick, version_label: label || null, max_rows: max } }),
    onSuccess: (r) => { toast(r.notice || '평가를 시작했습니다 — 답변 재생 뒤 채점 Job 이 돕니다'); onDone() } })
  return (
    <Modal title="평가 실행" onClose={onClose} footer={<Button variant="primary" disabled={!pick.length || run.isPending} onClick={() => run.mutate()}>{run.isPending ? '시작 중…' : '평가 시작'}</Button>}>
      <div className="stack">
        <Field label="에이전트 버전" hint="비우면 지금 게시본"><input className="input" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="예: 0.2.0" /></Field>
        <Field label="문제 수 상한" hint="한 건에 1~2분 — 요청한 사람 권한으로 답을 다시 받습니다"><input className="input" type="number" min={1} max={50} value={max} onChange={(e) => setMax(Math.max(1, Math.min(50, Number(e.target.value) || 1)))} /></Field>
        <Field label="채점 기준">{scorers.map((s) => (
          <label key={s.name} className="row small"><input type="checkbox" checked={pick.includes(s.name)} onChange={(e) => setPick(e.target.checked ? [...pick, s.name] : pick.filter((x) => x !== s.name))} />{s.name}{s.required && <Badge tone="outline">필수</Badge>}</label>))}</Field>
        {run.error && <ErrorState error={run.error} compact />}
      </div>
    </Modal>
  )
}

function EvalDrawer({ evalId, onClose, openTr }: { evalId: string; onClose: () => void; openTr: (t: string) => void }) {
  const q = useQuery({ queryKey: ['quality', 'eval', evalId], queryFn: () => api<any>(`/api/quality/evals/${evalId}`) })
  const e = q.data
  return (
    <Drawer title={e ? `평가 ${e.version_label} · ${fmtTime(e.created_at)}` : '평가'} onClose={onClose} wide>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : (
        <div className="stack">
          <div className="row">{Object.entries(e.pass_rates || {}).map(([n, r]: any) => <Badge key={n} tone={r.rate == null ? 'outline' : r.rate >= 0.8 ? 'ok' : 'warn'}>{n} {pct(r.rate)}</Badge>)}
            {e.run_url && <a className="link small" href={e.run_url} target="_blank" rel="noreferrer">MLflow 평가 실행 ↗</a>}</div>
          {e.error && <Note tone="err">{e.error}</Note>}
          <table className="tbl"><thead><tr><th>질문</th><th>판정</th><th /></tr></thead>
            <tbody>{(e.rows || []).map((r: any, i: number) => (
              <tr key={i}><td className="small" style={{ maxWidth: 260 }}>{r.question}<div className="muted">{(r.answer || '').slice(0, 120)}</div></td>
                <td className="small">{Object.entries(r.scores || {}).map(([n, v]: any) => <div key={n}><Badge tone={v.ok === false ? 'warn' : v.ok ? 'ok' : 'outline'}>{n} {valText(v.value)}</Badge>{v.rationale && <span className="muted"> {String(v.rationale).slice(0, 140)}</span>}</div>)}</td>
                <td>{(r.eval_trace_id || r.trace_id) && <a className="link small" onClick={() => openTr(r.trace_id || r.eval_trace_id)}>트레이스</a>}</td></tr>))}</tbody></table>
        </div>)}
    </Drawer>
  )
}

// ── 7 운영 모니터링 ──────────────────────────────────────────────────────────────────
function StepMonitor({ id, data, refetch, goIssues }: { id: string; data: any; refetch: () => void; goIssues: () => void }) {
  const qc = useQueryClient()
  const trend = useQuery({ queryKey: ['quality', 'trend', id], queryFn: () => api<any>(`${Q(id)}/trend?days=14`) })
  const act = useMutation({ mutationFn: (actions: any[]) => api(`${Q(id)}/monitor`, { method: 'POST', json: { actions } }),
    onSuccess: () => { toast('운영 채점을 바꿉니다 — 등록 Job 이 돕니다(1~3분)'); refetch(); qc.invalidateQueries({ queryKey: ['quality', 'scorers', id] }) } })
  if (!data) return <Loading rows={3} />
  const items: any[] = data.items || []
  const bad = (data.diagnosis || []).filter((d: any) => !d.ok)
  const days: any[] = trend.data?.days || []
  const tn: string[] = (trend.data?.scorers || []).filter((n: string) => n !== 'user_feedback')
  return (
    <div className="stack">
      <Note tone={bad.length ? 'warn' : 'ok'}>{bad.length ? `확인 필요 — ${bad.map((d: any) => `${d.check}${d.hint ? ` (${d.hint})` : ''}`).join(' · ')}` : `운영 채점 준비됨 — 등록 스코어러 ${items.filter((s) => s.registered).length}개 · 첫 결과는 등록 ${data.first_result_minutes}분 뒤`}</Note>
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.3fr) minmax(0, 1fr)', alignItems: 'start' }}>
        <Card pad={false}>
          <div className="between" style={{ padding: '12px 16px' }}><b>운영 기록 채점 {items.filter((s) => s.monitor_state === 'active').length}개</b>
            <Button size="sm" disabled={act.isPending || !items.some((s) => s.monitor_state === 'active')} onClick={() => act.mutate(items.filter((s) => s.monitor_state === 'active').map((s) => ({ name: s.name, op: 'backfill', days: 7 })))}>지난 기록에도 적용</Button></div>
          {!items.length ? <EmptyState title="채점 기준이 없습니다">4. 채점 기준에서 먼저 붙이세요.</EmptyState> : (
            <table className="tbl"><thead><tr><th>채점 기준</th><th>상태</th><th>표본 비율</th><th>대상</th><th /></tr></thead>
              <tbody>{items.map((s) => (
                <tr key={s.name}>
                  <td className="name">{s.name}</td>
                  <td><Badge tone={s.monitor_state === 'active' ? 'ok' : s.monitor_state === 'failed' ? 'err' : s.monitor_state === 'pending' ? 'info' : 'outline'}>{({ active: '감시 중', stopped: '멈춤', pending: '등록 중', failed: '실패', off: '꺼짐', unknown: '확인 필요' } as any)[s.monitor_state] || s.monitor_state}</Badge></td>
                  <td><select className="select" disabled={s.monitor_state !== 'active' || act.isPending} value={String(s.sample_rate ?? '')} onChange={(e) => act.mutate([{ name: s.name, op: 'update', sample_rate: Number(e.target.value) }])}>
                    {s.sample_rate == null && <option value="">—</option>}{[0.05, 0.1, 0.2, 0.5, 1].map((r) => <option key={r} value={String(r)}>{Math.round(r * 100)}%</option>)}</select></td>
                  <td className="small muted">{s.filter_string || '전체'}</td>
                  <td>{s.monitorable === false ? <span className="small muted" title={s.monitor_block}>정답이 필요해 못 씀</span>
                    : <Toggle on={['active', 'pending'].includes(s.monitor_state)} disabled={act.isPending || s.monitor_state === 'pending'} label="운영 감시"
                      onChange={(on) => act.mutate([on ? { name: s.name, op: 'start', sample_rate: s.default_rate || 0.2 } : { name: s.name, op: 'stop' }])} />}</td>
                </tr>))}</tbody></table>)}
        </Card>
        <Card>
          <b>운영 채점 추이 (최근 14일)</b>
          {!days.length || !tn.length ? <div className="small muted mt8">아직 운영 채점 결과가 없습니다 — 감시를 켜고 새 대화가 들어오면 15~20분 뒤부터 보입니다.</div> : (
            <table className="tbl mt8"><thead><tr><th>날짜</th>{tn.map((n) => <th key={n}>{n}</th>)}</tr></thead>
              <tbody>{days.slice(-14).map((d) => <tr key={d.day}><td className="small">{d.day.slice(5)}</td>{tn.map((n) => <td key={n} className="small">{pct(d[n])}<span className="muted"> ({d.n?.[n] || 0})</span></td>)}</tr>)}</tbody></table>)}
          <div className="small mt8"><a className="link" onClick={goIssues}>기준 아래로 떨어진 대화 → 문제함</a></div>
        </Card>
      </div>
      <AlertsCard id={id} scorers={items} />
    </div>
  )
}
