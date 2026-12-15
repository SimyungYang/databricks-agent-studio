// 구성 절 고르기 창 3개 — 모델(과제 × 모델 서비스) · 도구(트랙 E 도구 추가 창) · 데이터 · 지식(트랙 G 고르기 API).
// 새 에이전트 구성 화면과 에이전트 상세 구성 탭이 같이 쓴다. 원본: Unity AI Gateway 모델 목록 · 과제 모델 서비스 ·
// GET /api/pick/tools (UC 함수 · HTTP 연결 · MCP 서버 · 에이전트) · GET /api/pick/knowledge (데이터 질문 · 문서 검색 · 지표).
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Chip, EmptyState, ErrorState, Loading, Modal } from '../../shared/kit'
import { ToolPicker } from '../connections/ToolPicker'
import type { PickItem } from '../knowledge/ready'
import { modelKey, pickFromSpec, serviceOf, SVC_LABEL, type DataPick, type ToolPick } from './draft'

export interface ModelRow {
  name: string; label: string; kind: string; provider?: string; cost?: string; speed?: string; locked?: boolean; lock_reason?: string
  context_tokens?: number | null; capabilities?: Record<string, any>; default?: boolean
}
interface Services { schema: string; base_model: string; base_service: string; items: { service: string }[]; error?: string | null }

export function useModels(project?: string) {
  return useQuery({
    queryKey: ['create', 'models', project], enabled: !!project, staleTime: 300_000, retry: 0,
    queryFn: () => api<{ items: ModelRow[] }>(`/api/playground/models?project=${project}`),
  })
}
export function useServices(project?: string) {
  return useQuery({
    queryKey: ['create', 'services', project], enabled: !!project, staleTime: 60_000, retry: 0,
    queryFn: () => api<Services>(`/api/model/services/${project}/models`),
  })
}

/** 저장된 모델 서비스 이름 → 고른 모델 (기본 서비스면 null). */
export function modelOfService(svc: string | null | undefined, sv?: Services, models: ModelRow[] = []): string | null {
  if (!svc || !sv || svc === sv.base_service) return null
  const leaf = svc.split('.').pop() || ''
  return models.find((m) => m.kind === 'foundation' && modelKey(m.name) === leaf)?.name || null
}

export function ModelLine({ project, model, onPick, disabled }:
  { project?: string; model: string | null | undefined; onPick: (m: string | null) => void; disabled?: boolean }) {
  const ms = useModels(project)
  const sv = useServices(project)
  const [open, setOpen] = useState(false)
  if (!project) return <div className="small muted mt8">과제를 고르면 그 과제의 모델 서비스에서 고릅니다.</div>
  if (ms.isLoading || sv.isLoading) return <Loading rows={1} height={40} />
  const base = sv.data?.base_model || ''
  const rows = ms.data?.items || []
  const cur = rows.find((m) => m.name === (model || base))
  const s = sv.data ? serviceOf(sv.data.schema, model, base, (sv.data.items || []).map((i) => i.service)) : null
  return (
    <>
      <div className="between mt8">
        <div style={{ minWidth: 0 }}>
          <div><b>{cur?.label || model || base}</b>{(!model || model === base) && <span className="muted small"> · 과제 기본</span>}</div>
          {s && <div className="xsmall muted ellipsis" title={s.fq}>{s.fq.split('.').slice(1).join('.')} · {SVC_LABEL[s.state]}</div>}
          {cur && <div className="xsmall muted">{[cur.provider, cur.cost && `비용 ${cur.cost}`, cur.speed && `속도 ${cur.speed}`].filter(Boolean).join(' · ')}</div>}
        </div>
        <Button size="xs" disabled={disabled} onClick={() => setOpen(true)}>바꾸기</Button>
      </div>
      {s?.state === 'new' && <div className="xsmall muted mt8">이 과제에 이 모델의 모델 서비스가 없어, 저장할 때 셸이 새로 만듭니다 (한도는 과제 기본에서 복사 · 가드레일은 과제에서 상속).</div>}
      <ErrorState error={ms.error || sv.error} compact />
      {open && <ModelModal rows={rows} base={base} value={model || base} sv={sv.data} onClose={() => setOpen(false)}
        onPick={(m) => { setOpen(false); onPick(m === base ? null : m) }} />}
    </>
  )
}

