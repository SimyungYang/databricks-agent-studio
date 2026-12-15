// 과제 상세 탭 (목업 순서) — 개요 · 에이전트 · 도구 · 모델 · 한도 · 구성원 · 권한 · 품질 · 비용 · 예산 · 감사 · 설정 (T190B).
// 다른 트랙 탭은 등록 규약으로 끼움: 코딩 에이전트(K) order 25 · 사람 승인(D) order 85. 기술 식별자는 "자세히" 안에만.
import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, Details, EmptyState, ErrorState, Field, Kpi, Loading, Modal, Note, Pagination, StatusBadge, fmtAgo, fmtTime,
  paginate, toast, usePageParams,
} from '../../shared/kit'
import type { TabDef } from '../define'
import { ModelRules } from './ModelRules'
import { LifeEndCard } from './ProjectMenu'
import { PersonField } from './PersonField'
import { PrepCard } from './PrepSteps'
import type { PCtx } from './ProjectsPages'
import { ROLE_LABEL } from './ProjectsPages'
import { ROLE, krwRef, pjKeys, usd, useWho } from './api'
import { ApiError } from '../../api/client'

const PRIV_TEXT: Record<string, string> = {
  USE_CATALOG: '카탈로그 쓰기', USE_SCHEMA: '저장 공간 쓰기', SELECT: '표 읽기', MODIFY: '표 바꾸기', CREATE_TABLE: '표 만들기',
  READ_VOLUME: '문서 읽기', WRITE_VOLUME: '문서 올리기', EXECUTE: '함수 · 모델 실행', ALL_PRIVILEGES: '모든 권한', CREATE_FUNCTION: '함수 만들기',
  CREATE_MODEL: '모델 등록', CREATE_VOLUME: '폴더 만들기', MANAGE: '관리',
}
export function groupRole(group: string): string {
  const m = /-(owners|developers|users)$/.exec(group)
  return m ? `${ROLE_LABEL[m[1]]} 그룹` : group
}

function useCost(key: string, days: number, enabled = true) {
  return useQuery({ queryKey: pjKeys.cost(key, days), enabled, retry: false, queryFn: () => api<any>(`/api/projects/${key}/cost?days=${days}`) })
}
function useMembers(key: string, enabled = true) {
  return useQuery({ queryKey: pjKeys.members(key), enabled, retry: false, queryFn: () => api<any>(`/api/projects/${key}/members`) })
}

function Overview({ c }: { c: PCtx }) {
  const nav = useNavigate()
  const active = c.p.status === 'active'
  const cost = useCost(c.key, 30, active && c.canOwn)
  const mem = useMembers(c.key, active)
  const ql = useQuery({ queryKey: ['quality', 'summary', c.key], enabled: active && c.d.agents.length > 0, retry: false,
    queryFn: () => api<any>(`/api/quality/summary?project=${c.key}`) })
  const qItems: any[] = ql.data?.items || []
  const cnt = mem.data?.counts
  const cd = cost.data
  return (
    <div className="stack">
      {active && (
        <div className="grid g4 pj-ov-kpi">
          <Kpi k="에이전트" v={`${c.d.agents.length}개`} d={`게시 ${c.d.agents.filter((a: any) => ['listed', 'certified'].includes(a.hub_status)).length}`} />
          <Kpi k="구성원" v={cnt ? `${cnt.people}명` : '—'} d={cnt ? `${ROLE.owners[0]} ${cnt.owners} · ${ROLE.developers[0]} ${cnt.developers} · ${ROLE.users[0]} ${cnt.users}` : mem.error ? '읽지 못함' : ''} />
          {c.canOwn && <Kpi k="이번 달 비용" v={cd?.state === 'ready' ? usd(cd.month_effective_usd, 2) : '집계 준비 중'}
            d={cd?.budget?.monthly_usd ? (cd.used_pct != null ? `월 예산의 ${cd.used_pct}%` : `월 예산 ${usd(cd.budget.monthly_usd)}`) : '예산 없음'} />}
          {c.canOwn && <Kpi k="평균 품질" v={ql.data?.avg_score != null ? `${ql.data.avg_score}점` : '—'} d={qItems.length ? `새 문제 ${ql.data?.totals?.new_issues ?? 0}건` : '게시 에이전트 없음'} />}
        </div>
      )}
      <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.3fr)', gap: 18, alignItems: 'start' }}>
        <PrepCard p={c.p} />
        <Card pad={false}>
          <div style={{ padding: '14px 16px 4px' }}><b className="strong">에이전트 품질 · 사용 요약</b></div>
          {!c.d.agents.length ? <div className="small muted" style={{ padding: 16 }}>아직 에이전트가 없습니다</div> : (
            <table className="tbl"><tbody>{c.d.agents.slice(0, 8).map((a: any) => {
              const q = qItems.find((x) => x.agent_id === a.id)
              return <tr key={a.id} className="click pj-ov-ag" onClick={() => nav(`/agents/${a.id}/quality`)}><td className="name">{a.display_name}</td>
                <td><StatusBadge value={a.hub_status} /></td><td className="small">{q?.score != null ? `${q.score}점` : '—'}</td></tr>
            })}</tbody></table>
          )}
        </Card>
      </div>
      <Card className="pj-intro">
        <b className="strong">과제 소개</b>
        <table className="tbl mt8"><tbody>{([['과제 오너', c.p.owner_email], ['부서', c.p.dept || '—'], ['하는 일', c.p.purpose], ['다룰 데이터', c.p.sens_label],
          ['예상 사용자', c.p.expected_users || '—'], ['신청한 사람', c.p.created_by]] as [string, string][]).map(([k, v]) => (
          <tr key={k}><td className="small muted" style={{ width: 140 }}>{k}</td><td className="small">{v}</td></tr>))}</tbody></table>
      </Card>
    </div>
  )
}

