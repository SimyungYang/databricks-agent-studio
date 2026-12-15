// 검토 탭 — UC 표 · 열 설명(COMMENT) 초안 대기열 (목업 OntoReview · T184A).
// 초안 = 과제 모델이 빈 설명을 채운 것 (카탈로그 탭 "설명 초안 만들기"). 저장 = 과제 오너 권한으로 COMMENT,
// 반려 = 사유와 함께 셸 기록. UC Pages 초안 · 게시 · 인증은 Databricks 화면에서.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, Details, EmptyState, ErrorState, Field, Loading, Modal, Note, fmtAgo, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { GapsReview, useGaps } from './GapsReview'
import { rowStyle } from './ready'

export interface Draft {
  id: string; project_key: string; project_name?: string; table: string; column: string | null; target: string
  kind: 'table' | 'column'; before: string | null; draft: string; sensitive: string[]; status: string
  created_by: string; created_at: string; mine: boolean; decided_by?: string | null; decided_at?: string | null
  memo?: string | null; sql: string | null; can_decide: boolean; can_cancel: boolean; link: string
}

const ST: Record<string, [string, 'ok' | 'err' | 'plain']> = { saved: ['UC 에 저장됨', 'ok'], returned: ['반려됨', 'err'], canceled: ['취소됨', 'plain'] }

/** 검토 탭 — 종류 칩 (목업 O.revKinds): 표 · 열 설명 초안 · 문제함 빈틈. */
export function ReviewTab() {
  const [k, setK] = useState<'comment' | 'gap'>(new URLSearchParams(window.location.search).get('k') === 'gap' ? 'gap' : 'comment')
  const drafts = useQuery({ queryKey: ['knowledge', 'review', 'pending'], queryFn: () => api<{ counts: { pending: number } }>('/api/knowledge/review?state=pending') })
  const gaps = useGaps()
  return (
    <div className="stack">
      <div className="chips">
        <Chip size="sm" on={k === 'comment'} onClick={() => setK('comment')}>표 · 열 설명 초안 <span className="faint">{drafts.data?.counts.pending ?? ''}</span></Chip>
        <Chip size="sm" on={k === 'gap'} onClick={() => setK('gap')}>문제함 빈틈 <span className="faint">{gaps.data ? gaps.data.items.length : ''}</span></Chip>
      </div>
      {k === 'comment' ? <DraftsReview /> : <GapsReview />}
    </div>
  )
}

