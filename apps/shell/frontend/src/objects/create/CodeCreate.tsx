// 코드 프레임워크 (competitive-gap 6.4) — Agent Bricks CLI 프로젝트: 새 프로젝트 · 기존 코드 가져오기 · 노코드에서 내보내기.
// 뒤에서: 스캐폴드 Job(Lakeflow Jobs 서버리스 + Agent Bricks CLI) → zip · Git 폴더 · 바로 배포(전용 실행 서버 앱) → 허브 자동 연결.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Loading, Note, StatusBadge, Toggle } from '../../shared/kit'
import { CreateHead, Guard, ProjectField, SaveBar, codeName, defaultProject, useMyBuildProjects } from './common'

type Tab = 'new' | 'import' | 'export'
const TABS: [Tab, string][] = [['new', '새 프로젝트'], ['import', '기존 코드 가져오기'], ['export', '노코드에서 내보내기']]

export function CodeCreatePage() {
  return <Guard item="code"><CodeCreate /></Guard>
}

function CodeCreate() {
  const [sp, setSp] = useSearchParams()
  const tab = (sp.get('tab') as Tab) || 'new'
  const projects = useMyBuildProjects()
  const [project, setProject] = useState(() => defaultProject(projects, sp.get('project')))
  const setTab = (t: Tab) => { const n = new URLSearchParams(sp); n.set('tab', t); setSp(n, { replace: true }) }
  return (
    <div className="page wide create">
      <CreateHead title="코드 프레임워크" sub="코드 프로젝트를 만들어 드리고, 허브 · 실행 기록 · 품질에 자동으로 연결합니다." mode="code" />
      <div className="tabs mb16" role="tablist">
        {TABS.map(([id, label]) => <button type="button" role="tab" key={id} aria-selected={tab === id} className={`tab ${tab === id ? 'on' : ''}`} onClick={() => setTab(id)}>{label}</button>)}
      </div>
      <div className="create-grid">
        <div>
          {tab === 'new' && <Card><ScaffoldForm project={project} setProject={setProject} templateId={sp.get('tpl')} /></Card>}
          {tab === 'import' && <ImportForm project={project} setProject={setProject} />}
          {tab === 'export' && <ExportForm project={project} setProject={setProject} />}
          <Details rows={[['만드는 곳', '서버리스 Job 에서 Agent Bricks CLI (Beta)'], ['결과 앱', '전용 실행 서버 앱 agent-bricks-<이름>'], ['API', 'GET /api/builder/frameworks · POST /api/builder/agents/scaffold']]} />
        </div>
        <Card className="create-preview">
          <h3>로컬에서 이어 짜기</h3>
          <div className="small muted mb8">프로젝트를 만든 뒤 쓸 명령입니다</div>
          <pre className="code-block">{'agentbricks dev\nagentbricks deploy'}</pre>
          <div className="small muted mt8">Git 폴더에서 Genie Code 로 열기 · 배포 상태 보기 · 기록 실험 열기</div>
          <Note tone="info">배포하면 허브 등록 · 실행 기록 · 피드백 · 품질 탭이 자동으로 붙습니다.</Note>
        </Card>
      </div>
    </div>
  )
}

interface Fw { items: any[]; options: { server: any[]; chat_app: any; tools: any[]; platform: any[]; destinations: any[] }; cli: { name: string; version: string } }

