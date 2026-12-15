// 연결 (목업 ConnectionsList · ConnectionView · ConnectionNew 기준, T190E) — 원본은 UC 연결 · MCP 서비스 · UC 함수.
import { useMemo, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, Crumb, Details, EmptyState, ErrorState, Field, Icon, LinkTabs, Loading, Note, PageHead, Pagination,
  fmtTime, paginate, toast, usePageParams,
} from '../../shared/kit'
import { useMe } from '../../shared/me'
import { useWho } from '../../shared/role'
import { AgentAttachModal } from './AgentAttach'
import {
  RISK_WORD, inferRisk, matchQ, maxRisk, useConnections, useMcpTools,
  type Connection, type ProbeResult, type RiskWord,
} from './api'
import { AgentForm, AgentsTab, CredentialForm, CredentialsTab, koDescription } from './ConnectionsPages'
import { HttpToFunction, RiskBadge, ToolPicker } from './ToolPicker'
import { ConnMetrics, NoAuthNote, PublicCard, useNoAuthRule } from './E2'
import './e.css'

type Row = {
  id: string; name: string; sub: string; kind: 'http' | 'mcp' | 'agent'; kindLabel: string; from: string; fnCount: number | null
  uses: number | null; auth: string; href: string | null; login?: string | null
}
const KIND_CHIPS: [string, string][] = [['all', '전체'], ['http', 'HTTP 도구'], ['mcp', 'MCP 서버'], ['agent', '외부 에이전트'], ['cred', '자격 증명']]

/** 목록 행 하나로 — 과제 UC 연결 · 기본 제공 MCP · 외부 에이전트 (pure, 화면 시험용 export). */
export function connRows(conns: Connection[], managed: any[], ext: any[], projectName: (k: string | null) => string): Row[] {
  return [
    ...conns.map((c): Row => ({
      id: c.name, name: c.display_name, sub: c.comment || c.host || '', kind: c.kind, kindLabel: c.kind_label,
      from: `과제 ${projectName(c.project_key)}`, fnCount: c.kind === 'http' ? c.functions.length : null, uses: c.used_by.length,
      auth: c.auth_label, href: `/connections/uc/${encodeURIComponent(c.name)}/overview`, login: c.login_url,
    })),
    ...managed.map((m): Row => ({
      id: m.full_name, name: m.name, sub: koDescription(m), kind: 'mcp', kindLabel: 'MCP 서버', from: 'Databricks 기본 제공',
      fnCount: null, uses: null, auth: m.user_login ? '사용자별 계정 연결' : '사용자 본인 권한',
      href: `/connections/mcp/${encodeURIComponent(m.full_name)}/overview`, login: m.login_url,
    })),
    ...ext.map((a): Row => ({
      id: a.id, name: a.display_name, sub: a.description || '', kind: 'agent', kindLabel: '외부 에이전트', from: a.provider || '외부',
      fnCount: null, uses: null, auth: (a.allowed_groups || []).length ? '과제 구성원' : '전사', href: null,
    })),
  ]
}

