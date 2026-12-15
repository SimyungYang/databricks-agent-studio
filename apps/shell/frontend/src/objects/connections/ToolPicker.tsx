// 도구 추가 창 (목업 ToolAddModal) — 탭 4개: UC 함수 · HTTP 연결 · MCP 서버 · 에이전트. 목록 = GET /api/pick/tools (내가 쓸 수 있는 것만).
// 다른 트랙이 쓰는 법: <ToolPicker project="hr-regs" agentId={id} onAdd={(spec, item) => …} onClose={…} />
//   onAdd 를 안 주면 agentId 초안에 바로 붙입니다 (POST /api/pick/agents/{id}/attach).
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Details, EmptyState, ErrorState, Loading, Modal, Note, toast } from '../../shared/kit'
import {
  RISK_TONE, RISK_WORD, TOOL_TABS, inferRisk, matchQ, maxRisk, useMcpTools, usePickTools,
  type RiskWord, type ToolItem, type ToolKind,
} from './api'
import { koDescription } from './ConnectionsPages'
import './e.css'

export function RiskBadge({ risk }: { risk?: RiskWord | null }) {
  if (!risk) return null
  return <Badge tone={RISK_TONE[risk]}>{RISK_WORD[risk]}</Badge>
}

interface Props {
  project: string | null
  agentId?: string | null
  onAdd?: (spec: Record<string, any>, item: ToolItem) => void | Promise<void>
  onClose: () => void
  initialTab?: ToolKind
}

