// 스킬 상세 탭 — 바로 시험(한 질문 · 스킬 켬/끔 나란히) · 사용 지표(현황 대시보드 집계) (T190E2).
// API: POST /api/skills/try · GET /api/skills/metrics. 원천 = 과제 모델 서비스(Unity AI Gateway) · 트랙 F 대시보드 뷰.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Kpi, Loading, Note } from '../../shared/kit'
import { useMe } from '../../shared/me'
import type { SkillCtx } from './SkillDetail'
import { pctText, tryLine } from './e2logic'
import '../connections/e.css'

interface TryOut {
  skill: { name: string; label: string }; model: string; project_key: string | null
  with_skill: { text: string; loaded: boolean; ms: number; tokens: number }
  without_skill: { text: string; ms: number; tokens: number } | null
}

export function TryTab({ ctx }: { ctx: SkillCtx }) {
  const nav = useNavigate()
  const me = useMe()
  const s = ctx.data.skill
  const cases: string[] = (ctx.data.draft?.test_cases || []).filter((c: any) => c.should_trigger).map((c: any) => c.question).slice(0, 3)
  const [q, setQ] = useState(cases[0] || '')
  const [inp, setInp] = useState('')
  const pjs = (me.data?.projects || []).filter((p: any) => p.status === 'active')
  const [pj, setPj] = useState<string>(s.project_key || pjs[0]?.key || '')
  const [cmp, setCmp] = useState(true)
  const run = useMutation({
    mutationFn: () => api<TryOut>('/api/skills/try', { method: 'POST', json: {
      ...(ctx.standard ? { standard: s.name } : { skill_id: s.id }), question: q, context: inp, project_key: pj || null, compare: cmp } }),
  })
  const r = run.data
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(280px, 1fr) 1.6fr', gap: 16, alignItems: 'start' }}>
      <Card>
        <b className="strong">입력</b>
        <Field label="질문 · 요청"><textarea className="textarea" rows={3} aria-label="시험 질문" value={q} onChange={(e) => setQ(e.target.value)}
          placeholder="이 스킬이 맡을 만한 질문 — 예시 질문을 고르거나 직접" /></Field>
        {!!cases.length && <div className="chips mb8">{cases.map((c) => <button key={c} type="button" className="chip" style={{ height: 26, fontSize: 12 }} onClick={() => setQ(c)}>{c}</button>)}</div>}
        <Field label="함께 넘길 입력 (선택)" hint="직전 답 · 문서 일부를 붙여 넣으면 질문 앞에 같이 넘깁니다">
          <textarea className="textarea" rows={3} aria-label="함께 넘길 입력" value={inp} onChange={(e) => setInp(e.target.value)} /></Field>
        <Field label="모델" hint={ctx.standard ? '고른 과제의 모델 서비스 — 비용은 그 과제로' : '이 과제의 모델 서비스 (Unity AI Gateway, 내 권한)'}>
          {ctx.standard ? <select className="select" aria-label="시험할 과제" value={pj} onChange={(e) => setPj(e.target.value)}>
            <option value="">플랫폼 기본 모델</option>{pjs.map((p: any) => <option key={p.key} value={p.key}>{p.name} 과제 모델</option>)}</select>
            : <div className="small">{s.project_key} 과제 모델</div>}</Field>
        <label className="row small mb8" style={{ gap: 6 }}><input type="checkbox" checked={cmp} onChange={() => setCmp(!cmp)} />스킬 없이도 같이 돌려 나란히 보기</label>
        <Button variant="primary" disabled={!q.trim() || run.isPending} onClick={() => run.mutate()}>{run.isPending ? '실행하는 중…' : '실행'}</Button>
        <Details rows={[['스킬 켬', '이름 · 설명만 보이고, 질문이 맞으면 모델이 불러 씀 — 에이전트에 붙였을 때와 같은 방식'],
          ['시험 대상', ctx.standard ? '표준 스킬 게시본' : '저장한 초안 (없으면 마지막 버전)'], ['기록', 'Unity AI Gateway 사용량 · 비용 (트레이스 · 평가에는 남기지 않음)']]} />
      </Card>
      <Card>
        <b className="strong">결과</b>
        {run.isPending && <Loading rows={4} />}
        {run.error && <ErrorState error={run.error} onRetry={() => run.mutate()} />}
        {!r && !run.isPending && !run.error && <div className="small muted mt8">질문을 넣고 실행하면 이 스킬을 불러 쓴 답{cmp ? '과 스킬 없이 한 답이 나란히' : '이'} 여기에 나옵니다</div>}
        {r && <>
          <div className="small muted mb8">{r.skill.label} · 모델 {r.model.split('.').pop()}</div>
          <div className={r.without_skill ? 'grid g2' : ''} style={{ alignItems: 'start' }}>
            <div><div className="row mb4" style={{ gap: 6 }}><Badge tone={r.with_skill.loaded ? 'ok' : 'neutral'}>스킬 켬</Badge><span className="xsmall muted">{tryLine(r.with_skill, true)}</span></div>
              <div className="code-box" style={{ fontFamily: 'inherit', fontSize: 13, maxHeight: 420 }}>{r.with_skill.text || '(빈 답)'}</div></div>
            {r.without_skill && <div><div className="row mb4" style={{ gap: 6 }}><Badge tone="outline">스킬 끔</Badge><span className="xsmall muted">{tryLine(r.without_skill, false)}</span></div>
              <div className="code-box" style={{ fontFamily: 'inherit', fontSize: 13, maxHeight: 420 }}>{r.without_skill.text || '(빈 답)'}</div></div>}
          </div>
          {!r.with_skill.loaded && <Note tone="info">스킬을 부르지 않았습니다 — 설명(언제 쓰나)에 이런 질문이 들어가게 고치면 잘 불립니다</Note>}
          <div className="row mt12" style={{ gap: 6 }}>{!ctx.standard && <Button size="sm" onClick={() => nav(`${ctx.base}/test`)}>호출 시험으로 여러 질문 재기</Button>}
            {!ctx.standard && <Button size="sm" onClick={() => nav(`${ctx.base}/settings`)}>내용 고치기</Button>}</div>
        </>}
      </Card>
    </div>
  )
}

