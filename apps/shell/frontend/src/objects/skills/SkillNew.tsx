// 새 스킬 — 빈 상태로 시작 (spec 5.11): 시작 방법 5갈래 → 초안 → 편집 · 검증 → "저장하고 시험하기".
// 말로 설명하기 · 빈 스킬 · 표준 스킬 복제 · 문서에서 · 에이전트 지시문에서 추출(?from_agent=)
import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, EmptyState, ErrorState, Field, Note, PageHead, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { useWho } from '../../shared/role'
import { EMPTY, SkillEditor, ValidationCard, useValidation, type SkillFields } from './Editor'
import { NAME_RE, documentPrompt, slugify } from './logic'
import type { BrowseResult } from './SkillsList'

type Start = 'talk' | 'blank' | 'clone' | 'doc' | 'extract'
const STARTS: [Start, string, string][] = [
  ['talk', '말로 설명하기', 'AI 와 대화하며 초안'],
  ['blank', '빈 스킬에서', '양식만 두고 직접 쓰기'],
  ['clone', '표준 스킬 복제', '비슷한 스킬을 고쳐 쓰기'],
  ['doc', '문서에서', '업무 매뉴얼 · 절차서로 초안'],
  ['extract', '지시문에서 추출', '에이전트 지침에서 떼어 내기'],
]
const EXAMPLES = ['설비 고장 보고서를 증상 · 원인 · 조치로 요약하는 요령', '품질 불량을 유형별로 분류하고 담당 공정을 안내하는 요령',
  '작업 표준서에서 안전 수칙을 뽑아 점검표로 만드는 요령']
interface Msg { role: 'user' | 'assistant'; content: string }
interface TestCase { question: string; should_trigger: boolean }

