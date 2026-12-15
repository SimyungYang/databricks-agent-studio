// 과제 — 목록 · 등록 신청 · 상세 머리 (목업 ProjectsList · ProjectNew · ProjectDetail, T190B).
// 숫자 · 상태는 실제 API: /api/projects (Lakebase 신청 + Databricks 준비 상태).
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { errorCode } from '../../api/errors'
import {
  Badge, Button, Card, Chip, DetailHead, DetailTabs, EmptyState, ErrorState, Field, Icon, Loading, Note, PageHead,
  Pagination, paginate, toast, usePageParams,
} from '../../shared/kit'
import { PersonField } from './PersonField'
import { PrepCard } from './PrepSteps'
import { ProjectMenu } from './ProjectMenu'
import {
  type ProjectView, REQ_TONE, lifeReqWaiting, SENS, USERS_OPTS, keyOk, krwRef, monthCostText, schemaOf, statusText, useMonthCosts, useProject, useProjects, useWho, usd,
} from './api'

export const DATA_CLASS: Record<string, [string, string]> = Object.fromEntries(SENS.map(([k, l, h]) => [k, [l, h]]))
export const ROLE_LABEL: Record<string, string> = { owners: '과제 오너', developers: '만드는 사람', users: '쓰는 사람', admin: '관리자' }
export function roleText(roles: string[]): string {
  const r = roles.includes('owners') ? 'owners' : roles.includes('developers') ? 'developers' : roles.includes('users') ? 'users' : roles.includes('admin') ? 'admin' : ''
  return ROLE_LABEL[r] || '—'
}

function StatusB({ p }: { p: ProjectView }) {
  const [t, tone] = statusText(p)
  const w = lifeReqWaiting(p.life_request)
  return <><Badge tone={tone}>{t}</Badge>{w && <span className="pj-end-b"><Badge tone="warn">{w}</Badge></span>}</>
}

