// 에이전트 › 사용량 탭 (트랙 D, 목업 Activity · ActivitySummary): 요약(상태 · 대화 수 · 만족도) · 일별 대화 · 최근 대화 기록 · 실행 기록.
// 원본: 앱 상태 = Databricks Apps, 사용량 = observe(MLflow 트레이스), 대화 기록 = UC 트레이스 표 / MLflow 실험 (conversations API).
import { Suspense, lazy, useState, type ComponentType } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, Details, Drawer, EmptyState, ErrorState, Kpi, Loading, QueryState, fmtTime } from '../../shared/kit'
import type { AgentCtx } from './AgentDetail'
import { deployLine, usageOf, usePublishState } from './release'

const TraceView = lazy(async () => ({ default: (await import('../../modules/observe/ObservePages')).TraceView as ComponentType<any> }))

export function ActivityTab({ c }: { c: AgentCtx }) {
  const id = c.id
  const published = c.data.versions.some((v) => v.status === 'published')
  const [sub, setSub] = useState<'sum' | 'conv'>('sum')
  const st = usePublishState(id)
  const usage = useQuery({ queryKey: ['conversations', id, 'summary'], queryFn: () => api<any>(`/api/agents/${id}/conversations?size=100`), enabled: published, retry: 0 })
  const [pick, setPick] = useState<string | null>(null)
  if (!published) return <Card><EmptyState title="게시 후 사용 기록이 쌓입니다">게시 전에는 구성 탭 미리보기에서 대화해 보세요.</EmptyState></Card>
  const line = deployLine(st.data)
  const a = st.data?.app
  return (
    <div className="stack">
      {a?.down && <div className="note warn"><div className="n-body"><b>에이전트 앱이 {a.state === 'stopped' ? '멈춰 있습니다' : '오류 상태입니다'}</b> — 허브 대화가 잠겨 있습니다
        {a.links && <> · <a className="link" href={a.links.logs} target="_blank" rel="noreferrer">앱 로그 보기</a></>}</div></div>}
      <div className="seg" style={{ alignSelf: 'flex-start' }}>
        <button type="button" className={sub === 'sum' ? 'on' : ''} onClick={() => setSub('sum')}>요약</button>
        <button type="button" className={sub === 'conv' ? 'on' : ''} onClick={() => setSub('conv')}>대화 기록</button>
      </div>
      {sub === 'sum' && <QueryState q={usage}>{(d) => {
        const u = usageOf(d.items || [], d.total || 0)
        const days = u.by_day
        const max = Math.max(1, ...days.map((x) => x.traces))
        return (
          <>
            <div className="grid g4">
              <Card><div className="small muted">상태</div><div className="mt8"><Badge tone={line.tone}>{line.label}</Badge></div>
                <div className="xsmall muted mt8">{a?.name || '공용 실행 서버'}</div></Card>
              <Kpi k="대화 수 · 7일" v={u.traces.toLocaleString()} d={`세션 ${u.sessions}개 · 사용자 ${u.users}명`} />
              <Kpi k="만족도" v={u.up + u.down ? `${Math.round((u.up / (u.up + u.down)) * 100)}%` : '—'} d={`좋아요 ${u.up} · 아쉬움 ${u.down}`} />
              <Kpi k="평균 응답" v={u.avg_ms ? `${(u.avg_ms / 1000).toFixed(1)}초` : '—'} d={u.truncated ? '최근 100건 기준' : ''} />
            </div>
            <Card><b>일별 대화 수</b>
              {days.length === 0 ? <div className="small muted mt8">아직 대화가 없습니다</div> : <>
                <div className="bars">{days.map((dd) => <div key={dd.day} title={`${dd.day} · ${dd.traces}건`} style={{ height: `${Math.max(4, (dd.traces / max) * 100)}%` }} />)}</div>
                <div className="bars-x">{days.map((dd) => <span key={dd.day}>{dd.day.slice(5)}</span>)}</div></>}</Card>
            <Recent id={id} limit={8} onPick={setPick} onMore={() => setSub('conv')} />
          </>
        )
      }}</QueryState>}
      {sub === 'conv' && <Conversations id={id} onPick={setPick} />}
      {pick && <ConversationDrawer agentId={id} traceId={pick} onClose={() => setPick(null)} />}
    </div>
  )
}

function fbText(v: boolean | null | undefined) { return v === true ? '좋아요' : v === false ? '아쉬움' : '—' }

function Recent({ id, limit, onPick, onMore }: { id: string; limit: number; onPick: (t: string) => void; onMore: () => void }) {
  const q = useQuery({ queryKey: ['conversations', id, 'recent'], queryFn: () => api<any>(`/api/agents/${id}/conversations?size=${limit}`), retry: 0 })
  return (
    <Card pad={false}>
      <div className="between" style={{ padding: '14px 18px' }}><b>최근 대화 기록</b><Button size="sm" onClick={onMore}>전체 대화 기록</Button></div>
      <ConvTable q={q} onPick={onPick} />
    </Card>
  )
}

