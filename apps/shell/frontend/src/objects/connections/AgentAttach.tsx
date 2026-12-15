// 자산 쪽 "에이전트에 붙이기" (스킬 상세 · 연결 상세) — 내가 초안을 고칠 수 있는 에이전트만 (GET /api/pick/agents).
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, EmptyState, ErrorState, Loading, Modal, toast } from '../../shared/kit'
import './e.css'

interface PickAgent { id: string; display_name: string; project_key: string; project_name: string; hub_status: string; skills: string[]; tools: string[] }

export function AgentAttachModal({ what, skill, tool, toolKey, project, onClose }:
  { what: string; skill?: string; tool?: Record<string, any>; toolKey?: string; project?: string | null; onClose: () => void }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [q, setQ] = useState('')
  const list = useQuery({ queryKey: ['pick', 'agents', project || '', q], queryFn: () => api<{ items: PickAgent[] }>(`/api/pick/agents?${new URLSearchParams({ ...(q ? { q } : {}), ...(project ? { project } : {}) })}`) })
  const [done, setDone] = useState<string[]>([])
  const go = useMutation({
    mutationFn: (id: string) => api<any>(`/api/pick/agents/${id}/attach`, { method: 'POST', json: skill ? { skill } : { tool } }),
    onSuccess: (r, id) => {
      setDone((d) => [...d, id]); qc.invalidateQueries({ queryKey: ['skills'] }); qc.invalidateQueries({ queryKey: ['tools'] })
      toast(r.changed ? `${r.rule?.text || '붙였습니다'}` : '이미 붙어 있습니다')
    },
  })
  const has = (a: PickAgent) => (skill ? a.skills.includes(skill) : !!toolKey && a.tools.includes(toolKey))
  return (
    <Modal title={`"${what}" 에이전트에 붙이기`} onClose={onClose} footer={<Button onClick={onClose}>닫기</Button>}>
      <input className="input mb8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="에이전트 · 과제 이름으로 찾기" aria-label="에이전트 찾기" />
      <div className="small muted mb8">초안을 고칠 수 있는 에이전트만 보입니다 — 붙이면 초안에 바로 들어가고, 공개 · 게시 때 과제 오너가 확인합니다.</div>
      {list.isLoading && <Loading rows={4} />}
      {list.error && <ErrorState error={list.error} compact />}
      {list.data && !list.data.items.length && <EmptyState title="붙일 수 있는 에이전트가 없습니다">새 에이전트를 만들거나 과제 오너에게 만드는 사람 역할을 요청하세요.</EmptyState>}
      {(list.data?.items || []).map((a) => (
        <div key={a.id} className="att-row">
          <div style={{ flex: 1, minWidth: 0 }}><div className="an">{a.display_name}</div><div className="ad">{a.project_name} · {a.hub_status === 'private' ? '나만 · 초안' : a.hub_status}</div></div>
          {has(a) || done.includes(a.id) ? <><Badge tone="ok">붙음</Badge><Button size="xs" variant="ghost" onClick={() => nav(`/agents/${a.id}/build`)}>구성 열기</Button></>
            : <Button size="xs" variant="primary" disabled={go.isPending} onClick={() => go.mutate(a.id)}>붙이기</Button>}
        </div>
      ))}
      {go.error && <ErrorState error={go.error} compact />}
    </Modal>
  )
}
