// 만들기 페이지 공통 (competitive-gap 6.0): 머리(이 방식이 맞나요? · 이어서 만들기) · 소속 과제 · 단계 표시 · 권한 필요 화면.
// 만들기 페이지는 출발점 — 첫 저장 때 에이전트(초안)가 생기고 에이전트 상세 구성 탭으로 넘어간다(R1).
import type { ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError, api } from '../../api/client'
import { Button, Card, Crumb, EmptyState, Icon, toast } from '../../shared/kit'
import { useWho } from '../../shared/role'
import { MENU, baseFor, rolesOf } from '../../shell/nav'

export const TALK_EXAMPLES = ['설비 알람 코드를 물으면 정비 매뉴얼에서 원인과 조치를 찾아 답하는 비서',
  '생산 실적 표로 라인별 가동률을 알려 주는 비서', '사내 안전 규정을 근거 조항과 함께 답하는 도우미']

/** 표시 이름 → 에이전트 이름(소문자 · 숫자 · 하이픈 3~48자). 한글만이면 임의 이름. */
export function slugOf(display: string, max = 40): string {
  const s = display.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, max).replace(/-+$/, '')
  return /^[a-z][a-z0-9-]{1,46}[a-z0-9]$/.test(s) ? s : `agent-${Math.random().toString(36).slice(2, 8)}`
}

/** 코드 프로젝트 이름(앱 agent-bricks-<이름>) — 17자 이내, 소문자로 시작. */
export function codeName(display: string): string {
  const s = display.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+/, '').slice(0, 17).replace(/-+$/, '')
  return /^[a-z][a-z0-9-]{0,16}$/.test(s) ? s : ''
}

export interface Template {
  id: string; name: string; category?: string; description?: string; default_prompt?: string; default_skills?: string[]
  example_questions?: string[]; authoring_mode?: string; kind?: string; parts?: any; scope?: string; project_key?: string
  usage_count?: number; tools?: string[]
}

export function useTemplates() {
  return useQuery({ queryKey: ['builder', 'templates'], queryFn: () => api<{ items: Template[] }>('/api/builder/templates'), staleTime: 60_000 })
}

/** 내가 빌더 이상인 과제 (만들기 페이지의 소속 과제 칸). */
export function useMyBuildProjects() {
  const who = useWho()
  return (who.me?.projects || []).filter((p) => p.status === 'active' && who.builderOf(p.key))
}

export function ProjectField({ value, onChange, disabled }: { value: string; onChange: (k: string) => void; disabled?: boolean }) {
  const projects = useMyBuildProjects()
  return (
    <div className="field">
      <label className="label">소속 과제</label>
      <select className="select" value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} aria-label="소속 과제">
        <option value="">과제를 고르세요</option>
        {projects.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
      </select>
      <div className="hint">내가 빌더 이상인 과제만 보입니다. 과제가 없으면 <Link className="link" to="/projects/new">과제 등록을 신청</Link>합니다.</div>
    </div>
  )
}

/** 처음 들어오면 과제가 하나뿐일 때 그 과제를 고른다. */
export function defaultProject(projects: { key: string }[], fromUrl?: string | null): string {
  if (fromUrl && projects.some((p) => p.key === fromUrl)) return fromUrl
  return projects.length === 1 ? projects[0].key : ''
}

export function Steps({ steps, cur }: { steps: string[]; cur: number }) {
  return (
    <ol className="create-steps" aria-label="단계">
      {steps.map((s, i) => (
        <li key={s} className={i === cur ? 'on' : i < cur ? 'done' : ''} aria-current={i === cur ? 'step' : undefined}>
          <span className="n">{i < cur ? <Icon name="check" size={12} /> : i + 1}</span>{s}
        </li>
      ))}
    </ol>
  )
}

/** 이어서 만들기 — 내 초안 3개 (에이전트 목록과 같은 원본). */
function ContinueDrafts({ mode }: { mode?: string }) {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['builder', 'agents'], queryFn: () => api<{ items: any[] }>('/api/builder/agents'), staleTime: 30_000 })
  const drafts = (q.data?.items || []).filter((a) => a.hub_status !== 'listed' && a.hub_status !== 'retired' && (!mode || a.authoring_mode === mode)).slice(0, 3)
  if (!drafts.length) return null
  return (
    <div className="create-continue">
      <span className="small muted">이어서 만들기</span>
      {drafts.map((a) => <button type="button" key={a.id} className="chip sm" onClick={() => nav(`/agents/${a.id}/build`)}>{a.display_name}</button>)}
    </div>
  )
}