interface MetricsOut {
  ready: boolean; reason?: string; detail?: string; days: number; agents: number; conversations?: number; users?: number
  satisfaction?: number | null; feedback_n?: number; note?: string; source?: string
  by_agent?: { project_key: string; agent: string; conversations: number; users: number; satisfaction: number | null; feedback_n: number }[]
}

export function useSkillMetrics(ctx: SkillCtx, days: number) {
  const s = ctx.data.skill
  const qs = ctx.standard ? `standard=${encodeURIComponent(s.name)}` : `skill_id=${s.id}`
  return useQuery({ queryKey: ['skills', 'metrics', qs, days], queryFn: () => api<MetricsOut>(`/api/skills/metrics?${qs}&days=${days}`), staleTime: 5 * 60_000 })
}

export function MetricsTab({ ctx }: { ctx: SkillCtx }) {
  const [days, setDays] = useState(30)
  const m = useSkillMetrics(ctx, days)
  const d = m.data
  return (
    <div className="stack">
      <div className="chips">{[7, 30, 90].map((n) => <button key={n} type="button" className={`chip${days === n ? ' on' : ''}`} onClick={() => setDays(n)}>{n}일</button>)}</div>
      {m.isLoading && <Loading rows={3} />}
      {m.error && <ErrorState error={m.error} onRetry={() => m.refetch()} />}
      {d && !d.ready && <EmptyState icon="chart" title="집계 준비 중">{d.detail || '현황 대시보드 원천이 준비되면 쓰는 에이전트의 대화 · 만족도가 여기 보입니다.'}</EmptyState>}
      {d?.ready && <>
        <div className="grid g4">
          <Kpi k="쓰는 에이전트" v={`${d.agents}개`} />
          <Kpi k={`${d.days}일 대화`} v={(d.conversations ?? 0).toLocaleString()} />
          <Kpi k="쓴 사람" v={(d.users ?? 0).toLocaleString()} />
          <Kpi k="만족도" v={pctText(d.satisfaction)} d={d.feedback_n ? `피드백 ${d.feedback_n}건` : '피드백 없음'} />
        </div>
        {!!d.by_agent?.length && <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>과제</th><th>대화</th><th>쓴 사람</th><th>만족도</th></tr></thead>
          <tbody>{d.by_agent.map((a) => <tr key={a.project_key + a.agent}><td className="name">{a.agent}</td><td className="small">{a.project_key}</td>
            <td className="small">{a.conversations}</td><td className="small">{a.users}</td><td className="small">{pctText(a.satisfaction)}{a.feedback_n ? ` · ${a.feedback_n}건` : ''}</td></tr>)}</tbody></table></Card>}
        {d.note && <div className="xsmall muted">{d.note} · 원천 {d.source}</div>}
      </>}
    </div>
  )
}
