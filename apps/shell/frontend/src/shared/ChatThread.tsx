import { useReducer, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, postSSE } from '../api/client'
import { errorText } from '../api/errors'

interface Turn {
  id?: string
  question: string
  answer: string
  status: 'streaming' | 'completed' | 'interrupted' | 'failed'
  traceId?: string
  error?: { code: string; message: string }
  interrupt?: { id: string; value: any }
  feedback?: boolean
  latency?: number
}
interface State { sessionId: string | null; turns: Turn[]; streaming: boolean }
type Action =
  | { t: 'start'; question: string }
  | { t: 'event'; event: string; data: any }
  | { t: 'end' }
  | { t: 'fail'; message: string }
  | { t: 'feedback'; idx: number; value: boolean }

function reducer(s: State, a: Action): State {
  const turns = [...s.turns]
  const last = turns.length - 1
  const cur: Turn | undefined = last >= 0 ? { ...turns[last] } : undefined  // pure reducer: copy, never mutate
  if (cur) turns[last] = cur
  switch (a.t) {
    case 'start':
      return { ...s, streaming: true, turns: [...turns, { question: a.question, answer: '', status: 'streaming' }] }
    case 'event': {
      const d = a.data || {}
      if (!cur) return s
      if (a.event === 'turn') { cur.id = d.turn_id; return { ...s, sessionId: d.session_id, turns } }
      if (a.event === 'delta') cur.answer += d.content || ''
      if (a.event === 'interrupt') { cur.interrupt = d; cur.status = 'interrupted' }
      if (a.event === 'trace') { cur.traceId = d.trace_id; if (d.status === 'interrupted') cur.status = 'interrupted' }
      if (a.event === 'error') { cur.error = d; cur.status = 'failed' }
      if (a.event === 'done') {
        cur.latency = d.latency_ms
        if (cur.status === 'streaming') cur.status = d.status === 'failed' ? 'failed' : 'completed'
      }
      return { ...s, turns }
    }
    case 'end':
      if (cur && cur.status === 'streaming') cur.status = 'completed'
      return { ...s, streaming: false, turns }
    case 'fail':
      if (cur) { cur.status = 'failed'; cur.error = { code: 'CLIENT', message: a.message } }
      return { ...s, streaming: false, turns }
    case 'feedback':
      turns[a.idx] = { ...turns[a.idx], feedback: a.value }
      return { ...s, turns }
  }
}

