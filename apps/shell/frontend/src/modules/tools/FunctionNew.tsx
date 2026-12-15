import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useProject } from '../../shared/store'
import { Field, ProblemAlert } from '../../shared/ui'
import { IDENT_RE, SQL_TYPES } from './util'

interface Param { name: string; type: string; comment: string }

/** Simple form → a SQL function in the project schema (created with the caller's rights). */
export function FunctionNew() {
  const project = useProject()
  const [f, setF] = useState({ name: '', description: '', returns: 'STRING', body: '', risk: 'read' })
  const [params, setParams] = useState<Param[]>([{ name: 'emp_id', type: 'STRING', comment: '사번' }])
  const run = useMutation({
    mutationFn: () => api<any>('/api/tools/functions', { method: 'POST', json: { project_key: project.key, ...f, params } }),
  })
  const setP = (i: number, p: Partial<Param>) => setParams(params.map((x, n) => (n === i ? { ...x, ...p } : x)))
  const ok = IDENT_RE.test(f.name) && f.description.trim() && f.body.trim() && params.every((p) => IDENT_RE.test(p.name))
  if (!project.key) return <div className="alert info">위쪽에서 과제를 먼저 고르세요.</div>
  return (
    <>
      <div className="crumb"><Link to="/tools">도구</Link> › 함수 도구 만들기</div>
      <h1>함수 도구 만들기</h1>
      <p className="lead">정해진 입력을 받아 값 하나를 돌려주는 조회 함수를 과제 공간에 만듭니다. 에이전트는 설명을 보고 언제 부를지 정하므로,
        설명에 "무엇을 돌려주는지 · 언제 쓰는지"를 적으세요. 본문은 조회 식 하나만 됩니다(바꾸는 문장 불가).</p>
      <div className="card stack" style={{ maxWidth: 820 }}>
        <div className="grid cols-2">
          <Field label="함수 이름" hint="소문자로 시작, 소문자 · 숫자 · 밑줄"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="leave_days_left" /></Field>
          <Field label="돌려주는 값">
            <select className="in" value={f.returns} onChange={(e) => setF({ ...f, returns: e.target.value })}>{SQL_TYPES.map((t) => <option key={t}>{t}</option>)}</select>
          </Field>
        </div>
        <Field label="설명"><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} placeholder="사번을 받아 올해 남은 연차 일수를 돌려준다. 연차 잔여 질문에 쓴다" /></Field>
        <b className="small">입력</b>
        {params.map((p, i) => (
          <div key={i} className="row">
            <input className="mono" style={{ width: 180 }} value={p.name} onChange={(e) => setP(i, { name: e.target.value })} />
            <select className="in" value={p.type} onChange={(e) => setP(i, { type: e.target.value })}>{SQL_TYPES.map((t) => <option key={t}>{t}</option>)}</select>
            <input style={{ flex: 1 }} value={p.comment} onChange={(e) => setP(i, { comment: e.target.value })} placeholder="설명" />
            <button className="btn small ghost" onClick={() => setParams(params.filter((_, n) => n !== i))}>삭제</button>
          </div>
        ))}
        <div className="row"><button className="btn small" disabled={params.length >= 10} onClick={() => setParams([...params, { name: '', type: 'STRING', comment: '' }])}>입력 추가</button></div>
        <Field label="본문 (SQL 식 또는 SELECT 하나)" hint="입력 이름을 그대로 씁니다. 예: SELECT remaining FROM <카탈로그>.<스키마>.leave_balance WHERE emp = emp_id">
          <textarea className="mono" style={{ minHeight: 110 }} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} />
        </Field>
        <Field label="위험도">
          <select className="in" value={f.risk} onChange={(e) => setF({ ...f, risk: e.target.value })}>
            <option value="read">조회</option><option value="write">변경</option><option value="external">사외 전송</option>
          </select>
        </Field>
        <ProblemAlert error={run.error} />
        <div className="row"><button className="btn primary" disabled={!ok || run.isPending} onClick={() => run.mutate()}>{run.isPending ? '만드는 중…' : '만들기'}</button></div>
        {run.data && (
          <div className="stack">
            <div className="alert ok">만들었습니다 — <span className="mono">{run.data.full_name}</span></div>
            <pre className="small mono" style={{ whiteSpace: 'pre-wrap', background: 'var(--oat)', padding: 10, borderRadius: 8 }}>{run.data.sql}</pre>
            <div className="row">
              <a className="btn" href={run.data.links.function} target="_blank" rel="noreferrer">원본 위치 열기</a>
              <Link className="btn" to="/tools">도구 카탈로그로</Link>
            </div>
          </div>
        )}
      </div>
    </>
  )
}