/** 새 코드 프로젝트 — 노코드 빌더 › 템플릿으로 › 코드 프레임워크에서도 같은 부품을 쓴다. */
export function ScaffoldForm({ project, setProject, templateId, defaultDisplay, agentId }:
  { project: string; setProject: (k: string) => void; templateId?: string | null; defaultDisplay?: string; agentId?: string }) {
  const fws = useQuery({ queryKey: ['builder', 'frameworks'], queryFn: () => api<Fw>('/api/builder/frameworks'), staleTime: 300_000 })
  const code = (fws.data?.items || []).filter((f) => f.kind === 'code')
  const [fw, setFw] = useState('')
  const [display, setDisplay] = useState(defaultDisplay || '')
  const [name, setName] = useState('')
  const [server, setServer] = useState('agentbricks')
  const [chat, setChat] = useState(true)
  const [tools, setTools] = useState<Record<string, Record<string, string> | null>>({})
  const [dest, setDest] = useState('zip')
  const [git, setGit] = useState('')
  const [job, setJob] = useState<string | null>(null)
  const pick = fw || code.find((f) => f.default_code)?.id || code[0]?.id || 'langgraph'
  const nm = name || codeName(display)
  const toolList = Object.entries(tools).filter(([, v]) => v).map(([kind, v]) => ({ kind, ...v }))
  const missing = (fws.data?.options.tools || []).some((t) => tools[t.kind] && t.fields.some((f: any) => f.required && !tools[t.kind]![f.key]))
  const go = useMutation({
    mutationFn: () => api<any>('/api/builder/agents/scaffold', { method: 'POST', json: {
      project_key: project, name: nm, display_name: display.trim() || nm, template_id: templateId || null, agent_id: agentId || null,
      framework: pick, server, chat_app: chat, ...(toolList.length ? { tools: toolList } : {}),
      destination: { kind: dest, ...(dest === 'git' ? { git_url: git } : {}) } } }),
    onSuccess: (r) => setJob(r.job_run),
  })
  if (fws.isLoading) return <Loading rows={3} />
  if (fws.error) return <ErrorState error={fws.error} onRetry={() => fws.refetch()} />
  const ok = project && /^[a-z][a-z0-9-]{0,16}$/.test(nm) && (dest !== 'git' || git.startsWith('https://')) && !missing
  return (
    <>
      <h3 className="mb8">프레임워크</h3>
      <div className="grid g2">
        {code.map((f) => (
          <button type="button" key={f.id} className={`card kind-card ${pick === f.id ? 'on' : ''}`} aria-pressed={pick === f.id} onClick={() => setFw(f.id)}>
            <span className="kt">{f.label} {f.default_code && <Badge tone="outline">기본</Badge>}</span><span className="kd">{f.pros}</span><span className="kx">{f.who}</span>
          </button>
        ))}
      </div>
      <div className="small muted mt8 mb16">지원 프레임워크가 늘면 카드가 자동으로 늘어납니다 ({fws.data?.cli.name} {fws.data?.cli.version})</div>
      <div className="grid g2">
        <Field label="에이전트 이름"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예: 휴가 규정 코드 비서" /></Field>
        <Field label="프로젝트 이름" error={nm && !/^[a-z][a-z0-9-]{0,16}$/.test(nm) ? '영문 소문자로 시작 · 17자 이내' : null} hint="영문 소문자 · 17자 이내 (앱 agent-bricks-<이름>)">
          <input className="input" value={nm} onChange={(e) => setName(e.target.value.toLowerCase())} placeholder="leave-code" />
        </Field>
      </div>
      {!agentId && <ProjectField value={project} onChange={setProject} />}
      <Field label="서버">
        <div className="seg">{fws.data!.options.server.map((s) => <button type="button" key={s.id} className={server === s.id ? 'on' : ''} title={s.hint} onClick={() => setServer(s.id)}>{s.label}{s.recommended ? ' (권장)' : ''}</button>)}</div>
      </Field>
      <Field label="미리 붙일 것">
        <label className="row small"><Toggle on={chat} onChange={setChat} label={fws.data!.options.chat_app.label} />{fws.data!.options.chat_app.label}</label>
        {fws.data!.options.tools.map((t) => (
          <div key={t.kind} className="mt8">
            <label className="row small"><Toggle on={!!tools[t.kind]} onChange={(v) => setTools({ ...tools, [t.kind]: v ? {} : null })} label={t.label} />{t.label}</label>
            {tools[t.kind] && t.fields.length > 0 && (
              <div className="grid g2 mt8">{t.fields.map((f: any) => (
                <input key={f.key} className="input" placeholder={`${f.label}${f.placeholder ? ` — ${f.placeholder}` : ''}`} value={tools[t.kind]![f.key] || ''}
                  onChange={(e) => setTools({ ...tools, [t.kind]: { ...tools[t.kind]!, [f.key]: e.target.value.trim() } })} />))}</div>
            )}
          </div>
        ))}
        <div className="small muted mt8">고정 스킬 · 문서 블록 · 실행 규칙은 템플릿 · 내보낼 에이전트의 값을 그대로 넣습니다.</div>
      </Field>
      <h3 className="mt16 mb8">받는 곳</h3>
      <div className="grid g3">
        {fws.data!.options.destinations.map((d) => (
          <button type="button" key={d.id} className={`card kind-card ${dest === d.id ? 'on' : ''}`} aria-pressed={dest === d.id} onClick={() => setDest(d.id)}>
            <span className="kt">{d.label}</span>{d.hint && <span className="kd">{d.hint}</span>}
          </button>
        ))}
      </div>
      {dest === 'git' && <Field label="원격 저장소 주소"><input className="input" value={git} onChange={(e) => setGit(e.target.value.trim())} placeholder="https://github.com/…" /></Field>}
      <ErrorState error={go.error} />
      <SaveBar hint={!ok ? '프레임워크 · 이름 · 과제를 고르면 열립니다' : undefined}>
        <Button variant="primary" disabled={!ok || go.isPending || !!job} onClick={() => go.mutate()}>{go.isPending ? '시작하는 중…' : '프로젝트 만들기'}</Button>
      </SaveBar>
      {job && <ScaffoldStatus jobRun={job} />}
    </>
  )
}