export function ToolPicker({ project, agentId, onAdd, onClose, initialTab = 'mcp' }: Props) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [tab, setTab] = useState<ToolKind>(initialTab)
  const [q, setQ] = useState('')
  const [added, setAdded] = useState<string[]>([])
  const [open, setOpen] = useState<string | null>(null)
  const pick = usePickTools(project, 'all', agentId)
  const attach = useMutation({
    mutationFn: async ({ spec, item }: { spec: Record<string, any>; item: ToolItem }) => {
      if (onAdd) return onAdd(spec, item)
      if (!agentId) throw new Error('붙일 에이전트가 없습니다')
      return api(`/api/pick/agents/${agentId}/attach`, { method: 'POST', json: { tool: spec } })
    },
    onSuccess: (_r, { spec, item }) => {
      setAdded((a) => [...a, item.key]); setOpen(null)
      const risk = (spec.risk || 'read') as RiskWord
      toast(risk === 'read' ? `"${item.name}" 을(를) 붙였습니다`
        : `"${item.name}" 을(를) 초안에 붙였습니다 — 부를 때마다 확인 카드(${risk === 'external' ? '과제 오너' : '질문한 사람'}) · 공개 · 게시 때 과제 오너 승인`)
      if (agentId) qc.invalidateQueries({ queryKey: ['builder', 'agent', agentId] })
    },
  })
  const items = useMemo(() => (pick.data?.items || []).filter((i) => i.kind === tab && matchQ(q, i.name, i.description, i.key)), [pick.data, tab, q])
  const add = (item: ToolItem, spec?: Record<string, any> | null) => spec && attach.mutate({ spec, item })
  const counts = pick.data?.counts
  return (
    <Modal title={<>도구 추가{added.length > 0 && <span className="small muted" style={{ marginLeft: 8, fontWeight: 500 }}>이번에 붙인 것 {added.length}개</span>}</>} onClose={onClose} wide
      footer={<Button onClick={onClose}>닫기</Button>}>
      <div className="ta-grid" style={{ minHeight: 420 }}>
        <nav className="subnav" aria-label="도구 종류">
          {TOOL_TABS.map(([k, l]) => (
            <button key={k} type="button" className={tab === k ? 'on' : ''} onClick={() => { setTab(k); setOpen(null) }}>
              {l}{counts && <span className="count">{counts[k]}</span>}</button>
          ))}
        </nav>
        <div style={{ minWidth: 0 }}>
          <div className="between mb8" style={{ gap: 8 }}>
            <input className="input" style={{ flex: 1 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="이름 · 하는 일로 찾기" aria-label="도구 찾기" />
            {tab === 'fn' && <Button size="sm" onClick={() => { onClose(); nav(`/connections/functions/new${project ? `?project=${project}` : ''}`) }}>새 함수 만들기</Button>}
            {tab === 'http' && <Button size="sm" onClick={() => { onClose(); nav(`/connections/new?kind=http${project ? `&project=${project}` : ''}`) }}>HTTP 연결 등록</Button>}
            {tab === 'mcp' && <Button size="sm" onClick={() => { onClose(); nav(`/connections/new?kind=mcp${project ? `&project=${project}` : ''}`) }}>MCP 서버 등록</Button>}
          </div>
          <div className="small muted mb8">{tab === 'fn' ? '이 과제 스키마의 함수 — 내 권한으로 보이는 것만'
            : tab === 'http' ? '이 과제의 HTTP 연결 — 부를 기능(경로 · 매개변수)을 정하면 함수 도구가 됩니다'
              : tab === 'mcp' ? 'Databricks 기본 제공 · 이 과제 MCP 서버 — 쓸 기능만 골라 붙입니다'
                : '허브에 게시된 에이전트 · 외부 에이전트 · Genie 에이전트 — 부르는 사람 권한으로 실행'}</div>
          {pick.isLoading && <Loading rows={5} />}
          {pick.error && <ErrorState error={pick.error} onRetry={() => pick.refetch()} />}
          {pick.data && !items.length && (
            <EmptyState icon="tool" title={q ? `"${q}" 와(과) 맞는 것이 없습니다` : tab === 'fn' ? '이 과제 함수가 아직 없습니다' : tab === 'http' ? '이 과제 HTTP 연결이 없습니다' : '고를 것이 없습니다'}>
              {!project && tab !== 'agent' && tab !== 'mcp' ? '과제를 고르면 그 과제 도구가 보입니다.' : tab === 'fn' ? 'HTTP 연결을 함수 도구로 만들거나 Databricks 에서 함수를 만드세요.' : null}
            </EmptyState>
          )}
          {items.map((it) => (
            <div key={it.key}>
              <div className="att-row">
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="an">{it.name} {it.source_label && <Badge tone="outline">{it.source_label}</Badge>}</div>
                  <div className="ad ellipsis">{it.kind === 'mcp' && it.source === 'managed' ? koDescription({ ...it, kind: 'mcp_service' }) : it.description || it.host || it.key}</div>
                </div>
                <RiskBadge risk={it.risk} />
                {it.user_login && it.login_url && <a className="link small" href={it.login_url} target="_blank" rel="noreferrer">내 계정 연결</a>}
                {added.includes(it.key) ? <span className="small muted">붙임</span>
                  : it.kind === 'mcp' || (it.kind === 'http' && !it.spec)
                    ? <Button size="xs" variant="primary" onClick={() => setOpen(open === it.key ? null : it.key)}>{open === it.key ? '닫기' : it.kind === 'http' ? '도구로 만들기' : '기능 고르기'}</Button>
                    : <Button size="xs" variant="primary" disabled={attach.isPending} onClick={() => add(it, it.spec)}>붙이기</Button>}
              </div>
              {open === it.key && it.kind === 'mcp' && <McpPick item={it} onDone={(spec) => add(it, spec)} busy={attach.isPending} />}
              {open === it.key && it.kind === 'http' && project && <HttpToFunction item={it} project={project} attach onDone={(spec) => add(it, spec)} />}
              {it.kind === 'http' && !!it.functions?.length && <div className="xsmall muted" style={{ margin: '4px 0 0 12px' }}>만든 함수 도구: {it.functions.map((f) => f.split('.').pop()).join(' · ')} — UC 함수 탭에서 붙입니다</div>}
            </div>
          ))}
          {attach.error && <ErrorState error={attach.error} compact />}
          <Details rows={[
            ['원본', 'UC 함수 · UC 연결 · MCP 서비스(Unity AI Gateway) · 게시된 에이전트 — 앱은 사본을 두지 않음'],
            ['승인', pick.data?.rule_text || '—'],
          ]} />
        </div>
      </div>
    </Modal>
  )
}

/** MCP 서버 — 기능 목록(tools/list, 내 권한)에서 쓸 것만 고름. 조회 기능만 기본 선택. */
function McpPick({ item, onDone, busy }: { item: ToolItem; onDone: (spec: Record<string, any>) => void; busy: boolean }) {
  const t = useMcpTools(item.tools_url)
  const external = !!item.external || item.source !== 'managed'
  const [sel, setSel] = useState<string[] | null>(null)
  const tools = t.data?.tools || []
  const picked = sel ?? tools.filter((x) => x.selectable && inferRisk(x.name, x.description, external) === 'read').map((x) => x.name)
  const risk = maxRisk(tools.filter((x) => picked.includes(x.name)).map((x) => inferRisk(x.name, x.description, external)))
  const toggle = (n: string) => setSel(picked.includes(n) ? picked.filter((x) => x !== n) : [...picked, n])
  return (
    <div className="att-sub">
      {t.isLoading && <Loading rows={2} />}
      {t.error && <ErrorState error={t.error} compact />}
      {t.data?.needs_login && <Note tone="warn" actions={t.data.login_url && <a className="btn sm" href={t.data.login_url} target="_blank" rel="noreferrer">내 계정 연결</a>}>
        이 서버는 사람마다 계정 연결이 필요합니다 — 연결한 뒤 다시 여세요.</Note>}
      {tools.map((x) => (
        <label key={x.name} className="row nowrap small" style={{ padding: '4px 0', opacity: x.selectable ? 1 : 0.55 }} title={x.reason || undefined}>
          <input type="checkbox" disabled={!x.selectable} checked={picked.includes(x.name)} onChange={() => toggle(x.name)} />
          <span className="mono" style={{ minWidth: 160 }}>{x.name}</span>
          <span className="muted ellipsis" style={{ flex: 1 }}>{x.reason || x.description}</span>
          <RiskBadge risk={inferRisk(x.name, x.description, external)} />
        </label>
      ))}
      {!!tools.length && (
        <div className="row mt8">
          <span className="small muted grow">고른 기능 {picked.length}개 · 위험도 {RISK_WORD[risk]}{risk !== 'read' && ' — 부를 때 확인 카드'}</span>
          <Button size="sm" variant="primary" disabled={!picked.length || busy}
            onClick={() => onDone({ ...(item.spec || {}), include_tools: picked, risk, approval: risk === 'read' ? 'none' : 'ask' })}>붙이기</Button>
        </div>
      )}
    </div>
  )
}

/** HTTP 연결 → 함수 도구 (POST /api/tools/http-functions, 내 권한으로 UC 함수 만들기) → 바로 붙이기. */
export function HttpToFunction({ item, project, onDone, attach = false }: { item: ToolItem; project: string; onDone?: (spec: Record<string, any>) => void; attach?: boolean }) {
  const qc = useQueryClient()
  const [f, setF] = useState({ name: '', description: '', method: 'GET', path: '', params: '' })
  const make = useMutation({
    mutationFn: () => api<any>('/api/tools/http-functions', { method: 'POST', json: {
      project_key: project, connection: item.key, name: f.name, description: f.description, method: f.method, path: f.path,
      params: f.params.split(/[,\s]+/).filter(Boolean).map((n) => ({ name: n, type: 'STRING', comment: n })) } }),
    onSuccess: (r) => { toast(`함수 도구 ${r.full_name.split('.').pop()} 을(를) 만들었습니다`); qc.invalidateQueries({ queryKey: ['pick'] }); qc.invalidateQueries({ queryKey: ['tools'] }); onDone?.(r.spec) },
  })
  const nameOk = /^[a-z][a-z0-9_]{1,40}$/.test(f.name)
  return (
    <div className="att-sub stack tight">
      <div className="grid g2">
        <label className="small">함수 이름<input className="input mono" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="get_weather" aria-label="함수 이름" /></label>
        <label className="small">하는 일 (에이전트가 읽음)<input className="input" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} placeholder="좌표의 지금 기온을 알려 줌" aria-label="하는 일" /></label>
        <label className="small">방식<select className="select" value={f.method} onChange={(e) => setF({ ...f, method: e.target.value })} aria-label="방식"><option>GET</option><option>POST</option></select></label>
        <label className="small">경로 (연결 주소 뒤)<input className="input mono" value={f.path} onChange={(e) => setF({ ...f, path: e.target.value })} placeholder="비우면 연결 주소 그대로" aria-label="경로" /></label>
      </div>
      <label className="small">매개변수 (쉼표로)<input className="input mono" value={f.params} onChange={(e) => setF({ ...f, params: e.target.value })} placeholder="latitude, longitude" aria-label="매개변수" /></label>
      <div className="row">
        <span className="xsmall muted grow">{f.method === 'GET' ? '매개변수는 질의 문자열로 보냅니다 · 위험도 조회' : '매개변수는 JSON 본문으로 보냅니다 · 위험도 외부 전송'}</span>
        <Button size="sm" variant="primary" disabled={!nameOk || !f.description.trim() || make.isPending} onClick={() => make.mutate()}>{make.isPending ? '만드는 중…' : attach ? '만들고 붙이기' : '함수 도구 만들기'}</Button>
      </div>
      {make.error && <ErrorState error={make.error} compact />}
    </div>
  )
}
