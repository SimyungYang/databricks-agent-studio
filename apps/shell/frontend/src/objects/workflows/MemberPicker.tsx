// 기존 에이전트 넣기 — 사내 게시본 · 이 과제 초안 · Genie 에이전트 · 외부 A2A 중 내가 쓸 수 있는 것만 (GET /api/workflows/candidates).
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Badge, Button, Chip, EntityAvatar, Modal, useDebounced } from '../../shared/kit'
import { flowApi, type Candidate } from './api'
import { SOURCE_LABEL } from './logic'

const SOURCES: [string, string][] = [['', '전체'], ['hub', '사내 게시본'], ['draft', '이 과제 초안'], ['genie', 'Genie 에이전트'], ['a2a', '외부 (A2A)']]

export function MemberPicker({ agentId, exclude, onClose, onAdd, single }:
  { agentId: string; exclude: string[]; onClose: () => void; onAdd: (c: Candidate[]) => void; single?: boolean }) {
  const [q, setQ] = useState('')
  const [source, setSource] = useState('')
  const [sel, setSel] = useState<Candidate[]>([])
  const dq = useDebounced(q, 250)
  const c = useQuery({ queryKey: ['workflows', 'cand', agentId, dq, source], queryFn: () => flowApi.candidates(agentId, dq, source), staleTime: 60_000 })
  const items = (c.data?.items || []).filter((x) => !exclude.includes(x.ref))
  const on = (x: Candidate) => sel.some((s) => s.ref === x.ref)
  const toggle = (x: Candidate) => (single ? onAdd([x]) : setSel(on(x) ? sel.filter((s) => s.ref !== x.ref) : [...sel, x]))
  return (
    <Modal title="기존 에이전트 넣기" wide onClose={onClose}
      footer={!single && <><span className="small muted" style={{ marginRight: 'auto' }}>{sel.length ? `${sel.length}개 고름` : '여러 개를 고를 수 있습니다'}</span>
        <Button onClick={onClose}>취소</Button><Button variant="primary" disabled={!sel.length} onClick={() => onAdd(sel)}>넣기</Button></>}>
      <input className="input" autoFocus placeholder="에이전트 이름 · 하는 일로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="wf-vars mt8">{SOURCES.map(([k, l]) => <Chip key={k} size="sm" on={source === k} onClick={() => setSource(k)}>{l}</Chip>)}</div>
      <div className="mf-pick-list mt8">
        {c.isLoading && <div className="small muted">불러오는 중…</div>}
        {!c.isLoading && !items.length && <div className="small muted">쓸 수 있는 에이전트가 없습니다 — 허브에서 찾아 접근을 요청하세요</div>}
        {items.slice(0, 60).map((x) => (
          <button key={x.ref} type="button" className={`wf-cand ${on(x) ? 'on' : ''}`} onClick={() => toggle(x)} aria-pressed={on(x)}>
            <EntityAvatar kind={x.source === 'a2a' ? 'external' : 'agent'} seed={x.ref} size="sm" label={x.name} />
            <span className="wf-cand-t"><b>{x.name}</b>
              <span className="small muted">{(x as any).draft ? '이 과제 초안' : SOURCE_LABEL[x.source]}{x.project_key ? ` · ${x.project_key}` : ''}{x.description ? ` · ${x.description}` : ''}</span></span>
            {(x as any).draft && <Badge tone="warn">게시 전</Badge>}
            {on(x) && <Badge tone="info">고름</Badge>}
          </button>
        ))}
      </div>
      {(c.data?.warnings || []).map((w) => <div key={w} className="small muted">{w}</div>)}
    </Modal>
  )
}
