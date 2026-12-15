// One chat surface for the hub (게시본) and the builder preview (초안). SSE events: turn · delta · interrupt · trace ·
// error · done (backend hub.chat / studio.preview_chat). Tool approvals resume the same session with my own token.
import { useEffect, useReducer, useRef, useState, type ReactNode } from 'react'
import { api, postSSE } from '../../api/client'
import { errorText } from '../../api/errors'
import { Button, Details, Icon } from '../../shared/kit'

export interface ChatTurn {
  id?: string; question: string; answer: string; status: 'streaming' | 'completed' | 'interrupted' | 'failed'
  traceId?: string; error?: { code: string; message: string }; interrupt?: { id: string; value: any }; feedback?: boolean
  latency?: number; resumeOf?: boolean
}
export interface ChatState { sessionId: string | null; turns: ChatTurn[]; streaming: boolean }
type Action =
  | { t: 'start'; question: string; resume?: boolean } | { t: 'event'; event: string; data: any } | { t: 'end' }
  | { t: 'fail'; message: string } | { t: 'feedback'; idx: number; value: boolean } | { t: 'reset' }

export function chatReducer(s: ChatState, a: Action): ChatState {
  const turns = [...s.turns]
  const last = turns.length - 1
  const cur: ChatTurn | undefined = last >= 0 ? { ...turns[last] } : undefined
  if (cur) turns[last] = cur
  switch (a.t) {
    case 'reset': return { sessionId: null, turns: [], streaming: false }
    case 'start': return { ...s, streaming: true, turns: [...turns, { question: a.question, answer: '', status: 'streaming', resumeOf: a.resume }] }
    case 'event': {
      const d = a.data || {}
      if (!cur) return s
      if (a.event === 'turn') { cur.id = d.turn_id; return { ...s, sessionId: d.session_id || s.sessionId, turns } }
      if (a.event === 'delta') cur.answer += d.content || ''
      if (a.event === 'interrupt') { cur.interrupt = d; cur.status = 'interrupted' }
      if (a.event === 'trace') { cur.traceId = d.trace_id; if (d.status === 'interrupted') cur.status = 'interrupted' }
      if (a.event === 'error') { cur.error = d; cur.status = 'failed' }
      if (a.event === 'done') {
        cur.latency = d.latency_ms
        if (d.session_id && !s.sessionId) s = { ...s, sessionId: d.session_id }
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

const RUNTIME_TEXT: Record<string, string> = {
  AGENT_ACCESS_DENIED: '이 에이전트를 쓸 권한이 없습니다 — 접근을 요청하세요',
  AGENT_NOT_PLACED: '아직 실행 서버에 반영되지 않았습니다 — 잠시 뒤 다시 시도하세요',
  RUNTIME_ERROR: '실행 서버 응답에 문제가 있습니다 — 잠시 뒤 다시 시도하세요',
  RUNTIME_UNAUTHORIZED: '실행 서버가 내 권한을 확인하지 못했습니다',
}

function Approval({ interrupt, onDecide, disabled }: { interrupt: { value: any }; onDecide: (d: { type: 'approve' | 'reject'; message?: string }) => void; disabled: boolean }) {
  const reqs: any[] = interrupt.value?.action_requests || []
  return (
    <div className="approve-card">
      <div className="strong">실행 전에 확인해 주세요</div>
      {reqs.map((r, i) => (
        <div key={i} className="small mt8">
          <b>{r.name}</b>
          <Details title="보낼 내용" rows={Object.entries(r.args || {}).slice(0, 8).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)])} open />
        </div>
      ))}
      <div className="row mt12">
        <Button variant="success" size="sm" disabled={disabled} onClick={() => onDecide({ type: 'approve' })}>실행 허락</Button>
        <Button size="sm" disabled={disabled} onClick={() => onDecide({ type: 'reject', message: '사용자가 거절함' })}>거절</Button>
      </div>
    </div>
  )
}

/** Saved turns of a session (hub.chat_turns via /api/hub/me/sessions/{id}) → panel turns, so a resumed chat shows its past. */
export function turnsFromHistory(items: { id: string; question_preview?: string | null; answer_preview?: string | null; status: string; trace_id?: string | null
  latency_ms?: number | null; feedback_value?: boolean | null; interrupt?: any }[]): ChatTurn[] {
  return items.map((t) => {
    const resume = (t.question_preview || '').startsWith('[resume]')
    return {
      id: t.id, question: resume ? '실행 확인에 답했습니다' : t.question_preview || '', answer: t.answer_preview || '', resumeOf: resume,
      status: t.status === 'interrupted' ? 'interrupted' : t.status === 'failed' ? 'failed' : 'completed', traceId: t.trace_id || undefined,
      latency: t.latency_ms ?? undefined, feedback: t.feedback_value ?? undefined, interrupt: t.status === 'interrupted' && t.interrupt ? t.interrupt : undefined,
      error: t.status === 'failed' ? { code: 'RUNTIME_ERROR', message: '' } : undefined,
    }
  })
}

export function ChatPanel({ endpoint, feedbackAgentId, examples = [], placeholder, header, empty, initialSession = null, onTurnDone,
  onTrace, disabled, disabledReason, history, initialText = '', meta }:
  { endpoint: string; feedbackAgentId?: string; examples?: string[]; placeholder?: string; header?: ReactNode; empty?: ReactNode
    initialSession?: string | null; onTurnDone?: (t: ChatTurn) => void; onTrace?: (traceId: string) => void; disabled?: boolean; disabledReason?: ReactNode
    history?: ChatTurn[]; initialText?: string; meta?: (t: ChatTurn) => ReactNode }) {
  const [s, dispatch] = useReducer(chatReducer, { sessionId: initialSession, turns: history || [], streaming: false })
  const [text, setText] = useState(initialText)
  const [fbErr, setFbErr] = useState<string | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => { scroller.current?.scrollTo({ top: scroller.current.scrollHeight }) }, [s.turns])
  useEffect(() => () => abort.current?.abort(), [])
  const lastTurn = s.turns[s.turns.length - 1]
  useEffect(() => { if (lastTurn && !s.streaming && lastTurn.status !== 'streaming') onTurnDone?.(lastTurn) }, [s.streaming]) // eslint-disable-line

  async function send(body: Record<string, unknown>, question: string, resume = false) {
    if (s.streaming) return
    dispatch({ t: 'start', question, resume })
    abort.current = new AbortController()
    try {
      await postSSE(endpoint, { session_id: s.sessionId, ...body }, (event, data) => dispatch({ t: 'event', event, data }), abort.current.signal)
      dispatch({ t: 'end' })
    } catch (e) {
      dispatch({ t: 'fail', message: errorText(e) })
    }
  }
  async function feedback(idx: number, value: boolean) {
    const turn = s.turns[idx]
    if (!turn.id || !feedbackAgentId) return
    setFbErr(null)
    try {
      await api(`/api/hub/agents/${feedbackAgentId}/feedback`, { method: 'POST', json: { turn_id: turn.id, value } })
      dispatch({ t: 'feedback', idx, value })
    } catch (e) { setFbErr(errorText(e)) }
  }
  const submit = () => { const q = text.trim(); if (q && !disabled) { setText(''); send({ message: q }, q) } }
  const pending = lastTurn?.status === 'interrupted' && lastTurn.interrupt
  return (
    <div className="chat-pane">
      {header}
      <div className="chat-scroll" ref={scroller}>
        {!s.turns.length && (empty || (
          <div className="chat-empty">
            <div className="strong">무엇이든 물어보세요</div>
            {examples.length > 0 && <div className="chips mt12" style={{ justifyContent: 'center' }}>
              {examples.slice(0, 4).map((q) => <button type="button" key={q} className="chip sm" disabled={disabled} onClick={() => send({ message: q }, q)}>{q}</button>)}
            </div>}
          </div>
        ))}
        {s.turns.map((t, i) => (
          <div key={i} className="stack">
            <div className="msg me"><div className="bubble">{t.question}</div></div>
            <div className="msg bot">
              {meta && t.status !== 'streaming' && meta(t)}
              <div className="bubble pre">
                {t.answer || (t.status === 'streaming' ? <span className="typing"><i /><i /><i /></span> : null)}
                {t.error && <div className="note err mt8"><div className="n-body">{RUNTIME_TEXT[t.error.code] || t.error.message || '답을 만들지 못했습니다'}</div></div>}
                {pending && i === s.turns.length - 1 && t.interrupt && (
                  <Approval interrupt={t.interrupt} disabled={s.streaming}
                    onDecide={(d) => send({ resume: { decisions: (t.interrupt!.value?.action_requests || [1]).map(() => d) } },
                      d.type === 'approve' ? '실행을 허락했습니다' : '실행을 거절했습니다', true)} />
                )}
              </div>
              {t.status !== 'streaming' && (t.traceId || t.latency) && (
                <div className="fb">
                  {feedbackAgentId && t.id && t.traceId && <>
                    <button type="button" className={t.feedback === true ? 'on' : ''} onClick={() => feedback(i, true)}>도움 됨</button>
                    <button type="button" className={t.feedback === false ? 'on' : ''} onClick={() => feedback(i, false)}>아쉬움</button>
                  </>}
                  {t.traceId && onTrace && <button type="button" onClick={() => onTrace(t.traceId!)}>실행 기록 보기</button>}
                  {t.latency != null && <span className="faint xsmall">{(t.latency / 1000).toFixed(1)}초</span>}
                </div>
              )}
            </div>
          </div>
        ))}
        {fbErr && <div className="note err"><div className="n-body">{fbErr}</div></div>}
      </div>
      <div className="composer">
        {disabled && disabledReason ? <div className="grow small muted">{disabledReason}</div> : (
          <textarea value={text} placeholder={placeholder || '메시지를 입력하세요'} disabled={disabled}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() } }} />
        )}
        <button type="button" className="send" aria-label="보내기" disabled={disabled || s.streaming || !text.trim()} onClick={submit}><Icon name="send" size={18} /></button>
      </div>
      {s.turns.length > 0 && !s.streaming && <button type="button" className="link small chat-reset" onClick={() => dispatch({ t: 'reset' })}>새 대화</button>}
    </div>
  )
}