export function ConnectionsHome() {
  const nav = useNavigate()
  const who = useWho()
  const me = useMe()
  const [sp, setSp] = useSearchParams()
  const { tab: legacy } = useParams()
  const k = sp.get('tab') || ({ tools: 'http', mcp: 'mcp', agents: 'agent', credentials: 'cred' } as Record<string, string>)[legacy || ''] || 'all'
  const [q, setQ] = useState('')
  const pg = usePageParams(20)
  const conns = useConnections()
  const managed = useQuery({ queryKey: ['tools', 'catalog', ''], queryFn: () => api<any>('/api/tools/catalog') })
  const ext = useQuery({ queryKey: ['hub', 'external-agents'], queryFn: () => api<any>('/api/hub/external-agents') })
  const pjName = (key: string | null) => (me.data?.projects || []).find((p) => p.key === key)?.name || key || ''
  const all = useMemo(() => connRows(conns.data?.items || [], (managed.data?.items || []).filter((i: any) => i.kind === 'mcp_service' && i.source === 'managed'),
    ext.data?.items || [], pjName), [conns.data, managed.data, ext.data, me.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const list = all.filter((r) => (k === 'all' || r.kind === k) && matchQ(q, r.name, r.sub, r.id))
  const { rows, total } = paginate(list, pg.page, pg.size)
  const setK = (v: string) => { const n = new URLSearchParams(sp); n.set('tab', v); n.delete('page'); setSp(n, { replace: true }) }
  const loading = conns.isLoading || managed.isLoading
  return (
    <div className="page">
      <PageHead title="연결" sub={who.isAdmin ? '관리자 — 모든 연결을 관리합니다' : '기본 제공 · 내 과제 연결을 씁니다 — 다른 과제 연결은 그 과제 구성원만 붙입니다'}
        actions={<>
          <Button onClick={() => nav('/connections/new?kind=credential')}>자격 증명 등록</Button>
          <Button onClick={() => setK('agent')}>외부 에이전트 {(ext.data?.items || []).length}</Button>
          <Button onClick={() => nav('/connections/functions/new')}>새 함수 도구</Button>
          <Button variant="primary" onClick={() => nav('/connections/new')}>새 연결</Button>
        </>} />
      <div className="between mb12">
        <div className="chips">{KIND_CHIPS.map(([key, l]) => (
          <Chip key={key} on={k === key} onClick={() => setK(key)}>{l} <span className="faint">{key === 'all' ? all.length : key === 'cred' ? '' : all.filter((r) => r.kind === key).length}</span></Chip>
        ))}</div>
        {k !== 'cred' && <input className="input" style={{ width: 280 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="연결 이름 찾기" aria-label="연결 찾기" />}
      </div>
      {k === 'cred' ? <CredentialsTab /> : k === 'agent' && !q ? <AgentsTab /> : <>
        {loading && <Loading rows={6} />}
        {conns.error && <ErrorState error={conns.error} onRetry={() => conns.refetch()} />}
        {!loading && !list.length && <EmptyState icon="tool" title={q ? `"${q}" 연결이 없습니다` : '아직 연결이 없습니다'}
          action={<Button variant="primary" onClick={() => nav('/connections/new')}>새 연결</Button>}>새 연결을 등록하거나 관리자에게 요청하세요.</EmptyState>}
        {!!rows.length && <>
          <Card pad={false}><table className="tbl">
            <thead><tr><th>이름</th><th>종류</th><th>제공</th><th>기능</th><th>쓰는 에이전트</th><th>인증</th><th /></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.kind + r.id} className={r.href ? 'click' : ''} onClick={() => r.href && nav(r.href)}>
                <td style={{ maxWidth: 420 }}><div className="name">{r.name}</div><div className="desc ellipsis">{r.sub}</div></td>
                <td><Badge tone="outline">{r.kindLabel}</Badge></td><td className="small">{r.from}</td>
                <td className="small">{r.fnCount == null ? '—' : `${r.fnCount}개`}</td><td className="small">{r.uses == null ? '—' : `${r.uses}개`}</td>
                <td className="small">{r.auth}</td>
                <td onClick={(e) => e.stopPropagation()}>{r.login && <a className="link small" href={r.login} target="_blank" rel="noreferrer">내 계정 연결</a>}</td>
              </tr>))}</tbody>
          </table></Card>
          <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />
        </>}
      </>}
    </div>
  )
}

// ── 상세 — 과제 UC 연결 (/connections/uc/:name) · 기본 제공 MCP (/connections/mcp/:full) ─────────────────
const TABS: [string, string][] = [['overview', '개요'], ['tools', '기능'], ['settings', '설정'], ['uses', '쓰는 에이전트'], ['test', '시험'], ['audit', '감사']]
const SCOPE_WORD: Record<string, string> = { me: '나만', project: '과제 · 팀', company: '전사' }

export function UcConnectionDetail() {
  const { name = '', tab = 'overview' } = useParams()
  const nav = useNavigate()
  const who = useWho()
  const d = useQuery({ queryKey: ['tools', 'connection', name], queryFn: () => api<Connection>(`/api/tools/connections/${encodeURIComponent(name)}`) })
  const [spec, setSpec] = useState<Record<string, any> | null>(null)
  if (d.isLoading) return <div className="page"><Loading rows={6} /></div>
  if (d.error || !d.data) return <div className="page"><ErrorState error={d.error || new Error('연결을 찾을 수 없습니다')} onRetry={() => d.refetch()} /></div>
  const c = d.data
  const base = `/connections/uc/${encodeURIComponent(name)}`
  const cur = TABS.some(([t]) => t === tab) ? tab : 'overview'
  return (
    <div className="page">
      <Crumb items={[['연결', '/connections'], [c.display_name]]} />
      <div className="between mb12" style={{ alignItems: 'flex-start' }}><div>
        <div className="row"><h1 className="page-title" style={{ fontSize: 21, margin: 0 }}>{c.display_name}</h1><Badge tone="outline">{c.kind_label}</Badge><RiskBadge risk={c.risk} /></div>
        <div className="small muted mt4">과제 {c.project_key} · {c.auth_label} · 쓰는 에이전트 {c.used_by.length}개</div></div>
        <div className="row">
          {c.login_url && <a className="btn" href={c.login_url} target="_blank" rel="noreferrer">내 계정 연결</a>}
          <Button onClick={() => nav(`${base}/test`)}>도구 시험</Button>
          <Button variant="primary" onClick={() => nav(`${base}/tools`)}>{c.kind === 'mcp' ? '기능 골라 에이전트에 붙이기' : '함수 도구로 만들기'}</Button>
        </div></div>
      <LinkTabs items={TABS.map(([id, label]) => ({ id, label, to: `${base}/${id}`, count: id === 'uses' ? c.used_by.length : id === 'tools' && c.kind === 'http' ? c.functions.length : null }))} />
      {cur === 'overview' && <div className="grid g2">
        <Card>{([['종류', c.kind_label], ['소속 과제', c.project_key || '—'], ['주소', `${c.host || ''}${c.base_path && c.base_path !== '/' ? c.base_path : ''}`],
          ['인증', c.auth_label], ['만든 사람', c.owner], ['공개 범위', SCOPE_WORD[c.scope || 'project'] || c.scope]] as [string, string][]).map(([k2, v]) => (
          <div key={k2} className="kv-row"><span className="k">{k2}</span><span className="v">{v}</span></div>))}</Card>
        <Card><b className="strong">하는 일</b><p className="small mt8">{c.comment || '설명이 없습니다 — 에이전트가 이 연결을 고를 때 읽는 설명입니다.'}</p>
          <div className="small muted mt8">{c.kind === 'mcp' ? '에이전트는 Unity AI Gateway 의 MCP 서비스로 부릅니다 — 고른 기능만 허용' : 'HTTP 연결은 함수 도구로 감싸 에이전트에 붙입니다 (기능 탭)'}</div></Card>
        <div style={{ gridColumn: '1 / -1' }}><ConnMetrics name={c.name} /></div>
      </div>}
      {cur === 'tools' && (c.kind === 'mcp'
        ? <McpToolsTab full={c.mcp_service} external onAttach={setSpec} />
        : <HttpTools c={c} onAttach={setSpec} />)}
      {cur === 'settings' && <><ScopeCard kind={c.mcp_service ? 'mcp_service' : 'connection'} full={c.mcp_service || c.name} project={c.project_key || ''} scope={c.scope} ucUrl={c.uc_url} />
        <PublicCard kind={c.mcp_service ? 'mcp_service' : 'connection'} full={c.mcp_service || c.name} pub={c.public} canRevoke={!!who.isAdmin || !!c.project_key} /></>}
      {cur === 'uses' && <UsesList uses={c.used_by} />}
      {cur === 'test' && <ConnTest c={c} />}
      {cur === 'audit' && <AuditList rows={c.audit || []} />}
      <Details rows={[['UC 연결', c.name], ['MCP 서비스', c.mcp_service || '—'], ['함수 도구', c.functions.join(', ') || '—'], ['Databricks 에서 열기', c.uc_url]]} />
      {spec && <AgentAttachModal what={c.display_name} tool={spec} toolKey={spec.service || spec.function} project={c.project_key} onClose={() => setSpec(null)} />}
    </div>
  )
}