export function ChatThread({ agentId, examples = [], initialSession = null }: { agentId: string; examples?: string[]; initialSession?: string | null }) {
  const [s, dispatch] = useReducer(reducer, { sessionId: initialSession, turns: [], streaming: false })
  const [text, setText] = useState('')
  const [fbError, setFbError] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  async function send(body: Record<string, unknown>, question: string) {
    dispatch({ t: 'start', question })
    abort.current = new AbortController()
    try {
      await postSSE(`/api/hub/agents/${agentId}/chat`, { session_id: s.sessionId, ...body },
        (event, data) => { dispatch({ t: 'event', event, data }); bottom.current?.scrollIntoView({ behavior: 'smooth' }) },
        abort.current.signal)
      dispatch({ t: 'end' })
    } catch (e) {
      dispatch({ t: 'fail', message: errorText(e) })
    }
  }

  async function feedback(idx: number, value: boolean) {
    const turn = s.turns[idx]
    if (!turn.id) return
    setFbError(null)
    try {
      await api(`/api/hub/agents/${agentId}/feedback`, { method: 'POST', json: { turn_id: turn.id, value } })
      dispatch({ t: 'feedback', idx, value })
    } catch (e) {
      setFbError(errorText(e))
    }
  }

  const pending = s.turns.length ? s.turns[s.turns.length - 1].interrupt && s.turns[s.turns.length - 1].status === 'interrupted' : false
  return (
    <div className="chat">
      <div className="thread">
        {!s.turns.length && (
          <div className="empty" style={{ border: 0 }}>
            <h3>{s.sessionId ? '이전 대화를 이어 갑니다' : '무엇을 도와드릴까요?'}</h3>
            <div className="row" style={{ justifyContent: 'center' }}>
              {examples.map((q) => (
                <button key={q} className="btn small" onClick={() => send({ message: q }, q)}>{q}</button>
              ))}
            </div>
          </div>
        )}
        {s.turns.map((t, i) => (
          <div key={i} className="stack">
            <div className="msg user">{t.question}</div>
            <div className="msg bot">
              {t.answer}
              {t.status === 'streaming' && <span className="cursor" />}
              {t.error && <div className="alert err" style={{ marginTop: 8 }}>{t.error.message || t.error.code}</div>}
              {t.interrupt && t.status === 'interrupted' && i === s.turns.length - 1 && (
                <ApprovalCard interrupt={t.interrupt} disabled={s.streaming}
                  onDecide={(d) => send({ resume: { decisions: (t.interrupt!.value?.action_requests || [1]).map(() => d) } },
                    d.type === 'approve' ? '✔ 승인' : `✖ 거절${d.message ? ` — ${d.message}` : ''}`)} />
              )}
              {t.status !== 'streaming' && (
                <div className="meta small">
                  {t.traceId && (
                    <>
                      <button className={`btn small ${t.feedback === true ? 'primary' : ''}`} onClick={() => feedback(i, true)}
                        title="좋아요 — 같은 트레이스에 기록">👍</button>
                      <button className={`btn small ${t.feedback === false ? 'dark' : ''}`} onClick={() => feedback(i, false)}
                        title="싫어요 — 같은 트레이스에 기록">👎</button>
                      <Link className="small" to={`/console/traces/${encodeURIComponent(t.traceId)}`}>트레이스 보기</Link>
                    </>
                  )}
                  {t.feedback !== undefined && <span className="badge ok">의견 기록됨</span>}
                  {t.latency !== undefined && <span className="muted">{(t.latency / 1000).toFixed(1)}초</span>}
                </div>
              )}
            </div>
          </div>
        ))}
        {fbError && <div className="alert err">{fbError}</div>}
        <div ref={bottom} />
      </div>
      <form className="composer" onSubmit={(e) => { e.preventDefault(); if (text.trim() && !s.streaming && !pending) { send({ message: text }, text); setText('') } }}>
        <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder={pending ? '먼저 승인 카드에서 결정하세요' : '질문을 입력하세요 (Enter 전송, Shift+Enter 줄바꿈)'}
          disabled={!!pending}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); (e.currentTarget.form as HTMLFormElement).requestSubmit() } }} />
        {s.streaming
          ? <button type="button" className="btn" onClick={() => abort.current?.abort()}>중지</button>
          : <button className="btn primary" disabled={!text.trim() || !!pending}>보내기</button>}
      </form>
    </div>
  )
}

function ApprovalCard({ interrupt, onDecide, disabled }: { interrupt: { value: any }; onDecide: (d: { type: string; message?: string }) => void; disabled: boolean }) {
  const [reason, setReason] = useState('')
  const reqs = interrupt.value?.action_requests || []
  return (
    <div className="approval stack" style={{ marginTop: 10 }}>
      <b>도구 실행 승인이 필요합니다</b>
      {reqs.map((r: any, i: number) => (
        <div key={i} className="small">
          <code>{r.name}</code> <span className="muted">인자</span> <code>{JSON.stringify(r.args)}</code>
        </div>
      ))}
      <input placeholder="거절 사유 (선택)" value={reason} onChange={(e) => setReason(e.target.value)} />
      <div className="row">
        <button className="btn primary small" disabled={disabled} onClick={() => onDecide({ type: 'approve' })}>승인하고 실행</button>
        <button className="btn small" disabled={disabled} onClick={() => onDecide({ type: 'reject', message: reason || '사용자가 거절함' })}>거절</button>
      </div>
    </div>
  )
}
