// 스킬 묶음 — 유형별로 함께 쓰는 세트 (spec 5.10 · 5.10.1). 보기 · 만들기 · 보관.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, EmptyState, ErrorState, Field, Loading, Modal, Pagination, toast, usePageParams,
} from '../../shared/kit'
import { useWho } from '../../shared/role'
import { useMe } from '../../shared/me'
import type { BrowseResult } from './SkillsList'
import type { SkillRow } from './logic'

export interface Bundle {
  id: string; name: string; description: string; target: string; project_key: string | null; shipped: boolean
  created_by?: string; used_by: number; missing: number
  skills: { id: string | null; name: string; ref: string; description: string; category: string | null; kind: string }[]
}

export function BundlesView() {
  const who = useWho()
  const nav = useNavigate()
  const qc = useQueryClient()
  const pg = usePageParams(20, 'b')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const list = useQuery({ queryKey: ['skills', 'bundles', q, pg.page, pg.size],
    queryFn: () => api<{ items: Bundle[]; total: number; page: number }>(`/api/skills/bundles?q=${encodeURIComponent(q)}&page=${pg.page}&size=${pg.size}`) })
  const archive = useMutation({
    mutationFn: (id: string) => api(`/api/skills/bundles/${id}`, { method: 'DELETE' }),
    onSuccess: () => { toast('묶음을 보관했습니다'); qc.invalidateQueries({ queryKey: ['skills'] }) },
  })
  const canMake = who.isAdmin || (who.me?.projects || []).some((p) => p.roles.includes('owners'))
  return (
    <>
      <div className="row nowrap mb16">
        <input className="input" placeholder="묶음 이름 · 들어 있는 스킬로 찾기" value={q} onChange={(e) => setQ(e.target.value)} aria-label="묶음 검색" />
        {canMake && <Button variant="primary" onClick={() => setOpen(true)}>묶음 만들기</Button>}
      </div>
      <p className="small muted mb16">묶음은 한 유형의 에이전트가 함께 쓰는 스킬 세트입니다. 에이전트 구성의 스킬 고르기 창에서 한 번에 더합니다.</p>
      {list.isLoading && <Loading rows={4} />}
      {list.error && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
      {list.data && !list.data.items.length && <EmptyState title="조건에 맞는 묶음이 없습니다" />}
      <div className="grid g2">
        {(list.data?.items || []).map((b) => (
          <Card key={b.id}>
            <div className="between">
              <div className="strong">{b.name}</div>
              <Badge tone="outline">{b.shipped ? '기본 제공' : b.project_key ? '과제 묶음' : '표준 묶음'}</Badge>
            </div>
            <div className="small muted mt8">{b.description}</div>
            {b.target && <div className="xsmall faint mt8">이런 에이전트에: {b.target}</div>}
            <div className="chips mt12">
              {b.skills.map((s) => (
                <Chip key={s.ref} size="sm" onClick={() => nav(s.id ? `/skills/${s.id}` : `/skills/std/${encodeURIComponent(s.name)}`)}>{s.name}</Chip>
              ))}
            </div>
            {b.missing > 0 && <div className="xsmall muted mt8">볼 수 없는 스킬 {b.missing}개는 빠져 있습니다</div>}
            {!b.shipped && (who.isAdmin || b.created_by === who.me?.email) && (
              <div className="row mt12"><Button size="sm" variant="ghost" onClick={() => confirm('이 묶음을 보관할까요?') && archive.mutate(b.id)}>보관</Button></div>
            )}
          </Card>
        ))}
      </div>
      {list.data && <Pagination page={list.data.page} size={pg.size} total={list.data.total} onPage={pg.setPage} onSize={pg.setSize} />}
      {open && <BundleNew onClose={() => setOpen(false)} />}
    </>
  )
}

function BundleNew({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const me = useMe()
  const who = useWho()
  const owned = (me.data?.projects || []).filter((p) => p.status === 'active' && (who.isAdmin || p.roles.includes('owners')))
  const [f, setF] = useState({ name: '', description: '', target: '', project_key: '' })
  const [picked, setPicked] = useState<SkillRow[]>([])
  const [q, setQ] = useState('')
  const found = useQuery({ queryKey: ['skills', 'browse', 'bundle-pick', q], enabled: q.trim().length > 0,
    queryFn: () => api<BrowseResult>(`/api/skills/browse?tab=all&q=${encodeURIComponent(q)}&status=certified&size=8`) })
  const save = useMutation({
    mutationFn: () => api('/api/skills/bundles', { method: 'POST', json: { ...f, project_key: f.project_key || null, skill_refs: picked.map((s) => s.ref) } }),
    onSuccess: () => { toast('묶음을 만들었습니다'); qc.invalidateQueries({ queryKey: ['skills'] }); onClose() },
  })
  const scopeOk = !!f.project_key || who.isAdmin
  return (
    <Modal wide title="스킬 묶음 만들기" onClose={onClose} footer={<>
      <Button onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!f.name.trim() || picked.length < 2 || !scopeOk || save.isPending} onClick={() => save.mutate()}>만들기</Button>
    </>}>
      <div className="grid g2">
        <Field label="이름"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="예: 설비 보전 기본 묶음" /></Field>
        <Field label="어디에 둘까요">
          <select className="select" value={f.project_key} onChange={(e) => setF({ ...f, project_key: e.target.value })}>
            <option value="">{who.isAdmin ? '표준 묶음 (모든 과제)' : '과제 고르기'}</option>
            {owned.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
          </select>
        </Field>
      </div>
      <Field label="설명"><input className="input" value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} placeholder="예: 설비 고장 문의에 답하는 에이전트에 기본으로" /></Field>
      <Field label="이런 에이전트에" hint="고르기 창에서 이 유형의 에이전트에 먼저 보여 줍니다">
        <input className="input" value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} placeholder="예: 설비 · 보전 질의응답" />
      </Field>
      <Field label={`스킬 (${picked.length}개 · 2개 이상)`} hint="인증된 스킬만 묶을 수 있습니다">
        {!!picked.length && (
          <div className="chips mb8">{picked.map((s, i) => (
            <Chip key={s.ref} size="sm" on onClick={() => setPicked(picked.filter((x) => x.ref !== s.ref))}>{i + 1}. {s.name} ×</Chip>
          ))}</div>
        )}
        <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="스킬 이름 · 설명으로 찾기" />
        <div className="stack tight mt8">
          {(found.data?.items || []).filter((s) => !picked.some((p) => p.ref === s.ref)).map((s) => (
            <div key={s.ref} className="between">
              <span className="small"><b>{s.name}</b> <span className="muted">{s.category || ''}</span></span>
              <Button size="xs" variant="ghost" onClick={() => setPicked([...picked, s])}>더하기</Button>
            </div>
          ))}
        </div>
      </Field>
      {save.error && <ErrorState error={save.error} />}
    </Modal>
  )
}