export function ScaffoldStatus({ jobRun }: { jobRun: string }) {
  const nav = useNavigate()
  const q = useQuery({
    queryKey: ['builder', 'scaffold', jobRun], queryFn: () => api<any>(`/api/builder/scaffolds/${jobRun}`),
    refetchInterval: (qq) => (['succeeded', 'failed', 'canceled'].includes(qq.state.data?.state) ? false : 5000),
  })
  const d = q.data
  if (!d) return <Loading rows={1} />
  return (
    <Card className="mt16" flat>
      <div className="row"><span className="strong">코드 프로젝트 만들기</span><StatusBadge value={d.state} /></div>
      {(d.steps || []).length > 0 && <ul className="small mt8" style={{ paddingLeft: 18 }}>{d.steps.map((s: any, i: number) => <li key={i}>{s.label || s.name} — {s.ok === false ? '실패' : s.ok ? '완료' : '진행 중'}</li>)}</ul>}
      {d.state === 'failed' && <Note tone="err">실패한 단계: {d.failed_step || '알 수 없음'} — {d.error || '로그를 확인하세요'}</Note>}
      <div className="row mt8">
        {(d.outputs || []).map((o: any) => o.kind === 'zip'
          ? <a key="zip" className="btn sm" href={o.download}>zip 내려받기</a>
          : <a key={o.kind} className="btn sm" href={o.link} target="_blank" rel="noreferrer">{o.kind === 'git' ? 'Git 폴더 열기' : '배포된 앱 열기'}</a>)}
        {d.registered?.agent_id && <Button size="sm" variant="primary" onClick={() => nav(`/agents/${d.registered.agent_id}/build`)}>에이전트 상세로</Button>}
      </div>
      <div className="xsmall muted mt8">보통 2~5분 걸립니다. 끝나면 알림과 작업함으로도 알려 드립니다.</div>
    </Card>
  )
}

