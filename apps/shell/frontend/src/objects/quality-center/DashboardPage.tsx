// 품질 · 운영 › 현황 대시보드 — 사용량 · 비용 · 품질. 숫자 = /api/ops/dash/* (셸 SP 소유 동적 뷰를 보는 사람 권한으로 읽음).
// 예산 = 트랙 H 계약 GET /api/policy/projects/{key}/budget (monthly_usd = 목록가) — 쓴 비율은 month.list_usd 로.
import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import { Badge, Card, Details, EmptyState, ErrorState, Loading, Note } from '../../shared/kit'
import { TABS, byDay, cell, channelApplies, plainText, num, pctOf, ratio, scopeOf, scopeQuery, scopeText, summaryLine, tabOf, usd, type DashTab, type Scope } from './dash'

const CH: Record<string, string> = { 'hub-chat': '허브', api: 'API', a2a: 'A2A', teams: 'Teams', slack: 'Slack', unknown: '채널 태그 없음' }

export function DashboardPage() {
  const { tab: t0 } = useParams()
  const tab = tabOf(t0)
  const [sp, setSp] = useSearchParams()
  const nav = useNavigate()
  const s = scopeOf(sp)
  const meta = useQuery({ queryKey: ['dash', 'meta'], queryFn: () => api<any>('/api/ops/dash/meta'), staleTime: 300_000 })
  const qs = (t: DashTab) => scopeQuery(s, t)
  const usage = useQuery({ queryKey: ['dash', 'usage', qs('usage')], queryFn: () => api<any>(`/api/ops/dash/usage?${qs('usage')}`), retry: 0 })
  const cost = useQuery({ queryKey: ['dash', 'cost', qs('cost')], queryFn: () => api<any>(`/api/ops/dash/cost?${qs('cost')}`), retry: 0 })
  const quality = useQuery({ queryKey: ['dash', 'quality', qs('quality')], queryFn: () => api<any>(`/api/ops/dash/quality?${qs('quality')}`), retry: 0, enabled: tab === 'quality' || !!cost.data })
  const projKey = s.kind === 'project' ? s.value : s.kind === 'agent' ? s.value.split('/')[0] : ''
  const guard = useQuery({ queryKey: ['dash', 'guard', qs('cost')], queryFn: () => api<any>(`/api/ops/dash/guardrails?${qs('cost')}`), retry: 0, enabled: tab === 'quality' })
  const budget = useQuery({ queryKey: ['dash', 'budget', projKey], enabled: !!projKey, retry: 0,
    queryFn: () => api<any>(`/api/policy/projects/${encodeURIComponent(projKey)}/budget`) })
  const set = (n: Partial<Scope>) => {
    const m = { ...s, ...n }
    const p: Record<string, string> = { d: String(m.days) }
    if (m.kind !== 'all') { p.k = m.kind; if (m.value) p.v = m.value }
    if (m.channel) p.ch = m.channel
    setSp(p)
  }
  const missing = [usage.error, cost.error].find((e: any) => e?.code === 'DASH_VIEWS_MISSING') as any
  const M = meta.data
  const kinds: [Scope['kind'], string][] = [['all', '내 과제 전체'], ['dept', '부서'], ['project', '과제'], ['agent', '에이전트'], ['model', '모델']]
  const opts: [string, string][] = s.kind === 'dept' ? (M?.departments || []).map((d: any) => [d.dept, `${d.dept} · 과제 ${d.projects.length}개`])
    : s.kind === 'project' ? (M?.projects || []).map((p: any) => [p.key, p.name])
    : s.kind === 'agent' ? (M?.agents || []).map((a: any) => [`${a.project_key}/${a.name}`, `${a.display_name} · ${a.project_key}`])
      : s.kind === 'model' ? (usage.data?.models || []).map((m: any) => [m.model, m.model]) : []
  const scopeName = s.kind === 'all' ? '내 과제 전체' : `${kinds.find((k) => k[0] === s.kind)![1]} · ${opts.find((o) => o[0] === s.value)?.[1] || s.value || '고르는 중'}`
  const host = M?.host || ''
  return (
    <div className="page wide">
      <div className="crumb">품질 · 운영 › 현황 대시보드</div>
      <div className="page-head"><div><h1 className="page-title">현황 대시보드</h1></div>
        <div className="actions">{M?.dashboard_id && <a className="btn" href={`${host}/dashboardsv3/${M.dashboard_id}/published`} target="_blank" rel="noreferrer">Databricks 에서 열기 ↗</a>}</div></div>
      <Card>
        <div className="row" style={{ flexWrap: 'wrap', gap: 10 }}>
          <span className="small muted">범위</span>
          <div className="seg">{kinds.map(([k, l]) => <button key={k} type="button" className={s.kind === k ? 'on' : ''} onClick={() => set({ kind: k, value: '' })}>{l}</button>)}</div>
          {s.kind !== 'all' && <select className="select" value={s.value} onChange={(e) => set({ value: e.target.value })}>
            <option value="">고르세요</option>{opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}
          <span className="small muted" style={{ marginLeft: 12 }}>채널</span>
          <select className="select" style={{ width: 120 }} value={s.channel} disabled={!channelApplies(tab)} title={channelApplies(tab) ? '' : '비용은 채널로 나누지 않습니다'} onChange={(e) => set({ channel: e.target.value })}>
            <option value="">전체</option>{(M?.channels || []).filter((c: string) => c !== 'eval').map((c: string) => <option key={c} value={c}>{CH[c] || c}</option>)}<option value="unknown">채널 태그 없음</option></select>
          <span className="small muted" style={{ marginLeft: 12 }}>기간</span>
          <div className="seg">{[7, 30, 90].map((d) => <button key={d} type="button" className={s.days === d ? 'on' : ''} onClick={() => set({ days: d })}>{d}일</button>)}</div>
        </div>
      </Card>
      {missing ? <Card className="mt8"><EmptyState title="현황 숫자를 준비하고 있습니다">{missing.detail || '관리자가 현황 원천을 만들면 보입니다.'}</EmptyState></Card> : <>
        <div className="card pad mt8 row" style={{ gap: 12 }}>
          <span className="small muted">이번 달 요약</span>
          <span className="small grow">{cost.isLoading || usage.isLoading ? '계산 중…' : summaryLine(cost.data, usage.data, quality.data)}</span>
          {M?.genie_space_id && <a className="btn sm" href={`${host}/genie/rooms/${M.genie_space_id}`} target="_blank" rel="noreferrer">Genie 에서 열기 ↗</a>}
        </div>
        {M?.genie_space_id && <GenieSummary label={scopeText(s, scopeName)} days={s.days} />}
        <div className="tabs mt8">{TABS.map(([k, l]) => <button key={k} type="button" className={`tab ${tab === k ? 'on' : ''}`} onClick={() => nav(`/dashboard/${k}?${sp.toString()}`)}>{l}</button>)}
          <span className="small muted" style={{ marginLeft: 'auto', alignSelf: 'center' }}>{scopeName} · 최근 {s.days}일</span></div>
        {s.kind !== 'all' && !s.value ? <Card><EmptyState title="범위를 고르면 그 범위로 바뀝니다">위 범위 줄에서 고르세요 · 탭을 옮겨도 범위는 그대로</EmptyState></Card> : <>
          {tab === 'usage' && <Usage q={usage} />}
          {tab === 'cost' && <Cost q={cost} budget={projKey ? budget.data : null} />}
          {tab === 'quality' && <Quality q={quality} guard={guard} />}
        </>}
      </>}
      <Details rows={[
        ['그리는 곳', '앱이 동적 뷰(보는 사람의 과제 · 에이전트만)를 읽어 그림 — 같은 뷰를 AI/BI 대시보드 · Genie 가 씀'],
        ['사용량', M?.sources?.usage || '—'], ['비용', `${M?.sources?.cost || '—'} — 할인 반영 금액(USD)`], ['품질', M?.sources?.quality || '—'],
        ['가드레일', M?.sources?.guardrails || '—'], ['부서', '과제 설정의 부서 (부서가 없는 과제는 부서 범위에 안 잡힘)'],
        ['채널', '대화 · 품질 숫자만 — 모델 호출 · 비용은 채널 태그가 붙기 전'], ['요약 · 이유', 'Genie — 같은 뷰를 보는 사람 권한으로 읽음, 결과가 물을 때마다 다를 수 있음'],
        ['원천 위치', M?.location || '—'],
      ]} />
    </div>
  )
}

const GENIE_Q = ['이번 달 모델 비용 · 사용량 · 품질을 세 줄로 요약하고, 크게 바뀐 것이 있으면 이유를 짚어 줘',
  '지난주보다 비용이 늘어난 과제와 모델은? 이유도', '품질 점수가 떨어진 에이전트와 그 무렵 바뀐 것은?']

function GenieSummary({ label, days }: { label: string; days: number }) {
  const [q, setQ] = useState(GENIE_Q[0])
  const [ids, setIds] = useState<{ c: string; m: string } | null>(null)
  const ask = useMutation({ mutationFn: () => api<any>('/api/ops/dash/genie', { method: 'POST', json: { question: `${q} (범위: ${label} · 최근 ${days}일)` } }),
    onSuccess: (r) => setIds({ c: r.conversation_id, m: r.message_id }) })
  const poll = useQuery({ queryKey: ['dash', 'genie', ids?.c, ids?.m], enabled: !!ids, retry: 0,
    queryFn: () => api<any>(`/api/ops/dash/genie/${ids!.c}/${ids!.m}`), refetchInterval: (qq) => ((qq.state.data as any)?.done ? false : 3000) })
  const g = poll.data
  return (
    <Card className="mt8">
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <b className="small">Genie 요약 · 이유</b>
        <select className="select grow" value={q} onChange={(e) => setQ(e.target.value)}>{GENIE_Q.map((x) => <option key={x} value={x}>{x}</option>)}</select>
        <button type="button" className="btn sm" disabled={ask.isPending || (!!ids && !g?.done)} onClick={() => ask.mutate()}>{ids && !g?.done ? 'Genie 가 보는 중…' : 'Genie 에게 묻기'}</button>
      </div>
      {ask.error && <div className="mt8"><ErrorState error={ask.error} compact /></div>}
      {g && !g.done && <div className="small muted mt8">Genie 가 동적 뷰를 읽고 있습니다 — 보통 30초~1분</div>}
      {g?.done && <div className="mt8 stack">
        {g.text && <div className="small" style={{ whiteSpace: 'pre-wrap' }}>{plainText(g.text)}</div>}
        {!!g.rows?.length && <div style={{ overflowX: 'auto' }}><table className="tbl"><thead><tr>{(g.columns || []).map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{g.rows.slice(0, 8).map((r: any[], i: number) => <tr key={i}>{r.map((v, j) => <td key={j} className="small">{cell(v)}</td>)}</tr>)}</tbody></table></div>}
        {g.status === 'FAILED' && <Note tone="warn">Genie 가 답하지 못했습니다{g.error ? ` — ${g.error}` : ''}</Note>}
        <div className="small muted">Genie 답 — 같은 질문도 물을 때마다 조금 다를 수 있습니다. 위 숫자 카드가 원본입니다.{g.sql && ' · Genie 가 쓴 SQL 은 Genie 에서 열어 확인'}</div>
      </div>}
    </Card>
  )
}

function Tiles({ items }: { items: [string, string, string?][] }) {
  return <div className={`grid g${Math.min(4, items.length)} mt8`}>{items.map(([k, v, d]) => (
    <Card key={k}><div className="small muted">{k}</div><div style={{ fontSize: 26, fontWeight: 700, marginTop: 4 }}>{v}</div>{d && <div className="small muted mt8">{d}</div>}</Card>))}</div>
}

function Bars({ rows, fmt, unit }: { rows: { day: string; v: number }[]; fmt: (v: number) => string; unit?: string }) {
  if (!rows.length) return <div className="small muted">이 기간에 기록이 없습니다.</div>
  const max = Math.max(...rows.map((r) => r.v))
  const W = 1000, H = 160, bw = Math.max(4, Math.min(28, W / rows.length - 6))
  return (
    <svg viewBox={`0 0 ${W} ${H + 22}`} width="100%" role="img" aria-label={`일별 ${unit || ''}`}>
      {rows.map((r, i) => { const x = (i + 0.5) * (W / rows.length), h = ratio(r.v, max) * H; return (
        <g key={r.day}><title>{`${r.day} · ${fmt(r.v)}`}</title>
          <rect x={x - bw / 2} y={H - h} width={bw} height={Math.max(1, h)} rx={3} fill="#2272B4" />
          {(i === 0 || i === rows.length - 1 || rows.length <= 12) && <text x={x} y={H + 16} textAnchor="middle" fontSize="11" fill="#6F6F6F">{r.day.slice(5)}</text>}</g>) })}
    </svg>
  )
}

function HBars({ rows, fmt }: { rows: [string, number][]; fmt: (v: number) => string }) {
  const max = Math.max(1e-9, ...rows.map((r) => r[1]))
  if (!rows.length) return <div className="small muted">없음</div>
  return <div className="stack" style={{ gap: 6 }}>{rows.map(([k, v]) => (
    <div key={k} className="row small"><span style={{ width: 180 }} className="ellipsis">{k}</span>
      <div className="grow" style={{ background: '#EEF2F5', borderRadius: 4, height: 10 }}><div style={{ width: `${ratio(v, max) * 100}%`, background: '#2272B4', height: 10, borderRadius: 4 }} /></div>
      <span style={{ width: 90, textAlign: 'right' }}>{fmt(v)}</span></div>))}</div>
}

function useState3(q: any) {
  if (q.isLoading) return <Loading rows={3} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  return null
}

function Usage({ q }: { q: any }) {
  const st = useState3(q); if (st) return st
  const d = q.data
  return <>
    <Tiles items={[['사용자 (모델 호출 기준)', `${num(d.tiles.users)}명`, `오류 ${num(d.tiles.errors)} · 한도 걸림 ${num(d.tiles.throttled)}`],
      ['대화 (트레이스)', `${num(d.tiles.conversations)}회`, '평가 재생은 뺌'], ['모델 호출', `${num(d.tiles.requests)}회`, `토큰 ${num(d.tiles.tokens)}`],
      ['도구 호출 (MCP)', `${num(d.tiles.tool_calls)}회`, `막힘 ${num(d.tiles.tool_blocked)} · 한도 걸림 ${num(d.tiles.tool_limited)} — 호출 수만 (비용에 안 더함)`]]} />
    <Card className="mt8"><b>일별 모델 호출</b><Bars rows={byDay(d.daily, 'requests')} fmt={(v) => `${num(v)}회`} unit="호출" /></Card>
    <div className="grid g2 mt8">
      <Card><b>채널 비율 (대화)</b><div className="mt8"><HBars rows={d.channels.map((c: any) => [CH[c.channel] || c.channel, c.n])} fmt={(v) => `${v}회`} /></div></Card>
      <Card><b>모델별 호출</b><div className="mt8"><HBars rows={d.models.map((m: any) => [m.model, m.requests])} fmt={(v) => `${num(v)}회`} /></div></Card>
    </div>
    {!!d.tools?.length && <Card className="mt8"><b>도구 서비스별 호출 (Unity AI Gateway · tools/call)</b><div className="mt8"><HBars rows={d.tools.map((t: any) => [t.service_name.split('.').slice(1).join('.'), t.calls])} fmt={(v) => `${num(v)}회`} /></div></Card>}
    <Card pad={false} className="mt8"><div style={{ padding: '12px 16px' }}><b>많이 쓰는 에이전트</b></div>
      {!d.top_agents.length ? <div className="small muted" style={{ padding: '0 16px 12px' }}>이 범위에 대화 기록이 없습니다.</div> : (
        <table className="tbl"><thead><tr><th>에이전트</th><th>과제</th><th>대화</th><th>마지막</th></tr></thead>
          <tbody>{d.top_agents.slice(0, 10).map((a: any) => <tr key={a.project_key + a.agent}><td className="name">{a.agent}</td><td className="small">{a.project_key}</td><td className="small">{num(a.conversations)}회</td><td className="small muted">{(a.last_at || '').slice(0, 10)}</td></tr>)}</tbody></table>)}
    </Card>
  </>
}

function Cost({ q, budget }: { q: any; budget: any }) {
  const st = useState3(q); if (st) return st
  const d = q.data
  const b = budget?.monthly_usd
  return <>
    <Tiles items={[[`이번 달 (${d.month.day_of_month}일까지)`, usd(d.month.effective_usd), `목록가 ${usd(d.month.list_usd)}`],
      ['월말 예상 (추정)', usd(d.month.forecast_usd), `지난달 ${usd(d.month.last_month_usd)}`],
      ...(b ? [['예산 대비 (목록가 기준)', pctOf(d.month.list_usd / b), `예산 ${usd(b)}`] as [string, string, string]] : [])]} />
    <Card className="mt8"><b>일별 모델 비용</b><Bars rows={byDay(d.daily, 'effective_usd')} fmt={usd} unit="비용" /></Card>
    <div className="grid g2 mt8">
      <Card><b>과제별</b><div className="mt8"><HBars rows={d.by_project.map((p: any) => [p.project_key, p.effective_usd])} fmt={usd} /></div>
        <div className="small muted mt8">과제를 누르면 과제 › 비용 · 예산 — <Link to="/projects">과제 목록</Link></div></Card>
      <Card><b>모델 서비스별</b><div className="mt8"><HBars rows={d.by_service.map((x: any) => [x.service_name.split('.').slice(1).join('.'), x.effective_usd])} fmt={usd} /></div></Card>
    </div>
    <Card pad={false} className="mt8"><div className="between" style={{ padding: '12px 16px' }}><b>급증</b><span className="small muted">지난주 · 이번 주</span></div>
      {!d.spikes.length ? <div className="small muted" style={{ padding: '0 16px 12px' }}>이 범위에 비용이 크게 는 과제가 없습니다.</div> : (
        <table className="tbl"><thead><tr><th>과제</th><th>지난주 · 이번 주</th><th>늘어남</th></tr></thead>
          <tbody>{d.spikes.map((x: any) => <tr key={x.project_key}><td className="name">{x.project_key}</td><td className="small">{usd(x.prev_usd)} 에서 {usd(x.cur_usd)}</td><td>{x.pct == null ? <Badge tone="info">새로 생김</Badge> : <Badge tone="warn">+{Math.round(x.pct)}%</Badge>}</td></tr>)}</tbody></table>)}
    </Card>
    <Note>금액 = 할인 반영 금액(system.billing.cost, USD). 에이전트별 비용은 모델 호출에 에이전트 태그가 붙은 뒤부터 나뉩니다.</Note>
  </>
}

function Quality({ q, guard }: { q: any; guard: any }) {
  const st = useState3(q); if (st) return st
  const d = q.data
  const g = guard.data?.tiles
  return <>
    <Tiles items={[['만족도 (좋아요)', pctOf(d.tiles.satisfaction), `응답 ${num(d.tiles.feedback_n)}건`], ['운영 채점 평균', d.tiles.judge_avg == null ? '—' : `${Math.round(d.tiles.judge_avg * 100)}점`, `판정 ${num(d.tiles.judge_n)}건`],
      ['열린 문제', `${num(d.tiles.open_issues)}건`, '앱 문제함'],
      ['가드레일 걸림', g ? `${num(g.hits)}건` : '—', g ? `막음 ${g.denied} · 가림 ${g.transformed}${g.failed ? ` · 검사 실패 ${g.failed}` : ''} (Unity AI Gateway)` : guard.error ? '가드레일 기록을 읽지 못함' : '읽는 중']]} />
    <Card pad={false} className="mt8"><div style={{ padding: '12px 16px' }}><b>주별 추이</b></div>
      {!d.weekly.length ? <div className="small muted" style={{ padding: '0 16px 12px' }}>이 기간에 UC 트레이스 표에 쌓인 판정 · 피드백이 없습니다.</div> : (
        <table className="tbl"><thead><tr><th>주</th><th>운영 채점 평균</th><th>만족도</th></tr></thead>
          <tbody>{d.weekly.map((w: any) => <tr key={w.week}><td className="small">{String(w.week).slice(0, 10)}</td><td className="small">{w.judge_avg == null ? '—' : `${Math.round(w.judge_avg * 100)}점`}</td><td className="small">{pctOf(w.satisfaction)}</td></tr>)}</tbody></table>)}
    </Card>
    <div className="grid g2 mt8">
      <Card pad={false}><div style={{ padding: '12px 16px' }}><b>떨어진 에이전트</b></div>
        {!d.drops.length ? <div className="small muted" style={{ padding: '0 16px 12px' }}>이 범위에 품질이 떨어진 에이전트가 없습니다.</div> : (
          <table className="tbl"><thead><tr><th>에이전트</th><th>지난주 · 이번 주</th><th>열린 문제</th></tr></thead>
            <tbody>{d.drops.map((x: any) => <tr key={x.project_key + x.agent}><td className="name">{x.agent}</td><td className="small">{Math.round(x.prev * 100)} 에서 <b>{Math.round(x.cur * 100)}점</b></td><td className="small">{x.open_issues}건</td></tr>)}</tbody></table>)}
      </Card>
      <Card pad={false}><div style={{ padding: '12px 16px' }}><b>열린 문제 — 에이전트별</b></div>
        {!d.open_issues_by_agent.length ? <div className="small muted" style={{ padding: '0 16px 12px' }}>열린 문제가 없습니다.</div> : (
          <table className="tbl"><thead><tr><th>에이전트</th><th>과제</th><th>열린 문제</th></tr></thead>
            <tbody>{d.open_issues_by_agent.map((x: any) => <tr key={x.project_key + x.agent}><td className="name">{x.agent}</td><td className="small">{x.project_key}</td><td className="small">{x.n}건</td></tr>)}</tbody></table>)}
      </Card>
    </div>
  </>
}
