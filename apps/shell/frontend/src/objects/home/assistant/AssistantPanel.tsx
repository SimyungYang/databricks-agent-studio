// Agent Studio 도우미 창 (목업 AiPanel · HlpMsg). 셸 머리글이 <AssistantButton /> 와 <AssistantDock /> 를 올림 — 홈도
// <AssistantDock /> 를 올려 두어 머리글 통합 전에도 같은 창이 열림(먼저 올린 하나만 그림).
import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '../../../api/client'
import { Details, Icon } from '../../../shared/kit'
import { useWho } from '../../../shared/role'
import { mdBlocks } from '../../playground/logic'
import { BUSY_LABEL, pastQuestions, whereOf, type Answer, type HAction, type HCard, type Msg, type Quota } from './logic'
import { assistant, useAssistant } from './store'
import '../home.css'

export interface About {
  name: string; agent_id: string | null; examples: string[]; back: [string, string][]
  quota?: Quota; registered?: { project: string; agent_id: string | null; official: boolean }
}
export function useAssistantAbout() {
  return useQuery({ queryKey: ['assistant', 'about'], queryFn: () => api<About>('/api/assistant/about'), staleTime: 10 * 60_000 })
}

/** 사용자별 기록을 붙이고 상태를 돌려줌 — 창 · 홈 질문 창이 같이 씀. */
export function useHelper() {
  const who = useWho()
  useEffect(() => { if (who.me?.email) assistant.init(who.me.email) }, [who.me?.email])
  return useAssistant()
}

function inline(text: string) {
  return text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g).map((p, i) =>
    p.startsWith('**') && p.endsWith('**') && p.length > 4 ? <b key={i}>{p.slice(2, -2)}</b>
      : p.startsWith('`') && p.endsWith('`') && p.length > 2 ? <code key={i}>{p.slice(1, -1)}</code> : p)
}