/** 기본 제공 MCP (system.ai.*) — 개요 · 기능 · 쓰는 에이전트. 계정 연결이 필요한 것은 Databricks 화면으로. */
export function ManagedMcpDetail() {
  const { full = '', tab = 'overview' } = useParams()
  const nav = useNavigate()
  const cat = useQuery({ queryKey: ['tools', 'catalog', ''], queryFn: () => api<any>('/api/tools/catalog') })
  const uses = useQuery({ queryKey: ['tools', 'usage', full], queryFn: () => api<any>(`/api/tools/usage?name=${encodeURIComponent(full)}`) })
  const [spec, setSpec] = useState<Record<string, any> | null>(null)
  const m = (cat.data?.items || []).find((i: any) => i.full_name === full)
  const base = `/connections/mcp/${encodeURIComponent(full)}`
  const T: [string, string][] = [['overview', '개요'], ['tools', '기능'], ['uses', '쓰는 에이전트']]
  const cur = T.some(([t]) => t === tab) ? tab : 'overview'
  if (cat.isLoading) return <div className="page"><Loading rows={5} /></div>
  if (!m) return <div className="page"><EmptyState title="MCP 서버를 찾을 수 없습니다" action={<Button onClick={() => nav('/connections')}>연결 목록</Button>} /></div>
  const u = (uses.data?.items || []).map((i: any) => ({ agent_id: i.agent_id, name: i.display_name || i.name, project_key: i.project_key }))
  return (
    <div className="page">
      <Crumb items={[['연결', '/connections'], [m.name]]} />
      <div className="between mb12"><div><div className="row"><h1 className="page-title" style={{ fontSize: 21, margin: 0 }}>{m.name}</h1><Badge tone="outline">MCP 서버</Badge><Badge tone="info">Databricks 기본 제공</Badge></div>
        <div className="small muted mt4">{koDescription(m)}</div></div>
        <div className="row">{m.login_url && <a className="btn" href={m.login_url} target="_blank" rel="noreferrer">내 계정 연결</a>}
          <Button variant="primary" onClick={() => nav(`${base}/tools`)}>기능 골라 에이전트에 붙이기</Button></div></div>
      <LinkTabs items={T.map(([id, label]) => ({ id, label, to: `${base}/${id}`, count: id === 'uses' ? u.length : null }))} />
      {cur === 'overview' && <Card>{([['이름', full], ['제공', 'Databricks 기본 제공 (Unity AI Gateway)'], ['인증', m.user_login ? '사용자별 계정 연결 — 처음 부를 때 연결' : '부르는 사람 본인 권한'],
        ['설명', m.description || '—']] as [string, string][]).map(([k, v]) => <div key={k} className="kv-row"><span className="k">{k}</span><span className="v">{v}</span></div>)}</Card>}
      {cur === 'tools' && <McpToolsTab full={full} external={false} onAttach={setSpec} />}
      {cur === 'uses' && <UsesList uses={u} />}
      {spec && <AgentAttachModal what={m.name} tool={spec} toolKey={full} onClose={() => setSpec(null)} />}
    </div>
  )
}