export function SkillNew() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const me = useMe()
  const who = useWho()
  const builderProjects = (me.data?.projects || []).filter((p) => p.status === 'active' && (who.isAdmin || p.roles.includes('owners') || p.roles.includes('developers')))
  const fromAgent = sp.get('from_agent') || ''
  const initialStart = (fromAgent ? 'extract' : (sp.get('start') as Start)) || 'talk'
  const [start, setStart] = useState<Start>(STARTS.some(([s]) => s === initialStart) ? initialStart : 'talk')
  const [project, setProject] = useState<string>(sp.get('project') || '')
  const [fields, setFields] = useState<SkillFields | null>(null)
  const [cases, setCases] = useState<TestCase[]>([])
  const [origin, setOrigin] = useState<any>(null)
  const [chat, setChat] = useState<Msg[]>([])
  const [input, setInput] = useState('')
  const standard = project === '__standard__'
  const pk = standard ? null : project || null
  const validation = useValidation(fields || EMPTY, pk, !!fields)

  const applyDraft = (d: any) => {
    setFields({ ...(fields || EMPTY), name: fields?.name || d.name || '', description: d.description || '', body: d.body || '', risk: d.risk || 'read',
      requires_tools: d.requires_tools || [], files: fields?.files || {} })
    if (d.test_cases?.length) setCases(d.test_cases)
  }
  const draft = useMutation({
    mutationFn: (messages: Msg[]) => api<any>('/api/skills/ai-draft', { method: 'POST', json: { project_key: pk, messages, current: fields?.body ? fields : null } }),
    onSuccess: (r, messages) => {
      applyDraft(r.draft)
      setChat([...messages, { role: 'assistant', content: `초안을 만들었습니다 — 시험 질문 ${r.draft.test_cases?.length || 0}개 포함. 오른쪽에서 고치거나 바꿀 점을 더 말해 주세요.` }])
    },
  })
  const send = (text: string) => {
    if (!text.trim() || !pk) return
    const messages: Msg[] = [...chat, { role: 'user', content: text.trim() }]
    setChat(messages); setInput(''); draft.mutate(messages)
  }
  const create = useMutation({
    mutationFn: () => api<any>('/api/skills', { method: 'POST', json: { ...fields, project_key: pk, test_cases: cases, origin } }),
    onSuccess: (r) => { toast('스킬 초안을 저장했습니다'); nav(`/skills/${r.skill.id}/${cases.length ? 'test' : 'content'}`) },
  })
  const nameOk = !!fields && NAME_RE.test(fields.name) && fields.name.length <= 64
  const canSave = !!project && nameOk && !!validation.data?.ok && !create.isPending
  const choose = (s: Start) => { setStart(s); if (!fields) { setChat([]); setInput('') } }

  return (
    <div className="page wide">
      <PageHead crumb={[['스킬', '/skills'], ['새 스킬']]} title="새 스킬"
        sub="업무 요령을 한 번 정리해 두면 여러 에이전트가 같이 씁니다. 시작 방법을 고르세요."
        actions={
          <select className="select" style={{ minWidth: 220 }} value={project} onChange={(e) => setProject(e.target.value)} aria-label="소속 과제">
            <option value="">소속 과제 고르기</option>
            {builderProjects.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
            {who.isAdmin && <option value="__standard__">표준 스킬 (모든 과제 공용)</option>}
          </select>
        } />
      <div className="grid mb16" style={{ gridTemplateColumns: 'repeat(5, minmax(0, 1fr))' }}>
        {STARTS.map(([id, label, hint]) => (
          <button key={id} type="button" className={`card kind-card ${start === id ? 'on' : ''}`} onClick={() => choose(id)} aria-pressed={start === id}>
            <span className="kt" style={{ fontSize: 'var(--fs-md)' }}>{label}</span><span className="kd">{hint}</span>
          </button>
        ))}
      </div>
      <div className="grid" style={{ gridTemplateColumns: fields ? 'minmax(300px, 380px) minmax(0, 1fr) 280px' : 'minmax(0, 1fr) minmax(0, 1fr)', alignItems: 'start' }}>
        <div className="stack">
          {!project && <Note tone="info">먼저 오른쪽 위에서 소속 과제를 고르세요 — 그 과제의 모델로 초안을 쓰고, 그 과제에 저장합니다.</Note>}
          {start === 'talk' && (
            <Card>
              <b className="strong">어떤 업무 요령인가요?</b>
              <div className="stack tight mt8" style={{ maxHeight: 360, overflow: 'auto' }}>
                {chat.map((m, i) => <div key={i} className={`small ${m.role === 'user' ? 'strong' : 'muted'}`} style={{ whiteSpace: 'pre-wrap' }}>{m.role === 'user' ? '나: ' : 'AI: '}{m.content}</div>)}
                {draft.isPending && <div className="small muted typing"><i /><i /><i /> 초안을 쓰는 중 (10~40초)</div>}
              </div>
              <textarea className="textarea mt8" style={{ minHeight: 110 }} value={input} disabled={!pk || draft.isPending} onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send(input) }}
                placeholder={chat.length ? '바꿀 점 (예: 위험도는 조회로, 본문을 더 짧게)' : '언제 쓰는지 · 어떤 순서로 하는지 · 하지 말 것을 적어 주세요'} />
              {!chat.length && (
                <>
                  <div className="xsmall muted mt8 mb8">예시로 시작하기</div>
                  <div className="chips">{EXAMPLES.map((e) => <Chip key={e} size="sm" onClick={() => setInput(e)}>{e}</Chip>)}</div>
                </>
              )}
              <div className="row mt12">
                <Button variant="primary" disabled={!pk || !input.trim() || draft.isPending} onClick={() => send(input)}>{chat.length ? '고쳐 쓰기' : '초안 만들기'}</Button>
                {standard && <span className="xsmall muted">표준 스킬은 AI 초안 없이 직접 씁니다 — "빈 스킬에서"를 고르세요</span>}
              </div>
              {draft.error && <ErrorState error={draft.error} />}
            </Card>
          )}
          {start === 'blank' && (
            <Card>
              <b className="strong">빈 스킬에서 시작</b>
              <p className="small muted mt8">이름 · 설명 · 본문 칸만 있는 양식을 엽니다. 칸 안의 흐린 글자는 예시일 뿐 저장되지 않습니다.</p>
              <Button variant="primary" disabled={!project || !!fields} onClick={() => setFields({ ...EMPTY })}>양식 열기</Button>
            </Card>
          )}
          {start === 'clone' && <ClonePicker initial={sp.get('from') || ''} disabled={!project} onPick={(r) => { setFields({ ...EMPTY, ...r.fields }); setCases(r.fields.test_cases || []); setOrigin(r.origin) }} />}
          {start === 'doc' && <DocStart disabled={!pk || draft.isPending} pending={draft.isPending} error={draft.error}
            onDraft={(text) => { const m: Msg[] = [{ role: 'user', content: text }]; setChat(m); draft.mutate(m) }} />}
          {start === 'extract' && <ExtractStart agentId={fromAgent} project={pk} onProject={(k) => setProject(k)}
            onDraft={(d, o) => { applyDraft(d); setOrigin(o) }} />}
          {fields && start === 'doc' && chat.length > 0 && (
            <Card>
              <b className="strong">바꿀 점</b>
              <textarea className="textarea mt8" value={input} onChange={(e) => setInput(e.target.value)} placeholder="예: 절차를 5단계 이내로 줄여 줘" />
              <Button size="sm" className="mt8" disabled={!input.trim() || draft.isPending} onClick={() => send(input)}>고쳐 쓰기</Button>
            </Card>
          )}
        </div>
        {!fields ? (
          <Card flat>
            <div className="between mb8"><b className="strong">초안</b><span className="xsmall muted">아직 비어 있음</span></div>
            <EmptyState icon="skill" title="왼쪽에서 시작하면 여기에 SKILL.md 초안이 만들어집니다" />
            <div className="stack tight">
              {['## 언제 쓰나', '## 절차', '## 하지 말 것', '참고 파일'].map((h) => (
                <div key={h} className="xsmall faint" style={{ border: '1px dashed var(--c-line)', borderRadius: 8, padding: '10px 12px', fontFamily: 'var(--font-mono)' }}>{h}</div>
              ))}
            </div>
          </Card>
        ) : (
          <>
            <div className="stack">
              <SkillEditor value={fields} onChange={setFields} validation={validation.data} projectKey={pk} />
              {fields.name && !nameOk && (
                <Note tone="warn" actions={<Button size="sm" onClick={() => setFields({ ...fields, name: slugify(fields.name) })}>{slugify(fields.name) || '—'} 로 고치기</Button>}>
                  이름은 소문자 · 숫자 · 하이픈만 씁니다.</Note>
              )}
            </div>
            <div className="stack">
              <ValidationCard v={validation.data} loading={validation.isFetching} />
              <Card>
                <b className="strong">시험 질문 {cases.length}개</b>
                <p className="xsmall muted">불러야 할 질문과 부르면 안 될 질문입니다. 저장하면 시험 탭에서 그대로 씁니다.</p>
                <div className="stack tight">{cases.slice(0, 8).map((c, i) => (
                  <div key={i} className="row nowrap xsmall"><Badge tone={c.should_trigger ? 'ok' : 'outline'}>{c.should_trigger ? '부름' : '안 부름'}</Badge><span className="ellipsis">{c.question}</span></div>
                ))}</div>
              </Card>
              {origin?.kind === 'clone' && <Note tone="info">{origin.source_name} 을(를) 복제했습니다 — 원본 버전 {origin.source_version || '—'} 을 기록합니다.</Note>}
              <Button variant="primary" block disabled={!canSave} onClick={() => create.mutate()}>{create.isPending ? '저장 중…' : cases.length ? '저장하고 시험하기' : '초안 저장'}</Button>
              {!validation.data?.ok && <span className="xsmall muted">검증을 통과하면 저장할 수 있습니다.</span>}
              {create.error && <ErrorState error={create.error} />}
            </div>
          </>
        )}
      </div>
    </div>
  )
}

