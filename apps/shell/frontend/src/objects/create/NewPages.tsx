// 새 에이전트 (T190C, 목업 #/new · #/new/template · #/new/skill · #/new/build) — 입구 하나 + 하나의 구성 화면.
// 저장 = POST /api/builder/agents (Agent Spec → Lakebase 초안, 공개 범위 '나만') → 에이전트 상세 구성 탭(공용 런타임 미리보기).
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError, api } from '../../api/client'
import { Badge, Button, Card, Chip, Crumb, EmptyState, ErrorState, Loading, Note, SkillPicker, Toggle } from '../../shared/kit'
import { useWho } from '../../shared/role'
import {
  blankDraft, createBody, draftFromHandoff, draftFromTemplate, leafOf, clearHandoff, missing, modelKey, peekHandoff, readReturn, returnUrl, saveHandoff,
  sectionsFor, SECTIONS, specParts, splitProjects, RETURN_KEY, type DataPick, type Handoff, type NewDraft, type ReturnTo, type TemplateLite, type ToolPick,
} from './draft'
import { AiFill, ExampleBar, LangChips, RunModeLine, type FillCtx } from './ai'
import { DataPickModal, ModelLine, ToolPickModal, useServices } from './pickers'

export const EXAMPLES = ['직원이 경비 처리 기준을 물으면 경비 규정에서 근거 조항을 찾아 답해 줘',
  '영업 사원이 채널별 판매 실적과 목표 달성률을 물으면 판매 실적 표에서 답해 줘',
  '들어온 고객 문의를 유형 · 심각도로 나누고 담당 부서와 답변 초안을 제안해 줘']

function useBuilderProjects() {
  const who = useWho()
  const { mine, others } = splitProjects(who.me?.projects || [], (k) => who.pjRole(k), who.isAdmin)
  return { who, mine, others, projects: [...mine, ...others] }
}

function useTemplates() {
  return useQuery({ queryKey: ['builder', 'templates'], queryFn: () => api<{ items: TemplateLite[] }>('/api/builder/templates'), staleTime: 300_000 })
}