function ApiKeys({ c }: { c: PCtx }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['console', 'api-keys', c.key], retry: false, queryFn: () => api<any>(`/api/console/projects/${c.key}/api-keys`) })
  const [shown, setShown] = useState<any>(null)
  const [name, setName] = useState('')
  const [days, setDays] = useState(90)
  const issue = useMutation({ mutationFn: () => api<any>(`/api/console/projects/${c.key}/api-keys`, { method: 'POST', json: { name, lifetime_days: days } }),
    onSuccess: (r) => { setShown(r); setName(''); qc.invalidateQueries({ queryKey: ['console', 'api-keys', c.key] }) } })
  const revoke = useMutation({ mutationFn: (id: string) => api(`/api/console/projects/${c.key}/api-keys/${id}`, { method: 'DELETE' }),
    onSuccess: () => { toast('키를 회수했습니다'); qc.invalidateQueries({ queryKey: ['console', 'api-keys', c.key] }) } })
  const unavailable = q.error && (q.error as any).status === 404
  return (
    <div className="stack">
      <Note tone="info">과제 밖의 시스템이 이 과제의 에이전트를 부를 때 쓰는 키입니다. 키는 과제 서비스 계정의 OAuth 비밀이고, 발급할 때 한 번만 보입니다.</Note>
      {unavailable && <EmptyState icon="key" title="키 발급 기능이 아직 준비되지 않았습니다">에이전트 앱 배포 담당이 발급 기능을 만들면 여기서 발급 · 회수합니다.</EmptyState>}
      {q.error && !unavailable && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && (
        <>
          {c.canOwn && (
            <Card>
              <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1fr) 160px auto', alignItems: 'end' }}>
                <Field label="키 이름"><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="예: MES 연동 서버" /></Field>
                <Field label="유효 기간"><select className="select" value={days} onChange={(e) => setDays(+e.target.value)}><option value={30}>30일</option><option value={90}>90일</option><option value={365}>1년</option></select></Field>
                <div className="field"><Button variant="primary" disabled={name.trim().length < 2 || issue.isPending} onClick={() => issue.mutate()}>키 발급</Button></div>
              </div>
              {issue.error && <ErrorState error={issue.error} />}
            </Card>
          )}
          {shown && <Note tone="warn" actions={<Button size="sm" onClick={() => { navigator.clipboard?.writeText(shown.secret || ''); toast('복사했습니다') }}>복사</Button>}>
            지금 한 번만 보입니다 — 안전한 곳에 저장하세요. 이 창을 닫으면 다시 볼 수 없습니다.</Note>}
          <Card pad={false}><table className="tbl"><thead><tr><th>이름</th><th>만든 사람</th><th>만든 때</th><th>만료</th><th /></tr></thead>
            <tbody>{(q.data.items || []).map((k: any) => (
              <tr key={k.id}><td className="name">{k.name}</td><td className="small">{k.created_by}</td><td className="small">{fmtTime(k.created_at)}</td>
                <td className="small">{k.expires_at ? <span style={{ color: new Date(k.expires_at) < new Date() ? 'var(--c-err)' : undefined }}>{fmtTime(k.expires_at)}</span> : '—'}</td>
                <td>{c.canOwn && <Button size="xs" variant="ghost" disabled={revoke.isPending} onClick={() => confirm('이 키를 회수할까요? 쓰던 시스템은 바로 끊깁니다.') && revoke.mutate(k.id)}>회수</Button>}</td></tr>
            ))}
              {!(q.data.items || []).length && <tr><td colSpan={5} className="small muted">발급한 키가 없습니다</td></tr>}</tbody></table></Card>
        </>
      )}
    </div>
  )
}

