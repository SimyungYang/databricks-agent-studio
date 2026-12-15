// 지식 줄 메뉴 (목업 RowMenu kind 'know') — 고치기 · 다시 갱신 · 보관 · 되살리기 · 삭제 (T190G2).
// 보관 · 되살리기 = 앱 상태만 (Databricks 자원 그대로). 삭제 = Genie 공간 · 검색 색인 · 만든 표를 실제로 지움 —
// 이름을 그대로 적어 확인, 만든 사람 · 과제 오너 · 관리자만 (서버가 다시 확인).
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Button, Field, Icon, Modal, Note, toast } from '../../shared/kit'
import type { MenuState, ReadyKind } from './ready'

export interface MenuTarget { id: string; name: string; kind: ReadyKind | string; archived: boolean; used_by: number; menu: MenuState }

/** 지우면 Databricks 에서 사라지는 것 — 종류별 (서버 data_connect.delete_plan 과 같은 목록). */
export const DELETE_WHAT: Record<string, string[]> = {
  genie: ['데이터 질문 에이전트 (Genie 공간) — 휴지통으로'],
  search: ['검색 색인', '조각 표 · 읽은 문서 표 · 평가 질문 표', '자동 갱신 작업 (있으면)'],
  metric_view: ['메트릭 뷰'],
  terms: ['앱 목록에서만 뺌 — Unity Catalog 설명 · 업무 용어 페이지는 그대로'],
}

export function useKnowledgeRefresh() {
  const qc = useQueryClient()
  return () => { qc.invalidateQueries({ queryKey: ['knowledge'] }); qc.invalidateQueries({ queryKey: ['data'] }) }
}

export function useRetry(id: string, name: string) {
  const done = useKnowledgeRefresh()
  return useMutation({
    mutationFn: () => api<any>(`/api/data/connections/${id}/retry`, { method: 'POST' }),
    onSuccess: () => { toast(`"${name}" 다시 갱신을 시작했습니다 — 진행은 상세 화면에서 봅니다`); done() },
    onError: (e: any) => toast(e?.message || '다시 시작하지 못했습니다', 'err'),
  })
}

export function KnowledgeMenu({ t, onDeleted }: { t: MenuTarget; onDeleted?: () => void }) {
  const nav = useNavigate()
  const done = useKnowledgeRefresh()
  const [op, setOp] = useState(false)
  const [dlg, setDlg] = useState<'archive' | 'delete' | null>(null)
  useEffect(() => {
    if (!op) return
    const h = () => setOp(false)
    document.addEventListener('click', h)
    return () => document.removeEventListener('click', h)
  }, [op])
  const m = t.menu
  const retry = useRetry(t.id, t.name)
  const restore = useMutation({
    mutationFn: () => api(`/api/data/connections/${t.id}/restore`, { method: 'POST' }),
    onSuccess: () => { toast(`"${t.name}"을 되살렸습니다`); done() },
    onError: (e: any) => toast(e?.message || '되살리지 못했습니다', 'err'),
  })
  return (
    <span style={{ position: 'relative', display: 'inline-block' }} onClick={(e) => e.stopPropagation()}>
      <Button size="xs" variant="ghost" className="kn-menu" aria-label={`${t.name} 줄 메뉴`} onClick={() => setOp(!op)}><Icon name="more" size={15} /></Button>
      {op && (
        <div className="menu" onClick={(e) => e.stopPropagation()}>
          <button type="button" data-km="edit" disabled={!!m.edit} title={m.edit || ''} onClick={() => { setOp(false); nav(`/knowledge/${t.id}/settings`) }}>고치기</button>
          {m.refreshable && <button type="button" data-km="refresh" disabled={!!m.refresh || retry.isPending} title={m.refresh || ''}
            onClick={() => { setOp(false); retry.mutate() }}>다시 갱신</button>}
          {t.archived
            ? <button type="button" data-km="restore" disabled={!!m.archive || restore.isPending} title={m.archive || ''} onClick={() => { setOp(false); restore.mutate() }}>되살리기</button>
            : <button type="button" data-km="archive" disabled={!!m.archive} title={m.archive || ''} onClick={() => { setOp(false); setDlg('archive') }}>
              보관{t.used_by > 0 && !m.archive && <span className="xsmall muted"> · 쓰는 곳 {t.used_by}개</span>}</button>}
          <div className="m-sep" />
          <button type="button" data-km="delete" disabled={!!m.del} title={m.del || ''} style={m.del ? undefined : { color: 'var(--c-err)' }}
            onClick={() => { setOp(false); setDlg('delete') }}>삭제{m.del && <span className="xsmall muted"> · 잠김</span>}</button>
          {m.why.map((w) => <div key={w} className="xsmall muted" style={{ padding: '4px 10px 6px', maxWidth: 260, whiteSpace: 'normal' }}>{w}</div>)}
        </div>
      )}
      {dlg === 'archive' && <ArchiveDialog t={t} onClose={() => setDlg(null)} onDone={() => { setDlg(null); done() }} />}
      {dlg === 'delete' && <DeleteDialog t={t} onClose={() => setDlg(null)} onDone={() => { setDlg(null); done(); onDeleted?.() }} />}
    </span>
  )
}

