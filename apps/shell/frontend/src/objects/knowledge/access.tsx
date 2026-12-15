// 권한 상태 · 권한 요청 — 요청은 Unity Catalog 접근 요청 기능(Databricks 화면)으로 보냅니다.
// UC 에 "내 요청 목록" API 가 아직 없어 보낸 요청은 이 브라우저에만 기억하고, 읽기가 되면 "승인됨"으로 바꿉니다.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Field, Modal, toast } from '../../shared/kit'
import { useBuilderProjects } from './common'

export interface Asset { name: string; kind: string; short?: string }
export interface Access { name: string; can_read: boolean | null; requestable?: boolean; reason?: string }

const KEY = 'as.access-requests'
export function sentRequests(): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(KEY) || '{}') } catch { return {} }
}
export function rememberRequest(name: string, at = Date.now()) {
  localStorage.setItem(KEY, JSON.stringify({ ...sentRequests(), [name]: at }))
}

/** Access of up to 25 assets in one call (the caller's own permissions). */
export function useAccess(items: Asset[]) {
  const list = items.filter((i) => i.kind !== 'genie').slice(0, 25)
  return useQuery({
    queryKey: ['catalog', 'access', list.map((i) => i.name).join('|')], enabled: list.length > 0, staleTime: 60_000,
    queryFn: async () => {
      const r = await api<{ items: Access[] }>('/api/catalog/access/check', { method: 'POST', json: { items: list.map(({ name, kind }) => ({ name, kind })) } })
      return Object.fromEntries(r.items.map((a) => [a.name, a])) as Record<string, Access>
    },
  })
}

/** 읽기 가능 · 권한 없음 · 요청 보냄 · 다른 작업 공간 전용 · 확인 못함 */
export const canRequest = (a?: Access) => a?.can_read === false && a.requestable !== false
export function accessLabel(a: Access | undefined, sentAt?: number): ['ok' | 'warn' | 'plain' | 'neutral', string] {
  if (!a) return ['plain', '확인 중']
  if (a.can_read) return ['ok', sentAt ? '승인됨' : '읽기 가능']
  if (a.can_read === false && a.requestable === false) return ['plain', a.reason || '쓸 수 없음']
  if (a.can_read === false) return sentAt ? ['neutral', '요청 보냄'] : ['warn', '권한 없음']
  return ['plain', '확인 못함']
}

export function AccessBadge({ a, name }: { a?: Access; name: string }) {
  const [tone, label] = accessLabel(a, sentRequests()[name])
  return <Badge tone={tone}>{label}</Badge>
}

export function RequestAccessButton({ asset, size = 'sm' }: { asset: Asset; size?: 'sm' | 'xs' }) {
  const [open, setOpen] = useState(false)
  return <>
    <Button size={size} onClick={(e) => { e.stopPropagation(); setOpen(true) }}>권한 요청 보내기</Button>
    {open && <RequestAccessModal asset={asset} onClose={() => setOpen(false)} />}
  </>
}

/** Catalog Explorer address of an asset — its "Request access" button sends the Unity Catalog access request. */
export function explorerPath(asset: Asset): string {
  const parts = asset.name.split('.')
  return asset.kind === 'volume' ? `/explore/data/volumes/${parts.join('/')}` : `/explore/data/${parts.join('/')}`
}

/** Request text the user pastes into Databricks' request form (who · what · why). */
export function requestText(asset: Asset, forWho: string, comment: string): string {
  const perm = asset.kind === 'volume' ? 'READ VOLUME (문서 폴더 읽기)' : 'SELECT (읽기)'
  return [`요청 대상: ${asset.name}`, `권한: ${perm}`, `받을 사람: ${forWho}`,
    `이유: ${comment.trim() || 'Agent Studio 에서 에이전트 데이터 연결에 쓰려고 합니다'}`].join('\n')
}

// 셸에는 Unity Catalog 접근 요청 API 의 앱 범위가 없어(리드 결정 2026-12-11) 요청은 Databricks 화면에서 보냅니다 —
// 받는 곳(소유자 · 메일 · Slack)은 그대로 보여 주고, 요청 내용은 미리 채워 복사해 둡니다.
export function RequestAccessModal({ asset, onClose }: { asset: Asset; onClose: () => void }) {
  const projects = useBuilderProjects()
  const [forWho, setForWho] = useState('')
  const [comment, setComment] = useState('')
  const dest = useQuery({ queryKey: ['catalog', 'dest', asset.name], retry: false,
    queryFn: () => api<any>(`/api/catalog/access/destinations?name=${encodeURIComponent(asset.name)}&kind=${asset.kind}`) })
  const host = useQuery({ queryKey: ['data', 'external', 'links'], staleTime: 3600_000, retry: false, queryFn: () => api<any>('/api/data/external') })
  const base = String(host.data?.links?.connections || '').replace(/\/explore\/connections.*$/, '')
  const who = forWho ? `과제 ${projects.find((p) => p.key === forWho)?.name || forWho} 사용자 그룹 (agt-${forWho}-users)` : '나'
  const go = async () => {
    await navigator.clipboard?.writeText(requestText(asset, who, comment)).catch(() => null)
    rememberRequest(asset.name)
    window.open(`${base}${explorerPath(asset)}`, '_blank', 'noopener')
    toast('요청 내용을 복사했습니다 — Databricks 화면의 "권한 요청"에 붙여 넣어 보내세요')
    onClose()
  }
  return (
    <Modal title="Databricks 에서 권한 요청 보내기" onClose={onClose} footer={<><Button onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!base} onClick={go}>Databricks 에서 권한 요청 보내기</Button></>}>
      <div className="small mb8"><b>{asset.short || asset.name.split('.').pop()}</b> 을(를) {asset.kind === 'volume' ? '읽을 수 있게(문서 폴더 읽기)' : '조회할 수 있게(읽기)'} 요청합니다.</div>
      <Field label="누구에게 권한을" hint="과제 사용자 그룹으로 받으면 그 과제의 에이전트를 쓰는 사람 모두가 읽을 수 있습니다">
        <select className="select" value={forWho} onChange={(e) => setForWho(e.target.value)}>
          <option value="">나</option>
          {projects.map((p) => <option key={p.key} value={p.key}>과제 {p.name} 사용자 그룹</option>)}
        </select>
      </Field>
      <Field label="이유 (선택)"><textarea className="textarea" value={comment} onChange={(e) => setComment(e.target.value)} placeholder="예: 설비 보전 에이전트가 정지 이력을 근거로 답하게 하려고" /></Field>
      <div className="xsmall muted">받는 곳: {dest.isLoading ? '확인 중…' : dest.data?.destinations?.length ? dest.data.destinations.join(' · ') : '확인하지 못함 — Databricks 화면에 나옵니다'}</div>
      <div className="xsmall muted mt8">버튼을 누르면 요청 내용이 복사되고 그 자산의 Databricks 화면이 열립니다. "권한 요청"에 붙여 넣어 보내면 위 받는 곳으로 갑니다. 승인되면 이 화면에서 "승인됨"으로 바뀝니다.</div>
    </Modal>
  )
}