function DraftsReview() {
  const qc = useQueryClient()
  const me = useMe()
  const [sv, setSv] = useState<'pending' | 'done'>('pending')
  const [sel, setSel] = useState<string | null>(null)
  const [chk, setChk] = useState<string[]>([])
  const [rj, setRj] = useState<Draft[] | null>(null)
  const r = useQuery({ queryKey: ['knowledge', 'review', sv], queryFn: () => api<{ items: Draft[]; counts: { pending: number; done: number } }>(`/api/knowledge/review?state=${sv}`) })
  const list = r.data?.items || []
  const cur = list.find((d) => d.id === sel) || list[0]
  const refresh = () => qc.invalidateQueries({ queryKey: ['knowledge', 'review'] })
  const owner = (me.data?.owner_of || []).length > 0 || !!me.data?.is_admin
  const decidable = list.filter((d) => d.can_decide)
  const picked = decidable.filter((d) => chk.includes(d.id))
  const pickedSafe = picked.filter((d) => !d.sensitive.length)
  const saveMany = useMutation({
    mutationFn: async (ds: Draft[]) => {
      let ok = 0
      for (const d of ds) { await api(`/api/knowledge/review/${d.id}/save`, { method: 'POST', json: {} }); ok += 1 }
      return ok
    },
    onSuccess: (n) => { toast(`${n}건 UC 에 저장했습니다`); setChk([]); refresh() },
    onError: (e: any) => { toast(e.message || '저장하지 못했습니다', 'err'); refresh() },
  })
  return (
    <div className="stack">
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <div className="seg">
          <button type="button" className={sv === 'pending' ? 'on' : ''} onClick={() => { setSv('pending'); setSel(null); setChk([]) }}>검토 대기 {r.data?.counts.pending ?? ''}</button>
          <button type="button" className={sv === 'done' ? 'on' : ''} onClick={() => { setSv('done'); setSel(null); setChk([]) }}>처리한 것 {r.data?.counts.done ?? ''}</button>
        </div>
        <span className="small muted" style={{ marginLeft: 'auto' }}>{owner ? '저장 · 반려: 과제 오너' : '내가 만든 초안만 보입니다 — 저장은 과제 오너가 합니다'}</span>
      </div>
      <Note tone="info" actions={<a className="btn sm ghost" href={`${me.data?.workspace_url || ''}/explore/pages`} target="_blank" rel="noopener noreferrer">Databricks 에서 검토 ↗</a>}>
        UC Pages 초안 · 게시 · 인증은 Databricks 화면에서 검토합니다</Note>
      {r.isLoading && <Card><Loading rows={5} /></Card>}
      {r.error && <Card><ErrorState error={r.error} onRetry={() => r.refetch()} /></Card>}
      {r.data && !list.length && <Card><EmptyState icon="check" title={sv === 'pending' ? '검토할 항목이 없습니다' : '처리한 항목이 없습니다'}>
        카탈로그 탭에서 표를 고르고 "설명 초안 만들기"를 누르면 빈 설명의 초안이 여기 올라옵니다.</EmptyState></Card>}
      {!!list.length && (
        <div className="grid" style={{ gridTemplateColumns: 'minmax(280px, 380px) minmax(0, 1fr)', gap: 12, alignItems: 'start' }}>
          <Card pad={false}>
            {sv === 'pending' && decidable.length > 0 && (
              <div className="between" style={{ padding: '8px 12px', borderBottom: '1px solid var(--c-line-soft)' }}>
                <label className="row small" style={{ gap: 6 }}><input type="checkbox" checked={picked.length === decidable.length} onChange={(e) => setChk(e.target.checked ? decidable.map((d) => d.id) : [])} />{picked.length}건 고름</label>
                <span className="row" style={{ gap: 6 }}>
                  <Button size="xs" variant="primary" disabled={!pickedSafe.length || saveMany.isPending} onClick={() => saveMany.mutate(pickedSafe)}>고른 {pickedSafe.length}건 UC 에 저장</Button>
                  <Button size="xs" disabled={!picked.length} onClick={() => setRj(picked)}>고른 {picked.length}건 반려</Button>
                </span>
              </div>
            )}
            {picked.length > pickedSafe.length && <div className="xsmall" style={{ padding: '4px 12px', color: 'var(--c-warn, #B7791F)' }}>민감 경고 {picked.length - pickedSafe.length}건은 따로 확인</div>}
            <div style={{ maxHeight: 560, overflow: 'auto' }}>
              {list.map((d) => (
                <div key={d.id} className="rv-row" style={rowStyle(cur?.id === d.id)} onClick={() => setSel(d.id)}>
                  {sv === 'pending' && d.can_decide && <input type="checkbox" checked={chk.includes(d.id)} onClick={(e) => e.stopPropagation()}
                    onChange={(e) => setChk(e.target.checked ? [...chk, d.id] : chk.filter((x) => x !== d.id))} aria-label={`${d.target} 고르기`} />}
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div className="between"><b className="small mono ellipsis">{d.column || d.table.split('.').pop()}</b>
                      {ST[d.status] ? <Badge tone={ST[d.status][1]}>{ST[d.status][0]}</Badge> : d.sensitive.length ? <Badge tone="err">민감 정보</Badge> : null}</div>
                    <div className="xsmall muted ellipsis">{d.kind === 'column' ? '열 설명' : '표 설명'} · {d.table.split('.').slice(1).join('.')} · {d.mine ? '내 초안' : d.created_by} · {fmtAgo(d.created_at)}</div>
                  </div>
                </div>
              ))}
            </div>
          </Card>
          {cur && <ReviewDetail key={cur.id} d={cur} onReturn={() => setRj([cur])} onDone={refresh} />}
        </div>
      )}
      <Details rows={[['검토 대기열 원본', '카탈로그 탭의 설명 초안 (과제 모델 서비스) — 열 때마다 읽음'],
        ['저장', 'COMMENT ON TABLE · ALTER TABLE … ALTER COLUMN … COMMENT (저장하는 사람 권한)'], ['반려', '사유와 함께 셸 감사 기록']]} />
      {rj && <ReturnModal items={rj} onClose={() => setRj(null)} onDone={() => { setRj(null); setChk([]); refresh() }} />}
    </div>
  )
}