function McpToolsTab({ full, external, onAttach }: { full: string | null; external: boolean; onAttach: (spec: Record<string, any>) => void }) {
  const t = useMcpTools(full ? `/api/tools/mcp/${full}/tools` : null)
  const [sel, setSel] = useState<string[] | null>(null)
  const tools = t.data?.tools || []
  const picked = sel ?? tools.filter((x) => x.selectable && inferRisk(x.name, x.description, external) === 'read').map((x) => x.name)
  const risk: RiskWord = maxRisk(tools.filter((x) => picked.includes(x.name)).map((x) => inferRisk(x.name, x.description, external)))
  if (!full) return <EmptyState title="MCP 서비스가 아직 없습니다" />
  return (
    <Card pad={false}>
      {t.isLoading && <div className="pad"><Loading rows={3} /></div>}
      {t.error && <div className="pad"><ErrorState error={t.error} onRetry={() => t.refetch()} /></div>}
      {t.data?.needs_login && <div className="pad"><Note tone="warn" actions={t.data.login_url && <a className="btn sm" href={t.data.login_url} target="_blank" rel="noreferrer">내 계정 연결</a>}>
        계정을 연결해야 기능 목록이 보입니다.</Note></div>}
      {!!tools.length && <>
        <table className="tbl"><thead><tr><th style={{ width: 36 }} /><th>기능</th><th>설명</th><th>위험도</th></tr></thead>
          <tbody>{tools.map((x) => {
            const on = picked.includes(x.name)
            return (
              <tr key={x.name} className={x.selectable ? 'click' : ''} onClick={() => x.selectable && setSel(on ? picked.filter((n) => n !== x.name) : [...picked, x.name])}>
                <td><input type="checkbox" readOnly disabled={!x.selectable} checked={on} aria-label={x.name} /></td>
                <td className="name mono">{x.name}</td><td className="small">{x.reason || x.description}</td>
                <td><RiskBadge risk={inferRisk(x.name, x.description, external)} /></td></tr>)
          })}</tbody></table>
        <div className="row pad" style={{ borderTop: '1px solid var(--c-line-soft)' }}>
          <span className="small muted grow">고른 기능 {picked.length}개 · 위험도 {RISK_WORD[risk]} — 조회만 기본으로 골라 둡니다. 쓰기 · 외부 전송은 부를 때 확인 카드</span>
          <Button variant="primary" disabled={!picked.length} onClick={() => onAttach({ kind: 'mcp_service', id: full.split('.').pop(), service: full, include_tools: picked,
            auth: 'user', risk, approval: risk === 'read' ? 'none' : 'ask' })}>에이전트에 붙이기</Button>
        </div></>}
    </Card>
  )
}

function HttpTools({ c, onAttach }: { c: Connection; onAttach: (spec: Record<string, any>) => void }) {
  const qc = useQueryClient()
  return (
    <div className="stack">
      {!!c.functions.length && <Card pad={false}><table className="tbl"><thead><tr><th>함수 도구</th><th /></tr></thead>
        <tbody>{c.functions.map((f) => <tr key={f}><td className="name mono">{f.split('.').pop()}<div className="desc">{f}</div></td>
          <td style={{ textAlign: 'right' }}><Button size="xs" variant="primary" onClick={() => onAttach({ kind: 'uc_function', id: f.split('.').pop(), function: f, auth: 'user' })}>에이전트에 붙이기</Button></td></tr>)}</tbody></table></Card>}
      <Card><b className="strong">새 함수 도구</b><div className="small muted mb8">이 연결로 부를 기능 하나를 정합니다 — 에이전트는 이 함수를 내 권한(부르는 사람 권한)으로 부릅니다.</div>
        {c.project_key && <HttpToFunction project={c.project_key} item={{ kind: 'http', kind_label: 'HTTP 연결', key: c.name, name: c.display_name, description: '', risk: null, spec: null }}
          onDone={() => qc.invalidateQueries({ queryKey: ['tools', 'connection', c.name] })} />}</Card>
    </div>
  )
}