function Agents({ c }: { c: PCtx }) {
  const nav = useNavigate()
  const pg = usePageParams(20, 'a')
  const { rows, total } = paginate(c.d.agents as any[], pg.page, pg.size)
  if (!c.d.agents.length) return <EmptyState icon="agent" title={c.d.retired ? `사용 중인 에이전트가 없습니다 (보관 ${c.d.retired}개)` : '이 과제의 에이전트가 없습니다'} action={<Button variant="primary" onClick={() => nav(`/agents/new?project=${c.key}`)}>에이전트 만들기</Button>} />
  return (
    <>
      <Card pad={false}><table className="tbl"><thead><tr><th>이름</th><th>상태</th><th>만든 때</th></tr></thead>
        <tbody>{rows.map((a: any) => (
          <tr key={a.id} className="click" onClick={() => nav(`/agents/${a.id}/build`)}><td className="name">{a.display_name}</td><td><StatusBadge value={a.hub_status} /></td>
            <td className="small muted">{fmtAgo(a.created_at)}</td></tr>
        ))}</tbody></table></Card>
      <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />
      {!!c.d.retired && <div className="xsmall muted">보관된 에이전트 {c.d.retired}개는 숨겼습니다.</div>}
    </>
  )
}

function useAccess(key: string) {
  return useQuery({ queryKey: ['policy', 'access', key], queryFn: () => api<any>(`/api/policy/projects/${key}/access`) })
}

function Members({ c }: { c: PCtx }) {
  const qc = useQueryClient()
  const [sp] = useSearchParams()
  const q = useMembers(c.key, c.p.status === 'active')
  const [adding, setAdding] = useState(sp.get('add') === '1')
  const [who, setWho] = useState<string[]>([])
  const [role, setRole] = useState('developers')
  const done = (m: string) => { toast(m); qc.invalidateQueries({ queryKey: pjKeys.members(c.key) }); qc.invalidateQueries({ queryKey: ['projects'] }) }
  const add = useMutation({
    mutationFn: async () => { for (const email of who) await api(`/api/projects/${c.key}/members`, { method: 'POST', json: { email, role } }) },
    onSuccess: () => { done(`${who.length}명을 ${ROLE[role][0]}(으)로 넣었습니다`); setWho([]); setAdding(false) },
    onError: (e: any) => { if (e instanceof ApiError && e.code === 'GROUP_WRITE_DENIED') { setDenied(e.body); setAdding(false) } },
  })
  const [denied, setDenied] = useState<any>(null)
  const onErr = (e: any) => { if (e instanceof ApiError && e.code === 'GROUP_WRITE_DENIED') setDenied(e.body); else toast(e?.message || '바꾸지 못했습니다', 'err') }
  const change = useMutation({
    mutationFn: ({ id, r }: { id: string; r: string | null }) => r ? api(`/api/projects/${c.key}/members/${id}`, { method: 'PUT', json: { role: r } })
      : api(`/api/projects/${c.key}/members/${id}`, { method: 'DELETE' }),
    onSuccess: (_r, v) => done(v.r ? `역할을 ${ROLE[v.r][0]}(으)로 바꿨습니다` : '과제에서 뺐습니다'),
    onError: onErr,
  })
  if (c.p.status !== 'active') return <EmptyState icon="users" title="준비가 끝나면 구성원을 넣을 수 있습니다">승인 · 준비가 끝나면 과제 오너 · 만드는 사람 · 쓰는 사람 그룹이 생깁니다.</EmptyState>
  if (q.isLoading) return <Loading rows={4} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const can = d.can_change
  return (
    <div className="stack">
      {!can && <Note tone="info">보기만 가능합니다 — 구성원 · 역할은 과제 오너가 바꿉니다</Note>}
      {denied && <GroupDenied d={denied} onClose={() => setDenied(null)} />}
      <div className="grid g3">
        {(['owners', 'developers', 'users'] as const).map((r) => <Card key={r}><div className="between"><b className="strong">{ROLE[r][0]}</b><span className="small">{d.counts[r]}명</span></div><div className="xsmall muted mt4">{ROLE[r][1]}</div></Card>)}
      </div>
      <Card pad={false}>
        <div className="between" style={{ padding: '14px 16px 4px' }}><b className="strong">구성원</b>
          {can && <Button size="sm" icon="plus" className="pj-mem-add" onClick={() => setAdding(true)}>구성원 초대</Button>}</div>
        <table className="tbl"><thead><tr><th>이름</th><th>역할</th><th>들어온 그룹</th><th /></tr></thead>
          <tbody>{d.items.map((m: any) => (
            <tr key={m.principal_id} className="pj-mem" data-email={m.email || ''}>
              <td><div className="name">{m.name}{m.is_record_owner && <Badge tone="outline">대표 오너</Badge>}</div><div className="desc">{m.email || (m.kind === 'sp' ? '서비스 주체' : m.kind === 'group' ? '그룹' : '')}</div></td>
              <td>{can && m.kind !== 'sp' ? (
                <select className="select pj-mem-role" style={{ width: 150 }} value={m.role || ''} disabled={change.isPending}
                  onChange={(e) => change.mutate({ id: m.principal_id, r: e.target.value })}>
                  {(['owners', 'developers', 'users'] as const).map((r) => <option key={r} value={r}>{ROLE[r][0]}</option>)}
                </select>) : <span className="small">{m.role_label}</span>}</td>
              <td className="xsmall muted">{(m.groups || []).map((g: string) => ROLE[g]?.[0] || g).join(' · ')}</td>
              <td>{can && m.kind !== 'sp' && <Button size="xs" variant="ghost" disabled={change.isPending}
                onClick={() => window.confirm(`${m.email || m.name} 님을 과제에서 뺄까요?`) && change.mutate({ id: m.principal_id, r: null })}>빼기</Button>}</td>
            </tr>
          ))}</tbody></table>
      </Card>
      <div className="xsmall muted">원본 {d.source} — 역할을 바꾸면 계정 그룹 구성원이 바로 바뀝니다. 에이전트 · 데이터 권한은 몇 분 안에 따라옵니다.</div>
      <Details rows={Object.values(d.groups).map((g: any) => [g.name, g.id || '없음'])}>
        <a className="link" href={d.links?.groups} target="_blank" rel="noreferrer">Databricks 에서 그룹 보기 ↗</a>
      </Details>
      {adding && (
        <Modal title="구성원 초대" onClose={() => setAdding(false)}
          footer={<><Button onClick={() => setAdding(false)}>닫기</Button><Button variant="primary" className="pj-mem-ok" disabled={!who.length || add.isPending} onClick={() => add.mutate()}>{add.isPending ? '넣는 중…' : '넣기'}</Button></>}>
          <Field label="사람"><PersonField multi values={who} onValues={setWho} placeholder="이름 · 이메일로 찾기" /></Field>
          <Field label="역할"><div className="chips">{(['owners', 'developers', 'users'] as const).map((r) => <Chip key={r} on={role === r} onClick={() => setRole(r)}>{ROLE[r][0]}</Chip>)}</div>
            <div className="xsmall muted mt4">{ROLE[role][1]}</div></Field>
          {add.error && <ErrorState error={add.error} compact />}
        </Modal>
      )}
    </div>
  )
}