function ReviewDetail({ d, onReturn, onDone }: { d: Draft; onReturn: () => void; onDone: () => void }) {
  const [text, setText] = useState(d.draft)
  const changed = text.trim() !== d.draft
  const save = useMutation({
    mutationFn: () => api<any>(`/api/knowledge/review/${d.id}/save`, { method: 'POST', json: changed ? { text } : {} }),
    onSuccess: () => { toast(`${d.column ? '열' : '표'} 설명을 UC 에 저장했습니다`); onDone() },
    onError: (e: any) => toast(e.message || '저장하지 못했습니다', 'err'),
  })
  const edit = useMutation({
    mutationFn: () => api<any>(`/api/knowledge/review/${d.id}`, { method: 'PUT', json: { text } }),
    onSuccess: () => { toast('초안을 고쳤습니다'); onDone() },
    onError: (e: any) => toast(e.message || '고치지 못했습니다', 'err'),
  })
  const cancel = useMutation({
    mutationFn: () => api<any>(`/api/knowledge/review/${d.id}/cancel`, { method: 'POST' }),
    onSuccess: () => { toast('초안을 취소했습니다'); onDone() },
  })
  const pending = d.status === 'pending'
  return (
    <Card>
      <div className="between"><div><b className="strong">{d.column ? `열 설명 · ${d.column}` : '표 설명'}</b>
        <div className="xsmall muted mono mt4">{d.target}</div></div>
        <a className="xsmall" href={d.link} target="_blank" rel="noopener noreferrer">Databricks 에서 보기 ↗</a></div>
      <div className="small muted mt8">{d.project_name || d.project_key} · {d.mine ? '내 초안' : d.created_by} · {fmtAgo(d.created_at)}</div>
      {!!d.sensitive.length && <Note tone="warn">{d.sensitive.join(' · ')} — 설명에 값이나 개인정보가 없는지 확인하세요</Note>}
      <div className="grid g2 mt12" style={{ gap: 12 }}>
        <Field label={pending ? "지금 (UC)" : "저장 전 (UC)"}><div className="small" style={{ minHeight: 60, padding: 8, background: 'var(--c-bg-soft, #F6F7F8)', borderRadius: 6 }}>{d.before || <span className="muted">비어 있음</span>}</div></Field>
        <Field label={pending ? '초안 — 고쳐서 저장할 수 있습니다' : '저장한 설명'}>
          {pending ? <textarea className="textarea" rows={3} value={text} onChange={(e) => setText(e.target.value)} aria-label="설명 초안" />
            : <div className="small" style={{ minHeight: 60, padding: 8 }}>{d.draft}</div>}
        </Field>
      </div>
      {!pending && <div className="small mt8">{ST[d.status]?.[0]} · {d.decided_by} · {d.decided_at ? fmtAgo(d.decided_at) : ''}{d.memo ? ` · 사유: ${d.memo}` : ''}</div>}
      {pending && (
        <div className="row mt12" style={{ gap: 6, justifyContent: 'flex-end' }}>
          {d.can_cancel && <Button size="sm" variant="ghost" onClick={() => cancel.mutate()}>초안 취소</Button>}
          {changed && !d.can_decide && <Button size="sm" disabled={edit.isPending} onClick={() => edit.mutate()}>고친 초안 저장</Button>}
          {d.can_decide && <Button size="sm" onClick={onReturn}>반려</Button>}
          {d.can_decide && <Button size="sm" variant="primary" disabled={!text.trim() || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : 'UC 에 저장'}</Button>}
          {!d.can_decide && !d.can_cancel && <span className="small muted">과제 오너가 확인합니다</span>}
        </div>
      )}
      {d.sql && <Details rows={[['실행할 SQL', <code className="xsmall" style={{ whiteSpace: 'pre-wrap' }}>{d.sql}</code>], ['권한', '저장하는 사람의 Unity Catalog 권한 (표 소유 또는 MODIFY)']]} />}
    </Card>
  )
}

function ReturnModal({ items, onClose, onDone }: { items: Draft[]; onClose: () => void; onDone: () => void }) {
  const [memo, setMemo] = useState('')
  const go = useMutation({
    mutationFn: async () => { for (const d of items) await api(`/api/knowledge/review/${d.id}/return`, { method: 'POST', json: { memo } }) },
    onSuccess: () => { toast(items.length > 1 ? `${items.length}건 반려했습니다` : '반려했습니다 — 제안한 사람에게 사유가 보입니다'); onDone() },
    onError: (e: any) => toast(e.message || '반려하지 못했습니다', 'err'),
  })
  return (
    <Modal title={items.length > 1 ? `${items.length}건 반려` : '반려'} onClose={onClose}
      footer={<><Button onClick={onClose}>취소</Button><Button variant="primary" disabled={memo.trim().length < 2 || go.isPending} onClick={() => go.mutate()}>반려</Button></>}>
      <Field label="사유 (필수)" hint="제안한 사람이 이 사유를 보고 다시 고칩니다">
        <textarea className="textarea" rows={3} value={memo} onChange={(e) => setMemo(e.target.value)} placeholder="예: 값의 단위를 더 적어 주세요" aria-label="반려 사유" />
      </Field>
    </Modal>
  )
}