// ── 목록 ─────────────────────────────────────────────────────────────────────────
export function ProjectsList() {
  const nav = useNavigate()
  const who = useWho()
  const pg = usePageParams(20)
  const [view, setView] = useState<'all' | 'own' | 'arch'>(() => (new URLSearchParams(window.location.search).get('f') === 'own' ? 'own' : 'all'))
  const own = view === 'own'
  const q = useProjects()
  const costs = useMonthCosts(!!q.data?.items?.length)
  const every: ProjectView[] = (q.data?.items || []).filter((p) => p.request.state !== 'canceled')
  const all = every.filter((p) => p.life !== 'archived')
  const archived = every.filter((p) => p.life === 'archived')
  const mineOwner = all.filter((p) => p.roles.includes('owners'))
  const list = view === 'own' ? mineOwner : view === 'arch' ? archived : all
  const { rows, total } = paginate(list, pg.page, pg.size)
  return (
    <div className="page">
      <PageHead title="과제" actions={<Button variant="primary" icon="plus" onClick={() => nav('/projects/new')}>과제 등록</Button>} />
      <div className="chips mb16" role="group" aria-label="보기">
        <Chip on={view === 'all'} onClick={() => setView('all')}>{`전체 ${all.length}`}</Chip>
        <Chip on={own} onClick={() => setView('own')}>{`내가 오너인 과제 ${mineOwner.length}`}</Chip>
        {!!archived.length && <Chip on={view === 'arch'} onClick={() => setView('arch')}>{`보관됨 ${archived.length}`}</Chip>}
      </div>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !list.length && (
        <EmptyState icon="project" title={view === 'arch' ? '보관된 과제가 없습니다' : own ? '내가 오너인 과제가 없습니다' : '아직 속한 과제가 없습니다'}
          action={<Button variant="primary" onClick={() => nav('/projects/new')}>과제 등록 신청</Button>}>
          과제를 등록하면 팀이 함께 에이전트를 만들 수 있습니다.
        </EmptyState>
      )}
      <div className="grid g3">
        {rows.map((p) => (
          <Card key={p.key} className="agent-card pj-card" onClick={() => nav(`/projects/${p.key}/overview`)}>
            <div className="between" style={{ alignItems: 'flex-start', gap: 8 }}>
              <div style={{ minWidth: 0 }}>
                <div className="strong ellipsis" style={{ fontSize: 'var(--fs-lg)' }}>{p.name}</div>
                <div className="xsmall muted mt4">과제 오너 {p.owner_email}</div>
                <div className="xsmall muted">{who.pjRoleLabel(p.key)}{p.dept ? ` · ${p.dept}` : ''}</div>
              </div>
              <span className="row nowrap" style={{ gap: 4 }}><StatusB p={p} />{(who.isAdmin || p.roles.includes('owners')) && <ProjectMenu p={p} />}</span>
            </div>
            <div className="small mt8" style={{ display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{p.purpose}</div>
            <div className="xsmall muted mt12 row" style={{ gap: 6, borderTop: '1px solid var(--c-line-soft)', paddingTop: 8 }}>
              <span>에이전트 {p.agents}</span><span>·</span><span>{p.sens_label}</span>
              {p.status === 'active' && <><span>·</span><span className="pj-card-cost" title={costs.data?.basis}>이번 달 {monthCostText(costs.data, p.key)}</span></>}
              {p.budget_usd ? <><span>·</span><span>월 예산 {usd(p.budget_usd)}</span></> : null}
            </div>
          </Card>
        ))}
      </div>
      {!!list.length && <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />}
    </div>
  )
}

// ── 등록 신청 ──────────────────────────────────────────────────────────────────
const AUTO = [
  ['users', '그룹 3개', '과제 오너 · 만드는 사람 · 쓰는 사람'], ['user', '서비스 주체', '과제 작업 · 도구를 돌리는 계정'],
  ['table', '전용 저장 공간', '표 · 문서 · 색인을 둘 곳'], ['model', '모델 서비스', '과제 기본 모델 · 호출 한도'],
  ['cost', '예산 · 비용 태그', '월 예산 · 80% 에서 알림 · 과제별 비용 집계'], ['key', '권한', '그룹별 읽기 · 쓰기 자동 설정'],
  ['tag', '부서 태그', '모델 서비스 · 저장 공간에 부서 키'], ['folder', '실험 폴더', '에이전트 실행 기록을 모을 곳'],
] as const

export function ProjectNew() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const who = useWho()
  const me = who.me?.email || ''
  const [f, setF] = useState({ key: '', name: '', purpose: '', data_class: '', owner_email: '', dept: '', budget: '', users: '' })
  const [invite, setInvite] = useState<string[]>([])
  const deptDefault = (who.me as any)?.department || ''
  const fx = useProjects().data?.fx_krw_per_usd
  const m = useMutation({
    mutationFn: () => api<ProjectView>('/api/projects', { method: 'POST', json: {
      key: f.key, name: f.name.trim(), purpose: f.purpose.trim(), data_class: f.data_class || 'internal',
      owner_email: f.owner_email || null, dept: (f.dept || deptDefault).trim(), expected_users: f.users,
      budget_usd: f.budget ? Number(f.budget.replace(/[^0-9.]/g, '')) : null, invite } }),
    onSuccess: (p) => {
      toast('등록을 신청했습니다 — 승인되면 알림으로 알려 드립니다')
      qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['me'] }); qc.invalidateQueries({ queryKey: ['inbox'] })
      nav(`/projects/${p.key}/overview`)
    },
  })
  const code = errorCode(m.error) || ''
  const budgetN = f.budget ? Number(f.budget.replace(/[^0-9.]/g, '')) : null
  const errs = {
    name: code === 'PROJECT_NAME_EXISTS' ? '같은 이름의 과제가 이미 있습니다' : null,
    key: code === 'PROJECT_EXISTS' ? '같은 키의 과제가 이미 있습니다 — 다른 키를 적으세요' : f.key && !keyOk(f.key) ? '영문 소문자로 시작 · 소문자 · 숫자 · 하이픈 3~32자' : null,
    budget: budgetN != null && budgetN < 10 ? '$10 이상으로 넣으세요' : null,
  }
  const ready = f.name.trim() && keyOk(f.key) && f.purpose.trim() && f.data_class && !errs.budget
  return (
    <div className="page" style={{ maxWidth: 1080 }}>
      <PageHead crumb={[['과제', '/projects'], ['과제 등록']]} title="과제 등록" />
      <div className="grid mt16" style={{ gridTemplateColumns: '1.3fr 1fr', gap: 18, alignItems: 'start' }}>
        <Card>
          <Field label="과제 이름" error={errs.name}><input className="input pjn-name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="예) 마케팅 콘텐츠 AI" /></Field>
          <Field label="과제 키" hint={f.key && keyOk(f.key) ? `저장 공간 ${schemaOf(f.key)} · 그룹 agt-${f.key}-…` : '그룹 · 저장 공간 이름에 쓰입니다 — 나중에 바꿀 수 없습니다'} error={errs.key}>
            <input className="input pjn-key mono" value={f.key} onChange={(e) => setF({ ...f, key: e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, '') })} placeholder="예) marketing-ai" />
          </Field>
          <Field label="무엇을 하려는 과제인가요"><textarea className="textarea pjn-purpose" rows={3} value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} placeholder="어떤 업무를 어떤 에이전트로 돕는지 한두 문장" /></Field>
          <div className="grid g2" style={{ gap: 12 }}>
            <Field label="과제 오너" hint={who.isAdmin ? '비우면 나' : '등록하는 사람이 과제 오너입니다'}>
              <PersonField value={f.owner_email} onChange={(v) => setF({ ...f, owner_email: v })} disabled={!who.isAdmin} placeholder={me || '나'} />
            </Field>
            <Field label="예상 사용자">
              <div className="chips">{USERS_OPTS.map((o) => <Chip key={o} size="sm" on={f.users === o} onClick={() => setF({ ...f, users: f.users === o ? '' : o })}>{o}</Chip>)}</div>
            </Field>
          </div>
          <Field label="부서" hint={`현황 대시보드 부서 칩 · 비용 태그에 씀${deptDefault ? ` — 기본 = 과제 오너 소속(${deptDefault})` : ''}`}>
            <input className="input pjn-dept" style={{ maxWidth: 260 }} value={f.dept} onChange={(e) => setF({ ...f, dept: e.target.value })} placeholder={deptDefault || '예) 마케팅팀'} />
          </Field>
          <Field label="함께 만들 사람" hint="준비가 끝나면 만드는 사람으로 넣습니다 (나중에 초대해도 됨)">
            <PersonField multi values={invite} onValues={setInvite} placeholder="이름 · 이메일로 찾기" />
          </Field>
          <Field label="월 예산 (USD)" hint="목록가 USD 기준 · 80% 에서 알림 · 넘으면 알림만 (나중에 바꿀 수 있음) — 비우면 과제 기본값" error={errs.budget}>
            <div className="row nowrap"><input className="input pjn-budget" style={{ maxWidth: 200 }} inputMode="decimal" value={f.budget} onChange={(e) => setF({ ...f, budget: e.target.value })} placeholder="예) 300" />
              {!!krwRef(budgetN, fx) && <span className="xsmall muted pjn-krw">{krwRef(budgetN, fx)}</span>}</div>
          </Field>
          <Field label="다룰 데이터의 민감도" hint="정책 등급 — 승인 때 관리자가 등급을 확정합니다">
            <div className="chips pjn-sens">{SENS.map(([k, l, h]) => <Chip key={k} on={f.data_class === k} onClick={() => setF({ ...f, data_class: k })}><span title={h}>{l}</span></Chip>)}</div>
          </Field>
          {m.error && !errs.key && !errs.name && <ErrorState error={m.error} compact />}
          <Button variant="primary" className="pjn-send mt8" disabled={!ready || m.isPending} onClick={() => m.mutate()}>{m.isPending ? '보내는 중…' : '등록 신청'}</Button>
        </Card>
        <Card>
          <b className="strong">승인되면 자동으로 생기는 것</b>
          <div className="stack tight mt12">
            {AUTO.map(([ic, t, d]) => (
              <div key={t} className="att row nowrap" style={{ gap: 10, alignItems: 'flex-start' }}><Icon name={ic as any} size={16} />
                <div><div className="an small">{t}</div><div className="xsmall muted">{t === '부서 태그' && (f.dept || deptDefault) ? `${f.dept || deptDefault} — ${d}` : d}</div></div></div>
            ))}
          </div>
          <div className="xsmall muted mt12">보통 승인 후 3분 안에 준비가 끝납니다.</div>
        </Card>
      </div>
    </div>
  )
}