/** 403 GROUP_WRITE_DENIED — 무엇이 막혔고 · 누가 · 무엇을 하면 풀리는지 (서버가 준 todo 그대로). */
function GroupDenied({ d, onClose }: { d: any; onClose: () => void }) {
  const msg = [d?.title, ...(d?.todo || [])].join('\n')
  return (
    <Note tone="warn" actions={<>
      <Button size="sm" onClick={() => { navigator.clipboard?.writeText(msg); toast('요청 문구를 복사했습니다 — 플랫폼 관리자에게 보내세요') }}>요청 문구 복사</Button>
      <Button size="sm" variant="ghost" onClick={onClose}>닫기</Button></>}>
      <div className="pj-denied"><b>{d?.title || '구성원을 바꾸지 못했습니다'}</b>
        <div className="small mt4">{d?.detail}</div>
        <div className="small mt8">누가 하나요: <b>{d?.who || '플랫폼 관리자'}</b></div>
        <ol className="small mt4" style={{ paddingLeft: 18, margin: 0 }}>{(d?.todo || []).map((t: string) => <li key={t}>{t}</li>)}</ol>
        {d?.links?.groups && <a className="link xsmall" href={d.links.groups} target="_blank" rel="noreferrer">Databricks 그룹 화면 ↗</a>}
      </div>
    </Note>
  )
}

function Access({ c }: { c: PCtx }) {
  const a = useAccess(c.key)
  if (a.isLoading) return <Loading rows={4} />
  if (a.error) return <ErrorState error={a.error} onRetry={() => a.refetch()} />
  const by: Record<string, Set<string>> = {}
  for (const g of a.data.grants) (by[g.principal] ||= new Set()).add(PRIV_TEXT[g.securable] || PRIV_TEXT[g.object] || g.securable)
  return (
    <div className="stack">
      <Note tone="info">에이전트는 질문한 사람의 권한으로 데이터를 읽습니다. 아래는 그룹마다 이 과제 저장 공간에서 할 수 있는 일입니다.</Note>
      <Card pad={false}><table className="tbl"><thead><tr><th>그룹</th><th>할 수 있는 일</th></tr></thead>
        <tbody>{Object.entries(by).map(([g, s]) => <tr key={g}><td className="name">{groupRole(g)}</td><td className="small">{[...s].join(' · ')}</td></tr>)}
          {!Object.keys(by).length && <tr><td colSpan={2} className="small muted">아직 권한 설정이 없습니다.</td></tr>}</tbody></table></Card>
      <Details rows={a.data.grants.slice(0, 40).map((g: any) => [g.principal, `${g.securable} ON ${g.object}`])}>
        {a.data.links?.catalog && <a className="link" href={a.data.links.catalog} target="_blank" rel="noreferrer">Databricks 에서 권한 보기</a>}
      </Details>
    </div>
  )
}