function ScopeCard({ kind, full, project, scope, ucUrl }: { kind: string; full: string; project: string; scope?: string | null; ucUrl: string }) {
  const qc = useQueryClient()
  const [v, setV] = useState(scope || 'project')
  const [why, setWhy] = useState('')
  const save = useMutation({ mutationFn: () => api<any>('/api/tools/scope', { method: 'PUT', json: { kind, full_name: full, project_key: project, scope: v, reason: why } }),
    onSuccess: (r) => { toast(r.scope_request ? '전사 공개를 요청했습니다 — 플랫폼 관리자가 승인합니다' : r.revoked ? `전사 공개를 내리고 "${SCOPE_WORD[r.scope]}" 으로 바꿨습니다` : `공개 범위를 "${SCOPE_WORD[r.scope]}" 으로 바꿨습니다`); qc.invalidateQueries({ queryKey: ['tools'] }) } })
  return (
    <Card>
      <Field label="공개 범위" hint="나만 · 과제 · 팀은 바로 바뀝니다 · 전사 공개만 플랫폼 관리자 승인">
        <div className="chips">{(['me', 'project', 'company'] as const).map((s) => <Chip key={s} on={v === s} onClick={() => setV(s)}>{SCOPE_WORD[s]}</Chip>)}</div></Field>
      {v === 'company' && <Field label="요청 이유"><input className="input" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="예: 영업 · 마케팅 과제도 같은 날씨 정보를 씀" /></Field>}
      <div className="row"><Button variant="primary" disabled={save.isPending || (v === (scope || 'project'))} onClick={() => save.mutate()}>{v === 'company' ? '전사 공개 요청' : '저장'}</Button>
        <a className="link small" href={ucUrl} target="_blank" rel="noreferrer">권한 · 자격 증명은 Databricks 연결 화면에서</a></div>
      {save.error && <ErrorState error={save.error} compact />}
    </Card>
  )
}

function UsesList({ uses }: { uses: { agent_id: string; name: string; project_key: string }[] }) {
  const nav = useNavigate()
  if (!uses.length) return <EmptyState title="아직 쓰는 에이전트가 없습니다" />
  return <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>과제</th></tr></thead>
    <tbody>{uses.map((u) => <tr key={u.agent_id} className="click" onClick={() => nav(`/agents/${u.agent_id}/build`)}><td className="name">{u.name}</td><td className="small">{u.project_key}</td></tr>)}</tbody></table></Card>
}

const ACTION_LABEL: Record<string, string> = {
  'tool.connection.create': '연결 등록', 'tool.function.http': '함수 도구 만들기', 'tool.scope.set': '공개 범위 변경',
  'tool.scope.request': '전사 공개 요청', 'tool.scope.approve': '전사 공개 승인', 'tool.scope.reject': '전사 공개 반려', 'tool.mcp.register': 'MCP 등록',
}
function AuditList({ rows }: { rows: { at: string; actor: string; action: string; detail: any }[] }) {
  if (!rows.length) return <EmptyState title="아직 기록이 없습니다" />
  return <Card pad={false}><table className="tbl"><thead><tr><th>때</th><th>누가</th><th>무엇을</th></tr></thead>
    <tbody>{rows.map((r, i) => <tr key={i}><td className="small">{fmtTime(r.at)}</td><td className="small">{r.actor}</td>
      <td className="small">{ACTION_LABEL[r.action] || r.action}{r.detail?.scope ? ` · ${SCOPE_WORD[r.detail.scope] || r.detail.scope}` : ''}</td></tr>)}</tbody></table></Card>
}

function ConnTest({ c }: { c: Connection }) {
  const [path, setPath] = useState('')
  const [params, setParams] = useState('')
  const [tool, setTool] = useState('')
  const [args, setArgs] = useState('{}')
  const mt = useMcpTools(c.kind === 'mcp' && c.mcp_service ? `/api/tools/mcp/${c.mcp_service}/tools` : null)
  const argsOk = (() => { try { return typeof JSON.parse(args || '{}') === 'object' } catch { return false } })()
  const run = useMutation({ mutationFn: () => api<any>(`/api/tools/connections/${encodeURIComponent(c.name)}/test`, { method: 'POST', json: {
    path, params: Object.fromEntries(params.split('&').map((kv) => kv.split('=')).filter(([k]) => k).map(([k, v]) => [k.trim(), (v || '').trim()])),
    ...(tool ? { tool, arguments: JSON.parse(args || '{}') } : {}) } }) })
  const r = run.data
  return (
    <div className="grid g2" style={{ alignItems: 'start' }}>
      <Card><b className="strong">{c.kind === 'mcp' ? '기능 목록 불러 보기' : '한 번 불러 보기'}</b>
        <div className="small muted mb8">내 권한으로 부릅니다 — {c.kind === 'mcp' ? 'Unity AI Gateway 를 거쳐 tools/list · tools/call' : 'Databricks SQL 의 http_request 로, 결과는 저장하지 않음'}</div>
        {c.kind === 'http' && <>
          <Field label="경로 (연결 주소 뒤, 선택)"><input className="input mono" value={path} onChange={(e) => setPath(e.target.value)} placeholder="/items" /></Field>
          <Field label="질의 매개변수 (선택)"><input className="input mono" value={params} onChange={(e) => setParams(e.target.value)} placeholder="latitude=37.57&longitude=126.98" /></Field></>}
        {c.kind === 'mcp' && <>
          <Field label="불러 볼 기능 (선택)" hint="고르면 그 기능을 한 번 부릅니다 (tools/call) — 비우면 기능 목록만">
            <select className="select" aria-label="불러 볼 기능" value={tool} onChange={(e) => setTool(e.target.value)}>
              <option value="">기능 목록만</option>{(mt.data?.tools || []).map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}</select></Field>
          {tool && <Field label="입력 (JSON)" error={argsOk ? null : 'JSON 객체로 넣으세요'}><textarea className="textarea mono" rows={3} aria-label="기능 입력" value={args} onChange={(e) => setArgs(e.target.value)} /></Field>}</>}
        <Button variant="primary" disabled={run.isPending || !argsOk} onClick={() => run.mutate()}>{run.isPending ? '부르는 중…' : '내 권한으로 불러 보기'}</Button>
        {run.error && <ErrorState error={run.error} compact />}</Card>
      <Card><b className="strong">결과</b>
        {!r ? <div className="small muted mt8">불러 보면 결과와 걸린 시간이 여기 보입니다</div> : <>
          <Note tone={r.ok ? 'ok' : 'warn'}>{r.ok ? `성공${r.code ? ` — ${r.code}` : ''} · ${r.ms}ms` : `실패${r.code ? ` — ${r.code}` : ''} · ${r.reason || ''}`}</Note>
          <div className="code-box mt8">{r.response}</div>
          {r.via && <div className="xsmall muted mt4">경로: {r.via}</div>}</>}</Card>
    </div>
  )
}

