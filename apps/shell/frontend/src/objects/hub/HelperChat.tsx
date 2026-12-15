// 허브 › Agent Studio 도우미 › 대화 (목업 HlpChat) — 머리글 도우미 창 · 홈 질문 창과 같은 대화 · 같은 기록을 본문 넓이로.
// 답 부품 · 대화 원본은 트랙 I 의 도우미(store · HelperMsg)를 그대로 씀 — 이 화면은 틀만. 클래스 이름은 목업 그대로(hlp-chat ·
// hlp-chat-b · hlp-chat-f) — 모양은 공용 목업 스타일(T194S)이 맡음, 여기서 새 스타일을 만들지 않음.
import { useEffect, useRef, useState } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { Busy, HelperMsg, useAssistantAbout, useHelper } from '../home/assistant/AssistantPanel'
import { assistant } from '../home/assistant/store'
import { whereOf } from '../home/assistant/logic'
export { isHelperCard } from './hub'

/** 도우미 에이전트 id — 등록된 것(과제 · 팀 게시 포함), 없으면 허브 공식 id. 공식이 아니어도 허브에서 열면 같은 대화. */
export function useHelperId(): string | null {
  const d = useAssistantAbout().data
  return d?.registered?.agent_id || d?.agent_id || null
}

export function HelperChat() {
  const s = useHelper()
  const about = useAssistantAbout()
  const loc = useLocation()
  const [sp, setSp] = useSearchParams()
  const [q, setQ] = useState('')
  const end = useRef<HTMLDivElement>(null)
  const where = whereOf(loc.pathname)
  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }) }, [s.msgs.length, s.busy])
  useEffect(() => { // 허브 대화 주소 ?q= 로 들어오면 바로 물음 (홈 · 다른 화면에서 넘겨줄 때)
    const q0 = sp.get('q')
    if (!q0) return
    const n = new URLSearchParams(sp); n.delete('q'); setSp(n, { replace: true })
    if (!s.msgs.some((m) => 'me' in m && m.me && m.text === q0)) assistant.ask(q0, where, false)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  const send = (t?: string) => { const v = (t ?? q).trim(); if (!v || s.busy) return; setQ(''); assistant.ask(v, where, false) }
  const ex = about.data?.examples || []
  return (
    <div className="card hlp-chat">
      <div className="hlp-chat-b ai-panel-b">
        {!s.msgs.length && <div className="small muted">에이전트 · 승인 · 예산 · 데이터를 물어보세요 — 머리글 도우미 창과 같은 대화입니다</div>}
        {!s.msgs.length && ex.map((x) => <button type="button" key={x} className="ai-ex" onClick={() => send(x)}>{x}</button>)}
        {s.msgs.map((m) => <HelperMsg key={m.id} m={m} onRetry={send} />)}
        <Busy busy={s.busy} progress={s.progress} />
        <div ref={end} />
      </div>
      <div className="hlp-chat-f row" style={{ gap: 6 }}>
        <input className="input" aria-label="도우미에게 묻기" placeholder="에이전트 · 승인 · 예산 · 데이터 묻기" value={q}
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) send() }} />
        <button type="button" className="btn primary sm" disabled={!q.trim() || !!s.busy} onClick={() => send()}>보내기</button>
        {s.msgs.length > 0 && <button type="button" className="btn sm" disabled={!!s.busy} onClick={() => assistant.clear()}>기록 지우기</button>}
      </div>
    </div>
  )
}