const TIER_HINT: Record<string, string> = { fast: '빠른형 — 짧은 답 · 분류', balanced: '균형형 — 대부분의 업무', powerful: '고성능형 — 긴 문서 · 복잡한 추론' }

function Model({ c }: { c: PCtx }) {
  return <div className="stack"><ModelRules projectKey={c.key} canOwn={c.canOwn} /><ModelPick c={c} /></div>
}

function ModelPick({ c }: { c: PCtx }) {
  const svc = useQuery({ queryKey: ['model', 'services'], queryFn: () => api<any>('/api/model/services') })
  const avail = useQuery({ queryKey: ['models', 'available', c.key], retry: false, queryFn: () => api<any>(`/api/models/available?project=${c.key}`) })
  const cat = useQuery({ queryKey: ['model', 'catalog'], queryFn: () => api<any>('/api/model/catalog') })
  const s = (svc.data?.items || []).find((i: any) => i.project_key === c.key)
  const [mode, setMode] = useState<'auto' | 'direct'>('direct')
  const [pick, setPick] = useState<string>('')
  const [tested, setTested] = useState<any>(null)
  const route = useMutation({ mutationFn: (model: string) => api<any>(`/api/model/services/${c.key}/route`, { method: 'POST', json: { model } }),
    onSuccess: () => toast('모델을 바꾸는 중입니다 — 1~2분 걸립니다') })
  const test = useMutation({ mutationFn: () => api<any>('/api/model/test', { method: 'POST', json: { project_key: c.key, prompt: '한 문장으로 자기소개를 해 주세요.' } }), onSuccess: setTested })
  if (svc.isLoading) return <Loading rows={4} />
  if (svc.error) return <ErrorState error={svc.error} onRetry={() => svc.refetch()} />
  if (!s) return <EmptyState title="모델 서비스가 아직 없습니다">과제 준비가 끝나면 만들어집니다.</EmptyState>
  const models: any[] = avail.data?.items || (cat.data?.items || []).map((m: any) => ({ name: m.name, display_name: m.name.replace('system.ai.', ''), tiers: m.tiers }))
  return (
    <div className="stack">
      <Card>
        <div className="between"><b className="strong">쓰는 모델</b>
          <div className="chips"><Chip size="sm" on={mode === 'auto'} onClick={() => setMode('auto')}>자동 (등급으로 고르기)</Chip><Chip size="sm" on={mode === 'direct'} onClick={() => setMode('direct')}>직접 고르기</Chip></div></div>
        <div className="small mt8">지금: <b>{(s.model || '').replace('system.ai.', '')}</b></div>
        {mode === 'auto' && (
          <div className="stack mt12">
            <div className="small muted">질문에 맞춰 등급 안의 모델을 고릅니다. 에이전트마다 등급을 덮어쓸 수 있습니다.</div>
            <div className="grid g3">{Object.entries(TIER_HINT).map(([k, v]) => <Card key={k} flat><div className="small strong">{v.split(' — ')[0]}</div><div className="xsmall muted">{v.split(' — ')[1]}</div></Card>)}</div>
            <Note tone="info">자동 고르기는 Unity AI Gateway 의 경로 설정을 씁니다 — 플랫폼 관리자가 등급별 모델을 정합니다.</Note>
          </div>
        )}
        {mode === 'direct' && (
          <div className="stack mt12">
            <table className="tbl"><thead><tr><th>모델</th><th>제공사</th><th>강점</th><th>상대 비용</th><th>속도</th><th>데이터</th><th /></tr></thead>
              <tbody>{models.map((m) => (
                <tr key={m.name}><td className="name">{m.label || m.display_name || m.name}</td><td className="small">{m.provider || '—'}</td><td className="small">{m.tier || (m.tiers || m.policy_tiers || []).join(', ') || '—'}</td>
                  <td className="small">{m.relative_cost ? ['낮음', '보통', '높음'][m.relative_cost - 1] || '—' : '—'}</td><td className="small">{m.speed || '—'}</td>
                  <td>{m.egress ? <Badge tone="warn">사외 전송</Badge> : <Badge tone="outline">사내 처리</Badge>}</td>
                  <td><input type="radio" name="model" checked={pick === m.name} onChange={() => setPick(m.name)} aria-label={m.name} /></td></tr>
              ))}</tbody></table>
            {!avail.data && <div className="xsmall muted">허용 모델 목록 서비스가 준비되면 제공사 · 비용 · 속도가 함께 나옵니다.</div>}
            {c.canOwn && <div className="row"><Button variant="primary" disabled={!pick || pick === s.model || route.isPending} onClick={() => route.mutate(pick)}>이 모델로 바꾸기</Button></div>}
            {route.error && <ErrorState error={route.error} />}
          </div>
        )}
      </Card>
      <div className="grid g2" style={{ alignItems: 'start' }}>
        <Card>
          <b className="strong">모델 시험</b>
          <Button size="sm" className="mt8" disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? '묻는 중…' : '한 문장 시험'}</Button>
          {tested && <div className="small mt8">{tested.text || tested.answer || JSON.stringify(tested).slice(0, 200)}</div>}
          {test.error && <ErrorState error={test.error} compact />}
        </Card>
      </div>
      <Details rows={[['모델 서비스', s.service], ['모델', s.model], ['한도 원문', JSON.stringify(s.limits || [])]]} />
    </div>
  )
}

