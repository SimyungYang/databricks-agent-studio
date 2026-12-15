// 검토 › 문제함 빈틈 (목업 OntoReview k='gap') — 품질 문제함(트랙 F)의 '지식 빈틈'을 검토 할 일로.
// 원본 = GET /api/knowledge/review/gaps (앱 규칙 문제 중 원인이 검색 누락 · 데이터 해석 오류 + MLflow Issue Detection 의 지식 관련 문제).
// 처리 = F 의 문제함 API 로 상태만 바꿈 (고치는 중 · 고침 · 문제 아님). 지식 자체는 문서 · 용어 · 표 설명 화면에서 고칩니다.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Loading, Note, fmtAgo, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { rowStyle } from './ready'

export interface Gap {
  id: string; source: 'app' | 'native'; source_label: string; agent_id: string; agent_name: string; project_key: string; project_name?: string
  title: string; hint: string; rationale: string | null; trace_ids: string[]; count: number; status: string; seen: string | null
  cause: string | null; to: string; href: string | null
}
export interface GapsResp { items: Gap[]; native: { checked: number; available: number | null; skipped?: number } }

/** 빈틈 종류 → 고치는 곳 (화면 주소 · Databricks 링크). */
export function fixesOf(g: Gap, ws: string): { label: string; to?: string; href?: string }[] {
  const pj = encodeURIComponent(g.project_key)
  if (g.cause === 'data_misread') return [
    { label: '카탈로그에서 표 · 열 설명 초안 만들기', to: '/knowledge?v=catalog' },
    { label: '지표로 계산식 정하기', to: `/knowledge/new/metric?project=${pj}` },
  ]
  return [
    { label: '문서 검색에 문서 더하기', to: `/knowledge/new/docs?project=${pj}` },
    { label: '업무 용어 정의 넣기', to: `/knowledge/new/terms?project=${pj}` },
    { label: '업무 개념(Pages) 열기 ↗', href: `${ws}/explore/pages` },
  ]
}

export function useGaps() {
  return useQuery({ queryKey: ['knowledge', 'review', 'gaps'], queryFn: () => api<GapsResp>('/api/knowledge/review/gaps') })
}

export function GapsReview() {
  const r = useGaps()
  const [sel, setSel] = useState<string | null>(null)
  const list = r.data?.items || []
  const cur = list.find((g) => g.id === sel) || list[0]
  if (r.isLoading) return <Card><Loading rows={4} /></Card>
  if (r.error) return <Card><ErrorState error={r.error} onRetry={() => r.refetch()} /></Card>
  const nat = r.data!.native
  return (
    <div className="stack">
      {!list.length ? (
        <Card><EmptyState icon="check" title="지식 빈틈이 없습니다">
          품질 문제함에서 원인이 "검색 누락" · "데이터 해석 오류"인 문제와, Issue Detection 이 찾은 지식 관련 문제가 여기 올라옵니다.
          {nat.checked ? ` 에이전트 ${nat.checked}개의 Issue Detection 결과를 확인했습니다.` : ''}</EmptyState></Card>
      ) : (
        <div className="grid" style={{ gridTemplateColumns: 'minmax(280px, 380px) minmax(0, 1fr)', gap: 12, alignItems: 'start' }}>
          <Card pad={false}>
            <div style={{ maxHeight: 560, overflow: 'auto' }}>
              {list.map((g) => (
                <div key={g.id} className="gap-row" style={rowStyle(cur?.id === g.id)} onClick={() => setSel(g.id)}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="between"><b className="small ellipsis">{g.title}</b><Badge tone="warn">{g.count}건</Badge></div>
                    <div className="xsmall muted ellipsis">{g.agent_name} · {g.project_name || g.project_key} · {g.source_label}{g.seen ? ` · ${fmtAgo(g.seen)}` : ''}</div>
                  </div>
                </div>
              ))}
            </div>
          </Card>
          {cur && <GapDetail key={cur.id} g={cur} onDone={() => r.refetch()} />}
        </div>
      )}
      <Details rows={[['원본', '품질 문제함 (앱 규칙 문제 · MLflow Issue Detection) — 열 때마다 읽음, 사본 없음'],
        ['처리', '문제 상태만 바꿉니다 (고치는 중 · 고침 · 문제 아님) — 지식은 문서 · 용어 · 표 설명 화면에서 고칩니다']]} />
    </div>
  )
}

function GapDetail({ g, onDone }: { g: Gap; onDone: () => void }) {
  const nav = useNavigate()
  const me = useMe()
  const qc = useQueryClient()
  const ws = me.data?.workspace_url || ''
  const set = useMutation({
    mutationFn: (status: 'fixing' | 'fixed' | 'dismissed') => api<any>(`/api/knowledge/review/gaps/${encodeURIComponent(g.id)}/status`, { method: 'POST', json: { status } }),
    onSuccess: (_r, st) => { toast(st === 'fixing' ? '고치는 중으로 바꿨습니다' : st === 'fixed' ? '고쳤다고 표시했습니다 — 문제함에서 빠집니다' : '문제 아님으로 정했습니다'); qc.invalidateQueries({ queryKey: ['quality'] }); onDone() },
    onError: (e: any) => toast(e?.message || '바꾸지 못했습니다', 'err'),
  })
  return (
    <Card>
      <div className="between"><div><b className="strong">{g.title}</b>
        <div className="small muted mt4">{g.agent_name} · {g.project_name || g.project_key} · 근거 대화 {g.count}건 · {g.source_label}</div></div>
        <Badge tone={g.status === 'fixing' ? 'info' : 'warn'}>{g.status === 'fixing' ? '고치는 중' : g.status === 'labeled' ? '원인 표시됨' : '미해결'}</Badge></div>
      <Note tone="info">{g.hint}</Note>
      {g.rationale && <div className="small mt8"><span className="muted">판정 이유 · </span>{g.rationale}</div>}
      <div className="small strong mt12">고치는 곳</div>
      <div className="row mt8" style={{ gap: 6, flexWrap: 'wrap' }}>
        {fixesOf(g, ws).map((f) => f.href
          ? <a key={f.label} className="btn sm" href={f.href} target="_blank" rel="noopener noreferrer">{f.label}</a>
          : <Button key={f.label} size="sm" onClick={() => nav(f.to!)}>{f.label}</Button>)}
      </div>
      <div className="row mt12" style={{ gap: 6, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
        <Button size="sm" variant="ghost" onClick={() => nav(g.to)}>품질 탭에서 대화 보기</Button>
        {g.href && <a className="btn sm ghost" href={g.href} target="_blank" rel="noopener noreferrer">Issue Detection 에서 보기 ↗</a>}
        <Button size="sm" disabled={set.isPending} onClick={() => set.mutate('dismissed')}>문제 아님</Button>
        {g.source === 'app' && g.status !== 'fixing' && <Button size="sm" disabled={set.isPending} onClick={() => set.mutate('fixing')}>고치는 중</Button>}
        <Button size="sm" variant="primary" disabled={set.isPending} onClick={() => set.mutate('fixed')}>고침</Button>
      </div>
      <Details rows={[['근거 트레이스', g.trace_ids.slice(0, 5).join(', ') || '—'], ['원인 코드', g.cause || '—']]} />
    </Card>
  )
}