export function CreateHead({ title, sub, mode, actions }: { title: string; sub: string; mode?: string; actions?: ReactNode }) {
  return (
    <>
      <Crumb items={[['만들기', '/create'], [title]]} />
      <div className="page-head">
        <div><h1 className="page-title">{title}</h1><p className="page-sub">{sub}</p></div>
        <div className="actions">{actions}<Link className="link small" to="/create">이 방식이 맞나요?</Link></div>
      </div>
      <ContinueDrafts mode={mode} />
    </>
  )
}

/** 역할에 이 만들기 방식 권한이 없으면 주소로 들어와도 '권한 필요' (competitive-gap 6.0). */
export function useAllowed(itemId: string): boolean | null {
  const who = useWho()
  if (!who.ready) return null
  const it = MENU.find((m) => m.id === itemId)
  return !!it && baseFor(it, rolesOf(who)) !== 'none'
}

export function Guard({ item, children }: { item: string; children: ReactNode }) {
  const ok = useAllowed(item)
  const projects = useMyBuildProjects()
  if (ok === null) return <div className="page" />
  if (!ok) {
    return (
      <div className="page">
        <Card><EmptyState icon="lock" title="이 만들기 화면을 쓸 권한이 없습니다" action={<Link className="btn primary" to="/projects/new">과제 등록 신청</Link>}>
          과제의 빌더 · 개발자가 되면 열립니다. 쓸 수 있는 에이전트는 허브에서 찾을 수 있습니다.</EmptyState></Card>
      </div>
    )
  }
  if (projects.length === 0) {
    return (
      <div className="page">
        <Card><EmptyState title="에이전트를 만들 수 있는 과제가 없습니다" action={<Link className="btn primary" to="/projects/new">과제 등록 신청</Link>}>
          과제를 등록하면 팀 그룹 · 권한 · 저장 공간이 자동으로 준비되고 여기서 만들 수 있습니다.</EmptyState></Card>
      </div>
    )
  }
  return <>{children}</>
}

/** 에이전트(초안) 만들기 → 구성 탭. 같은 이름이 있으면 꼬리를 붙여 한 번 더. */
export function useCreateAgent() {
  const qc = useQueryClient()
  const nav = useNavigate()
  return useMutation({
    mutationFn: async ({ body, after, to }: { body: any; after?: (agent: any) => Promise<void>; to?: (agent: any) => string }) => {
      let r: any
      try {
        r = await api<any>('/api/builder/agents', { method: 'POST', json: body })
      } catch (e) {
        if (!(e instanceof ApiError && e.code === 'AGENT_EXISTS')) throw e
        r = await api<any>('/api/builder/agents', { method: 'POST', json: { ...body, name: `${String(body.name).slice(0, 40)}-${Math.random().toString(36).slice(2, 6)}` } })
      }
      if (after) await after(r.agent)
      return { ...r, to: to ? to(r.agent) : `/agents/${r.agent.id}/build` }
    },
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['builder'] })
      toast('에이전트 상세에서 이어서 다듬으세요 — 다음: 품질 탭에서 시험')
      nav(r.to)
    },
  })
}

/** 초안 설계도 고치기 (구성 탭과 같은 PUT draft). */
export async function patchDraft(agent: any, fn: (spec: any) => void) {
  const spec = JSON.parse(JSON.stringify(agent.draft_spec))
  fn(spec)
  await api(`/api/builder/agents/${agent.id}/draft`, { method: 'PUT', json: { spec } })
}

export function SaveBar({ children, hint }: { children: ReactNode; hint?: ReactNode }) {
  return <div className="create-save">{children}{hint && <span className="small muted">{hint}</span>}</div>
}

export function PreviewEmpty() {
  return (
    <Card className="create-preview">
      <div className="strong mb8"><Icon name="chat" size={16} /> 미리 보기 대화</div>
      <EmptyState title="아직 초안이 없습니다">저장하면 에이전트 상세에서 바로 시험할 수 있습니다.</EmptyState>
    </Card>
  )
}

export function MoreLink({ to, children }: { to: string; children: ReactNode }) {
  return <Button size="sm" onClick={() => window.location.assign(to)}>{children}</Button>
}