function ModelModal({ rows, base, value, sv, onPick, onClose }:
  { rows: ModelRow[]; base: string; value: string; sv?: Services; onPick: (m: string) => void; onClose: () => void }) {
  const [q, setQ] = useState('')
  const [prov, setProv] = useState('')
  const [pick, setPick] = useState(value)
  const all = rows.filter((m) => m.kind === 'foundation' && m.capabilities?.function_calling !== false)
  const list = all.filter((m) => !m.locked)  // 정책 등급이 허용하지 않은 모델은 이름도 보이지 않음 (수만 알림)
  const lockedN = all.length - list.length
  const provs = [...new Set(list.map((m) => m.provider).filter(Boolean))] as string[]
  const shown = list.filter((m) => (!prov || m.provider === prov) && (!q || `${m.label} ${m.name} ${m.provider}`.toLowerCase().includes(q.toLowerCase())))
    .sort((a, b) => Number(!!a.locked) - Number(!!b.locked) || (a.name === base ? -1 : b.name === base ? 1 : 0))
  const have = (sv?.items || []).map((i) => i.service)
  return (
    <Modal title="모델 고르기" wide onClose={onClose} footer={<>
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!pick || rows.find((m) => m.name === pick)?.locked} onClick={() => onPick(pick)}>이 모델로</Button></>}>
      <div className="row mb12">
        <input className="input grow" autoFocus placeholder="모델 이름 · 제공사로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="small muted">{shown.length}개</span>
      </div>
      <div className="chips mb12"><Chip size="sm" on={!prov} onClick={() => setProv('')}>전체</Chip>
        {provs.map((p) => <Chip key={p} size="sm" on={prov === p} onClick={() => setProv(prov === p ? '' : p)}>{p}</Chip>)}</div>
      <div style={{ maxHeight: 420, overflow: 'auto' }}>
        <table className="tbl">
          <thead><tr><th /><th>모델</th><th>제공사</th><th>비용</th><th>속도</th><th>모델 서비스</th></tr></thead>
          <tbody>{shown.map((m) => {
            const s = sv ? serviceOf(sv.schema, m.name, base, have) : null
            return (
              <tr key={m.name} className={m.locked ? 'faint' : 'click'} onClick={() => !m.locked && setPick(m.name)} title={m.lock_reason || m.name}>
                <td><input type="radio" readOnly checked={pick === m.name} disabled={m.locked} aria-label={m.label} /></td>
                <td><div className="name">{m.label}</div>{m.locked && <div className="xsmall muted">{m.lock_reason}</div>}</td>
                <td className="small">{m.provider}</td><td className="small">{m.cost || '—'}</td><td className="small">{m.speed || '—'}</td>
                <td className="xsmall muted">{m.locked ? '—' : s ? SVC_LABEL[s.state] : ''}</td>
              </tr>
            )
          })}</tbody>
        </table>
      </div>
      <div className="xsmall muted mt8">비용은 공개 가격표 기준 수준이며 실제 청구는 과제 비용 화면에서 봅니다.
        {lockedN > 0 && ` 과제 정책 등급이 허용하지 않은 모델 ${lockedN}개는 보이지 않습니다 — 더 필요하면 과제 오너가 관리자에게 등급 변경을 요청합니다.`}</div>
    </Modal>
  )
}

// ── 도구 — 트랙 E 의 도구 추가 창(<ToolPicker>) 그대로 ────────────────────────────────────────────────
/** 새 에이전트(저장 전): 고른 Spec 조각을 화면 초안에 더함. 저장된 에이전트는 agentId 만 주면 E 가 초안에 바로 붙임. */
export function ToolPickModal({ project, agentId, taken, onAdd, onClose }:
  { project: string; agentId?: string; taken: string[]; onAdd?: (t: ToolPick) => void; onClose: () => void }) {
  const ids = [...taken]
  return (
    <ToolPicker project={project} agentId={agentId} onClose={onClose}
      onAdd={onAdd ? (spec, item) => { const t = pickFromSpec(spec, item.name, ids); ids.push(t.id); onAdd(t) } : undefined} />
  )
}

// ── 데이터 · 지식 — GET /api/pick/knowledge (트랙 G, 쓸 수 있는 것만) ──────────────────────────────────────
const DKINDS: [string, string][] = [['', '전체'], ['genie', '데이터 질문'], ['search', '문서 검색'], ['metric_view', '지표']]

export function usePickKnowledge(project?: string) {
  return useQuery({
    queryKey: ['pick', 'knowledge', project || ''], staleTime: 30_000, refetchOnWindowFocus: true,
    queryFn: () => api<{ items: PickItem[] }>(`/api/pick/knowledge${project ? `?project=${encodeURIComponent(project)}` : ''}`),
  })
}

/** 고른 지식 → 화면 초안 값 (붙일 조각 포함). */
export function dataPickOf(i: PickItem): DataPick {
  return { id: i.id, kind: i.kind, label: i.name, ref: i.ref || i.id, attach: i.attach }
}