function ClonePicker({ initial, disabled, onPick }: { initial: string; disabled: boolean; onPick: (r: any) => void }) {
  const [q, setQ] = useState(initial)
  const list = useQuery({ queryKey: ['skills', 'browse', 'clone', q],
    queryFn: () => api<BrowseResult>(`/api/skills/browse?tab=all&q=${encodeURIComponent(q)}&status=certified&size=8&sort=standard_first`) })
  const clone = useMutation({ mutationFn: (ref: string) => api<any>('/api/skills/clone', { method: 'POST', json: { ref } }), onSuccess: onPick })
  return (
    <Card>
      <b className="strong">어떤 스킬을 고쳐 쓸까요?</b>
      <input className="input mt8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="스킬 이름 · 설명으로 찾기" />
      <div className="stack tight mt8">
        {(list.data?.items || []).map((s) => (
          <div key={s.ref} className="between" style={{ borderBottom: '1px solid var(--c-line-soft)', padding: '6px 0' }}>
            <div className="grow"><div className="small strong">{s.name}</div><div className="xsmall muted ellipsis">{s.description}</div></div>
            <Button size="xs" disabled={disabled || clone.isPending} onClick={() => clone.mutate(s.id || s.name)}>복제</Button>
          </div>
        ))}
        {list.data && !list.data.items.length && <span className="small muted">찾는 스킬이 없습니다.</span>}
      </div>
      {clone.error && <ErrorState error={clone.error} />}
    </Card>
  )
}

