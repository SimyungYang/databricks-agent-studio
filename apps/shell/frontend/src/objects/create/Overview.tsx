// 만들기 개요 — "어떤 방식이 맞나요?" (competitive-gap 6.1). 질문 세 개로 방식을 추천하고, 방식마다 별도 페이지로 보낸다.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Badge, Card, Crumb, Icon } from '../../shared/kit'
import { useWho } from '../../shared/role'
import { MENU, baseFor, rolesOf } from '../../shell/nav'
import { METHODS, recommend, type Answers } from './logic'

const QUESTIONS: { key: keyof Answers; text: string }[] = [
  { key: 'code', text: '팀이 코드를 직접 관리할 수 있나요?' },
  { key: 'dataOnly', text: '표 데이터에 말로 묻기만 하면 되나요?' },
  { key: 'many', text: '업무를 에이전트 여럿에게 나눠 맡기나요?' },
  { key: 'scheduled', text: '사람이 묻지 않아도 예약 · 배치로 알아서 돌아야 하나요?' },
]

export function CreateOverview() {
  const nav = useNavigate()
  const who = useWho()
  const roles = rolesOf(who)
  const [a, setA] = useState<Answers>({})
  const answered = Object.values(a).some((v) => v !== undefined)
  const rec = recommend(a)
  const allowed = METHODS.filter((m) => { const it = MENU.find((x) => x.id === m.menu); return it && baseFor(it, roles) !== 'none' })
  return (
    <div className="page create">
      <Crumb items={[['에이전트 빌더']]} />
      <div className="page-head">
        <div><h1 className="page-title">어떤 방법이 맞나요?</h1>
          <p className="page-sub">만드는 방법마다 빌더가 따로 있습니다. 어느 방법으로 시작해도 저장하면 같은 에이전트 상세에서 시험 · 게시 · 권한을 다룹니다.</p></div>
      </div>
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.6fr)', gap: 18 }}>
        <Card>
          <h3 className="mb8">질문에 답하면 추천합니다</h3>
          {QUESTIONS.map((q) => (
            <div key={q.key} className="create-q">
              <span className="grow small">{q.text}</span>
              <div className="seg">
                <button type="button" className={a[q.key] === true ? 'on' : ''} onClick={() => setA({ ...a, [q.key]: a[q.key] === true ? undefined : true })}>예</button>
                <button type="button" className={a[q.key] === false ? 'on' : ''} onClick={() => setA({ ...a, [q.key]: a[q.key] === false ? undefined : false })}>아니요</button>
              </div>
            </div>
          ))}
          <div className="small muted mt12">{answered ? '추천 방식에 표시했습니다. 나중에 에이전트 설정에서 다른 방식으로 바꿀 수 있습니다.' : '답하지 않으면 노코드 빌더로 시작하는 것을 권합니다.'}</div>
        </Card>
        <div className="grid g2" style={{ alignContent: 'start' }}>
          {allowed.map((m) => (
            <button type="button" key={m.id} className={`card kind-card ${answered && rec === m.id ? 'on' : ''}`} onClick={() => nav(m.to)} aria-label={m.title}>
              <span className="kt">{m.title} {answered && rec === m.id && <Badge tone="brand">추천</Badge>}</span>
              <span className="kd">{m.when}</span>
              <span className="kx"><Icon name="arrow-right" size={12} /> 이 방법으로 시작</span>
            </button>
          ))}
        </div>
      </div>
      <div className="small muted mt16">빌더마다 시작 화면에서 "빈 상태로 시작" 또는 "템플릿에서 시작"을 고를 수 있습니다.</div>
    </div>
  )
}