export function ImportForm({ project, setProject }: { project: string; setProject: (k: string) => void }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [f, setF] = useState({ app_name: '', name: '', display_name: '', description: '', framework: 'langgraph', experiment: '' })
  const imp = useMutation({
    mutationFn: () => api<any>('/api/builder/agents/import-code', { method: 'POST', json: { ...f, project_key: project, experiment: f.experiment || null } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['builder'] }); nav(`/agents/${r.agent_id}/build`) },
  })
  const ok = project && /^[a-z][a-z0-9-]{1,62}$/.test(f.app_name) && /^[a-z][a-z0-9-]{1,46}[a-z0-9]$/.test(f.name) && f.display_name.trim()
  return (
    <Card>
      <Note tone="info">이미 배포한 코드 에이전트 앱을 허브 · 권한 · 품질 흐름에 올립니다. 코드는 앱에 그대로 있습니다.</Note>
      <ProjectField value={project} onChange={setProject} />
      <div className="grid g2">
        <Field label="배포한 앱 이름" hint="예: agent-bricks-leave-code"><input className="input" value={f.app_name} onChange={(e) => setF({ ...f, app_name: e.target.value.trim() })} /></Field>
        <Field label="에이전트 이름 (영문)" hint="소문자 · 숫자 · 하이픈"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value.toLowerCase() })} /></Field>
        <Field label="표시 이름"><input className="input" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} /></Field>
        <Field label="프레임워크">
          <select className="select" value={f.framework} onChange={(e) => setF({ ...f, framework: e.target.value })}>
            <option value="langgraph">LangGraph</option><option value="openai-agents">OpenAI Agents SDK</option>
          </select>
        </Field>
      </div>
      <Field label="설명"><input className="input" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
      <Field label="기록 실험 (선택)" hint="ID 또는 경로 — 비우면 앱 설정에서 찾습니다"><input className="input" value={f.experiment} onChange={(e) => setF({ ...f, experiment: e.target.value.trim() })} /></Field>
      <ErrorState error={imp.error} />
      <SaveBar hint={!ok ? '과제 · 앱 이름 · 에이전트 이름을 채우면 열립니다' : undefined}>
        <Button variant="primary" disabled={!ok || imp.isPending} onClick={() => imp.mutate()}>{imp.isPending ? '확인하는 중…' : '허브에 등록'}</Button>
      </SaveBar>
    </Card>
  )
}

function ExportForm({ project, setProject }: { project: string; setProject: (k: string) => void }) {
  const q = useQuery({ queryKey: ['builder', 'agents'], queryFn: () => api<{ items: any[] }>('/api/builder/agents') })
  const [sp] = useSearchParams()
  const [agent, setAgent] = useState(sp.get('agent') || '')
  const list = (q.data?.items || []).filter((a) => a.authoring_mode !== 'code' && a.template_id !== 'code-import' && a.hub_status !== 'retired')
  const a = list.find((x) => x.id === agent)
  return (
    <Card>
      <Note tone="info">노코드 · 스킬로 만든 에이전트의 지침 · 스킬 · 데이터 블록 · 실행 규칙을 그대로 넣은 코드 프로젝트를 만듭니다. 원래 에이전트는 바뀌지 않습니다.</Note>
      {q.isLoading && <Loading rows={2} />}
      {q.data && list.length === 0 && <EmptyState title="내보낼 노코드 에이전트가 없습니다">노코드 빌더에서 먼저 만들어 보세요.</EmptyState>}
      {list.length > 0 && (
        <Field label="내보낼 에이전트">
          <select className="select" value={agent} onChange={(e) => { setAgent(e.target.value); const x = list.find((y) => y.id === e.target.value); if (x) setProject(x.project_key) }}>
            <option value="">에이전트를 고르세요</option>
            {list.map((x) => <option key={x.id} value={x.id}>{x.display_name} · {x.project_key}</option>)}
          </select>
        </Field>
      )}
      {a && <ScaffoldForm key={a.id} project={a.project_key || project} setProject={setProject} agentId={a.id} defaultDisplay={a.display_name} />}
    </Card>
  )
}