function DocStart({ disabled, pending, error, onDraft }: { disabled: boolean; pending: boolean; error: unknown; onDraft: (text: string) => void }) {
  const [name, setName] = useState('')
  const [text, setText] = useState('')
  const [focus, setFocus] = useState('')
  const [err, setErr] = useState<string | null>(null)
  async function load(f?: File | null) {
    setErr(null)
    if (!f) return
    if (!/\.(md|txt|csv|json|html?)$/i.test(f.name)) { setErr('지금은 글자 파일(.md · .txt · .csv · .html)만 읽습니다 — PDF 는 내용을 붙여 넣으세요'); return }
    setName(f.name); setText((await f.text()).slice(0, 200_000))
  }
  return (
    <Card>
      <b className="strong">문서에서 초안</b>
      <p className="xsmall muted">업무 매뉴얼 · 절차서 내용을 올리거나 붙여 넣으면, 과제 모델이 스킬 초안을 씁니다.</p>
      <input type="file" accept=".md,.txt,.csv,.json,.html,.htm" onChange={(e) => load(e.target.files?.[0])} disabled={disabled} aria-label="문서 파일" />
      {err && <div className="xsmall mt8" style={{ color: 'var(--c-err)' }}>{err}</div>}
      <textarea className="textarea mt8" style={{ minHeight: 140 }} value={text} onChange={(e) => setText(e.target.value)} placeholder="또는 문서 내용을 붙여 넣으세요" />
      <input className="input mt8" value={focus} onChange={(e) => setFocus(e.target.value)} placeholder="(선택) 뽑을 부분 — 예: 금형 교체 절차만" />
      <div className="row mt12"><Button variant="primary" disabled={disabled || !text.trim()} onClick={() => onDraft(documentPrompt(name, text, focus))}>{pending ? '초안 쓰는 중…' : '초안 만들기'}</Button>
        {text && <span className="xsmall muted">{text.length.toLocaleString()}자</span>}</div>
      {!!error && <ErrorState error={error} />}
    </Card>
  )
}

function ExtractStart({ agentId, project, onProject, onDraft }: { agentId: string; project: string | null; onProject: (k: string) => void; onDraft: (d: any, origin: any) => void }) {
  const [agent, setAgent] = useState(agentId)
  const [srcText, setSrcText] = useState('')
  const [hint, setHint] = useState('')
  const [result, setResult] = useState<any>(null)
  const agents = useQuery({ queryKey: ['builder', 'agents', project], enabled: !agentId && !!project,
    queryFn: () => api<any>(`/api/builder/agents?project=${project}`) })
  const src = useQuery({ queryKey: ['skills', 'extract-source', agent], enabled: !!agent, queryFn: () => api<any>(`/api/skills/extract-source?agent_id=${agent}`) })
  useEffect(() => {
    if (src.data) { setSrcText(src.data.instructions || ''); onProject(src.data.project_key) }
  }, [src.data?.agent_id]) // eslint-disable-line react-hooks/exhaustive-deps
  const extract = useMutation({
    mutationFn: () => api<any>('/api/skills/extract', { method: 'POST', json: { agent_id: agent, instructions: srcText, hint: hint || null } }),
    onSuccess: (r) => {
      setResult(r)
      if (r.draft?.body) onDraft(r.draft, { ...r.origin, remaining_instructions: r.remaining_instructions })
    },
  })
  return (
    <Card>
      <b className="strong">에이전트 지시문에서 추출</b>
      <p className="xsmall muted">지시문 안의 특정 업무 절차 · 답 형식을 스킬로 옮기고, 지시문은 짧게 남깁니다.</p>
      {!agentId && (
        <select className="select mt8" value={agent} onChange={(e) => setAgent(e.target.value)} disabled={!project} aria-label="에이전트">
          <option value="">{project ? '에이전트 고르기' : '먼저 과제를 고르세요'}</option>
          {(agents.data?.items || []).map((a: any) => <option key={a.id} value={a.id}>{a.display_name}</option>)}
        </select>
      )}
      {src.error && <ErrorState error={src.error} />}
      {src.data && (
        <>
          <div className="xsmall muted mt8">{src.data.display_name} 의 지시문 · {srcText.length}자</div>
          <textarea className="textarea mt8" style={{ minHeight: 150, fontSize: 12.5 }} value={srcText} onChange={(e) => setSrcText(e.target.value)} />
          <input className="input mt8" value={hint} onChange={(e) => setHint(e.target.value)} placeholder="(선택) 옮길 부분 — 예: 불량 판정 규칙만" />
          <Button variant="primary" className="mt12" disabled={!srcText.trim() || extract.isPending} onClick={() => extract.mutate()}>{extract.isPending ? '추출 중…' : '스킬로 추출'}</Button>
        </>
      )}
      {extract.error && <ErrorState error={extract.error} />}
      {result && !result.draft?.body && <Note tone="info">이 지시문에는 스킬로 옮길 업무 절차가 없습니다 — 지시문을 그대로 두세요.</Note>}
      {result?.draft?.body && (
        <Field label={`줄인 지시문 제안 (${result.shrink.before_chars}자 → ${result.shrink.after_chars}자)`} hint="스킬을 게시한 뒤 에이전트 구성에서 이 스킬을 붙이고 지시문을 이렇게 바꾸세요">
          <textarea className="textarea" readOnly style={{ minHeight: 90, fontSize: 12.5 }} value={result.remaining_instructions} />
        </Field>
      )}
    </Card>
  )
}
