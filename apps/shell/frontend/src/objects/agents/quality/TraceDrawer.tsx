// 트레이스 서랍 — 단계 · 평가 값 · 피드백 남기기(3.1) · 정답 달기(3.2) · 시험 문제로. 원본 = MLflow 트레이스 (assessments).
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../../api/client'
import { Badge, Button, Drawer, ErrorState, Field, Loading, Note, fmtTime, toast } from '../../../shared/kit'
import { compactNum, secs } from '../../../modules/observe/util'
import { chName, lines, valText, valTone } from './logic'

const SRC: Record<string, string> = { HUMAN: '사람', LLM_JUDGE: '판정기', CODE: '코드' }

export function TraceDrawer({ traceId, agentId, onClose }: { traceId: string; agentId: string; onClose: () => void }) {
  const qc = useQueryClient()
  const [tab, setTab] = useState<'spans' | 'assess' | 'feedback' | 'label'>('spans')
  const q = useQuery({
    queryKey: ['observe', 'trace', traceId], queryFn: () => api<any>(`/api/observe/traces/${encodeURIComponent(traceId)}?agent_id=${agentId}`),
    retry: (n, e: any) => e?.code === 'TRACE_NOT_READY' && n < 5, retryDelay: 3000,
  })
  const inv = () => { qc.invalidateQueries({ queryKey: ['observe', 'trace', traceId] }); qc.invalidateQueries({ queryKey: ['observe', 'traces', agentId] }); qc.invalidateQueries({ queryKey: ['quality'] }) }
  const toDs = useMutation({ mutationFn: () => api<any>(`/api/quality/agents/${agentId}/dataset/from-traces`, { method: 'POST', json: { trace_ids: [traceId] } }),
    onSuccess: (r) => { toast(`시험 문제에 넣었습니다 — 지금 ${r.rows}개`); inv() } })
  const t = q.data
  return (
    <Drawer title="트레이스" wide onClose={onClose}>
      {q.isLoading ? <Loading rows={4} /> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : (
        <div className="stack">
          <div className="row small muted" style={{ flexWrap: 'wrap', gap: 8 }}>
            <span className="mono">{t.trace_id}</span><span>{fmtTime(new Date(t.time_ms).toISOString())}</span><span>{t.user || '—'}</span>
            <span>{secs(t.ms)}</span><span>토큰 {compactNum(t.tokens?.total_tokens)}</span><span>버전 {t.version || '—'}</span><span>{chName(t.channel)}</span>
            <Badge tone={t.state === 'ERROR' ? 'err' : 'ok'}>{t.state === 'ERROR' ? '오류' : '정상'}</Badge>
            {t.experiment_url && <a className="link" href={t.experiment_url} target="_blank" rel="noreferrer">Databricks 에서 열기</a>}
          </div>
          <div className="grid g2">
            <div className="card flat pad"><div className="label">요청</div><div className="small" style={{ whiteSpace: 'pre-wrap' }}>{t.question}</div></div>
            <div className="card flat pad"><div className="label">답</div><div className="small" style={{ whiteSpace: 'pre-wrap', maxHeight: 220, overflow: 'auto' }}>{t.answer}</div></div>
          </div>
          <div className="row">
            <div className="seg">{([['spans', `단계 ${t.spans.length}`], ['assess', `평가 값 ${t.assessments.length}`], ['feedback', '피드백 남기기'], ['label', '정답 달기']] as const).map(([k, l]) => (
              <button key={k} type="button" className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{l}</button>))}</div>
            <Button size="sm" style={{ marginLeft: 'auto' }} disabled={toDs.isPending} onClick={() => toDs.mutate()}>시험 문제로</Button>
          </div>
          {tab === 'spans' && <table className="tbl"><thead><tr><th>단계</th><th>종류</th><th>시간</th></tr></thead>
            <tbody>{t.spans.slice(0, 120).map((s: any) => (
              <tr key={s.id}><td className="small" style={{ paddingLeft: 8 + s.depth * 14 }}>{s.name}</td><td className="small muted">{s.type || '—'}</td><td className="small">{secs(s.ms)}</td></tr>))}</tbody></table>}
          {tab === 'assess' && (!t.assessments.length ? <div className="small muted">아직 평가 값이 없습니다.</div> : (
            <table className="tbl"><thead><tr><th>이름</th><th>종류</th><th>값</th><th>출처</th><th>근거</th></tr></thead>
              <tbody>{t.assessments.map((a: any) => (
                <tr key={a.id}><td className="small mono">{a.name}</td><td className="small">{a.kind === 'expectation' ? '정답' : '피드백'}</td>
                  <td>{a.kind === 'expectation' ? <span className="small">{Array.isArray(a.value) ? a.value.join(' · ') : String(a.value).slice(0, 120)}</span> : <Badge tone={valTone(a.value)}>{valText(a.value)}</Badge>}</td>
                  <td className="small">{SRC[a.source_type] || a.source_type} · {a.source_id || '—'}</td><td className="small muted">{(a.rationale || '').slice(0, 160)}</td></tr>))}</tbody></table>))}
          {tab === 'feedback' && <FeedbackForm agentId={agentId} traceId={traceId} onDone={() => { inv(); setTab('assess') }} />}
          {tab === 'label' && <LabelForm agentId={agentId} traceId={traceId} onDone={() => { inv(); setTab('assess') }} />}
        </div>)}
    </Drawer>
  )
}

