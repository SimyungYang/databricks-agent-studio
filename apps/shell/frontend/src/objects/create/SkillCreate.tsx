// 스킬로 만들기 (competitive-gap 6.3) — 짧은 지시문 + 고정 스킬 + 실행 중 자동 찾기 + 실행 틀.
// 스킬 원본 = UC Skills(Skills MCP), 실행 틀 = 공용 실행 서버 또는 코딩 에이전트 하네스(Omnigent, Beta 관리자 승인).
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import { Button, Card, Details, ErrorState, Field, Note, SkillChips, SkillPicker, Toggle, type SkillPick } from '../../shared/kit'
import { useMenuSettings } from '../../shell/menuApi'
import { CreateHead, Guard, PreviewEmpty, ProjectField, SaveBar, Steps, defaultProject, patchDraft, slugOf, useCreateAgent, useMyBuildProjects, useTemplates } from './common'

const STEPS = ['지시문', '스킬 고르기', '자동 찾기', '실행 틀', '저장']

export function SkillCreatePage() {
  return <Guard item="skill"><SkillCreate /></Guard>
}

function SkillCreate() {
  const [sp] = useSearchParams()
  const projects = useMyBuildProjects()
  const [project, setProject] = useState(() => defaultProject(projects, sp.get('project')))
  const [instr, setInstr] = useState(sp.get('text') || '')
  const [display, setDisplay] = useState('')
  const [skills, setSkills] = useState<SkillPick[]>([])
  const [auto, setAuto] = useState(false)
  const [max, setMax] = useState<1 | 2 | 3 | 5>(3)
  const [frame, setFrame] = useState<'shared' | 'omnigent'>('shared')
  const [picker, setPicker] = useState(false)
  const create = useCreateAgent()
  const t = useTemplates()
  const menu = useMenuSettings()
  const fws = useQuery({ queryKey: ['builder', 'frameworks'], queryFn: () => api<any>('/api/builder/frameworks'), staleTime: 300_000 })
  const certified = useQuery({ queryKey: ['skills', 'catalog', project], enabled: !!project, queryFn: () => api<any>(`/api/skills/catalog?project=${encodeURIComponent(project)}`), retry: 0 })
  const omni = (fws.data?.items || []).find((f: any) => f.id === 'omnigent')
  const omniOn = !!omni && menu.data?.platform?.config.features?.['coding-harness'] !== false
  const tpl = (t.data?.items || []).find((x) => x.id === sp.get('tpl'))
  useEffect(() => {
    if (!tpl) return
    if (!instr && tpl.default_prompt) setInstr(tpl.default_prompt)
    if (!skills.length && tpl.default_skills?.length) setSkills(tpl.default_skills.map((ref) => ({ ref, name: ref.split('.').pop() || ref })))
    if (!display) setDisplay(tpl.name)
  }, [tpl?.id]) // eslint-disable-line
  const noCertified = certified.data && Array.isArray(certified.data.items) && certified.data.items.length === 0
  const cur = !instr.trim() ? 0 : !skills.length ? 1 : 3
  const ok = project && instr.trim() && display.trim()
  const save = () => create.mutate({
    body: { project_key: project, template_id: tpl?.id || 'business-data-assistant', name: slugOf(display), display_name: display.trim(), prompt: instr.trim(),
      skills: skills.map((s) => s.ref), authoring_mode: 'skill', location: frame === 'omnigent' ? 'omnigent' : 'shared' },
    after: auto && frame === 'shared' ? (a) => patchDraft(a, (spec) => {
      spec.spec.skills_auto_discover = { enabled: true, scope: ['project', 'standard'], certified_only: true, risk_max: 'read', max_loads: max }
    }) : undefined,
  })
  return (
    <div className="page wide create">
      <CreateHead title="스킬로 만들기" sub="짧은 지시문에 업무 요령(스킬)을 묶어 에이전트를 만듭니다. 실행 틀은 그대로, 스킬만 바꿔 여러 에이전트를 만들 수 있습니다." mode="skill" />
      <Steps steps={STEPS} cur={create.isPending ? 4 : cur} />
      <div className="create-grid">
        <div>
          <Card>
            <ProjectField value={project} onChange={setProject} />
            <Field label="① 짧은 지시문" hint="역할과 답하는 방식을 두세 문장으로. 업무 요령은 스킬이 맡습니다.">
              <textarea className="textarea" rows={3} value={instr} onChange={(e) => setInstr(e.target.value)} placeholder="예: 사내 규정 질문에 답하는 비서. 답은 3문장 이내, 조항 번호를 꼭 붙인다." />
            </Field>
            <Field label="② 고정 스킬" hint="지시문을 읽고 맞는 스킬을 추천합니다(인증 배지 · 사용처 수). 위에 있을수록 먼저 씁니다.">
              <div className="row">
                {skills.length > 0 && <SkillChips value={skills} onRemove={(ref) => setSkills(skills.filter((s) => s.ref !== ref))} />}
                <Button size="sm" disabled={!project} onClick={() => setPicker(true)}>{skills.length ? '스킬 바꾸기' : '스킬 고르기 — 추천 · 묶음 · 검색'}</Button>
              </div>
            </Field>
            {noCertified && <Note tone="warn" actions={<Link className="btn sm" to="/skills/new">스킬 먼저 만들기</Link>}>이 과제에서 쓸 수 있는 인증된 스킬이 아직 없습니다.</Note>}
            <Field label="③ 실행 중 자동 찾기" hint="고르지 않은 스킬도 질문에 맞으면 내 과제 · 표준 중 인증된 조회 스킬을 찾아 씁니다.">
              <div className="row">
                <Toggle on={auto && frame === 'shared'} disabled={frame !== 'shared'} onChange={setAuto} label="자동 찾기" />
                <span className="small">{auto && frame === 'shared' ? '켬' : '끔'}</span>
                {auto && frame === 'shared' && (
                  <select className="select" style={{ width: 150 }} value={max} onChange={(e) => setMax(Number(e.target.value) as 1 | 2 | 3 | 5)} aria-label="한 답에 최대">
                    {[1, 2, 3, 5].map((n) => <option key={n} value={n}>한 답에 최대 {n}개</option>)}
                  </select>
                )}
              </div>
            </Field>
            <Field label="④ 실행 틀">
              <div className="grid g2">
                <button type="button" className={`card kind-card ${frame === 'shared' ? 'on' : ''}`} aria-pressed={frame === 'shared'} onClick={() => setFrame('shared')}>
                  <span className="kt">공용 실행 서버 (기본)</span><span className="kd">데이터 · 문서 도구와 함께. 기록 · 승인 · 품질이 다른 에이전트와 같음</span>
                </button>
                {omniOn && (
                  <button type="button" className={`card kind-card ${frame === 'omnigent' ? 'on' : ''}`} aria-pressed={frame === 'omnigent'} onClick={() => setFrame('omnigent')}>
                    <span className="kt">{omni.label} (Beta)</span><span className="kd">{omni.pros}. {omni.cons}</span>
                  </button>
                )}
              </div>
            </Field>
            <Field label="에이전트 이름"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예: 안전 규정 도우미" /></Field>
            <ErrorState error={create.error} />
            <SaveBar hint={!ok ? '과제 · 지시문 · 이름을 채우면 열립니다' : undefined}>
              <Button variant="primary" disabled={!ok || create.isPending} onClick={save}>{create.isPending ? '저장하는 중…' : '저장하고 구성 열기'}</Button>
            </SaveBar>
          </Card>
          <Details rows={[['스킬 원본', 'UC Skills + Skills MCP'], ['자동 찾기', 'Spec skills_auto_discover (인증 · 조회 스킬만)'], ['코딩 하네스', 'Omnigent 세션 API · 관리자 승인 Beta']]} />
        </div>
        <PreviewEmpty />
      </div>
      {picker && <SkillPicker projectKey={project} instruction={instr} value={skills} onClose={() => setPicker(false)} onApply={(v) => { setSkills(v); setPicker(false) }} />}
    </div>
  )
}