// ── 새 연결 마법사 — 종류 → 주소 · 인증 → 시험 호출 → 기능 확인 → 허용 범위 ─────────────────────────────
const KIND_CARDS: [string, string, string][] = [
  ['http', 'HTTP 도구', '사내 · 외부 API 주소 — 정해진 조회 · 처리를 함수 도구로'],
  ['mcp', 'MCP 서버', '외부 MCP 서버 — 여러 기능을 한 번에, 고른 기능만'],
  ['agent', '외부 에이전트 (A2A)', '협력사 · 다른 플랫폼의 에이전트를 부르기'],
  ['credential', '자격 증명', '원천마다 쓰는 계정 · 토큰 (과제 · 팀 · 개인)'],
]
const AUTHS: [string, string][] = [['none', '없음 (허용 도메인 · 공개 API)'], ['bearer', '과제 공용 토큰'], ['oauth_u2m', '사용자별 계정 연결 (OAuth)']]

export function ConnectionNew() {
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const me = useMe()
  const who = useWho()
  const [kind, setKind] = useState<string | null>(sp.get('kind'))
  const [st, setSt] = useState(sp.get('kind') ? 1 : 0)
  const [url, setUrl] = useState('')
  const [auth, setAuth] = useState('none')
  const [token, setToken] = useState('')
  const [probe, setProbe] = useState<ProbeResult | null>(null)
  const [on, setOn] = useState<string[] | null>(null)
  const myPjs = (me.data?.projects || []).filter((p: any) => p.status === 'active')
  const [pj, setPj] = useState(sp.get('project') || myPjs[0]?.key || '')
  const [nm, setNm] = useState('')
  const [disp, setDisp] = useState('')
  const [desc, setDesc] = useState('')
  const [scope, setScope] = useState('project')
  const steps = ['종류 고르기', '주소 · 인증', '시험 호출', ...(kind === 'mcp' ? ['기능 확인'] : []), '허용 범위']
  const sn = steps[st]
  const urlOk = /^https:\/\/[^\s/]+\.[^\s/]+\S*$/.test(url)
  const tools = probe?.tools || []
  const picked = on ?? tools.filter((t) => !t.blocked && t.risk === 'read').map((t) => t.name)
  const pjRole = myPjs.find((p: any) => p.key === pj)?.role
  const tokLock = auth === 'bearer' && !who.isAdmin && pjRole !== 'owner'
  const slug = (nm || (url ? new URL(urlOk ? url : 'https://x.y').hostname.split('.').slice(-2, -1)[0] : '')).toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '')
  const rule = useNoAuthRule(url, auth === 'none' && (kind === 'http' || kind === 'mcp'))
  const doProbe = useMutation({ mutationFn: () => api<ProbeResult>('/api/tools/connections/probe', { method: 'POST', json: { kind, url, auth: auth === 'bearer' ? 'bearer' : 'none', bearer_token: auth === 'bearer' ? token : null } }),
    onSuccess: (r) => { setProbe(r); setOn(null) } })
  const save = useMutation({
    mutationFn: () => api<any>('/api/tools/connections', { method: 'POST', json: { project_key: pj, kind, name: slug, display_name: disp || slug, description: desc,
      url: kind === 'http' && urlOk ? url.split('?')[0] : url, auth, bearer_token: auth === 'bearer' ? token : null, include_tools: kind === 'mcp' ? picked : [], scope } }),
    onSuccess: (r) => {
      toast(r.scope_request ? '등록했습니다 — 지금은 과제 · 팀 공개, 전사 공개는 관리자 승인 뒤' : '등록했습니다')
      qc.invalidateQueries({ queryKey: ['tools'] }); qc.invalidateQueries({ queryKey: ['pick'] })
      nav(`/connections/uc/${encodeURIComponent(r.connection)}/${kind === 'http' ? 'tools' : 'overview'}`)
    },
  })
  if (kind === 'credential' || kind === 'agent') return (
    <div className="page"><PageHead crumb={[['연결', '/connections'], [kind === 'agent' ? '외부 에이전트 연결' : '자격 증명 등록']]} title={kind === 'agent' ? '외부 에이전트 연결' : '자격 증명 등록'} />
      {kind === 'agent' ? <AgentForm /> : <CredentialForm />}</div>)
  const why = sn === '종류 고르기' && !kind ? '종류를 고르세요' : sn === '주소 · 인증' && !urlOk ? 'https:// 로 시작하는 주소를 넣으세요'
    : sn === '주소 · 인증' && auth === 'none' && rule.data && !rule.data.allowed ? rule.data.reason || '인증 없이 연결할 수 없는 주소입니다'
    : sn === '주소 · 인증' && auth === 'oauth_u2m' ? '사용자별 계정 연결은 Databricks 연결 화면에서 만듭니다' : sn === '주소 · 인증' && auth === 'bearer' && !token ? '토큰을 넣으세요'
      : sn === '시험 호출' && !probe?.ok ? '시험 호출이 성공해야 다음으로 갑니다' : sn === '기능 확인' && !picked.length ? '기능을 하나 이상 고르세요' : ''
  const saveWhy = !pj ? '소속 과제를 고르세요' : !/^[a-z][a-z0-9_]{1,40}$/.test(slug) ? '이름은 영문 소문자로 시작, 소문자 · 숫자 · 밑줄' : tokLock ? '과제 공용 토큰은 그 과제 오너만 등록합니다 — 내가 오너인 과제를 고르거나 인증을 바꾸세요' : ''
  return (
    <div className="page">
      <Crumb items={[['연결', '/connections'], ['새 연결']]} />
      <h1 className="page-title mb12">새 연결</h1>
      <div className="e-steps">{steps.map((s, i) => <span key={s} className={`e-step${i < st ? ' done' : i === st ? ' on' : ''}`} onClick={() => i < st && setSt(i)}><span className="n">{i < st ? <Icon name="check" size={11} strokeWidth={3} /> : i + 1}</span>{s}</span>)}</div>
      <Card>
        <h3 style={{ fontSize: 17, marginBottom: 14 }}>{st + 1}. {sn}</h3>
        {sn === '종류 고르기' && <div className="grid g4" style={{ gap: 10 }}>{KIND_CARDS.map(([k2, t, d]) => (
          <button key={k2} type="button" className={`card kind-card${kind === k2 ? ' on' : ''}`} onClick={() => setKind(k2)}><span className="kt">{t}</span><span className="kd">{d}</span></button>))}</div>}
        {sn === '주소 · 인증' && <>
          <Field label={kind === 'mcp' ? 'MCP 서버 주소' : 'API 주소'} hint={kind === 'mcp' ? 'Streamable HTTP 를 지원하는 MCP 서버' : '질의 문자열까지 넣으면 시험 호출에 그대로 씁니다 — 등록은 경로까지만'}
            error={url && !urlOk ? 'https:// 로 시작하는 주소' : null}>
            <input className="input mono" aria-label="연결 주소" value={url} onChange={(e) => { setUrl(e.target.value.trim()); setProbe(null) }}
              placeholder={kind === 'mcp' ? 'https://mcp.example.com/mcp' : 'https://api.example.com/v1/items'} /></Field>
          <Field label="인증"><div className="chips">{AUTHS.map(([a, l]) => <Chip key={a} on={auth === a} onClick={() => { setAuth(a); setProbe(null) }}>{l}</Chip>)}</div></Field>
          {auth === 'none' && urlOk && <NoAuthNote rule={rule.data} />}
          {auth === 'bearer' && <Field label="토큰" hint="UC 연결에만 저장 — 화면 · 앱에 다시 나오지 않음 · 과제 공용 토큰은 그 과제 오너만 등록">
            <input className="input mono" type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" aria-label="토큰" /></Field>}
          {auth === 'oauth_u2m' && <Note tone="info" actions={me.data?.workspace_url && <a className="btn sm" href={`${me.data.workspace_url}/explore/connections`} target="_blank" rel="noreferrer">Databricks 연결 화면</a>}>
            사람마다 계정을 연결하는 방식은 Databricks 연결 화면에서 만듭니다 — 이름을 과제 스키마로 시작하면 이 목록에 보입니다.</Note>}
        </>}
        {sn === '시험 호출' && <div>
          <div className="small muted mb8">넣은 주소 · 인증으로 한 번 불러 봅니다 — 결과 · 토큰은 저장하지 않음</div>
          <div className="grid g2" style={{ gap: 12 }}>
            <div><div className="small strong mb4">요청</div><div className="code-box">{probe?.request || `${kind === 'mcp' ? 'POST' : 'GET'} ${url}`}</div></div>
            <div><div className="small strong mb4">응답</div>{probe ? <div className="code-box">{`${probe.code ?? '—'} · ${probe.ms}ms\n\n${probe.response || ''}`}</div> : <div className="small muted">시험 호출을 누르면 응답과 걸린 시간이 보입니다</div>}</div>
          </div>
          {probe && (probe.ok ? <Note tone="ok">시험 호출 성공 — {probe.code} · {probe.ms}ms</Note> : <Note tone="warn">시험 호출 실패{probe.code ? ` — ${probe.code}` : ''} · {probe.reason}</Note>)}
          <Button variant="primary" className="mt12" disabled={doProbe.isPending} onClick={() => doProbe.mutate()}>{doProbe.isPending ? '부르는 중…' : probe ? '다시 시험' : '시험 호출'}</Button>
          {doProbe.error && <ErrorState error={doProbe.error} compact />}
        </div>}
        {sn === '기능 확인' && <table className="tbl"><thead><tr><th style={{ width: 36 }} /><th>기능</th><th>설명</th><th>위험도</th></tr></thead>
          <tbody>{tools.map((t) => { const sel = picked.includes(t.name); return (
            <tr key={t.name} className={t.blocked ? '' : 'click'} onClick={() => !t.blocked && setOn(sel ? picked.filter((n) => n !== t.name) : [...picked, t.name])}>
              <td><input type="checkbox" readOnly checked={sel} disabled={!!t.blocked} aria-label={t.name} /></td><td className="name mono">{t.name}</td>
              <td className="small">{t.blocked || t.description}</td><td><RiskBadge risk={t.risk} /></td></tr>) })}</tbody></table>}
        {sn === '허용 범위' && <div style={{ maxWidth: 680 }}>
          <Field label="소속 과제"><select className="select" value={pj} onChange={(e) => setPj(e.target.value)} aria-label="소속 과제">
            <option value="">고르기</option>{myPjs.map((p: any) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>
          <div className="grid g2"><Field label="이름 (영문)" hint="UC 연결 이름 = 과제 스키마_이름"><input className="input mono" aria-label="연결 이름" value={slug} onChange={(e) => setNm(e.target.value)} /></Field>
            <Field label="보일 이름"><input className="input" aria-label="보일 이름" value={disp} onChange={(e) => setDisp(e.target.value)} placeholder="예: 날씨 API" /></Field></div>
          <Field label="설명" hint="에이전트가 이 연결을 고를 때 읽습니다"><textarea className="textarea" rows={2} aria-label="연결 설명" value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
          <Field label="공개 범위" hint="나만 · 과제 · 팀 = 바로 사용 · 전사 = 플랫폼 관리자 승인 (그동안 과제 · 팀)">
            <div className="chips">{(['me', 'project', 'company'] as const).map((s) => <Chip key={s} on={scope === s} onClick={() => setScope(s)}>{SCOPE_WORD[s]}</Chip>)}</div></Field>
          {kind === 'mcp' && <div className="small muted">허용 기능 {picked.length}개 · 위험도 {RISK_WORD[maxRisk(tools.filter((t) => picked.includes(t.name)).map((t) => t.risk))]}</div>}
          {save.error && <ErrorState error={save.error} compact />}
        </div>}
        <div className="between mt20" style={{ borderTop: '1px solid var(--c-line-soft)', paddingTop: 14 }}>
          <Button variant="ghost" onClick={() => (st > 0 ? setSt(st - 1) : nav('/connections'))}>이전</Button>
          {st < steps.length - 1
            ? <Button variant="primary" disabled={!!why} title={why} onClick={() => setSt(st + 1)}>다음</Button>
            : <Button variant="primary" disabled={!!saveWhy || save.isPending} title={saveWhy} onClick={() => save.mutate()}>{save.isPending ? '등록하는 중…' : scope === 'company' ? '등록하고 전사 공개 요청' : '등록'}</Button>}
        </div>
        {(why || saveWhy) && <div className="xsmall muted" style={{ textAlign: 'right' }}>{st < steps.length - 1 ? why : saveWhy}</div>}
      </Card>
    </div>
  )
}

// ── 에이전트에 도구 붙이기 (주소 하나로 여는 도구 추가 창 — 구성 탭이 창을 직접 품기 전까지 링크로도 씀) ──────────────
export function AddToolsPage() {
  const { agentId = '' } = useParams()
  const nav = useNavigate()
  const ag = useQuery({ queryKey: ['pick', 'agents', 'one', agentId], queryFn: () => api<{ items: any[] }>('/api/pick/agents') })
  const a = (ag.data?.items || []).find((x) => x.id === agentId)
  if (ag.isLoading) return <div className="page"><Loading rows={4} /></div>
  if (!a) return <div className="page"><EmptyState title="이 에이전트 초안을 고칠 수 없습니다" action={<Button onClick={() => nav('/agents')}>에이전트 목록</Button>}>과제 오너 · 만드는 사람, 또는 '나만' 초안을 만든 사람만 도구를 붙입니다.</EmptyState></div>
  return (
    <div className="page">
      <Crumb items={[['에이전트', '/agents'], [a.display_name, `/agents/${a.id}/build`], ['도구 추가']]} />
      <PageHead title={`${a.display_name} — 도구 추가`} sub={`과제 ${a.project_name} · 지금 붙은 도구 ${a.tools.length}개`} />
      <ToolPicker project={a.project_key} agentId={a.id} onClose={() => nav(`/agents/${a.id}/build`)} />
    </div>
  )
}
