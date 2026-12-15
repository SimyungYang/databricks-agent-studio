import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { Field, ProblemAlert } from '../../shared/ui'
import { SkillEditor, ValidationPanel, useValidation } from './SkillEditor'
import { EMPTY_FIELDS, NAME_RE, slugify, type SkillFields, type TestCase } from './util'

interface ChatMsg { role: 'user' | 'assistant'; content: string }

/** New skill: describe the know-how in a chat → AI draft (project model service) → edit → validate → save. */
export function SkillNew() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const me = useMe()
  const project = useProject()
  const builderProjects = (me.data?.projects || []).filter((p) => p.status === 'active' && (p.roles.includes('owners') || p.roles.includes('developers')))
  const [projectKey, setProjectKey] = useState<string>(sp.get('project') || project.key || '')
  const [fields, setFields] = useState<SkillFields>(EMPTY_FIELDS)
  const [cases, setCases] = useState<TestCase[]>([])
  const [chat, setChat] = useState<ChatMsg[]>([])
  const [input, setInput] = useState('')
  const fromAgent = sp.get('from_agent') || ''
  const [origin, setOrigin] = useState<any>(null)
  const [srcText, setSrcText] = useState('')
  const [hint, setHint] = useState('')
  const src = useQuery({
    queryKey: ['skills', 'extract-source', fromAgent],
    queryFn: () => api<any>(`/api/skills/extract-source?agent_id=${fromAgent}`), enabled: !!fromAgent,
  })
  useEffect(() => {
    if (src.data) { setSrcText(src.data.instructions || ''); setProjectKey(src.data.project_key) }
  }, [src.data?.agent_id]) // eslint-disable-line react-hooks/exhaustive-deps
  const extract = useMutation({
    mutationFn: () => api<any>('/api/skills/extract', { method: 'POST', json: { agent_id: fromAgent, instructions: srcText, hint: hint || null } }),
    onSuccess: (r) => {
      const d = r.draft
      setOrigin({ ...r.origin, remaining_instructions: r.remaining_instructions, original_chars: r.shrink.before_chars, remaining_chars: r.shrink.after_chars, empty: !d.body })
      if (!d.body) return
      setFields({ ...fields, name: fields.name || d.name, description: d.description, body: d.body, risk: d.risk, requires_tools: d.requires_tools })
      if (d.test_cases?.length) setCases(d.test_cases)
    },
  })
  const validation = useValidation(fields, projectKey || null)
  const standard = projectKey === '__standard__'
  const pk = standard ? null : projectKey || null

  const draft = useMutation({
    mutationFn: (messages: ChatMsg[]) => api<any>('/api/skills/ai-draft', {
      method: 'POST', json: { project_key: pk, messages, current: fields.body ? fields : null },
    }),
    onSuccess: (r, messages) => {
      const d = r.draft
      setFields({ ...fields, name: fields.name || d.name, description: d.description, body: d.body, risk: d.risk, requires_tools: d.requires_tools })
      if (d.test_cases?.length) setCases(d.test_cases)
      setChat([...messages, { role: 'assistant', content: `초안을 만들었습니다 — 이름 ${d.name}, 위험도 ${d.risk}, 시험 질문 ${d.test_cases?.length || 0}개. 오른쪽에서 고치거나, 바꿀 점을 더 말씀해 주세요.` }])
    },
  })
  const send = () => {
    if (!input.trim() || !pk) return
    const messages: ChatMsg[] = [...chat, { role: 'user', content: input.trim() }]
    setChat(messages)
    setInput('')
    draft.mutate(messages)
  }
  const create = useMutation({
    mutationFn: () => api<any>('/api/skills', { method: 'POST', json: { ...fields, project_key: pk, test_cases: cases, origin: origin && !origin.empty ? origin : null } }),
    onSuccess: (r) => nav(`/skills/${r.skill.id}`),
  })
  const nameOk = NAME_RE.test(fields.name) && fields.name.length <= 64
  return (
    <>
      <div className="crumb"><Link to="/skills">스킬</Link> › 새 스킬</div>
      <h1>새 스킬 만들기</h1>
      <p className="lead">왼쪽에 업무 요령을 말로 설명하면 과제 모델이 스킬 초안(이름 · 설명 · 본문 · 시험 질문)을 씁니다. 오른쪽 편집기에서 고치면
        플랫폼 검증기가 바로 확인합니다. 저장하면 초안이 만들어지고, 다음 화면에서 버전 확정 → 시험 → 인증 → 게시로 이어집니다.</p>
      <div className="row" style={{ marginBottom: 14 }}>
        <Field label="어디에 만들까요">
          <select className="in" value={projectKey} onChange={(e) => setProjectKey(e.target.value)}>
            <option value="">과제 선택</option>
            {builderProjects.map((p) => <option key={p.key} value={p.key}>과제 스킬 · {p.name}</option>)}
            {me.data?.is_admin && <option value="__standard__">표준 스킬 (모든 과제 공용)</option>}
          </select>
        </Field>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(260px, 340px) minmax(0, 1fr) 280px', gap: 16, alignItems: 'start' }}>
        <div className="stack">
        {fromAgent && (
          <div className="card stack">
            <b>지시문에서 스킬로 추출</b>
            <ProblemAlert error={src.error || extract.error} />
            {src.data && (
              <>
                <span className="small muted">에이전트 <b>{src.data.display_name}</b> 의 지시문에서 특정 업무의 절차 · 답 형식을 스킬로 옮기고, 지시문은 짧게 남깁니다.
                  지시문을 고치는 것은 저장 후 빌더에서 합니다.</span>
                <textarea style={{ minHeight: 140, fontSize: 12.5 }} value={srcText} onChange={(e) => setSrcText(e.target.value)} />
                <input value={hint} onChange={(e) => setHint(e.target.value)} placeholder="(선택) 옮길 부분 — 예: 휴가 답변 규칙만" />
                <div className="row between">
                  <span className="small muted">{srcText.length}자</span>
                  <button className="btn primary small" disabled={!srcText.trim() || extract.isPending} onClick={() => extract.mutate()}>{extract.isPending ? '추출 중…' : '스킬로 추출'}</button>
                </div>
              </>
            )}
            {origin?.empty && <div className="alert info small">이 지시문에는 스킬로 옮길 업무 절차가 없습니다 — 지시문을 그대로 두세요.</div>}
            {origin && !origin.empty && (
              <div className="stack">
                <span className="small">지시문 {origin.original_chars}자 → {origin.remaining_chars}자로 줄이는 제안</span>
                <textarea readOnly style={{ minHeight: 90, fontSize: 12.5 }} value={origin.remaining_instructions} />
                <span className="small muted">스킬을 저장 · 게시한 뒤 <Link to={origin.builder_url}>빌더</Link>에서 이 스킬을 붙이고 지시문을 위 내용으로 바꾸세요.</span>
              </div>
            )}
          </div>
        )}
        <div className="card stack">
          <b>AI 와 초안 쓰기</b>
          {!pk && <span className="small muted">{standard ? '표준 스킬은 AI 초안 없이 직접 씁니다.' : '먼저 과제를 고르세요 — 그 과제의 모델로 초안을 씁니다.'}</span>}
          <div className="stack" style={{ maxHeight: 420, overflow: 'auto' }}>
            {chat.length === 0 && pk && (
              <span className="small muted">예: "직원이 연차 · 반차 · 병가를 물으면 세 줄로 답하고, 숫자는 규정 근거가 없으면 추측하지 말고, 끝에 인사팀 포털 확인을 안내하는 스킬"</span>
            )}
            {chat.map((m, i) => <div key={i} className={`msg ${m.role === 'user' ? 'user' : 'bot'}`} style={{ fontSize: 13 }}>{m.content}</div>)}
            {draft.isPending && <div className="msg bot small">초안을 쓰는 중… (10~40초)</div>}
          </div>
          <ProblemAlert error={draft.error} />
          <textarea style={{ minHeight: 80 }} value={input} disabled={!pk || draft.isPending} onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send() }} placeholder={chat.length ? '바꿀 점 (예: 위험도는 조회로, 본문을 더 짧게)' : '이 스킬이 할 일을 설명하세요'} />
          <div className="row between">
            <span className="small muted">⌘/Ctrl + Enter</span>
            <button className="btn primary small" disabled={!pk || !input.trim() || draft.isPending} onClick={send}>{chat.length ? '고쳐 쓰기' : '초안 만들기'}</button>
          </div>
        </div>
        </div>
        <div className="card">
          <SkillEditor value={fields} onChange={setFields} validation={validation.data} projectKey={pk} />
          {fields.name && !nameOk && (
            <div className="row" style={{ marginTop: 8 }}>
              <span className="small" style={{ color: 'var(--err)' }}>이름 형식이 맞지 않습니다.</span>
              <button className="btn small" onClick={() => setFields({ ...fields, name: slugify(fields.name) })}>{slugify(fields.name) || '—'} 로 고치기</button>
            </div>
          )}
        </div>
        <div className="vpanel stack">
          <ValidationPanel v={validation.data} loading={validation.isFetching} />
          <div className="card stack">
            <b>시험 질문 ({cases.length})</b>
            <span className="small muted">불러야 할 질문과 부르면 안 될 질문입니다. 저장 후 시험에서 그대로 씁니다.</span>
            {cases.map((c, i) => (
              <div key={i} className="row small" style={{ alignItems: 'flex-start' }}>
                <span className={`badge ${c.should_trigger ? 'ok' : 'info'}`}>{c.should_trigger ? '부름' : '안 부름'}</span>
                <span style={{ flex: 1 }}>{c.question}</span>
              </div>
            ))}
          </div>
          <ProblemAlert error={create.error} />
          <button className="btn primary" disabled={!projectKey || !nameOk || !validation.data?.ok || create.isPending} onClick={() => create.mutate()}>
            {create.isPending ? '저장 중…' : '초안 저장'}
          </button>
          {!validation.data?.ok && <span className="small muted">검증을 통과하면 저장할 수 있습니다.</span>}
        </div>
      </div>
    </>
  )
}