// ── 상세 머리 ──────────────────────────────────────────────────────────────────
/** 탭에 넘기는 값. d.project · d.agents 는 다른 트랙 탭(코딩 에이전트 등)이 쓰는 v2 모양 그대로 둠. */
export interface PCtx { p: ProjectView; d: any; key: string; refresh: () => void; canOwn: boolean }

export function ProjectDetail() {
  const { key = '' } = useParams()
  const qc = useQueryClient()
  const who = useWho()
  const nav = useNavigate()
  const q = useProject(key)
  if (q.isLoading) return <div className="page"><Loading rows={6} /></div>
  if (q.error || !q.data) return <div className="page"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  const p = q.data
  const agents = p.agents_list || []
  const refresh = () => { qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['me'] }) }
  const ctx: PCtx = { p, key, refresh, canOwn: !p.life && (p.can_own || who.ownerOf(key)),
    d: { project: { ...p, owner_email: p.owner_email }, agents, roles: p.roles, retired: 0 } }
  const active = p.status === 'active'
  return (
    <div className="page">
      <DetailHead crumb={[['과제', '/projects'], [p.name]]} title={p.name}
        badges={<><StatusB p={p} /><Badge tone="outline">{who.pjRoleLabel(key)}</Badge>{who.isAdmin && !p.roles.some((r) => r !== 'admin') && <Badge tone="outline" title="관리 목적 — 구성원이 아니어도 모든 과제를 봅니다">관리자 전체 조회</Badge>}</>}
        meta={<span>과제 오너 {p.owner_email}{p.dept ? ` · ${p.dept}` : ''} · {p.sens_label}</span>}
        actions={active && ctx.canOwn && !p.life ? <>
          <Button icon="users" onClick={() => nav(`/projects/${key}/members?add=1`)}>구성원 초대</Button>
          <Button variant="primary" icon="plus" onClick={() => nav(`/agents/new?project=${key}`)}>에이전트 넣기 · 만들기</Button>
        </> : undefined} />
      {p.life === 'archived' && <div className="mb16"><Note tone="info" actions={who.isAdmin && <ProjectMenu p={p} />}>
        <span className="pj-archived">보관된 과제입니다{p.life_detail?.why ? ` — ${p.life_detail.why}` : ''} · 에이전트는 지금처럼 동작하고, 구성원 · 설정 · 한도는 바꿀 수 없습니다. 되살리기는 플랫폼 관리자가 합니다.</span></Note></div>}
      {!active && <PrepBanner p={p} />}
      <DetailTabs kind="project" base={`/projects/${key}`} ctx={ctx} />
    </div>
  )
}