function ConvTable({ q, onPick }: { q: any; onPick: (t: string) => void }) {
  return (
    <QueryState q={q} empty={<EmptyState title="아직 대화가 없습니다" />} isEmpty={(d: any) => !d.items?.length}>{(d: any) => (
      <>
        <table className="tbl"><thead><tr><th>시각</th><th>사용자</th><th>질문</th><th>시간</th><th>피드백</th></tr></thead>
          <tbody>{d.items.map((x: any) => (
            <tr key={x.trace_id} className="click" style={{ cursor: 'pointer' }} onClick={() => x.trace_id && onPick(x.trace_id)}>
              <td className="small muted">{x.time_ms ? fmtTime(new Date(x.time_ms).toISOString()) : '—'}</td><td className="small">{x.user || '—'}</td>
              <td className="ellipsis" style={{ maxWidth: 380 }}>{x.question || '—'}</td><td className="small">{x.ms != null ? `${(x.ms / 1000).toFixed(1)}초` : '—'}</td>
              <td className="small">{fbText(x.feedback)}</td></tr>
          ))}</tbody></table>
        {d.note && <div className="xsmall muted" style={{ padding: '8px 18px' }}>{d.note}</div>}
      </>
    )}</QueryState>
  )
}

function Conversations({ id, onPick }: { id: string; onPick: (t: string) => void }) {
  const [f, setF] = useState<{ q: string; feedback: string; page: number }>({ q: '', feedback: '', page: 1 })
  const [text, setText] = useState('')
  const qs = new URLSearchParams({ size: '20', page: String(f.page) })
  if (f.q) qs.set('q', f.q)
  if (f.feedback) qs.set('feedback', f.feedback)
  const q = useQuery({ queryKey: ['conversations', id, qs.toString()], queryFn: () => api<any>(`/api/agents/${id}/conversations?${qs}`), retry: 0 })
  const total = q.data?.total || 0
  return (
    <Card pad={false}>
      <div className="between" style={{ padding: '12px 18px', gap: 12, flexWrap: 'wrap' }}>
        <div className="row"><input className="input" style={{ width: 260 }} value={text} placeholder="질문 · 답에서 찾기" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && setF({ ...f, q: text.trim(), page: 1 })} />
          <div className="chips">{[['', '전체'], ['up', '좋아요'], ['down', '아쉬움'], ['none', '피드백 없음']].map(([k, l]) =>
            <Chip key={k} size="sm" on={f.feedback === k} onClick={() => setF({ ...f, feedback: k, page: 1 })}>{l}</Chip>)}</div></div>
        <span className="small muted">{total}건 · {q.data?.source === 'uc_trace_table' ? 'Unity Catalog 트레이스 표' : q.data?.source === 'mlflow_experiment' ? 'MLflow 실험' : ''}</span>
      </div>
      <ConvTable q={q} onPick={onPick} />
      {total > 20 && <div className="row" style={{ padding: '10px 18px', justifyContent: 'flex-end' }}>
        <Button size="sm" disabled={f.page <= 1} onClick={() => setF({ ...f, page: f.page - 1 })}>이전</Button>
        <span className="small muted">{f.page} / {Math.ceil(total / 20)}</span>
        <Button size="sm" disabled={f.page * 20 >= total} onClick={() => setF({ ...f, page: f.page + 1 })}>다음</Button></div>}
    </Card>
  )
}

function ConversationDrawer({ agentId, traceId, onClose }: { agentId: string; traceId: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['conversations', agentId, 'detail', traceId], queryFn: () => api<any>(`/api/agents/${agentId}/conversations/${encodeURIComponent(traceId)}`), retry: 0 })
  const [raw, setRaw] = useState(false)
  return (
    <Drawer title="실행 기록" wide onClose={onClose}>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} />}
      {q.data && <div className="stack">
        <div className="small muted">{q.data.time_ms ? fmtTime(new Date(q.data.time_ms).toISOString()) : ''} · {q.data.user || '—'} · {q.data.ms != null ? `${(q.data.ms / 1000).toFixed(1)}초` : ''}</div>
        <Card><div className="small muted">질문</div><div className="pre small mt4">{q.data.question}</div>
          <div className="small muted mt12">답</div><div className="pre small mt4">{q.data.answer}</div>
          {q.data.masked && <div className="xsmall muted mt8">전체 내용은 과제 오너 · 관리자만 봅니다</div>}</Card>
        {(q.data.skills?.length > 0 || q.data.tools?.length > 0) && <Card><b>쓴 것</b>
          {q.data.skills?.length > 0 && <div className="small mt8">스킬: {q.data.skills.join(' · ')}</div>}
          {q.data.tools?.length > 0 && <div className="small mt4">도구: {q.data.tools.map((t: any) => `${t.name} ${t.calls}회`).join(' · ')}</div>}
          {q.data.sources?.length > 0 && <div className="small mt4">근거: {q.data.sources.map((s: any) => s.title).join(' · ')}</div>}</Card>}
        <Card><b>피드백</b><div className="small mt8">{q.data.feedback ? `${fbText(q.data.feedback.value)}${q.data.feedback.comment ? ` — ${q.data.feedback.comment}` : ''}` : '없음'}</div></Card>
        <div className="row">{q.data.trace_url && <a className="btn sm" href={q.data.trace_url} target="_blank" rel="noreferrer">MLflow 에서 열기</a>}
          <Button size="sm" variant="ghost" onClick={() => setRaw(!raw)}>{raw ? '단계 숨기기' : '단계별 실행 보기'}</Button></div>
        {raw && <div className="legacy"><Suspense fallback={<Loading />}><TraceView traceId={traceId} agentId={agentId} actions={false} /></Suspense></div>}
        <Details rows={[['트레이스', q.data.trace_id], ['원본', q.data.source === 'uc_trace_table' ? q.data.table : 'MLflow 실험']]} />
      </div>}
    </Drawer>
  )
}
