// 연결 — 에이전트가 부르는 바깥 기능을 한곳에서: 도구 · MCP 서버 · 외부 에이전트(A2A) · 자격 증명.
// 원본은 모두 Databricks(UC 함수 · MCP 서비스 · UC 연결)이고, 자격 증명 값은 UC 연결에만 들어갑니다(화면 · 응답에 다시 나오지 않음).
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, Details, EmptyState, ErrorState, Field, Loading, Note, Pagination,
  Toggle, paginate, toast, usePageParams,
} from '../../shared/kit'
import { useMe } from '../../shared/me'
import { useWho } from '../../shared/role'
import { PoolsSection } from './Pools'


/** 만료 표시: 지남 = 빨강, 30일 안 = 주황 (기획 5.15.1). */
export function expiryState(expires: string, today = new Date()): 'expired' | 'soon' | 'ok' {
  const d = (new Date(expires).getTime() - today.getTime()) / 86400_000
  return d < 0 ? 'expired' : d <= 30 ? 'soon' : 'ok'
}
function expiryBadge(expires: string) {
  const st = expiryState(expires)
  return st === 'expired' ? <Badge tone="err">만료</Badge> : st === 'soon' ? <Badge tone="warn">곧 만료</Badge> : null
}

/** 영문 원문 설명은 한국어 한 줄로 바꾸고, 원문은 "자세히"에 둡니다. */
export function koDescription(i: { description?: string | null; comment?: string | null; kind?: string; source?: string; label?: string; name?: string }): string {
  const d = (i.description || i.comment || '').trim()
  if (/[가-힣]/.test(d)) return d
  const what = i.kind === 'mcp_service' ? 'MCP 서버' : '함수 도구'
  const who = i.source === 'managed' ? 'Databricks 기본 제공' : i.source === 'project' ? '과제 전용' : '공용'
  return `${who} ${what} — ${i.label || i.name || ''}${d ? ' (영문 설명은 자세히에)' : ''}`
}

export function AgentsTab() {
  const q = useQuery({ queryKey: ['hub', 'external-agents'], queryFn: () => api<any>('/api/hub/external-agents') })
  const pg = usePageParams(20)
  const { rows, total } = paginate(q.data?.items || [], pg.page, pg.size)
  return (
    <div className="stack">
      <p className="small muted">다른 회사 · 부서가 공개한 에이전트(A2A)를 연결해 허브에서 쓰거나, 내 에이전트의 협업 에이전트로 붙입니다.</p>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !total && <EmptyState icon="globe" title="연결한 외부 에이전트가 없습니다" />}
      {!!total && <><Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>제공</th><th>공개 범위</th></tr></thead>
        <tbody>{rows.map((a: any) => <tr key={a.id}><td><div className="name">{a.display_name}</div><div className="desc ellipsis">{a.description}</div></td>
          <td className="small">{a.provider || '외부'}</td><td className="small">{(a.allowed_groups || []).length ? '과제 구성원' : '전사'}</td></tr>)}</tbody></table></Card>
        <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>}
    </div>
  )
}

