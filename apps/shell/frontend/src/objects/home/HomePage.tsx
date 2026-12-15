// 홈 (목업 Home · T182A · T186A · T187CN) — 질문 창(= Agent Studio 도우미 입구) · 추천 질문 · 이어서 하기 · 확인할 일 · 내 에이전트.
// 세 역할 같은 화면 — 숫자 · 목록은 실제 원본(어댑터 sources.ts). 물으면 오른쪽 도우미 창이 같은 대화로 열림.
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Badge, Button, Card, EmptyState, ErrorState, Icon, Loading, fmtAgo } from '../../shared/kit'
import { useWho } from '../../shared/role'
import { AssistantDock, useAssistantAbout, useHelper } from './assistant/AssistantPanel'
import { agentLine } from './assistant/logic'
import { assistant } from './assistant/store'
import { useContinue, useMyAgents, useTodos } from './sources'
import './home.css'

function HomeAsk() {
  const [text, setText] = useState('')
  const [sp, setSp] = useSearchParams()
  const about = useAssistantAbout()
  const s = useHelper()
  const done = useRef(false)
  useEffect(() => { // 주소 ?q= 로 들어오면 바로 물음 (통합 검색 · 다른 화면의 "도우미에게 묻기")
    const q0 = sp.get('q')
    if (!q0 || done.current || !s.user) return
    done.current = true
    sp.delete('q')
    setSp(sp, { replace: true })
    assistant.ask(q0, '홈')
  }, [sp, setSp, s.user])
  const run = (t?: string) => { const v = (t ?? text).trim(); if (!v || s.busy) return; setText(''); assistant.ask(v, '홈') }
  return (
    <>
      <h1 className="page-title">무엇을 도와드릴까요?</h1>
      <div className="home-ask">
        <Icon name="search" size={18} className="faint" />
        <input value={text} aria-label="도우미에게 묻기" placeholder="예) 경비 처리 에이전트 있어?" onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) run() }} />
        <Button variant="primary" disabled={!text.trim() || !!s.busy} onClick={() => run()}>묻기</Button>
      </div>
      <div className="hlp-home-ex">
        {(about.data?.examples || []).map((x) => <button type="button" key={x} className="ai-ex sm" onClick={() => run(x)}>{x}</button>)}
      </div>
    </>
  )
}

function Continue() {
  const nav = useNavigate()
  const c = useContinue(4)
  return (
    <>
      <div className="section-title">이어서 하기</div>
      {c.isLoading && <Loading rows={1} height={104} />}
      {c.error && <Card><ErrorState error={c.error} onRetry={() => c.refetch()} compact /></Card>}
      {c.data && c.items.length === 0 && (
        <Card><EmptyState icon="chat" title="아직 나눈 대화가 없습니다" action={<Button onClick={() => nav('/hub')}>허브 둘러보기</Button>}>
          허브에서 에이전트를 골라 바로 물어보세요</EmptyState></Card>
      )}
      {c.items.length > 0 && (
        <div className="grid g4">{c.items.map((i) => (
          <div key={i.agent_id} className="card home-cont" role="link" tabIndex={0} onClick={() => nav(i.to)}
            onKeyDown={(e) => { if (e.key === 'Enter') nav(i.to) }}>
            <div className="hc-agent">{i.agent}</div>
            <div className="hc-q">{i.question}</div>
            <div className="hc-t">{fmtAgo(i.at)}</div>
          </div>
        ))}</div>
      )}
    </>
  )
}

function Todos() {
  const nav = useNavigate()
  const t = useTodos()
  if (!t.items.length) return null
  return (
    <div>
      <div className="section-title">확인할 일 <Badge>{t.items.length}</Badge><button type="button" className="more" onClick={() => nav('/inbox')}>작업함 보기</button></div>
      <Card pad={false}>
        {t.items.slice(0, 3).map((i) => (
          <div key={i.id} className="todo click" role="link" tabIndex={0} onClick={() => nav(`/inbox?item=${encodeURIComponent(i.id)}`)}>
            <div className="t-main"><div className="t-title">{i.title}</div>
              <div className="t-sub">{[i.kind_label, i.sub, i.at ? fmtAgo(i.at) : ''].filter(Boolean).join(' · ')}</div></div>
          </div>
        ))}
        {t.items.length > 3 && (
          <div className="todo click todo-more" role="link" tabIndex={0} onClick={() => nav('/inbox')}>
            <div className="t-main"><div className="t-sub">외 {t.items.length - 3}건 — 작업함에서 보기</div></div>
          </div>
        )}
      </Card>
    </div>
  )
}

function MyAgents() {
  const nav = useNavigate()
  const who = useWho()
  const q = useMyAgents(6)
  const pname = (k: string) => who.me?.projects.find((p) => p.key === k)?.name || k
  return (
    <div>
      <div className="section-title">내 에이전트 {q.total > 0 && <Badge>{q.total}</Badge>}
        {q.total > 0 && <button type="button" className="more" onClick={() => nav('/agents')}>모두 보기</button>}</div>
      <Card pad={false}>
        {q.isLoading && <Loading rows={2} />}
        {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} compact />}
        {q.data && q.items.length === 0 && (
          <EmptyState title="아직 만든 에이전트가 없습니다" action={<Button variant="primary" onClick={() => nav('/create')}>새 에이전트</Button>}>
            템플릿이나 스킬로 몇 분 안에 만들 수 있습니다</EmptyState>
        )}
        {q.items.map((a) => {
          const l = agentLine(a, pname(a.project_key), fmtAgo)
          return (
            <div key={a.id} className="todo click" role="link" tabIndex={0} onClick={() => nav(l.go)}
              onKeyDown={(e) => { if (e.key === 'Enter') nav(l.go) }}>
              <div className="t-main"><div className="t-title">{a.display_name}</div><div className={'t-sub' + (a.problem ? ' home-issue' : '')}>{l.sub}</div></div>
              <Badge tone={l.tone}>{l.badge}</Badge>
            </div>
          )
        })}
      </Card>
    </div>
  )
}

export function HomePage() {
  const who = useWho()
  const todos = useTodos()
  if (!who.ready) return <div className="page home"><Loading rows={3} height={120} /></div>
  return (
    <div className="page home">
      <HomeAsk />
      <Continue />
      <div className="grid" style={{ gridTemplateColumns: todos.items.length ? 'minmax(0, 1fr) minmax(0, 1fr)' : 'minmax(0, 1fr)', gap: 18 }}>
        <Todos />
        <MyAgents />
      </div>
      <AssistantDock />
    </div>
  )
}