/** 준비 전 · 중 머리 아래 띠 — 신청 상태 한 줄 + 신청자 단추(취소 · 고쳐서 다시 요청). */
function PrepBanner({ p }: { p: ProjectView }) {
  const qc = useQueryClient()
  const who = useWho()
  const mine = (who.me?.email || '').toLowerCase() === p.created_by.toLowerCase()
  const [fix, setFix] = useState(false)
  const cancel = useMutation({ mutationFn: () => api(`/api/projects/${p.key}/cancel`, { method: 'POST' }),
    onSuccess: () => { toast('신청을 취소했습니다'); qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['inbox'] }) } })
  const s = p.request.state
  const msg: Record<string, string> = {
    waiting: '관리자 승인을 기다리고 있습니다 — 승인되면 알림으로 알려 드립니다',
    returned: `관리자가 고쳐서 다시 요청해 달라고 했습니다 — ${p.request.comment || ''}`,
    preparing: '승인됨 — 그룹 · 저장 공간 · 모델 서비스를 만드는 중입니다',
    failed: '준비가 끝나지 못했습니다 — 관리자가 다시 시도합니다',
    rejected: `반려됨 — ${p.request.comment || ''}`, canceled: '신청을 취소했습니다',
  }
  return (
    <div className="mb16">
      <Note tone={REQ_TONE[s] === 'err' ? 'err' : REQ_TONE[s] === 'warn' ? 'warn' : 'info'}
        actions={mine && <>
          {s === 'waiting' && <Button size="sm" variant="ghost" disabled={cancel.isPending} onClick={() => window.confirm('신청을 취소할까요?') && cancel.mutate()}>신청 취소</Button>}
          {s === 'returned' && <Button size="sm" variant="primary" className="pj-resubmit" onClick={() => setFix(true)}>고쳐서 다시 요청</Button>}
        </>}>{msg[s] || p.request.label}</Note>
      {fix && <ResubmitForm p={p} onClose={() => setFix(false)} />}
    </div>
  )
}

function ResubmitForm({ p, onClose }: { p: ProjectView; onClose: () => void }) {
  const qc = useQueryClient()
  const [purpose, setPurpose] = useState(p.purpose)
  const [fixTxt, setFixTxt] = useState('')
  const m = useMutation({ mutationFn: () => api(`/api/projects/${p.key}/resubmit`, { method: 'POST', json: { purpose, fix: fixTxt } }),
    onSuccess: () => { toast('다시 요청했습니다 — 관리자 작업함 "과제 등록"으로 갑니다'); qc.invalidateQueries({ queryKey: ['projects'] }); onClose() } })
  return (
    <Card className="mt8">
      <Field label="관리자가 남긴 사유"><div className="small">{p.request.comment || '—'}</div></Field>
      <Field label="목적"><textarea className="textarea" rows={3} value={purpose} onChange={(e) => setPurpose(e.target.value)} /></Field>
      <Field label="고친 점"><input className="input" value={fixTxt} onChange={(e) => setFixTxt(e.target.value)} placeholder="예) 쓰려는 데이터 읽기 권한 요청을 넣었습니다" /></Field>
      {m.error && <ErrorState error={m.error} compact />}
      <div className="row"><Button onClick={onClose}>닫기</Button><Button variant="primary" disabled={!purpose.trim() || !fixTxt.trim() || m.isPending} onClick={() => m.mutate()}>다시 요청</Button></div>
    </Card>
  )
}

export { PrepCard }