export function CredentialsTab() {
  const nav = useNavigate()
  const [sp, setSp] = useSearchParams()
  const scope = sp.get('scope') || ''
  const q = sp.get('q') || ''
  const pg = usePageParams(20)
  const r = useQuery({ queryKey: ['connectors', 'credentials', scope, q, pg.page, pg.size],
    queryFn: () => api<any>(`/api/connectors/credentials/list?scope=${scope}&q=${encodeURIComponent(q)}&page=${pg.page}&size=${pg.size}`) })
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); n.delete('page'); setSp(n, { replace: true }) }
  const test = useMutation({ mutationFn: (name: string) => api<any>(`/api/connectors/credentials/${encodeURIComponent(name)}/test`, { method: 'POST' }),
    onSuccess: (t) => toast(t.ok ? `연결됨 — ${t.result} (${t.ms}ms)` : `${t.result}`, t.ok ? 'ok' : 'err') })
  return (
    <div className="stack">
      <Note tone="info">원천마다 정식 계정 · 키를 범위(전사 · 과제 · 팀 · 개인)별로 등록합니다. 값은 Databricks 연결에만 저장되고 다시 보이지 않습니다.</Note>
      <div className="row nowrap">
        <input className="input" defaultValue={q} onKeyDown={(e) => e.key === 'Enter' && set('q', (e.target as HTMLInputElement).value)} placeholder="이름 · 원천 · 소유자로 찾기 (Enter)" aria-label="검색" />
        <div className="chips">{[['', '전체'], ['personal', '개인'], ['team', '팀'], ['project', '과제'], ['company', '전사']].map(([k, l]) => <Chip key={k} size="sm" on={scope === k} onClick={() => set('scope', k)}>{l}</Chip>)}</div>
      </div>
      {r.isLoading && <Loading rows={5} />}
      {r.error && <ErrorState error={r.error} onRetry={() => r.refetch()} />}
      {r.data && !r.data.items.length && <EmptyState icon="key" title="등록한 자격 증명이 없습니다" action={<Button variant="primary" onClick={() => nav('/connections/new?kind=credential')}>자격 증명 등록</Button>} />}
      {!!r.data?.items.length && <>
        <Card pad={false}><table className="tbl"><thead><tr><th>이름</th><th>원천</th><th>종류</th><th>범위</th><th>소유자</th><th>만료</th><th>호출 한도</th><th /></tr></thead>
          <tbody>{r.data.items.map((c: any) => (
            <tr key={c.name} className="click" onClick={() => nav(`/connections/c/${encodeURIComponent(c.name)}/overview`)}><td><div className="name">{c.display_name}</div>{c.same_source > 1 && <div className="desc">같은 원천 계정 {c.same_source}개</div>}</td>
              <td className="small">{c.source || '—'}</td><td><Badge tone="outline">{c.mcp ? 'MCP 서버' : c.type_label}</Badge></td>
              <td className="small">{c.scope_label}{c.project_key ? ` · ${c.project_key}` : ''}</td><td className="small">{c.mine ? '나' : c.owner}</td>
              <td className="small">{c.expires ? <>{c.expires} {expiryBadge(c.expires)}</> : '—'}</td>
              <td className="small">{c.limits?.per_minute ? `분당 ${c.limits.per_minute}회` : '—'}{c.limits?.cache_minutes ? ` · 캐시 ${c.limits.cache_minutes}분` : ''}</td>
              <td><Button size="sm" variant="ghost" disabled={test.isPending} onClick={(e) => { e.stopPropagation(); test.mutate(c.name) }}>연결 시험</Button></td></tr>
          ))}</tbody></table></Card>
        <Pagination page={r.data.page} size={pg.size} total={r.data.total} onPage={pg.setPage} onSize={pg.setSize} /></>}
      <div className="xsmall muted">이름을 누르면 마지막 사용 · 쓰는 에이전트 · 권한을 봅니다. 지우기는 Databricks 연결 화면에서 합니다.</div>
      <Details rows={(r.data?.items || []).map((c: any) => [c.display_name, c.name])} />
      <PoolsSection />
    </div>
  )
}

