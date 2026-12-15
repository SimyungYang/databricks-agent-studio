// 에이전트에 붙이기 (지식 쪽 · 목업 AgentPickModal) — 붙일 수 있는 에이전트 = 그 사람이 고칠 수 있는 초안만.
// 목록 · 조각 = GET /api/knowledge/attach/targets, 저장 = 트랙 C 구성 API (GET → PUT /api/builder/agents/{id}/draft).
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Chip, EmptyState, ErrorState, Loading, Modal, Pagination, StatusBadge, paginate, toast } from '../../shared/kit'
import { filterTargets, mergeAttach, type AttachTarget } from './ready'

interface TargetsResp { item: { id: string; name: string; kind: string; kind_label: string; project_key: string; project_name?: string }
  attach: { tools: any[]; knowledge: any[] }; items: AttachTarget[] }

const VIS: Record<string, string> = { me: '나만', project: '과제', retired: '보관' }

export function AttachModal({ item, name, onClose }: { item: string; name: string; onClose: () => void }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [q, setQ] = useState('')
  const [scope, setScope] = useState<'all' | 'same'>('all')
  const [sel, setSel] = useState<string | null>(null)
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(20)
  const r = useQuery({ queryKey: ['knowledge', 'attach', item], queryFn: () => api<TargetsResp>(`/api/knowledge/attach/targets?item=${encodeURIComponent(item)}`) })
  const all = r.data?.items || []
  const list = filterTargets(all, q, scope)
  const { rows, total } = paginate(list, page, size)
  const same = all.filter((t) => t.same_project).length
  const pick = all.find((t) => t.id === sel) || null
  const go = useMutation({
    mutationFn: async () => {
      const a = await api<any>(`/api/builder/agents/${sel}`)
      const { spec, added } = mergeAttach(a.agent.draft_spec, r.data!.attach)
      if (!added) return { added, validation: null }
      const v = await api<any>(`/api/builder/agents/${sel}/draft`, { method: 'PUT', json: { spec } })
      return { added, validation: v.validation }
    },
    onSuccess: (x) => {
      qc.invalidateQueries({ queryKey: ['builder'] }); qc.invalidateQueries({ queryKey: ['knowledge'] })
      toast(x.added ? `"${name}"을 "${pick?.display_name}"에 붙였습니다 — 초안에 저장` : '이미 붙어 있습니다')
      nav(`/agents/${sel}/build`)
    },
    onError: (e: any) => toast(e?.message || '붙이지 못했습니다', 'err'),
  })
  return (
    <Modal wide title={`붙일 에이전트 고르기 — ${name}`} onClose={onClose}
      footer={<><Button onClick={onClose}>취소</Button>
        <Button variant="primary" className="kn-attach-ok" disabled={!pick || !pick.can_attach || go.isPending} onClick={() => go.mutate()}>{go.isPending ? '붙이는 중…' : '붙이고 구성으로'}</Button></>}>
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <input className="input" style={{ maxWidth: 300 }} placeholder="내가 고칠 수 있는 에이전트 찾기" value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} aria-label="에이전트 찾기" />
        <div className="chips">
          <Chip size="sm" on={scope === 'all'} onClick={() => { setScope('all'); setPage(1) }}>전체 <span className="faint">{all.length}</span></Chip>
          <Chip size="sm" on={scope === 'same'} onClick={() => { setScope('same'); setPage(1) }}>같은 과제 <span className="faint">{same}</span></Chip>
        </div>
      </div>
      <div className="xsmall muted mt8">초안에 붙고, 게시본은 다음 게시 때 바뀝니다 · 데이터는 질문한 사람 권한으로 읽습니다</div>
      {r.isLoading && <Loading rows={4} />}
      {r.error && <ErrorState error={r.error} onRetry={() => r.refetch()} />}
      {r.data && !all.length && <EmptyState icon="agent" title="붙일 수 있는 에이전트가 없습니다"
        action={<Button size="sm" onClick={() => nav('/new')}>새 에이전트 만들기</Button>}>내가 만드는 사람 · 과제 오너인 과제의 에이전트 초안에만 붙입니다.</EmptyState>}
      {!!all.length && (
        <div className="card mt8" style={{ boxShadow: 'none' }}>
          <table className="tbl"><thead><tr><th style={{ width: 28 }} /><th>에이전트</th><th>과제</th><th>공개 범위</th><th>상태</th></tr></thead>
            <tbody>
              {rows.map((t) => (
                <tr key={t.id} className={t.can_attach ? 'click' : ''} onClick={() => t.can_attach && setSel(t.id)} style={t.can_attach ? undefined : { opacity: 0.6 }}
                  aria-selected={sel === t.id}>
                  <td><input type="radio" name="kn-attach" checked={sel === t.id} disabled={!t.can_attach} onChange={() => setSel(t.id)} aria-label={`${t.display_name} 고르기`} /></td>
                  <td><div className="name">{t.display_name}</div>{t.why && <div className="xsmall muted">{t.why}</div>}</td>
                  <td className="small">{t.project_name || t.project_key}{t.same_project && <> <Badge tone="outline">같은 과제</Badge></>}</td>
                  <td className="small">{VIS[t.visibility] || t.visibility}</td>
                  <td>{t.attached ? <Badge tone="ok">붙어 있음</Badge> : <StatusBadge value={t.hub_status} />}</td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={5}><div className="empty small" style={{ padding: 16 }}>맞는 에이전트가 없습니다</div></td></tr>}
            </tbody></table>
          <Pagination page={page} size={size} total={total} onPage={setPage} onSize={(n) => { setSize(n); setPage(1) }} />
        </div>
      )}
      {pick && !pick.same_project && <div className="xsmall mt8" style={{ color: 'var(--c-warn, #B7791F)' }}>다른 과제의 지식입니다 — 질문한 사람이 이 지식의 과제 권한이 있어야 답에 씁니다</div>}
    </Modal>
  )
}