export function AnswerText({ text }: { text: string }) {
  return <div className="hlp-text">{mdBlocks(text).map((b, i) => b.kind === 'table' ? (
    <table key={i} className="tbl hlp-tbl"><thead><tr>{b.head.map((h, k) => <th key={k}>{inline(h)}</th>)}</tr></thead>
      <tbody>{b.rows.slice(0, 12).map((r, k) => <tr key={k}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody></table>
  ) : b.kind === 'heading' ? <div key={i} className="strong mt8">{inline(b.text)}</div>
    : <div key={i} className="pre">{inline(b.text.replace(/^\n+|\n+$/g, ''))}</div>)}</div>
}

function useGo() {
  const nav = useNavigate()
  return (x: { to?: string | null; href?: string | null }) => {
    if (x.href) window.open(x.href, '_blank', 'noopener')
    else if (x.to) nav(x.to)
  }
}

export function HelperMsg({ m, onRetry }: { m: Msg; onRetry?: (q: string) => void }) {
  const go = useGo()
  if ('me' in m && m.me) return <div className="ai-msg me">{m.text}</div>
  if ('error' in m) return (
    <div className="ai-msg err"><div>{m.error}</div>
      {onRetry && <button type="button" className="btn xs mt8" onClick={() => onRetry(m.question)}>다시 묻기</button>}</div>
  )
  const a = (m as { answer: Answer }).answer
  return (
    <div className="ai-msg">
      <div className="hlp-path">{a.path_label}{a.scope_label ? ` · ${a.scope_label}` : ''}{a.quota ? ` · ${a.quota.label}` : ''}</div>
      <AnswerText text={a.text} />
      {a.cards.length > 0 && <div className="hlp-cards">{a.cards.map((c: HCard, i) => (
        <button type="button" key={i} className="hlp-card" onClick={() => go(c)}>
          <span className="hlp-k">{c.kind}</span><span className="hlp-n">{c.name}{c.href ? ' ↗' : ''}</span><span className="hlp-s">{c.sub}</span>
        </button>))}</div>}
      {a.sources.length > 0 && <div className="ai-src"><span className="small muted">근거</span>{a.sources.map((s, i) => s.href
        ? <a key={i} className="link small" href={s.href} target="_blank" rel="noreferrer">{s.label}</a>
        : <span key={i} className="small">{s.label}</span>)}</div>}
      {a.actions.length > 0 && <div className="row mt8" style={{ gap: 6, flexWrap: 'wrap' }}>{a.actions.map((x: HAction, i) => (
        <button type="button" key={i} className="btn xs" onClick={() => go(x)}>{x.label}</button>))}</div>}
    </div>
  )
}

export function Busy({ busy, progress }: { busy: string | null; progress: string[] }) {
  if (!busy) return null
  return <div className="ai-msg"><span className="ai-think"><span className="hlp-spin" />{BUSY_LABEL[busy] || '찾는 중'}</span>
    {progress.length > 0 && <div className="xsmall muted mt4">{progress.join(' · ')}</div>}</div>
}

/** 머리글 단추 (셸 Topbar 가 올림). */
export function AssistantButton() {
  const s = useHelper()
  return (
    <button type="button" className="icon-btn ai-open" title="도우미" aria-label="도우미" aria-pressed={s.open} onClick={() => assistant.toggle()}>
      <Icon name="sparkles" size={19} />
    </button>
  )
}

/** 오른쪽 도우미 창 — 열렸을 때만 그림. 여러 곳이 올려도 하나만. */
export function AssistantDock() {
  const s = useHelper()
  const [me, setMe] = useState(0)
  useEffect(() => { const [id, off] = assistant.registerDock(); setMe(id); return off }, [])
  if (!s.open || assistant.activeDock() !== me) return null
  return <Panel />
}

function Panel() {
  const s = useHelper()
  const loc = useLocation()
  const go = useGo()
  const about = useAssistantAbout()
  const where = whereOf(loc.pathname)
  const [tab, setTab] = useState<'chat' | 'hist'>('chat')
  const [q, setQ] = useState('')
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [s.msgs.length, s.busy])
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === 'Escape') assistant.close() }
    window.addEventListener('keydown', f)
    return () => window.removeEventListener('keydown', f)
  }, [])
  const ex = about.data?.examples || []
  const send = (t?: string) => { const v = (t ?? q).trim(); if (!v || s.busy) return; setQ(''); setTab('chat'); assistant.ask(v, where, false) }
  const asked = new Set(s.msgs.filter((m) => 'me' in m && m.me).map((m) => (m as { text: string }).text))
  return (
    <aside className="ai-panel" role="complementary" aria-label="도우미">
      <div className="ai-panel-h"><b>{about.data?.name || 'Agent Studio 도우미'}</b><span className="ai-tag">AI</span><span className="grow" />
        <div className="seg ai-seg">
          <button type="button" className={tab === 'chat' ? 'on' : ''} onClick={() => setTab('chat')}>대화</button>
          <button type="button" className={tab === 'hist' ? 'on' : ''} onClick={() => setTab('hist')}>기록</button>
        </div>
        <button type="button" className="icon-btn" title="도우미 닫기" aria-label="도우미 닫기" onClick={() => assistant.close()}><Icon name="close" size={16} /></button>
      </div>
      <div className="ai-ctx">보고 있는 것: <b>{where}</b>
        {about.data?.agent_id && <a className="link hlp-about" onClick={() => go({ to: `/hub/${about.data!.agent_id}` })}>허브 공식 에이전트</a>}</div>
      <div className="ai-panel-b">
        {tab === 'hist' ? (
          <div>
            <div className="small muted mb8">지난 질문 — 누르면 다시 묻습니다</div>
            {pastQuestions(s.msgs).length === 0 && <div className="small muted">아직 물은 것이 없습니다</div>}
            {pastQuestions(s.msgs).map((h, i) => (
              <button type="button" key={i} className="ai-hist" onClick={() => send(h.text)}>
                <span className="xsmall muted">{new Date(h.at).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })} · {h.where}</span><span>{h.text}</span>
              </button>
            ))}
            {s.msgs.length > 0 && <button type="button" className="link small mt12" onClick={() => assistant.clear()}>기록 지우기</button>}
          </div>
        ) : <>
          {!s.msgs.length && <div className="small muted">에이전트 · 승인 · 예산 · 데이터를 물어보세요</div>}
          {!s.msgs.length && ex.slice(0, 4).map((x) => <button type="button" key={x} className="ai-ex" onClick={() => send(x)}>{x}</button>)}
          {s.msgs.map((m) => <HelperMsg key={m.id} m={m} onRetry={send} />)}
          <Busy busy={s.busy} progress={s.progress} />
          {s.msgs.length > 0 && !s.busy && <div className="ai-more">{ex.filter((x) => !asked.has(x)).slice(0, 2).map((x) => (
            <button type="button" key={x} className="ai-ex sm" onClick={() => send(x)}>{x}</button>))}</div>}
          <div ref={end} />
        </>}
      </div>
      <div className="ai-panel-f">
        <div className="row" style={{ gap: 6 }}>
          <input className="input" aria-label="도우미에게 묻기" placeholder="에이전트 · 승인 · 예산 · 데이터 묻기" value={q}
            onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) send() }} />
          <button type="button" className="btn primary sm" disabled={!q.trim() || !!s.busy} onClick={() => send()}>보내기</button>
        </div>
        {about.data && <Details rows={about.data.back} open={false} />}
      </div>
    </aside>
  )
}