export function CredentialForm() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const who = useWho()
  const me = useMe()
  const [sp] = useSearchParams()
  const [f, setF] = useState<any>({ display_name: '', type: 'HTTP', scope: 'personal', project: '', team: '', url: '', host: '', port: '', user: '', secret: '',
    auth: 'bearer', mcp: sp.get('mcp') === '1', expires: '', per_minute: '', cache_minutes: '' })
  const set = (patch: any) => setF({ ...f, ...patch })
  const save = useMutation({
    mutationFn: () => api<any>('/api/connectors/credentials', { method: 'POST', json: { ...f, port: f.port ? +f.port : null, per_minute: f.per_minute ? +f.per_minute : null,
      cache_minutes: f.cache_minutes ? +f.cache_minutes : null, expires: f.expires || null, project: f.project || null, team: f.team || null, secret: f.secret || null } }),
    onSuccess: async (r) => {
      setF({ ...f, secret: '' })
      const t = await api<any>(`/api/connectors/credentials/${encodeURIComponent(r.name)}/test`, { method: 'POST' }).catch(() => null)
      toast(t?.ok ? `저장했고 연결도 됩니다 (${t.result})` : '저장했습니다 — 연결 시험은 목록에서 다시 해 보세요', t?.ok ? 'ok' : 'err')
      qc.invalidateQueries({ queryKey: ['connectors'] }); nav('/connections/credentials')
    },
  })
  const http = f.type === 'HTTP'
  const ready = f.display_name.trim().length >= 2 && (http ? /^https:\/\//.test(f.url) && (f.auth === 'none' || f.secret) : f.host && f.user && f.secret)
    && (f.scope !== 'project' || f.project)
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1fr) 300px', alignItems: 'start' }}>
      <Card>
        <div className="grid g2">
          <Field label="이름"><input className="input" value={f.display_name} onChange={(e) => set({ display_name: e.target.value })} placeholder="예: 공공데이터 포털 (품질팀 키)" /></Field>
          <Field label="종류"><select className="select" value={f.type} onChange={(e) => set({ type: e.target.value })}>
            <option value="HTTP">웹 · API · MCP 서버</option><option value="POSTGRESQL">PostgreSQL</option><option value="MYSQL">MySQL</option>
            <option value="SQLSERVER">SQL Server</option><option value="ORACLE">Oracle</option><option value="SNOWFLAKE">Snowflake</option><option value="SFTP">SFTP</option></select></Field>
        </div>
        <div className="grid g2">
          <Field label="쓰는 범위"><select className="select" value={f.scope} onChange={(e) => set({ scope: e.target.value })}>
            <option value="personal">개인 — 나만</option><option value="team">팀</option><option value="project">과제 — 과제 구성원</option>
            {who.isAdmin && <option value="company">전사 — 모든 과제</option>}</select></Field>
          {f.scope === 'project' && <Field label="과제"><select className="select" value={f.project} onChange={(e) => set({ project: e.target.value })}><option value="">고르기</option>
            {(me.data?.projects || []).filter((p) => p.status === 'active' && (who.isAdmin || p.roles.includes('owners') || p.roles.includes('developers'))).map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>}
          {f.scope === 'team' && <Field label="팀 이름"><input className="input" value={f.team} onChange={(e) => set({ team: e.target.value })} placeholder="예: 품질팀" /></Field>}
        </div>
        {http ? (
          <>
            <Field label="주소"><input className="input" value={f.url} onChange={(e) => set({ url: e.target.value })} placeholder="https://api.example.com/v1" /></Field>
            <div className="grid g2">
              <Field label="인증"><select className="select" value={f.auth} onChange={(e) => set({ auth: e.target.value })}><option value="bearer">토큰 · API 키</option><option value="none">인증 없음 (공개)</option></select></Field>
              {f.auth === 'bearer' && <Field label="토큰 · API 키" hint="저장한 뒤에는 다시 보이지 않습니다"><input className="input" type="password" autoComplete="new-password" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>}
            </div>
            <label className="row nowrap small mb16"><Toggle on={f.mcp} onChange={(v) => set({ mcp: v })} label="MCP 서버" />이 주소는 MCP 서버입니다 (에이전트 도구로 씀)</label>
          </>
        ) : (
          <div className="grid g2">
            <Field label="서버 주소"><input className="input" value={f.host} onChange={(e) => set({ host: e.target.value })} /></Field>
            <Field label="포트 (비우면 기본값)"><input className="input" type="number" value={f.port} onChange={(e) => set({ port: e.target.value })} /></Field>
            <Field label="사용자"><input className="input" autoComplete="off" value={f.user} onChange={(e) => set({ user: e.target.value })} /></Field>
            <Field label="비밀번호" hint="저장한 뒤에는 다시 보이지 않습니다"><input className="input" type="password" autoComplete="new-password" value={f.secret} onChange={(e) => set({ secret: e.target.value })} /></Field>
          </div>
        )}
        <div className="grid g3">
          <Field label="만료일 (선택)"><input className="input" type="date" value={f.expires} onChange={(e) => set({ expires: e.target.value })} /></Field>
          <Field label="분당 호출 한도 (선택)" hint="원천이 정한 한도 안에서"><input className="input" type="number" min={1} value={f.per_minute} onChange={(e) => set({ per_minute: e.target.value })} /></Field>
          <Field label="결과 캐시 (분, 선택)"><input className="input" type="number" min={0} value={f.cache_minutes} onChange={(e) => set({ cache_minutes: e.target.value })} /></Field>
        </div>
        {save.error && <ErrorState error={save.error} />}
        <div className="row"><Button variant="primary" disabled={!ready || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : '저장하고 연결 시험'}</Button></div>
      </Card>
      <Card flat>
        <b className="strong">알아 둘 것</b>
        <div className="stack tight mt8 small">
          <div>값은 Databricks 연결(Unity Catalog)에만 저장됩니다. 이 화면 · 기록에는 남지 않습니다.</div>
          <div>같은 원천에 여러 계정을 둘 수 있습니다 — 팀 · 과제마다 정식으로 받은 계정을 따로 쓰세요.</div>
          <div>여러 계정을 번갈아 써서 사이트의 이용 한도를 피하는 기능은 제공하지 않습니다.</div>
          <div>개인 로그인(OAuth)이 필요한 원천은 Databricks 연결 화면에서 로그인해 만듭니다.</div>
        </div>
      </Card>
    </div>
  )
}

export function AgentForm() {
  const nav = useNavigate()
  const me = useMe()
  const [f, setF] = useState({ card_url: '', display_name: '', project_key: '', open_to_all: false })
  const save = useMutation({ mutationFn: () => api('/api/hub/external-agents', { method: 'POST', json: { ...f, project_key: f.project_key || null, display_name: f.display_name || null } }),
    onSuccess: () => { toast('외부 에이전트를 연결했습니다'); nav('/connections/agents') } })
  return (
    <Card>
      <Field label="에이전트 카드 주소" hint="A2A 에이전트가 공개한 카드(agent card) 주소"><input className="input" value={f.card_url} onChange={(e) => setF({ ...f, card_url: e.target.value })} placeholder="https://partner.example.com/.well-known/agent.json" /></Field>
      <div className="grid g2">
        <Field label="보일 이름 (선택)"><input className="input" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} /></Field>
        <Field label="과제"><select className="select" value={f.project_key} onChange={(e) => setF({ ...f, project_key: e.target.value })}><option value="">고르기</option>
          {(me.data?.projects || []).filter((p) => p.status === 'active').map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>
      </div>
      <label className="row nowrap small mb16"><Toggle on={f.open_to_all} onChange={(v) => setF({ ...f, open_to_all: v })} label="전사 공개" />전사에 공개 (끄면 과제 구성원만)</label>
      {save.error && <ErrorState error={save.error} />}
      <Button variant="primary" disabled={!/^https:\/\//.test(f.card_url) || save.isPending} onClick={() => save.mutate()}>카드 읽고 연결</Button>
    </Card>
  )
}