function Tools({ c }: { c: PCtx }) {
  const nav = useNavigate()
  const t = useQuery({ queryKey: ['tools', 'catalog', c.key], queryFn: () => api<any>(`/api/tools/catalog?project=${c.key}`) })
  const pg = usePageParams(20, 't')
  if (t.isLoading) return <Loading rows={4} />
  if (t.error) return <ErrorState error={t.error} onRetry={() => t.refetch()} />
  const items = (t.data.items || []).filter((i: any) => i.source !== 'managed')
  const { rows, total } = paginate(items, pg.page, pg.size)
  return (
    <div className="stack">
      <div className="between"><span className="small muted">이 과제 전용 도구입니다. 공용 도구는 모든 과제가 씁니다.</span>
        {c.canOwn && <Button onClick={() => nav('/knowledge/new/external')}>외부 도구 연결</Button>}</div>
      {!items.length ? <EmptyState icon="tool" title="과제 전용 도구가 없습니다">외부 원천 갤러리에서 메시지 · 협업 도구를 연결하면 여기에 보입니다.</EmptyState> : (
        <><Card pad={false}><table className="tbl"><thead><tr><th>도구</th><th>종류</th><th>위험도</th><th>계정 연결</th></tr></thead>
          <tbody>{rows.map((i: any) => (
            <tr key={i.full_name}><td><div className="name">{i.label || i.name}</div><div className="desc">{i.comment || ''}</div></td>
              <td className="small">{i.kind === 'function' ? '함수' : '외부 도구'}</td>
              <td><Badge tone={i.risk === 'read' ? 'neutral' : 'warn'}>{({ read: '조회', write: '변경', external: '사외 전송' } as any)[i.risk] || i.risk}</Badge></td>
              <td className="small">{i.login_url ? <a className="link" href={i.login_url} target="_blank" rel="noreferrer">내 계정 연결</a> : '필요 없음'}</td></tr>
          ))}</tbody></table></Card>
          <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>
      )}
    </div>
  )
}

function Quality({ c }: { c: PCtx }) {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['quality', 'summary', c.key], retry: false, queryFn: () => api<any>(`/api/quality/summary?project=${c.key}`) })
  if (q.isLoading) return <Loading rows={3} />
  const items: any[] = q.data?.items || q.data?.agents || []
  if (q.error || !items.length) return <EmptyState icon="quality" title="품질 기록이 아직 없습니다">에이전트를 평가하면 여기서 비교합니다.</EmptyState>
  return (
    <div className="stack">
      <div className="grid g3">
        <Kpi k="평균 점수" v={q.data?.avg_score != null ? `${q.data.avg_score}점` : '—'} />
        <Kpi k="새 문제" v={`${items.reduce((s, a) => s + (a.open_issues || 0), 0)}건`} />
        <Kpi k="평가한 에이전트" v={`${items.filter((a) => a.score != null).length} / ${items.length}`} />
      </div>
      <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>점수</th><th>새 문제</th><th>마지막 평가</th></tr></thead>
        <tbody>{items.map((a) => (
          <tr key={a.agent_id || a.id} className="click" onClick={() => nav(`/agents/${a.agent_id || a.id}/quality`)}><td className="name">{a.display_name || a.name}</td>
            <td className="small">{a.score != null ? `${a.score}점` : '—'}</td><td className="small">{a.open_issues ?? '—'}</td><td className="small muted">{fmtAgo(a.last_eval_at)}</td></tr>
        ))}</tbody></table></Card>
    </div>
  )
}