function ArchiveDialog({ t, onClose, onDone }: { t: MenuTarget; onClose: () => void; onDone: () => void }) {
  const go = useMutation({
    mutationFn: () => api(`/api/data/connections/${t.id}`, { method: 'DELETE' }),
    onSuccess: () => { toast(`"${t.name}"을 보관했습니다 — "보관됨"에서 되살릴 수 있습니다`); onDone() },
    onError: (e: any) => toast(e?.message || '보관하지 못했습니다', 'err'),
  })
  const rows: [string, string][] = [
    ['쓰는 에이전트', t.used_by ? `${t.used_by}개 — 지금처럼 씁니다 (다음 게시 전에 바꾸세요)` : '없음'],
    ['보관 뒤', '새로 붙이기 · 고르기 목록에서 빠지고, 준비된 지식의 "보관됨"에서 되살립니다'],
    ['Databricks 자원', 'Genie 공간 · 검색 색인 · 표는 그대로 둡니다'],
  ]
  return (
    <Modal title={`"${t.name}" 보관`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button><Button variant="primary" className="kn-arch-ok" disabled={go.isPending} onClick={() => go.mutate()}>{go.isPending ? '보관하는 중…' : '보관'}</Button></>}>
      <table className="tbl"><tbody>{rows.map(([k, v]) => <tr key={k}><td className="small muted" style={{ width: 130 }}>{k}</td><td className="small">{v}</td></tr>)}</tbody></table>
    </Modal>
  )
}

function DeleteDialog({ t, onClose, onDone }: { t: MenuTarget; onClose: () => void; onDone: () => void }) {
  const [confirm, setConfirm] = useState('')
  const [why, setWhy] = useState('')
  const [res, setRes] = useState<any[] | null>(null)
  const go = useMutation({
    mutationFn: () => api<any>(`/api/data/connections/${t.id}/delete`, { method: 'POST', json: { confirm, why: why.trim() } }),
    onSuccess: (r) => {
      if (r.ok) { toast(`"${t.name}"을 지웠습니다 — 감사에 남겼습니다`); onDone() }
      else setRes(r.results)
    },
    onError: (e: any) => toast(e?.message || '지우지 못했습니다', 'err'),
  })
  return (
    <Modal title={`"${t.name}" 삭제`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button>
        <Button variant="primary" className="kn-del-ok" disabled={confirm.trim() !== t.name.trim() || go.isPending} onClick={() => go.mutate()}>{go.isPending ? '지우는 중…' : '삭제'}</Button></>}>
      <Note tone="warn">Databricks 에서 실제로 지웁니다 — 되살릴 수 없습니다. 원본 볼륨 · 표 · 외부 문서는 그대로입니다.</Note>
      <div className="small strong mt12">지우는 것</div>
      <ul className="small" style={{ margin: '4px 0 0', paddingLeft: 18 }}>{(DELETE_WHAT[t.kind] || ['앱 목록에서만 뺌']).map((w) => <li key={w}>{w}</li>)}</ul>
      <Field label="사유 (선택)"><input className="input" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="예) 시험으로 만든 지식" /></Field>
      <Field label={`확인 — 지식 이름 "${t.name}"을 그대로 적으세요`}><input className="input kn-del-name" value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-label="지식 이름 확인" /></Field>
      {res && (
        <Note tone="err">일부를 지우지 못했습니다 — 목록에는 그대로 둡니다
          <ul className="xsmall" style={{ margin: '4px 0 0', paddingLeft: 18 }}>{res.map((r) => <li key={r.what + r.name}>{r.label}: {r.ok ? '지움' : r.error}</li>)}</ul></Note>
      )}
    </Modal>
  )
}