function ProjectSelect({ value, onChange }: { value?: string; onChange: (k: string) => void }) {
  const { who, mine, others } = useBuilderProjects()
  return (
    <label className="row small" style={{ gap: 6 }}>
      <span className="muted">과제</span>
      <select className="select" style={{ width: 230 }} value={value || ''} onChange={(e) => onChange(e.target.value)} aria-label="과제">
        <option value="">과제 고르기</option>
        {others.length > 0 ? <>
          <optgroup label="내 과제">{mine.map((p) => <option key={p.key} value={p.key}>{p.name} · {who.pjRoleLabel(p.key)}</option>)}</optgroup>
          <optgroup label="다른 과제 (관리자)">{others.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</optgroup>
        </> : mine.map((p) => <option key={p.key} value={p.key}>{p.name} · {who.pjRoleLabel(p.key)}</option>)}
      </select>
    </label>
  )
}

function NoProject() {
  return (
    <div className="page">
      <Crumb items={[['새 에이전트']]} />
      <h1 className="page-title mb16">무엇을 만드나요?</h1>
      <Card><EmptyState title="에이전트를 만들 수 있는 과제가 없습니다" action={<a className="btn primary" href="/projects/new">과제 등록 신청</a>}>
        과제의 만드는 사람 이상이면 만들 수 있습니다. 과제를 등록하면 팀 그룹 · 권한 · 모델 서비스가 자동으로 준비됩니다.</EmptyState></Card>
    </div>
  )
}

/** 프로젝트 기본값 — 주소 → 하나뿐이면 그것. */
function useProjectParam(): [string, (k: string) => void] {
  const [sp, setSp] = useSearchParams()
  const { mine } = useBuilderProjects()
  const cur = sp.get('project') || (mine.length === 1 ? mine[0].key : '')
  const set = (k: string) => { const n = new URLSearchParams(sp); if (k) n.set('project', k); else n.delete('project'); setSp(n, { replace: true }) }
  return [cur, set]
}

/** 새 서브에이전트로 만드는 중 (트랙 J 구성원 탭에서 옴) — 저장하면 그 대표의 구성원 · 흐름 탭으로 돌아감. */
function ReturnNote({ r }: { r: ReturnTo | null }) {
  const nav = useNavigate()
  const parent = useQuery({ queryKey: ['builder', 'agent', r?.parent], enabled: !!r?.parent, retry: 0,
    queryFn: () => api<{ agent: { display_name: string } }>(`/api/builder/agents/${r!.parent}`) })
  if (!r) return null
  return (
    <Note tone="info" actions={<Button size="xs" variant="ghost" onClick={() => { sessionStorage.removeItem(RETURN_KEY); nav(r.to) }}>그만두고 돌아가기</Button>}>
      <b>{parent.data?.agent.display_name || '대표 에이전트'}</b>의 서브에이전트로 만듭니다 — 초안을 저장하면 구성원으로 넣고 돌아갑니다.</Note>
  )
}

// ── #/new ───────────────────────────────────────────────────────────────────────
export function NewStart() {
  const nav = useNavigate()
  const { who, projects } = useBuilderProjects()
  const [project, setProject] = useProjectParam()
  const [sp0] = useSearchParams()
  const [ret] = useState(() => readReturn(sp0, sessionStorage, true))
  const [text, setText] = useState('')
  const recent = useQuery({ queryKey: ['builder', 'agents'], queryFn: () => api<{ items: any[] }>('/api/builder/agents'), enabled: who.ready })
  const draft = useMutation({
    mutationFn: () => api<any>('/api/builder/agents/draft', { method: 'POST', json: { project_key: project, text } }),
    onSuccess: (r) => {
      const d = r.draft
      saveHandoff({ from: 'describe', project_key: project, template_id: d.template_id, display_name: d.display_name,
        instructions: d.instructions, skills: (d.skills || []).map((ref: string) => ({ ref, name: r.skill_names?.[ref] })), questions: d.example_questions })
      nav(`/new/build?from=describe&project=${project}${d.template_id ? `&tpl=${d.template_id}` : ''}`)
    },
  })
  if (who.ready && projects.length === 0) return <NoProject />
  const q = project ? `?project=${project}` : ''
  const mine = (recent.data?.items || []).filter((a) => a.mine && a.visibility === 'me').slice(0, 3)
  return (
    <div className="page">
      <Crumb items={[['새 에이전트']]} />
      <div className="page-head"><div><h1 className="page-title">{ret ? '새 서브에이전트' : '무엇을 만드나요?'}</h1></div>
        <div className="actions"><ProjectSelect value={project} onChange={setProject} /></div></div>
      <ReturnNote r={ret} />
      <Card>
        <textarea className="textarea" rows={3} value={text} onChange={(e) => setText(e.target.value)} disabled={draft.isPending}
          placeholder={`예) ${EXAMPLES[0]}`} aria-label="하는 일" />
        <div className="between mt8">
          <div className="chips">{EXAMPLES.slice(1).map((e) => <button type="button" key={e} className="chip sm" onClick={() => setText(e)}>{e}</button>)}</div>
          <Button variant="primary" disabled={!project || text.trim().length < 4 || draft.isPending} onClick={() => draft.mutate()}>
            {draft.isPending ? '초안 만드는 중…' : '만들기'}</Button>
        </div>
        {!project && <div className="xsmall muted mt8">과제를 고르면 그 과제의 모델 서비스가 지침 · 스킬 · 템플릿 초안을 씁니다.</div>}
        <ErrorState error={draft.error} compact />
      </Card>
      <div className="grid g2 mt16">
        <button type="button" className="card kind-card" onClick={() => nav(`/new/template${q}`)}>
          <span className="kt">템플릿으로 만들기</span><span className="kd">자주 쓰는 모양에서 출발합니다.</span></button>
        <button type="button" className="card kind-card" onClick={() => nav(`/new/skill${q}`)}>
          <span className="kt">스킬로 만들기</span><span className="kd">업무 요령(스킬)을 고르고 짧은 지침을 씁니다.</span></button>
      </div>
      <div className="small mt12"><a className="link" href={`/new/build${q}`} onClick={(e) => { e.preventDefault(); nav(`/new/build${q}`) }}>빈 상태로 만들기</a>
        {' · '}<a className="link" href="/new/code" onClick={(e) => { e.preventDefault(); nav('/new/code') }}>코드로 만들기</a></div>
      {mine.length > 0 && <div className="small muted mt12">이어서 만들기: {mine.map((a, i) => (
        <span key={a.id}>{i > 0 && ' · '}<a className="link strong" href={`/agents/${a.id}/build`} onClick={(e) => { e.preventDefault(); nav(`/agents/${a.id}/build`) }}>{a.display_name} · 초안</a></span>))}</div>}
    </div>
  )
}

// ── #/new/template ──────────────────────────────────────────────────────────────
const CAT: Record<string, string> = { docs: '문서', data: '데이터', action: '업무 처리', routing: '분류 · 배정', research: '조사', dev: '개발' }

export function NewTemplate() {
  const nav = useNavigate()
  const [project, setProject] = useProjectParam()
  const t = useTemplates()
  const [q, setQ] = useState('')
  const [cat, setCat] = useState('')
  const items = (t.data?.items || []).filter((x) => !x.kind || x.kind === 'spec')  // 코드 · 옮긴 코드 틀은 다른 입구
  const cats = [...new Set(items.map((x) => x.category).filter(Boolean))] as string[]
  const shown = items.filter((x) => (!cat || x.category === cat) && (!q || `${x.name} ${x.description} ${x.parts}`.toLowerCase().includes(q.toLowerCase())))
  const admin = shown.filter((x) => x.source && x.source !== 'app-seed')
  const base = shown.filter((x) => !x.source || x.source === 'app-seed')
  const open = (x: TemplateLite) => nav(`/new/build?tpl=${x.id}${project ? `&project=${project}` : ''}`)
  const grid = (list: TemplateLite[]) => (
    <div className="grid g3">{list.map((x) => (
      <button type="button" key={x.id} className="card kind-card" onClick={() => open(x)} aria-label={x.name}>
        <span className="kt">{x.name}{x.certified && <Badge tone="ok">인증</Badge>}</span>
        <span className="kd">{x.description}</span>
        {x.parts && <ul className="small" style={{ margin: '6px 0 0', paddingLeft: 18 }}>{x.parts.split(' · ').slice(0, 3).map((p) => <li key={p}>{p}</li>)}</ul>}
        {x.example_questions?.[0] && <span className="kx">예시 {x.example_questions[0]}</span>}
      </button>
    ))}</div>
  )
  return (
    <div className="page">
      <Crumb items={[['새 에이전트', '/new'], ['템플릿으로 만들기']]} />
      <div className="page-head"><div><h1 className="page-title">템플릿 고르기</h1><p className="page-sub">하는 일(기능)로 고르고, 업무 내용은 구성 화면에서 채웁니다</p></div>
        <div className="actions"><ProjectSelect value={project} onChange={setProject} /></div></div>
      <div className="row mb12">
        <input className="input" style={{ width: 280 }} placeholder="템플릿 이름 · 하는 일로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="chips"><Chip size="sm" on={!cat} onClick={() => setCat('')}>전체</Chip>
          {cats.map((c) => <Chip key={c} size="sm" on={cat === c} onClick={() => setCat(cat === c ? '' : c)}>{CAT[c] || c}</Chip>)}</div>
      </div>
      {t.isLoading && <Loading rows={3} />}
      <ErrorState error={t.error} onRetry={() => t.refetch()} />
      {t.data && shown.length === 0 && <Card><EmptyState title="맞는 템플릿이 없습니다" action={<Button onClick={() => { setQ(''); setCat('') }}>필터 지우기</Button>} /></Card>}
      {admin.length > 0 && <><div className="section-title">관리자 템플릿</div>{grid(admin)}</>}
      {base.length > 0 && <><div className="section-title mt16">자주 쓰는 템플릿</div>{grid(base)}</>}
      <div className="small mt16"><a className="link" href="/new/code" onClick={(e) => { e.preventDefault(); nav('/new/code') }}>코드로 시작</a>
        {' · '}<a className="link" href="/new/build" onClick={(e) => { e.preventDefault(); nav(`/new/build${project ? `?project=${project}` : ''}`) }}>템플릿 없이 빈 상태로</a></div>
    </div>
  )
}

// ── #/new/skill ─────────────────────────────────────────────────────────────────
export function NewSkill() {
  const nav = useNavigate()
  const [project, setProject] = useProjectParam()
  const [step, setStep] = useState(1)
  const [what, setWhat] = useState('')
  const [skills, setSkills] = useState<{ ref: string; name: string }[]>([])
  const [inst, setInst] = useState('')
  const [auto, setAuto] = useState(false)
  const [picker, setPicker] = useState(false)
  const next = () => {
    saveHandoff({ from: 'skill', project_key: project, instructions: inst.trim() || what.trim(), skills })
    sessionStorage.setItem('agent-studio:new-auto', auto ? '1' : '')
    nav(`/new/build?from=skill${project ? `&project=${project}` : ''}`)
  }
  const steps: [number, string][] = [[1, '스킬 고르기'], [2, '지침'], [3, '시험']]
  return (
    <div className="page">
      <Crumb items={[['새 에이전트', '/new'], ['스킬로 만들기']]} />
      <div className="page-head"><div><h1 className="page-title">스킬로 만들기</h1></div>
        <div className="actions"><ProjectSelect value={project} onChange={setProject} /></div></div>
      <div className="chips mb12">{steps.map(([n, l]) => <Chip key={n} on={step === n} onClick={() => n < 3 && setStep(n)}>{n} {l}</Chip>)}</div>
      {step === 1 && (
        <Card>
          <div className="small strong">고른 스킬 {skills.length}개 <span className="muted" style={{ fontWeight: 400 }}>— 위에 있을수록 먼저 씁니다</span></div>
          {skills.length === 0 && <div className="small muted mt8">아직 고른 스킬이 없습니다. 하는 일을 쓰면 맞는 스킬을 추천합니다.</div>}
          <ol className="small mt8">{skills.map((s) => <li key={s.ref}>{s.name} <button type="button" className="link xsmall" onClick={() => setSkills(skills.filter((x) => x.ref !== s.ref))}>빼기</button></li>)}</ol>
          <input className="input mt8" value={what} onChange={(e) => setWhat(e.target.value)} placeholder="무엇을 하는 에이전트인가요? 예) 설비 경보가 오면 점검 순서를 안내" aria-label="하는 일" />
          <div className="row mt12" style={{ justifyContent: 'space-between' }}>
            <Button disabled={!project} onClick={() => setPicker(true)}>{skills.length ? '스킬 바꾸기' : '스킬 고르기 — 추천 · 묶음 · 검색'}</Button>
            <Button variant="primary" disabled={!skills.length} onClick={() => { if (!inst) setInst(what); setStep(2) }}>다음 — 지침</Button>
          </div>
          {!project && <div className="xsmall muted mt8">과제를 먼저 고르세요 — 그 과제 스킬과 표준 스킬에서 고릅니다.</div>}
        </Card>
      )}
      {step === 2 && (
        <Card>
          <div className="small strong">짧은 지침</div>
          <div className="xsmall muted">역할과 답하는 방식을 두세 문장으로. 업무 요령은 스킬이 맡습니다.</div>
          <textarea className="textarea mt8" rows={4} value={inst} onChange={(e) => setInst(e.target.value)} placeholder="예) 사내 규정 질문에 답하는 비서. 답은 3문장 이내, 조항 번호를 꼭 붙인다." />
          <div className="between mt12">
            <div><div className="small strong">실행 중 자동 찾기</div><div className="xsmall muted">고르지 않은 스킬도 질문에 맞으면 내 과제 · 표준 중 인증된 것을 찾아 씁니다</div></div>
            <Toggle on={auto} onChange={setAuto} label="자동 찾기" />
          </div>
          <div className="row mt16" style={{ justifyContent: 'space-between' }}>
            <Button variant="ghost" onClick={() => setStep(1)}>이전</Button>
            <Button variant="primary" disabled={!inst.trim()} onClick={next}>다음 — 구성 · 시험</Button>
          </div>
        </Card>
      )}
      {picker && <SkillPicker projectKey={project} instruction={what || inst} value={skills} onClose={() => setPicker(false)}
        onApply={(v) => { setSkills(v.map((x) => ({ ref: x.ref, name: x.name }))); setPicker(false) }} />}
    </div>
  )
}

// ── #/new/build — 하나의 구성 화면 ──────────────────────────────────────────────────
function Sec({ title, sub, children, onX, aside }: { title: string; sub?: string; children: ReactNode; onX?: () => void; aside?: ReactNode }) {
  return (
    <Card className="mt12">
      <div className="between"><div><h3 style={{ margin: 0 }}>{title}</h3>{sub && <div className="xsmall muted">{sub}</div>}</div>
        <div className="row">{aside}{onX && <button type="button" className="link xsmall" onClick={onX}>빼기</button>}</div></div>
      {children}
    </Card>
  )
}

export function NewBuild() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [sp] = useSearchParams()
  const { who, projects, mine } = useBuilderProjects()
  const tpls = useTemplates()
  const tplId = sp.get('tpl') || ''
  const tpl = tpls.data?.items.find((x) => x.id === tplId) || null
  const [d, setD] = useState<NewDraft | null>(null)
  const [open, setOpen] = useState<string[]>([])
  const [modal, setModal] = useState<'skills' | 'tools' | 'data' | null>(null)
  const [ret] = useState(() => readReturn(sp))
  const [ex, setEx] = useState<string | null>(null)
  useEffect(() => {  // 초안 한 번 만들기 — 넘겨받은 것 > 템플릿 > 빈 상태
    if (d || (tplId && tpls.isLoading)) return
    const project = sp.get('project') || (mine.length === 1 ? mine[0].key : undefined)
    const h: Handoff | null = sp.get('from') ? peekHandoff() : null
    const nd = h ? draftFromHandoff(h, tpl) : tpl ? draftFromTemplate(tpl, project) : blankDraft(project)
    if (!nd.project_key) nd.project_key = project
    if (h?.from === 'skill') nd.auto_discover = !!sessionStorage.getItem('agent-studio:new-auto')
    setD(nd); setOpen(sectionsFor(tpl, nd.start))
  }, [tpls.isLoading, projects.length]) // eslint-disable-line
  const sv = useServices(d?.project_key)
  const save = useMutation({
    mutationFn: async () => {
      let service: string | null = null
      if (d!.model) service = (await api<any>(`/api/model/services/${d!.project_key}/models`, { method: 'POST', json: { model: d!.model } })).service
      const body = createBody(d!, service)
      try { return await api<any>('/api/builder/agents', { method: 'POST', json: body }) } catch (e) {
        if (e instanceof ApiError && e.code === 'AGENT_EXISTS') return api<any>('/api/builder/agents', { method: 'POST', json: { ...body, name: `${body.name.slice(0, 40)}-${Math.random().toString(36).slice(2, 6)}` } })
        throw e
      }
    },
    onSuccess: (r) => {
      clearHandoff(); qc.invalidateQueries({ queryKey: ['builder'] }); qc.invalidateQueries({ queryKey: ['create', 'services'] })
      if (ret) { sessionStorage.removeItem(RETURN_KEY); nav(returnUrl(ret, String(r.agent.id))) } else nav(`/agents/${r.agent.id}/build?made=1`)
    },
  })
  const parts = useMemo(() => (d ? specParts(d) : { tools: [], knowledge: [] }), [d])
  if (who.ready && projects.length === 0) return <NoProject />
  if (!d) return <div className="page"><Loading rows={4} /></div>
  const set = (p: Partial<NewDraft>) => setD({ ...d, ...p })
  const lack = missing(d)
  const title = tpl ? `${tpl.name}` : d.start === 'skill' ? '스킬로 만들기' : d.start === 'playground' ? '설명으로 만든 초안' : '빈 상태로 만들기'
  const hidden = SECTIONS.filter(([k]) => !open.includes(k))
  const slots = (tpl?.data_slots || []).filter((s) => s.kind === 'genie' || s.kind === 'search')
  const crumb: [string, string?][] = [['새 에이전트', '/new'], ...(tpl ? [['템플릿', '/new/template'] as [string, string]] : []), [title]]
  const fctx: FillCtx = { project_key: d.project_key, name: d.display_name, instructions: d.instructions, template: tpl ? `${tpl.name} — ${tpl.description || ''}` : '',
    data: d.data.map((x) => x.label), tools: d.tools.map((t) => t.label), skills: d.skills.map((s) => s.name) }
  return (
    <div className="page wide">
      <Crumb items={crumb} />
      <div className="page-head">
        <div><h1 className="page-title">{title}</h1>
          <p className="page-sub">{tpl ? <>템플릿 · {tpl.name} · <a className="link" href="/new/template" onClick={(e) => { e.preventDefault(); nav(`/new/template${d.project_key ? `?project=${d.project_key}` : ''}`) }}>템플릿 바꾸기</a></> : '고른 방식에 맞는 절만 펼쳤습니다'}</p></div>
        <div className="actions">
          <input className="input" style={{ width: 220 }} placeholder="에이전트 이름" value={d.display_name} onChange={(e) => set({ display_name: e.target.value })} aria-label="에이전트 이름" />
          <ProjectSelect value={d.project_key} onChange={(k) => set({ project_key: k || undefined, model: null, tools: [], data: [] })} />
          <Button variant="primary" disabled={lack.length > 0 || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장하는 중…' : '초안 저장'}</Button>
        </div>
      </div>
      {lack.length > 0 && <div className="xsmall muted" style={{ textAlign: 'right' }}>저장하려면 {lack.join(' · ')}을 채우세요 · 초안은 나만 봅니다</div>}
      <ErrorState error={save.error} />
      <ReturnNote r={ret} />
      {tpl && sp.get('from') !== 'describe' && sp.get('from') !== 'playground' && <ExampleBar ctx={fctx} tplId={tpl.id} picked={ex}
        onPick={(e) => {
          setEx(e?.name || null)
          if (e) set({ display_name: d.display_name || e.name, instructions: e.instructions, questions: e.questions.length ? e.questions.slice(0, 5) : d.questions })
          else set({ instructions: tpl.default_prompt || '', questions: (tpl.example_questions || []).slice(0, 5) })
          if (e?.questions.length && !open.includes('questions')) setOpen([...open, 'questions'])
        }} />}
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.6fr) minmax(0, 1fr)', gap: 18, alignItems: 'start' }}>
        <div>
          {open.includes('instructions') && <Sec title="지침" sub="무엇을 · 어떤 근거로 · 어떻게 답할지"
            aside={<AiFill field="instructions" ctx={fctx} onFill={(v) => v.text && set({ instructions: v.text })} />}>
            <textarea className="textarea mt8" rows={7} value={d.instructions} onChange={(e) => set({ instructions: e.target.value })}
              placeholder="예) 작업자가 설비 경보를 물으면 정비 매뉴얼에서 점검 순서를 찾아 답한다" aria-label="지침" />
            <div className="between mt12"><span className="small strong">소개 <span className="muted" style={{ fontWeight: 400 }}>— 허브 카드 · 목록에 보이는 한두 문장</span></span>
              <AiFill field="intro" ctx={fctx} onFill={(v) => v.text && set({ description: v.text })} /></div>
            <input className="input mt8" value={d.description || ''} maxLength={300} onChange={(e) => set({ description: e.target.value })}
              placeholder="예) 휴가 · 출장 · 복리후생 규정을 물으면 근거 조항과 함께 3문장 안에 답합니다" aria-label="소개" />
            <LangChips value={d.language} onChange={(v) => set({ language: v })} /></Sec>}
          {open.includes('model') && <Sec title="모델" sub="과제의 모델 서비스(Unity AI Gateway)로 부릅니다">
            <ModelLine project={d.project_key} model={d.model} onPick={(m) => set({ model: m })} /></Sec>}
          {open.includes('skills') && <Sec title="스킬" sub="업무 요령 — 위에 있을수록 먼저 씁니다" onX={() => { set({ skills: [] }); setOpen(open.filter((k) => k !== 'skills')) }}
            aside={<Button size="xs" disabled={!d.project_key} onClick={() => setModal('skills')}>고르기 · 바꾸기</Button>}>
            {d.skills.length === 0 ? <div className="small muted mt8">고른 스킬이 없습니다</div>
              : <ol className="small mt8">{d.skills.map((s) => <li key={s.ref}>{s.name}</li>)}</ol>}
            <div className="between mt8"><span className="xsmall muted">실행 중 자동 찾기 — 인증된 과제 · 표준 스킬을 질문에 맞게 찾아 씀</span>
              <Toggle on={!!d.auto_discover} onChange={(v) => set({ auto_discover: v })} label="자동 찾기" /></div>
          </Sec>}
          {open.includes('data') && <Sec title="데이터" sub={slots.length ? slots.map((s) => `${s.label}${s.required ? ' (필수)' : ''}`).join(' · ') : '문서 검색 · 데이터 질문'}
            onX={() => { set({ data: [] }); setOpen(open.filter((k) => k !== 'data')) }}
            aside={<Button size="xs" disabled={!d.project_key} onClick={() => setModal('data')}>데이터 더하기</Button>}>
            {d.data.length === 0 ? <div className="small muted mt8">아직 고른 데이터가 없습니다 — 문서 · 표는 질문한 사람 권한으로 읽습니다</div>
              : d.data.map((x) => <div key={x.ref} className="between small mt8"><span>{x.label} <span className="muted">· {x.kind === 'genie' ? '데이터 질문' : '문서 검색'}</span></span>
                <button type="button" className="link xsmall" onClick={() => set({ data: d.data.filter((y) => y.ref !== x.ref) })}>떼기</button></div>)}
          </Sec>}
          {open.includes('tools') && <Sec title="도구" sub={tpl?.tools?.length ? `템플릿 도구 ${tpl.tools.join(' · ')} 포함` : '사내 시스템 · MCP · UC 함수'}
            onX={() => { set({ tools: [] }); setOpen(open.filter((k) => k !== 'tools')) }}
            aside={<Button size="xs" disabled={!d.project_key} onClick={() => setModal('tools')}>도구 더하기</Button>}>
            {d.tools.length === 0 ? <div className="small muted mt8">더한 도구가 없습니다</div>
              : d.tools.map((t) => <div key={t.id} className="between small mt8"><span>{t.label} <span className="muted">· {t.risk === 'read' ? '조회' : '실행 전 확인'}</span></span>
                <button type="button" className="link xsmall" onClick={() => set({ tools: d.tools.filter((y) => y.id !== t.id) })}>떼기</button></div>)}
          </Sec>}
          {open.includes('questions') && <Sec title="시험 질문" sub="미리보기 대화의 예시 · 허브 예시 질문 · 첫 품질 평가에 씁니다" onX={() => setOpen(open.filter((k) => k !== 'questions'))}
            aside={<AiFill field="questions" ctx={fctx} onFill={(v) => v.questions?.length && set({ questions: v.questions.slice(0, 5) })} />}>
            {d.questions.map((q, i) => <input key={i} className="input mt8" value={q} onChange={(e) => set({ questions: d.questions.map((x, j) => (j === i ? e.target.value : x)) })} />)}
            {d.questions.length < 5 && <button type="button" className="link small mt8" onClick={() => set({ questions: [...d.questions, ''] })}>질문 더하기</button>}
          </Sec>}
          {open.includes('run') && <Sec title="실행 방식" sub="대화형 — 질문 하나에 답하면 끝" onX={() => setOpen(open.filter((k) => k !== 'run'))}><RunModeLine /></Sec>}
          {hidden.length > 0 && <Card className="mt12"><div className="between"><span className="small strong">더 추가하기</span>
            <div className="chips">{hidden.map(([k, l]) => <Chip key={k} size="sm" onClick={() => setOpen([...open, k])}>{l}</Chip>)}</div></div></Card>}
        </div>
        <div className="panel" style={{ position: 'sticky', top: 12 }}>
          <div className="panel-head">미리보기<span className="r xsmall muted">초안 · 공용 미리보기 앱</span></div>
          <div className="panel-body">
            {d.questions.filter(Boolean).slice(0, 3).map((q) => <div key={q} className="card pad small mt8" style={{ marginLeft: 40 }}>{q}</div>)}
            <Note tone="info">초안을 저장하면 이 자리에서 바로 대화합니다 — 질문한 사람 권한으로 답하고, 대화마다 트레이스가 남습니다.</Note>
            <div className="xsmall muted mt8">저장 뒤 구성: 지침 {d.instructions.trim() ? '있음' : '없음'} · 스킬 {d.skills.length} · 데이터 {parts.knowledge.length + d.data.filter((x) => x.kind === 'genie').length} · 도구 {d.tools.length}
              {sv.data && d.project_key && <> · 모델 서비스 {sv.data.schema.split('.').pop()}.{d.model && d.model !== sv.data.base_model ? modelKey(d.model) : 'llm'}</>}</div>
          </div>
        </div>
      </div>
      {modal === 'skills' && <SkillPicker projectKey={d.project_key} instruction={d.instructions} value={d.skills.map((s) => ({ ref: s.ref, name: s.name || leafOf(s.ref) }))}
        onClose={() => setModal(null)} onApply={(v) => { set({ skills: v.map((x) => ({ ref: x.ref, name: x.name })) }); setModal(null) }} />}
      {modal === 'tools' && d.project_key && <ToolPickModal project={d.project_key} taken={d.tools.map((t) => t.id)} onClose={() => setModal(null)}
        onAdd={(t: ToolPick) => set({ tools: [...d.tools, t] })} />}
      {modal === 'data' && d.project_key && <DataPickModal project={d.project_key} taken={d.data.map((x) => x.ref)} onClose={() => setModal(null)}
        onAdd={(x: DataPick) => set({ data: [...d.data, x] })} />}
    </div>
  )
}