function Cost({ c }: { c: PCtx }) {
  const [days, setDays] = useState(30)
  const q = useCost(c.key, days)
  const d = q.data
  const daily: any[] = d?.daily || []
  const byDay: Record<string, number> = {}
  for (const r of daily) byDay[String(r.day)] = (byDay[String(r.day)] || 0) + Number(r.effective_usd || 0)
  const days_ = Object.keys(byDay).sort()
  const max = Math.max(1, ...Object.values(byDay))
  const b = d?.budget
  return (
    <div className="stack">
      <div className="chips">{[7, 30, 90].map((n) => <Chip key={n} size="sm" on={days === n} onClick={() => setDays(n)}>{n}일</Chip>)}</div>
      {q.isLoading && <Loading rows={3} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {d && (
        <>
          {d.state === 'pending' && <Note tone="info"><span className="pj-cost-pending">{d.note}</span></Note>}
          <div className="grid g3">
            <Kpi k="이번 달 비용" v={d.state === 'ready' ? <>{usd(d.month_effective_usd, 2)}{!!krwRef(d.month_effective_usd, d.fx_krw_per_usd) && <span className="xsmall muted pj-krw"> {krwRef(d.month_effective_usd, d.fx_krw_per_usd)}</span>}</> : '집계 준비 중'} d={d.forecast_usd != null ? `이달 예상 ${usd(d.forecast_usd, 0)} (추정)` : d.basis} />
            <Kpi k="월 예산" v={b?.monthly_usd ? <>{usd(b.monthly_usd)}{!!krwRef(b.monthly_usd, d.fx_krw_per_usd) && <span className="xsmall muted pj-krw"> {krwRef(b.monthly_usd, d.fx_krw_per_usd)}</span>}</> : '없음'} d={b ? `${b.alert_pct ?? 80}% 에서 알림 · 넘으면 ${b.blocks || b.on_reach === 'block' ? '새 호출 막기' : '알림만'}` : '관리 › 비용 · 예산에서 정합니다'} />
            <Kpi k="예산 쓴 비율" v={d.used_pct != null ? `${d.used_pct}%` : '—'} d={b?.state ? ({ applied: 'Databricks 예산 적용됨', requested: '적용 요청함', pending_account: '계정 연결 뒤 적용', failed: '적용 실패' } as any)[b.state] || b.state : ''} />
          </div>
          {!!days_.length && (
            <Card><b className="strong">일별 비용</b>
              <div className="bars">{days_.map((k) => <div key={k} title={`${k}: ${usd(byDay[k], 2)}`} style={{ height: `${(byDay[k] / max) * 100}%` }} />)}</div>
            </Card>
          )}
          {!!(d.by_model || []).length && (
            <Card pad={false}><table className="tbl"><thead><tr><th>모델</th><th>비용</th></tr></thead>
              <tbody>{d.by_model.map((r: any) => <tr key={r.model}><td className="small">{String(r.model || '').replace('system.ai.', '')}</td><td className="small">{usd(r.effective_usd, 2)}</td></tr>)}</tbody></table></Card>
          )}
          <div className="xsmall muted">{d.basis}{b?.reason ? ` · ${b.reason}` : ''}</div>
        </>
      )}
    </div>
  )
}

function Settings({ c }: { c: PCtx }) {
  const qc = useQueryClient()
  const init = () => ({ name: c.p.name, purpose: c.p.purpose, dept: c.p.dept, budget: c.p.approval_values?.budget_usd ?? c.p.budget_usd ?? '' })
  const [v, setV] = useState<any>(init)
  useEffect(() => { setV(init()) }, [c.key])  // eslint-disable-line react-hooks/exhaustive-deps
  const dirty = JSON.stringify(v) !== JSON.stringify(init())
  const m = useMutation({
    mutationFn: () => api<any>(`/api/projects/${c.key}/settings`, { method: 'PUT', json: {
      name: v.name !== c.p.name ? v.name : null, purpose: v.purpose !== c.p.purpose ? v.purpose : null,
      dept: v.dept !== c.p.dept ? v.dept : null, budget_usd: String(v.budget) !== String(init().budget) && v.budget !== '' ? Number(v.budget) : null } }),
    onSuccess: (r) => { toast(r.job ? '저장했습니다 — 부서 태그 · 예산을 Databricks 에 다시 적용합니다' : '저장했습니다'); qc.invalidateQueries({ queryKey: ['projects'] }); c.refresh() },
  })
  const ro = !c.canOwn
  const who = useWho()
  return (<>
    <Card className="pj-settings" >
      {ro && <Note tone="info">보기만 가능합니다 — 설정은 과제 오너가 바꿉니다</Note>}
      <b className="strong">기본 정보</b>
      <div className="grid g2 mt8" style={{ gap: 12 }}>
        <Field label="과제 이름"><input className="input" disabled={ro} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field>
        <Field label="부서" hint="부서 칩 · 비용 태그에 씀"><input className="input" disabled={ro} value={v.dept} onChange={(e) => setV({ ...v, dept: e.target.value })} /></Field>
      </div>
      <Field label="하는 일"><textarea className="textarea" rows={3} disabled={ro} value={v.purpose} onChange={(e) => setV({ ...v, purpose: e.target.value })} /></Field>
      <Field label="월 예산 (USD)" hint="바꾸면 Databricks 계정 예산에 다시 적용합니다"><input className="input" style={{ maxWidth: 200 }} disabled={ro} inputMode="decimal" value={v.budget} onChange={(e) => setV({ ...v, budget: e.target.value.replace(/[^0-9.]/g, '') })} /></Field>
      <Details rows={[['과제 키', c.key], ['저장 공간', c.p.schema], ['그룹', `agt-${c.key}-owners · developers · users`], ['서비스 주체', `agt-${c.key}-sp`]]} />
      {m.error && <ErrorState error={m.error} compact />}
      {!ro && <Button variant="primary" className="mt8" disabled={!dirty || !String(v.name).trim() || m.isPending} onClick={() => m.mutate()}>저장</Button>}
    </Card>
    {c.p.roles.includes('owners') && !who.isAdmin && <LifeEndCard p={c.p} onChanged={c.refresh} />}
  </>)
}

function Audit({ c }: { c: PCtx }) {
  const q = useQuery({ queryKey: ['ops', 'audit', c.key], queryFn: () => api<any>(`/api/ops/audit?project=${c.key}&limit=500`) })
  const pg = usePageParams(20, 'au')
  if (q.isLoading) return <Loading rows={4} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const { rows, total } = paginate(q.data.items || [], pg.page, pg.size)
  if (!total) return <EmptyState title="기록이 없습니다" />
  return (
    <><Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>누가</th><th>무엇을</th><th>대상</th></tr></thead>
      <tbody>{rows.map((r: any) => <tr key={r.id}><td className="small">{fmtTime(r.at)}</td><td className="small">{r.actor}</td><td className="small">{actionText(r.action)}</td><td className="xsmall muted">{r.detail?.email || (r.target_type === "project" ? r.target_id : r.target_type)}</td></tr>)}</tbody></table></Card>
      <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>
  )
}

/** audit action code → words (unknown codes stay as they are). */
export function actionText(a: string): string {
  const M: Record<string, string> = {
    'project.register': '과제 등록 신청', 'project.approved': '과제 승인', 'project.returned': '보완 요청', 'project.rejected': '과제 반려',
    'project.resubmit': '고쳐서 다시 요청', 'project.cancel': '신청 취소', 'project.provision.submit': '과제 준비 시작',
    'project.provision.ok': '과제 준비 끝남', 'project.provision.failed': '과제 준비 실패', 'project.update': '기본 정보 바꿈',
    'project.member.role': '역할 바꿈', 'project.member.remove': '구성원 뺌', 'project.policy.apply': '정책 · 예산 적용',
    'project.member.add': '구성원 추가', 'model.route': '모델 변경', 'model.limits': '호출 한도 변경',
    'skill.create': '스킬 만들기', 'skill.draft.save': '스킬 초안 저장', 'connector.setup': '외부 원천 연결', 'connector.request': '원천 연결 요청',
    'data.genie.create': '정형 데이터 연결', 'data.search.create': '문서 연결', 'data.external.create': '외부 원천 등록', 'data.archive': '연결 보관',
    'tool.mcp.register': '외부 도구 등록', 'agent.publish': '에이전트 게시',
  }
  return M[a] || a
}

const owner = (c: PCtx, who: any) => c.canOwn || c.p.can_own || who.isAdmin
const active = (c: PCtx) => c.p.status === 'active'
const builder = (c: PCtx, who: any) => who.isAdmin || who.builderOf(c.key)
// order 은 10 단위 — 다른 트랙 탭이 사이에 끼움 (코딩 에이전트 25 · 사람 승인 85)
export const PROJECT_TABS: TabDef<PCtx>[] = [
  { kind: 'project', id: 'overview', label: '개요', order: 10, render: (c) => <Overview c={c} /> },
  { kind: 'project', id: 'agents', label: '에이전트', order: 20, render: (c) => <Agents c={c} />, count: (c) => c.d.agents.length, visible: active },
  { kind: 'project', id: 'tools', label: '도구', order: 30, render: (c) => <Tools c={c} />, visible: (c, w) => active(c) && builder(c, w) },
  { kind: 'project', id: 'model', label: '모델 · 한도', order: 40, render: (c) => <Model c={c} />, visible: (c, w) => active(c) && builder(c, w) },
  { kind: 'project', id: 'members', label: '구성원', order: 50, render: (c) => <Members c={c} /> },
  { kind: 'project', id: 'access', label: '권한', order: 60, render: (c) => <Access c={c} />, visible: (c, w) => active(c) && builder(c, w) },
  { kind: 'project', id: 'quality', label: '품질', order: 70, render: (c) => <Quality c={c} />, visible: (c, w) => c.d.agents.length > 0 && builder(c, w) },
  { kind: 'project', id: 'cost', label: '비용 · 예산', order: 80, render: (c) => <Cost c={c} />, visible: (c, w) => active(c) && builder(c, w) },
  { kind: 'project', id: 'audit', label: '감사', order: 90, render: (c) => <Audit c={c} />, visible: owner },
  { kind: 'project', id: 'api-keys', label: 'API 키', order: 95, render: (c) => <ApiKeys c={c} />, visible: (c, who) => active(c) && (c.canOwn || who.isAdmin) },
  { kind: 'project', id: 'settings', label: '설정', order: 100, render: (c) => <Settings c={c} />, visible: owner },
]
