// 노코드 빌더 (competitive-gap 6.2) — 대화 · 템플릿 · 폼 세 갈래. ① 설명 · 과제 → ② 초안 검토 → ③ 데이터 자리 → ④ 저장.
// 초안 = 과제 모델 서비스(Unity Gateway), 결과 = Agent Spec → 공용 실행 서버. 저장하면 에이전트 상세 구성 탭(R1).
import { useEffect, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import { Button, Card, Details, EmptyState, ErrorState, Field, Loading, Note, SkillChips, SkillPicker, type SkillPick } from '../../shared/kit'
import { CreateHead, Guard, PreviewEmpty, ProjectField, SaveBar, Steps, TALK_EXAMPLES, defaultProject, slugOf, useCreateAgent, useMyBuildProjects, useTemplates } from './common'
import { ScaffoldForm } from './CodeCreate'

type Tab = 'talk' | 'template' | 'form'
const TABS: [Tab, string][] = [['talk', '대화로'], ['template', '템플릿으로'], ['form', '폼으로']]
const STEPS = ['설명 · 과제', '초안 검토', '데이터 채우기', '저장']

export function NoCodePage() {
  return <Guard item="nocode"><NoCode /></Guard>
}

function NoCode() {
  const [sp, setSp] = useSearchParams()
  const tab = (sp.get('tab') as Tab) || 'talk'
  const projects = useMyBuildProjects()
  const [project, setProject] = useState(() => defaultProject(projects, sp.get('project')))
  const setTab = (t: Tab) => { const n = new URLSearchParams(sp); n.set('tab', t); setSp(n, { replace: true }) }
  return (
    <div className="page wide create">
      <CreateHead title="노코드 빌더" sub="말로 설명하거나, 템플릿 · 폼을 채워 에이전트를 만듭니다." mode="nocode" />
      <div className="tabs mb16" role="tablist">
        {TABS.map(([id, label]) => <button type="button" role="tab" key={id} aria-selected={tab === id} className={`tab ${tab === id ? 'on' : ''}`} onClick={() => setTab(id)}>{label}</button>)}
      </div>
      <div className="create-grid">
        <div>
          {tab === 'talk' && <TalkTab project={project} setProject={setProject} />}
          {tab === 'template' && <TemplateTab project={project} setProject={setProject} />}
          {tab === 'form' && <FormTab project={project} setProject={setProject} />}
          <Details rows={[['초안 만드는 곳', '과제 모델 서비스 (Unity Gateway)'], ['결과', 'Agent Spec → 공용 실행 서버'], ['API', 'POST /api/builder/agents/draft · POST /api/builder/agents']]} />
        </div>
        <PreviewEmpty />
      </div>
    </div>
  )
}

interface P { project: string; setProject: (k: string) => void }

function TalkTab({ project, setProject }: P) {
  const [sp] = useSearchParams()
  const [text, setText] = useState(sp.get('text') || '')
  const [d, setD] = useState<any>(null)
  const [skills, setSkills] = useState<SkillPick[]>([])
  const [picker, setPicker] = useState(false)
  const create = useCreateAgent()
  const draft = useMutation({
    mutationFn: () => api<any>('/api/builder/agents/draft', { method: 'POST', json: { project_key: project, text } }),
    onSuccess: (r) => { setD(r.draft); setSkills((r.draft.skills || []).map((ref: string) => ({ ref, name: r.skill_names?.[ref] || ref.split('.').pop() }))) },
  })
  const step = !d ? 0 : (d.needs?.length ? 2 : 1)
  const save = () => create.mutate({ body: { project_key: project, template_id: d.template_id, name: d.name || slugOf(d.display_name), display_name: d.display_name,
    description: d.description, prompt: d.instructions, skills: skills.map((s) => s.ref), authoring_mode: 'nocode' } })
  return (
    <>
      <Steps steps={STEPS} cur={create.isPending ? 3 : step} />
      <Card>
        <Field label="어떤 일을 맡길까요?">
          <textarea className="textarea" rows={5} value={text} onChange={(e) => setText(e.target.value)} disabled={draft.isPending}
            placeholder="누가, 어떤 질문을 하면, 무엇을 근거로 어떻게 답해야 하는지 적어 주세요" />
        </Field>
        <div className="small muted mb8">예시를 누르면 입력칸에 채워집니다</div>
        <div className="chips mb16">{TALK_EXAMPLES.map((e) => <button type="button" key={e} className="chip sm" onClick={() => setText(e)}>{e}</button>)}</div>
        <ProjectField value={project} onChange={setProject} />
        <SaveBar hint={!project || text.trim().length < 4 ? '설명과 과제를 채우면 열립니다' : undefined}>
          <Button variant={d ? 'secondary' : 'primary'} icon="wand" disabled={!project || text.trim().length < 4 || draft.isPending} onClick={() => draft.mutate()}>
            {draft.isPending ? '초안 만드는 중…' : d ? '초안 다시 만들기' : '초안 만들기'}</Button>
        </SaveBar>
        {draft.isPending && <Loading rows={2} />}
        {draft.error && <><ErrorState error={draft.error} onRetry={() => draft.mutate()} />
          <div className="small mt8">입력한 설명은 그대로 남아 있습니다. 다시 시도하거나 <a className="link" href="?tab=form">폼으로</a> 만드세요.</div></>}
      </Card>
      {d && (
        <Card className="mt16">
          <h3 className="mb8">② 초안 검토</h3>
          <Field label="에이전트 이름"><input className="input" value={d.display_name} onChange={(e) => setD({ ...d, display_name: e.target.value })} /></Field>
          <Field label="지침" hint="구성 탭에서 더 고칠 수 있습니다"><textarea className="textarea" rows={6} value={d.instructions} onChange={(e) => setD({ ...d, instructions: e.target.value })} /></Field>
          <Field label="추천 스킬">
            <div className="row">
              {skills.length ? <SkillChips value={skills} onRemove={(ref) => setSkills(skills.filter((s) => s.ref !== ref))} /> : <span className="small muted">추천 스킬이 없습니다 — 스킬 없이 시작해도 됩니다</span>}
              <Button size="sm" onClick={() => setPicker(true)}>스킬 고르기</Button>
            </div>
          </Field>
          {(d.needs || []).length > 0 && (
            <Field label="③ 채울 데이터 자리" hint="저장 후 구성 탭의 데이터 · 지식 칸에서 붙입니다">
              <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>{d.needs.map((n: string) => <li key={n}>{n}</li>)}</ul>
            </Field>
          )}
          <ErrorState error={create.error} />
          <SaveBar><Button variant="primary" disabled={!d.display_name.trim() || !d.instructions.trim() || create.isPending} onClick={save}>{create.isPending ? '저장하는 중…' : '저장하고 구성 열기'}</Button></SaveBar>
          {picker && <SkillPicker projectKey={project} instruction={d.instructions} value={skills} onClose={() => setPicker(false)} onApply={(v) => { setSkills(v); setPicker(false) }} />}
        </Card>
      )}
    </>
  )
}

function TemplateTab({ project, setProject }: P) {
  const [sp] = useSearchParams()
  const t = useTemplates()
  const [pick, setPick] = useState(sp.get('tpl') || '')
  const [display, setDisplay] = useState('')
  const [fw, setFw] = useState<'nocode' | 'code'>('nocode')
  const create = useCreateAgent()
  const items = (t.data?.items || []).filter((x) => x.kind !== 'code')
  const tpl = (t.data?.items || []).find((x) => x.id === pick)
  useEffect(() => { if (tpl?.kind === 'code') setFw('code') }, [tpl?.kind])
  return (
    <>
      <Steps steps={STEPS} cur={tpl ? (display.trim() ? 3 : 1) : 0} />
      <Card>
        <h3 className="mb8">① 업무 유형</h3>
        {t.isLoading && <Loading rows={2} />}
        {t.error && <ErrorState error={t.error} onRetry={() => t.refetch()} />}
        {t.data && items.length === 0 && <EmptyState title="쓸 수 있는 템플릿이 없습니다">관리자에게 표준 템플릿 등록을 요청하세요.</EmptyState>}
        <div className="grid g3">
          {items.map((x) => (
            <button type="button" key={x.id} className={`card kind-card ${pick === x.id ? 'on' : ''}`} onClick={() => setPick(pick === x.id ? '' : x.id)} aria-pressed={pick === x.id}>
              <span className="kt">{x.name}</span><span className="kd">{x.description}</span>
              {x.example_questions?.[0] && <span className="kx">예: {x.example_questions[0]}</span>}
            </button>
          ))}
        </div>
        <h3 className="mt16 mb8">② 만드는 방식</h3>
        <div className="seg mb16">
          <button type="button" className={fw === 'nocode' ? 'on' : ''} onClick={() => setFw('nocode')}>노코드 (공용 실행 서버)</button>
          <button type="button" className={fw === 'code' ? 'on' : ''} onClick={() => setFw('code')}>코드 프레임워크 (Agent Bricks CLI)</button>
        </div>
        {fw === 'nocode' && (
          <>
            <ProjectField value={project} onChange={setProject} />
            <Field label="에이전트 이름"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder={tpl ? `예: ${tpl.name}` : '템플릿을 먼저 고르세요'} /></Field>
            <ErrorState error={create.error} />
            <SaveBar hint={!tpl ? '업무 유형을 하나 고르세요' : !project ? '과제를 고르세요' : undefined}>
              <Button variant="primary" disabled={!project || !tpl || create.isPending} onClick={() => create.mutate({ body: {
                project_key: project, template_id: tpl!.id, name: slugOf(display || tpl!.id), display_name: (display || tpl!.name).trim(), authoring_mode: 'nocode' } })}>
                {create.isPending ? '만드는 중…' : '이 템플릿으로 시작'}</Button>
            </SaveBar>
          </>
        )}
        {fw === 'code' && <ScaffoldForm project={project} setProject={setProject} templateId={pick || null} defaultDisplay={tpl?.name} />}
      </Card>
    </>
  )
}

function FormTab({ project, setProject }: P) {
  const [display, setDisplay] = useState('')
  const [desc, setDesc] = useState('')
  const [prompt, setPrompt] = useState('')
  const [skills, setSkills] = useState<SkillPick[]>([])
  const [picker, setPicker] = useState(false)
  const t = useTemplates()
  const [tpl, setTpl] = useState('business-data-assistant')
  const create = useCreateAgent()
  const ok = project && display.trim() && prompt.trim()
  return (
    <>
      <Steps steps={STEPS} cur={ok ? 3 : display || prompt ? 1 : 0} />
      <Card>
        <ProjectField value={project} onChange={setProject} />
        <div className="grid g2">
          <Field label="에이전트 이름"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예: 안전 규정 도우미" /></Field>
          <Field label="출발 모양" hint="도구 · 안전 규칙의 기본값을 정합니다">
            <select className="select" value={tpl} onChange={(e) => setTpl(e.target.value)}>
              {(t.data?.items || []).filter((x) => x.kind !== 'code').map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </select>
          </Field>
        </div>
        <Field label="한 줄 설명"><input className="input" value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="허브 카드에 보이는 설명" /></Field>
        <Field label="지침"><textarea className="textarea" rows={6} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="역할 · 답하는 방식 · 하지 말 것" /></Field>
        <Field label="스킬">
          <div className="row">
            {skills.length > 0 && <SkillChips value={skills} onRemove={(ref) => setSkills(skills.filter((s) => s.ref !== ref))} />}
            <Button size="sm" disabled={!project} onClick={() => setPicker(true)}>{skills.length ? '스킬 바꾸기' : '스킬 고르기 — 추천 · 묶음 · 검색'}</Button>
          </div>
        </Field>
        <Note tone="info">데이터 · 지식 · 도구는 저장 후 구성 탭에서 붙입니다 — 구성 탭과 같은 부품을 씁니다.</Note>
        <ErrorState error={create.error} />
        <SaveBar hint={!ok ? '과제 · 이름 · 지침을 채우면 열립니다' : undefined}>
          <Button variant="primary" disabled={!ok || create.isPending} onClick={() => create.mutate({ body: {
            project_key: project, template_id: tpl, name: slugOf(display), display_name: display.trim(), description: desc.trim(), prompt: prompt.trim(),
            skills: skills.map((s) => s.ref), authoring_mode: 'nocode' } })}>{create.isPending ? '저장하는 중…' : '저장하고 구성 열기'}</Button>
        </SaveBar>
        {picker && <SkillPicker projectKey={project} instruction={prompt} value={skills} onClose={() => setPicker(false)} onApply={(v) => { setSkills(v); setPicker(false) }} />}
      </Card>
    </>
  )
}