export function DataPickModal({ project, kinds = ['genie', 'search', 'metric_view'], taken, onAdd, onClose, title = '데이터 · 지식 더하기' }:
  { project: string; kinds?: string[]; taken: string[]; onAdd: (d: DataPick) => void; onClose: () => void; title?: string }) {
  const q = usePickKnowledge(project)
  const [kind, setKind] = useState('')
  const [text, setText] = useState('')
  const [added, setAdded] = useState<string[]>([])
  const items = useMemo(() => (q.data?.items || []).filter((i) => kinds.includes(i.kind) && (!kind || i.kind === kind)
    && (!text || `${i.name} ${i.description || ''} ${i.source} ${i.project_name || ''}`.toLowerCase().includes(text.toLowerCase()))), [q.data, kinds, kind, text])
  const n = (k: string) => (q.data?.items || []).filter((i) => kinds.includes(i.kind) && (!k || i.kind === k)).length
  const pq = `?project=${encodeURIComponent(project)}`
  return (
    <Modal title={title} wide onClose={onClose} footer={<>
      <span className="small muted grow">새로 만든 지식은 이 창을 다시 열면 보입니다</span>
      <Button variant="ghost" onClick={() => q.refetch()} disabled={q.isFetching}>{q.isFetching ? '읽는 중…' : '목록 새로 읽기'}</Button>
      <Button onClick={onClose}>닫기</Button></>}>
      <div className="row mb12" style={{ flexWrap: 'wrap', gap: 8 }}>
        <input className="input grow" autoFocus placeholder="이름 · 원본 · 과제로 찾기" value={text} onChange={(e) => setText(e.target.value)} aria-label="지식 찾기" />
        <div className="chips">{DKINDS.filter(([k]) => !k || kinds.includes(k)).map(([k, l]) => <Chip key={k} size="sm" on={kind === k} onClick={() => setKind(k)}>{l} {q.data ? n(k) : ''}</Chip>)}</div>
      </div>
      {q.isLoading && <Loading rows={4} />}
      <ErrorState error={q.error} onRetry={() => q.refetch()} compact />
      {q.data && items.length === 0 && <EmptyState title={text || kind ? '맞는 지식이 없습니다' : '쓸 수 있는 지식이 없습니다'}>
        문서는 문서 질문(검색 색인)으로, 표는 데이터 질문(Genie)으로 먼저 만듭니다 — 아래 단추로 새 창에서 만들 수 있습니다.</EmptyState>}
      <div style={{ maxHeight: 420, overflow: 'auto' }}>
        <table className="tbl"><tbody>{items.map((i) => {
          const on = taken.includes(i.ref || i.id) || added.includes(i.id)
          const metric = i.kind === 'metric_view'
          return (
            <tr key={i.id}>
              <td style={{ minWidth: 0 }}><div className="name">{i.name}</div>
                <div className="xsmall muted ellipsis" style={{ maxWidth: 440 }} title={i.source}>{[i.detail, !i.same_project && i.project_name ? `과제 ${i.project_name}` : null, i.used_by ? `쓰는 에이전트 ${i.used_by}` : null].filter(Boolean).join(' · ')}</div></td>
              <td className="small">{i.kind_label}</td>
              <td><Badge tone={i.status === 'ready' ? 'ok' : 'info'}>{i.status_label}</Badge></td>
              <td>{on ? <span className="small muted">붙음</span>
                : metric ? <span className="xsmall muted" title="지표는 데이터 질문(Genie)의 표로 넣어 씁니다">데이터 질문에 넣어 씀</span>
                  : <Button size="xs" onClick={() => { setAdded([...added, i.id]); onAdd(dataPickOf(i)) }}>붙이기</Button>}</td>
            </tr>
          )
        })}</tbody></table>
      </div>
      <div className="row mt12" style={{ gap: 8, flexWrap: 'wrap' }}>
        <a className="btn sm" href={`/knowledge/new/docs${pq}`} target="_blank" rel="noreferrer" title="문서 고르기 · 읽는 방식 · 조각 나누기 · 볼 수 있는 사람 · 검색 방식 · 확인">문서 질문 만들기 — 6단계</a>
        <a className="btn sm" href={`/knowledge/new/table${pq}`} target="_blank" rel="noreferrer">데이터 질문 만들기</a>
        <span className="xsmall muted">새 창에서 만들고 돌아와 '목록 새로 읽기' — 지금 고친 내용은 그대로 둡니다</span>
      </div>
      <div className="xsmall muted mt8">문서 · 표는 질문한 사람 권한으로 읽습니다 — 권한 없는 문서 · 행은 근거로 나오지 않습니다. 준비 중인 지식도 붙일 수 있고, 준비가 끝나면 답에 쓰입니다.</div>
    </Modal>
  )
}