function FeedbackForm({ agentId, traceId, onDone }: { agentId: string; traceId: string; onDone: () => void }) {
  const [name, setName] = useState('factual_correct')
  const [kind, setKind] = useState<'bool' | 'number' | 'text'>('bool')
  const [value, setValue] = useState<any>(true)
  const [why, setWhy] = useState('')
  const m = useMutation({ mutationFn: () => api(`/api/quality/traces/${encodeURIComponent(traceId)}/feedback`, { method: 'POST', json: { agent_id: agentId, name, kind, value, rationale: why || null } }),
    onSuccess: () => { toast('피드백을 남겼습니다 — 같은 트레이스의 평가 값에 붙습니다'); onDone() } })
  const ok = /^[a-z][a-z0-9_]{1,39}$/.test(name)
  return (
    <div className="stack">
      <Field label="무엇을 보았나" hint="검토 질문 이름 — 소문자 · 밑줄 (예: factual_correct · cites_clause)" error={ok ? null : '소문자로 시작, 소문자 · 숫자 · 밑줄만'}>
        <input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="답 형식"><div className="seg">{([['bool', '예/아니오'], ['number', '점수'], ['text', '글']] as const).map(([k, l]) => (
        <button key={k} type="button" className={kind === k ? 'on' : ''} onClick={() => { setKind(k); setValue(k === 'bool' ? true : k === 'number' ? 5 : '') }}>{l}</button>))}</div></Field>
      <Field label="판단">{kind === 'bool'
        ? <div className="seg"><button type="button" className={value === true ? 'on' : ''} onClick={() => setValue(true)}>예</button><button type="button" className={value === false ? 'on' : ''} onClick={() => setValue(false)}>아니오</button></div>
        : <input className="input" type={kind === 'number' ? 'number' : 'text'} value={value} onChange={(e) => setValue(e.target.value)} />}</Field>
      <Field label="이유"><textarea className="textarea" rows={3} value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
      <div className="small muted">누가: 사람 · 로그인한 계정으로 자동 기록</div>
      <Button variant="primary" disabled={!ok || m.isPending || (kind !== 'bool' && String(value).trim() === '')} onClick={() => m.mutate()}>피드백 남기기</Button>
      {m.error && <ErrorState error={m.error} compact />}
    </div>
  )
}

function LabelForm({ agentId, traceId, onDone }: { agentId: string; traceId: string; onDone: () => void }) {
  const [resp, setResp] = useState('')
  const [facts, setFacts] = useState('')
  const [gl, setGl] = useState('')
  const [toDs, setToDs] = useState(true)
  const m = useMutation({ mutationFn: () => api<any>(`/api/quality/traces/${encodeURIComponent(traceId)}/expectations`, { method: 'POST',
    json: { agent_id: agentId, expected_response: resp || null, expected_facts: lines(facts), guidelines: lines(gl), add_to_dataset: toDs } }),
    onSuccess: (r) => { toast(r.dataset ? `정답을 달고 시험 문제에 넣었습니다 — 지금 ${r.dataset.rows}개` : '정답을 달았습니다'); onDone() } })
  const empty = !resp.trim() && !lines(facts).length && !lines(gl).length
  return (
    <div className="stack">
      <Field label="기대하는 답"><textarea className="textarea" rows={3} value={resp} onChange={(e) => setResp(e.target.value)} /></Field>
      <Field label="꼭 들어갈 사실" hint="한 줄 = 사실 1개 (정답 맞음 · 근거 충분 판정이 읽음)"><textarea className="textarea" rows={3} value={facts} onChange={(e) => setFacts(e.target.value)} /></Field>
      <Field label="지켜야 할 규칙" hint="한 줄 = 규칙 1개 (행별 규칙 판정이 읽음)"><textarea className="textarea" rows={2} value={gl} onChange={(e) => setGl(e.target.value)} /></Field>
      <label className="row small"><input type="checkbox" checked={toDs} onChange={(e) => setToDs(e.target.checked)} />정답 달고 시험지에도 넣기</label>
      {empty && <Note>세 칸 중 하나 이상 채우세요.</Note>}
      <Button variant="primary" disabled={empty || m.isPending} onClick={() => m.mutate()}>정답 저장</Button>
      {m.error && <ErrorState error={m.error} compact />}
    </div>
  )
}
