// 관리 › 부품 엔진 — 부품(지식 검색 · 기억 · 모델)마다 어떤 Databricks 기능으로 돌릴지: 허용(켜기 · 관리자 승인 · 끄기) · 기본.
// Beta 는 관리자 승인 방식(사용자 결정), 실시간 데이터 검색은 검색 전용 Lakebase 프로젝트에서 켬. API = 엔진 · 모델 담당.
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Loading, Note, PageHead, fmtTime, toast } from '../../shared/kit'
import { useWho } from '../../shared/role'

const ALLOW: [string, string][] = [['on', '켜기'], ['admin', '관리자 승인'], ['off', '끄기']]
export interface EngineRow { part: string; part_label?: string; engine: string; label: string; feature?: string; status?: string; beta?: boolean
  allow?: string; allowed?: boolean; default?: boolean; conditions?: string; available?: boolean; note?: string }

/** Rows changed from the server copy → PUT body items. */
export function changedItems(orig: EngineRow[], cur: EngineRow[]): { part: string; engine: string; allow?: string; default?: boolean }[] {
  const key = (r: EngineRow) => `${r.part}/${r.engine}`
  const o = new Map(orig.map((r) => [key(r), r]))
  return cur.filter((r) => { const b = o.get(key(r)); return !b || b.allow !== r.allow || !!b.default !== !!r.default })
    .map((r) => ({ part: r.part, engine: r.engine, allow: r.allow, default: !!r.default }))
}

export function AdminEnginesV2() {
  const who = useWho()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'engine-policy'], enabled: who.isAdmin, retry: false, queryFn: () => api<any>('/api/admin/engine-policy') })
  const [rows, setRows] = useState<EngineRow[]>([])
  useEffect(() => { if (q.data) setRows(q.data.items || []) }, [q.data])
  const diff = changedItems(q.data?.items || [], rows)
  const save = useMutation({ mutationFn: () => api<any>('/api/admin/engine-policy', { method: 'PUT', json: { items: diff } }),
    onSuccess: (r) => {
      const hit = (r.affected || []).filter((a: any) => a.agents > 0)
      toast(hit.length ? `저장했습니다 — 바뀐 엔진을 쓰는 에이전트 ${hit.reduce((s: number, a: any) => s + a.agents, 0)}개는 다음 게시부터 적용됩니다` : '저장했습니다')
      qc.invalidateQueries({ queryKey: ['admin', 'engine-policy'] })
    } })
  const set = (i: number, patch: Partial<EngineRow>) => setRows(rows.map((r, j) => {
    if (patch.default && r.part === rows[i].part) return j === i ? { ...r, ...patch } : { ...r, default: false }
    return j === i ? { ...r, ...patch } : r
  }))
  if (!who.ready) return <div className="page"><Loading rows={3} /></div>
  if (!who.isAdmin) return <div className="page"><EmptyState icon="lock" title="플랫폼 관리자만 볼 수 있습니다" /></div>
  const parts = Array.from(new Set(rows.map((r) => r.part)))
  return (
    <div className="page">
      <PageHead title="부품 엔진" sub="지식 검색 · 기억 · 모델을 어떤 Databricks 기능으로 돌릴지 정합니다. Beta 기능은 관리자가 승인한 과제에서만 씁니다."
        actions={<Button variant="primary" disabled={!diff.length || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : `저장${diff.length ? ` (${diff.length})` : ''}`}</Button>} />
      <Note tone="info">실시간 데이터 검색은 검색 전용 Lakebase 프로젝트에서 켭니다. 엔진을 끄거나 바꾸면 쓰는 에이전트는 다음 게시부터 적용됩니다.</Note>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <EmptyState title="엔진 정책을 아직 불러올 수 없습니다">엔진 정책 서비스가 배포되면 여기에 부품별 엔진이 나옵니다.</EmptyState>}
      {parts.map((part) => (
        <Card key={part} pad={false} className="mt12">
          <div className="small strong" style={{ padding: '12px 14px 0' }}>{q.data?.parts?.[part] || rows.find((r) => r.part === part)?.part_label || part}</div>
          <table className="tbl"><thead><tr><th>엔진</th><th>상태</th><th>허용</th><th>기본</th><th>조건</th></tr></thead>
            <tbody>{rows.map((r, i) => r.part !== part ? null : (
              <tr key={r.engine}>
                <td><div className="name">{r.label}</div>{r.note && <div className="desc">{r.note}</div>}</td>
                <td>{r.available === false ? <Badge tone="plain">2차</Badge> : r.beta || r.status === 'Beta' || r.status === 'PrPr' ? <Badge tone="warn">미리 보기</Badge> : <Badge tone="ok">정식</Badge>}</td>
                <td><select className="select" style={{ width: 140 }} value={r.allow || 'on'} disabled={r.available === false} onChange={(e) => set(i, { allow: e.target.value })} aria-label="허용">
                  {ALLOW.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></td>
                <td><input type="radio" name={`def-${part}`} checked={!!r.default} disabled={r.allow === 'off' || r.available === false} onChange={() => set(i, { default: true })} aria-label="기본" /></td>
                <td className="xsmall muted">{r.conditions || '—'}</td>
              </tr>))}</tbody></table>
        </Card>
      ))}
      {!!(q.data?.approvals || []).length && (
        <Card pad={false} className="mt16">
          <div className="small strong" style={{ padding: '12px 14px 0' }}>과제별 승인</div>
          <table className="tbl"><thead><tr><th>과제</th><th>부품 · 엔진</th><th>결정</th><th>누가 · 언제</th></tr></thead>
            <tbody>{q.data.approvals.map((a: any, i: number) => <tr key={i}><td className="small">{a.project_key}</td><td className="small">{q.data.parts?.[a.part] || a.part} · {a.engine}</td>
              <td><Badge tone={a.allow === 'on' ? 'ok' : 'plain'}>{a.allow === 'on' ? '허용' : '막음'}</Badge></td><td className="xsmall muted">{a.decided_by} · {fmtTime(a.decided_at)}</td></tr>)}</tbody></table>
        </Card>
      )}
      {save.error && <ErrorState error={save.error} />}
      <Details rows={rows.map((r) => [`${r.part} · ${r.label}`, `${r.feature || r.engine} · ${r.status || ''}`])} />
    </div>
  )
}
