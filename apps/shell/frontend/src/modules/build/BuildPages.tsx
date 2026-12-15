import { useState } from 'react'
import { Link, NavLink, Outlet, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, idemKey } from '../../api/client'
import { errorText } from '../../api/errors'
import type { HarnessField, HarnessProfile } from '../../api/types'
import { ChatThread } from '../../shared/ChatThread'
import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { EmptyState, Field, JobProgress, ProblemAlert, Skeleton, StatusBadge, fmtTime } from '../../shared/ui'
import { ChangeModeDialog, MODE_LABEL, ModeCards } from './AuthoringPages'

export function BuildStart() {
  const project = useProject((s) => s.key)
  const me = useMe()
  const q = useQuery({ queryKey: ['builder', 'agents', project], queryFn: () => api<any>(`/api/builder/agents${project ? `?project=${project}` : ''}`) })
  const buildable = (me.data?.projects || []).filter((p) => p.status === 'active' && (p.roles.includes('owners') || p.roles.includes('developers') || me.data?.is_admin))
  return (
    <>
      <div className="crumb">빌더 › 시작</div>
      <div className="row between">
        <div>
          <h1>에이전트 만들기</h1>
          <p className="lead">노코드 · 스킬 · 코드 중 편한 방식으로 시작하세요. 어떤 방식이든 허브 · 권한 · 평가 · 트레이스 · 비용이 똑같이 적용되고, 나중에 다른 방식으로 옮길 수 있습니다.</p>
        </div>
      </div>
      {buildable.length > 0 && <ModeCards />}
      {!buildable.length && me.data && (
        <EmptyState title="먼저 과제를 등록하세요">
          <p>에이전트는 승인된 과제 안에서 만듭니다.</p>
          <Link className="btn primary" to="/console/projects/new">과제 등록</Link>
        </EmptyState>
      )}
      <h2>내 에이전트</h2>
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton rows={2} />}
      {q.data && !q.data.items.length && <EmptyState title="아직 만든 에이전트가 없습니다" />}
      {q.data?.items.length > 0 && (
        <table className="t">
          <thead><tr><th>이름</th><th>과제</th><th>방식</th><th>허브 상태</th><th>만든 시각</th><th /></tr></thead>
          <tbody>
            {q.data.items.map((a: any) => (
              <tr key={a.id}>
                <td><b>{a.display_name}</b> <span className="muted mono">{a.name}</span></td>
                <td>{a.project_key}</td><td>{MODE_LABEL[a.authoring_mode] || '노코드'}</td><td><StatusBadge value={a.hub_status} /></td><td>{fmtTime(a.created_at)}</td>
                <td><Link to={`/build/agents/${a.id}/spec`}>열기</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

export function TemplateGallery() {
  const [params] = useSearchParams()
  const [pick, setPick] = useState<any>(null)
  const t = useQuery({ queryKey: ['templates'], queryFn: () => api<any>('/api/builder/templates'), staleTime: 30 * 60_000 })
  const pre = params.get('template')
  const mode = params.get('mode') === 'skill' ? 'skill' : 'nocode'
  const items = t.data?.items || []
  return (
    <>
      <div className="crumb"><Link to="/build">빌더</Link> › 템플릿 갤러리</div>
      <h1>{mode === 'skill' ? '스킬로 만들기' : '템플릿 갤러리'}</h1>
      <p className="lead">{mode === 'skill'
        ? '스킬을 고르고 짧은 지시문만 씁니다. 업무 절차 · 답 형식은 스킬이 맡고, 실행 위치(공용 실행 서버 · 코딩 에이전트 세션)를 고릅니다.'
        : '템플릿은 검증된 하네스 구성 묶음입니다. 지시문 · 도구 · 데이터 연결만 고르면 나머지는 기본값으로 채워집니다.'}</p>
      <ProblemAlert error={t.error} />
      <div className="grid cols-3">
        {items.map((x: any) => (
          <div key={x.id} className="card stack" style={pre === x.id ? { borderColor: 'var(--lava)' } : undefined}>
            <div className="row between"><b>{x.name}</b>{x.status_badge && <span className="badge warn">{x.status_badge}</span>}</div>
            <span className="small muted">{x.description}</span>
            <div className="row">{x.tools.map((tl: string) => <span key={tl} className="badge info">도구 {tl}</span>)}</div>
            <button className="btn primary" onClick={() => setPick(x)}>이 템플릿으로 만들기</button>
          </div>
        ))}
      </div>
      {pick && <NewAgentDialog template={pick} mode={mode} onClose={() => setPick(null)} />}
    </>
  )
}

function NewAgentDialog({ template, mode, onClose }: { template: any; mode: 'nocode' | 'skill'; onClose: () => void }) {
  const me = useMe()
  const nav = useNavigate()
  const qc = useQueryClient()
  const selected = useProject((s) => s.key)
  const projects = (me.data?.projects || []).filter((p) => p.status === 'active')
  const [projectKey, setProjectKey] = useState(projects.find((p) => p.key === selected)?.key || projects[0]?.key || '')
  const [name, setName] = useState('')
  const [display, setDisplay] = useState('')
  const [prompt, setPrompt] = useState<string>(mode === 'skill' ? '너는 업무 비서다. 한국어로 답한다. 질문에 맞는 스킬이 있으면 먼저 불러 그 절차와 답 형식을 따른다.' : template.default_prompt || '')
  const [location, setLocation] = useState('shared')
  const [space, setSpace] = useState('')
  const skills = useQuery({ queryKey: ['skills', 'catalog', projectKey], queryFn: () => api<any>(`/api/skills/catalog?project=${projectKey}`), enabled: !!projectKey, staleTime: 5 * 60_000 })
  const defaults: string[] = (template.default_skills || []).map((s: string) => s.split('.').pop())
  const [picked, setPicked] = useState<string[] | null>(null)
  const chosen = picked ?? (skills.data?.items || []).filter((s: any) => defaults.includes(s.name)).map((s: any) => s.ref)
  const m = useMutation({
    mutationFn: () => api<any>('/api/builder/agents', { method: 'POST', json: { project_key: projectKey, template_id: template.id, name, display_name: display, prompt, skills: chosen, authoring_mode: mode, location, space_id: space || null } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['builder'] }); nav(`/build/agents/${r.agent.id}/spec`) },
  })
  return (
    <div className="dialog-bg" onClick={onClose}>
      <div className="dialog stack" onClick={(e) => e.stopPropagation()}>
        <h2 style={{ marginTop: 0 }}>{template.name} — 새 에이전트 ({MODE_LABEL[mode]})</h2>
        {!projects.length && <div className="alert warn">사용 가능한(승인 · 프로비저닝 완료) 과제가 없습니다.</div>}
        <Field label="과제">
          <select className="in" value={projectKey} onChange={(e) => setProjectKey(e.target.value)}>
            {projects.map((p) => <option key={p.key} value={p.key}>{p.name} ({p.key})</option>)}
          </select>
        </Field>
        <div className="grid cols-2">
          <Field label="이름 (영문 slug)" hint="소문자 · 숫자 · 하이픈 3~48자, 나중에 못 바꿉니다">
            <input value={name} onChange={(e) => setName(e.target.value.toLowerCase())} placeholder="booking-data-helper" />
          </Field>
          <Field label="표시 이름"><input value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예약 데이터 비서" /></Field>
        </div>
        <Field label="지시문 (프롬프트)" hint="게시할 때 프롬프트 저장소에 새 버전으로 등록되고 운영 별칭이 붙습니다">
          <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} />
        </Field>
        <Field label="스킬">
          <div className="stack">
            {(skills.data?.items || []).map((s: any) => (
              <label key={s.ref} className="row small" style={{ alignItems: 'flex-start' }}>
                <input type="checkbox" checked={chosen.includes(s.ref)}
                  onChange={(e) => setPicked(e.target.checked ? [...chosen, s.ref] : chosen.filter((x: string) => x !== s.ref))} />
                <span><b>{s.name}</b> {s.certified !== false && <span className="badge ok">인증</span>}<br /><span className="muted">{s.description}</span></span>
              </label>
            ))}
            <Link className="small" to={`/skills/new?project=${projectKey}`}>새 스킬 만들기</Link>
          </div>
        </Field>
        <Field label="실행 위치">
          <div className="stack">
            <label className="row small"><input type="radio" checked={location === 'shared'} onChange={() => setLocation('shared')} />공용 실행 서버 (기본)</label>
            {mode === 'skill' && <label className="row small"><input type="radio" checked={location === 'omnigent'} onChange={() => setLocation('omnigent')} />코딩 에이전트 세션 — 스킬 파일을 그대로 넘겨 답하게 함 (첫 대화는 준비로 30초 이상)</label>}
            {mode === 'nocode' && <label className="row small"><input type="radio" checked={location === 'data-question'} onChange={() => setLocation('data-question')} />데이터 질문 에이전트 그대로 연결 (모델 없이 전달)</label>}
            {location === 'data-question' && <input placeholder="데이터 질문 에이전트 ID" value={space} onChange={(e) => setSpace(e.target.value.trim())} />}
          </div>
        </Field>
        <ProblemAlert error={m.error} />
        <div className="row" style={{ justifyContent: 'flex-end' }}>
          <button className="btn" onClick={onClose}>취소</button>
          <button className="btn primary" disabled={!projectKey || !name || !display || !prompt.trim() || m.isPending || (location === 'data-question' && !space) || (location === 'omnigent' && !chosen.length)} onClick={() => m.mutate()}>
            {m.isPending ? '만드는 중…' : '만들기'}
          </button>
        </div>
      </div>
    </div>
  )
}

export function useBuilderAgent(agentId: string) {
  return useQuery({ queryKey: ['builder', 'agent', agentId], queryFn: () => api<any>(`/api/builder/agents/${agentId}`) })
}

export function AgentWorkspace() {
  const { agentId = '' } = useParams()
  const q = useBuilderAgent(agentId)
  const a = q.data?.agent
  const published = q.data?.versions?.find((v: any) => v.status === 'published')
  const [change, setChange] = useState(false)
  return (
    <>
      <div className="crumb"><Link to="/build">빌더</Link> › {a?.display_name || '에이전트'}</div>
      <ProblemAlert error={q.error} />
      {a && (
        <>
          <div className="row between">
            <div>
              <h1>{a.display_name}</h1>
              <div className="row small muted">
                <span className="mono">{a.name}</span><span>· 과제 {a.project_key}</span>
                <StatusBadge value={a.hub_status} />
                <span className="badge info">{MODE_LABEL[a.draft_spec?.metadata?.authoring_mode] || '노코드'}</span>
                {published && <span className="badge ok">게시 v{published.semver}</span>}
                {q.data.validation.ok ? <span className="badge ok">초안 검증 통과</span> : <span className="badge err">초안 오류 {q.data.validation.errors.length}</span>}
              </div>
            </div>
            <div className="row">
              <button className="btn" onClick={() => setChange(true)}>다른 방식으로 바꾸기</button>
              {a.hub_status !== 'retired' && <button className="btn ghost" onClick={() => {
                if (confirm('허브에서 내릴까요? 버전 · 대화 · 트레이스 기록은 남습니다'))
                  api(`/api/builder/agents/${agentId}/archive`, { method: 'POST' }).then(() => q.refetch(), (e) => alert(errorText(e)))
              }}>보관</button>}
              {published && <Link className="btn" to={`/hub/agents/${agentId}`}>허브에서 보기</Link>}
            </div>
          </div>
          {change && <ChangeModeDialog agent={a} onClose={() => setChange(false)} />}
          <div className="row" style={{ margin: '16px 0' }}>
            {[['spec', 'Spec 폼'], ['playground', '시험'], ['versions', '버전'], ['publish', '게시']].map(([p, l]) => (
              <NavLink key={p} to={`/build/agents/${agentId}/${p}`} className={({ isActive }) => `btn small ${isActive ? 'dark' : ''}`}>{l}</NavLink>
            ))}
          </div>
          <Outlet />
        </>
      )}
    </>
  )
}

export function Playground() {
  const { agentId = '' } = useParams()
  const q = useBuilderAgent(agentId)
  const published = q.data?.versions?.find((v: any) => v.status === 'published')
  if (!q.data) return <Skeleton />
  if (!published) return <EmptyState title="게시한 뒤 시험할 수 있습니다"><p className="small">1차 슬라이스는 게시본으로 시험합니다 (초안 시험 배치는 다음 단계).</p><Link className="btn primary" to={`/build/agents/${agentId}/publish`}>게시하러 가기</Link></EmptyState>
  return <ChatThread agentId={agentId} />
}

export function Versions() {
  const { agentId = '' } = useParams()
  const q = useBuilderAgent(agentId)
  if (!q.data) return <Skeleton />
  if (!q.data.versions.length) return <EmptyState title="확정한 버전이 없습니다" />
  return (
    <table className="t">
      <thead><tr><th>버전</th><th>상태</th><th>spec 해시</th><th>만든 시각</th><th>게시 결과</th></tr></thead>
      <tbody>
        {q.data.versions.map((v: any) => (
          <tr key={v.id}>
            <td><b>{v.semver}</b></td><td><StatusBadge value={v.status} /></td><td className="mono">{v.spec_hash.slice(0, 12)}</td>
            <td>{fmtTime(v.created_at)}</td>
            <td className="small muted">{v.compiled?.experiment_id ? `실험 ${v.compiled.experiment_id} · 프롬프트 v${v.compiled.prompt?.version ?? '—'}` : v.job_state || '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function PublishWizard() {
  const { agentId = '' } = useParams()
  const qc = useQueryClient()
  const q = useBuilderAgent(agentId)
  const [jobRun, setJobRun] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const version = useMutation({ mutationFn: () => api<any>(`/api/builder/agents/${agentId}/versions`, { method: 'POST' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['builder', 'agent', agentId] }) })
  const latest = q.data?.versions?.[0]
  const me = useMe()
  const [override, setOverride] = useState(false)
  const gate = useQuery({ queryKey: ['quality', 'gate', agentId, latest?.id], enabled: !!latest?.id, retry: false,
    queryFn: () => api<any>(`/api/quality/agents/${agentId}/gate?version_id=${latest?.id}`) })
  const blocked = !!gate.data?.evaluated && !gate.data?.passed
  const publish = useMutation({
    mutationFn: () => api<any>(`/api/builder/agents/${agentId}/publish`, { method: 'POST', json: { version_id: latest?.id, override_gate: override },
      headers: { 'Idempotency-Key': idemKey('publish', latest?.id || '') } }),
    onSuccess: (r) => setJobRun(r.job_run),
  })
  if (!q.data) return <Skeleton />
  const v = q.data.validation
  const runningJob = latest && ['publishing'].includes(latest.status) ? latest.job : null
  const step = done || latest?.status === 'published' ? 4 : jobRun || runningJob ? 3 : latest ? 2 : 1
  return (
    <div className="stack">
      <div className="steps">
        {['1 버전 확정', '2 점검', '3 게시', '4 완료'].map((l, i) => (
          <div key={l} className={`step ${step === i + 1 ? 'on' : step > i + 1 ? 'done' : ''}`}>{l}</div>
        ))}
      </div>
      <div className="card stack">
        <h3>1 · 버전 확정</h3>
        <span className="small muted">지금 초안을 다음 버전(semver)으로 고정합니다. 내용이 같으면 기존 버전을 다시 씁니다.</span>
        {!v.ok && <div className="alert err">초안에 오류가 {v.errors.length}건 있습니다 — Spec 폼에서 고치세요.</div>}
        <div className="row">
          <button className="btn dark" disabled={!v.ok || version.isPending} onClick={() => version.mutate()}>버전 확정</button>
          {latest && <span>최신 버전 <b>{latest.semver}</b> <StatusBadge value={latest.status} /></span>}
          {version.data?.reused && <span className="badge info">변경 없음 — 기존 버전 재사용</span>}
        </div>
        <ProblemAlert error={version.error} />
      </div>
      <div className="card stack">
        <h3>2 · 점검</h3>
        <dl className="kv">
          <dt>실행 위치</dt><dd>{q.data.agent.draft_spec?.spec?.harness?.mode === 'passthrough' ? '공용 실행 서버 · 통과형 (모델 없이 그대로 전달)' : '공용 실행 서버 (앱 재배포 없음)'}</dd>
          <dt>트레이스</dt><dd>에이전트 전용 실험 + 트레이스 테이블 (처음 게시 때 생성)</dd>
          <dt>지시문</dt><dd>프롬프트 저장소 등록 · 운영 별칭</dd>
          <dt>사용 그룹</dt><dd>과제 owners · developers · users</dd>
          <dt>경고</dt><dd>{v.warnings.length ? v.warnings.map((w: any) => w.message).join(' / ') : '없음'}</dd>
          <dt>품질 게이트</dt><dd>{gate.data ? (gate.data.evaluated ? (gate.data.passed ? '통과' : `미통과 — ${gate.data.reason || '기준 미달'}`)
            : `평가 전 (${gate.data.reason || '기록 없음'}) — 게시 후 품질 메뉴에서 평가하세요`) : '—'}</dd>
        </dl>
        {blocked && me.data?.is_admin && <label className="row small"><input type="checkbox" checked={override} onChange={(e) => setOverride(e.target.checked)} />관리자 권한으로 게이트 무시 (감사 기록에 남음)</label>}
      </div>
      <div className="card stack">
        <h3>3 · 게시</h3>
        <div className="row">
          <button className="btn primary" disabled={!latest || publish.isPending || latest.status === 'publishing' || (blocked && !override)} onClick={() => publish.mutate()}>
            {latest ? `v${latest.semver} 게시` : '먼저 버전을 확정하세요'}
          </button>
        </div>
        <ProblemAlert error={publish.error} />
        <JobProgress jobRunId={jobRun || runningJob} label="게시 Job (실험 · 트레이스 위치 · 프롬프트 · 배치)"
          onDone={(j) => { setDone(j.state); qc.invalidateQueries({ queryKey: ['builder'] }); qc.invalidateQueries({ queryKey: ['hub'] }) }} />
      </div>
      {step === 4 && (
        <div className="alert ok row between">
          <span>게시되었습니다 — 허브에서 바로 대화할 수 있습니다.</span>
          <Link className="btn primary small" to={`/hub/agents/${agentId}/chat`}>허브에서 대화</Link>
        </div>
      )}
    </div>
  )
}

export function HarnessProfiles() {
  const q = useQuery({ queryKey: ['harnessProfiles'], queryFn: () => api<{ items: HarnessProfile[]; fields: HarnessField[] }>('/api/builder/harness-profiles'), staleTime: 30 * 60_000 })
  if (q.isLoading) return <Skeleton />
  if (q.error) return <ProblemAlert error={q.error} />
  const d = q.data!
  return (
    <>
      <div className="crumb"><Link to="/build">빌더</Link> › 하네스 프로필</div>
      <h1>하네스 프로필</h1>
      <p className="lead">에이전트가 일하는 규칙 묶음입니다. 1차에서는 표준 3종을 읽기 전용으로 제공하고, 에이전트마다 필요한 값만 덮어씁니다.</p>
      <table className="t">
        <thead><tr><th>항목</th>{d.items.map((p) => <th key={p.id}>{p.label}<br /><span className="mono small">{p.id} · {p.used_by}개 사용</span></th>)}</tr></thead>
        <tbody>
          {d.fields.map((f) => (
            <tr key={f.key}>
              <td>{f.label}<br /><span className="mono small muted">{f.key}</span></td>
              {d.items.map((p) => <td key={p.id}>{String(p.values[f.key])}{f.unit ? ` ${f.unit}` : ''}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

export function errorOf(e: unknown) {
  return errorText(e)
}
