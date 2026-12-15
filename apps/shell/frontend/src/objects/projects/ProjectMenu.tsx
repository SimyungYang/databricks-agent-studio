// 과제 행 메뉴 (목업 RowMenu kind 'proj') — 보관 · 되살리기 · 삭제 · 준비 다시 적용 (T190B2).
// 보관 · 삭제는 앱 목록 상태만 바꾼다 — 그룹 · 저장 공간 · 모델 서비스 · 예산은 Databricks 에 그대로 둔다. 플랫폼 관리자만.
// 과제 오너(관리자 아님)는 "보관 — 과제 종료 요청" · "관리자에게 삭제 요청" → 관리자 작업함 → 같은 보관 · 삭제 (T190B3).
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useDecide } from '../../shell/inboxApi'
import { Button, Card, ErrorState, Field, Icon, Modal, Note, fmtTime, toast } from '../../shared/kit'
import { type LifeRequest, type ProjectView, lifeReqWaiting, useWho } from './api'

type Dlg = 'archive' | 'delete' | 'req-archive' | 'req-delete' | null

/** 과제 오너의 요청 단추 잠금 (화면 판정 — 서버 life_request_check 가 다시 확인). */
export function reqLocks(p: ProjectView, owner: boolean): { archive: string | null; del: string | null } {
  if (!owner) return { archive: '과제 종료는 과제 오너 · 관리자만 요청합니다', del: '과제 삭제는 관리자만 합니다' }
  const open = lifeReqWaiting(p.life_request)
  const preparing = !['active', 'failed'].includes(p.status)
  return {
    archive: open || (p.life === 'archived' ? '이미 보관된 과제입니다' : preparing ? '승인 · 준비가 끝난 과제만 종료를 요청합니다' : null),
    del: open || (p.agents > 0 ? `에이전트 ${p.agents}개가 있습니다 — 먼저 보관하거나 다른 과제로 옮긴 뒤 삭제를 요청하세요` : null),
  }
}

/** 무엇이 가능한지 · 왜 안 되는지 (화면 판정 — 서버가 다시 확인). */
export function lifeLocks(p: ProjectView, isAdmin: boolean): { archive: string | null; restore: string | null; del: string | null; reapply: string | null } {
  const notAdmin = isAdmin ? null : '과제 보관 · 삭제는 플랫폼 관리자가 합니다'
  const preparing = ['pending_approval', 'draft', 'provisioning', 'approved'].includes(p.status)
  return {
    archive: notAdmin || (p.life ? '이미 보관된 과제입니다' : preparing ? '승인 · 준비 중인 과제는 보관하지 않습니다' : null),
    restore: notAdmin || (p.life !== 'archived' ? '보관된 과제만 되살립니다' : null),
    del: notAdmin || (p.agents > 0 ? `에이전트 ${p.agents}개가 있습니다 — 먼저 보관하거나 다른 과제로 옮기세요` : null),
    reapply: isAdmin ? (p.life ? '보관된 과제는 다시 적용하지 않습니다' : !['active', 'failed'].includes(p.status) ? '승인된 과제만 다시 적용합니다' : null) : '플랫폼 관리자만 다시 적용합니다',
  }
}

export function ProjectMenu({ p, onDone }: { p: ProjectView; onDone?: () => void }) {
  const who = useWho()
  const qc = useQueryClient()
  const [op, setOp] = useState(false)
  const [dlg, setDlg] = useState<Dlg>(null)
  useEffect(() => {
    if (!op) return
    const h = () => setOp(false)
    document.addEventListener('click', h)
    return () => document.removeEventListener('click', h)
  }, [op])
  const L = lifeLocks(p, who.isAdmin)
  const R = reqLocks(p, p.roles.includes('owners') || p.can_own)
  const done = (m: string) => { toast(m); qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['me'] }); onDone?.() }
  const restore = useMutation({ mutationFn: () => api(`/api/projects/${p.key}/restore`, { method: 'POST' }),
    onSuccess: () => done(`"${p.name}" 과제를 되살렸습니다`), onError: (e: any) => toast(e?.message || '되살리지 못했습니다', 'err') })
  const reapply = useMutation({ mutationFn: () => api<any>(`/api/projects/${p.key}/reapply`, { method: 'POST' }),
    onSuccess: () => done('과제 준비를 다시 적용합니다 — 1~2분 걸립니다'), onError: (e: any) => toast(e?.message || '다시 적용하지 못했습니다', 'err') })
  const why = [...new Set([p.life === 'archived' ? L.restore : L.archive, L.del].filter(Boolean))] as string[]
  return (
    <span style={{ position: 'relative', display: 'inline-block' }} onClick={(e) => e.stopPropagation()}>
      <Button size="xs" variant="ghost" className="pj-menu" aria-label={`${p.name} 행 메뉴`} onClick={() => setOp(!op)}><Icon name="more" size={15} /></Button>
      {op && !who.isAdmin && (
        <div className="menu" onClick={(e) => e.stopPropagation()}>
          <button type="button" data-rp="archive-req" disabled={!!R.archive} title={R.archive || ''} onClick={() => { setOp(false); setDlg('req-archive') }}>
            보관 — 과제 종료 요청{p.agents > 0 && !R.archive && <span className="small muted"> · 에이전트 {p.agents}개</span>}</button>
          <button type="button" data-rp="delete-req" disabled={!!R.del} title={R.del || ''} onClick={() => { setOp(false); setDlg('req-delete') }}>관리자에게 삭제 요청</button>
          {[...new Set([R.archive, R.del].filter(Boolean))].map((w) => <div key={w} className="xsmall muted rp-lock" style={{ padding: '4px 10px 6px', maxWidth: 260, whiteSpace: 'normal' }}>{w}</div>)}
        </div>
      )}
      {op && who.isAdmin && (
        <div className="menu" onClick={(e) => e.stopPropagation()}>
          {p.life === 'archived'
            ? <button type="button" data-rp="restore" disabled={!!L.restore || restore.isPending} title={L.restore || ''} onClick={() => { setOp(false); restore.mutate() }}>되살리기</button>
            : <button type="button" data-rp="archive" disabled={!!L.archive} title={L.archive || ''} onClick={() => { setOp(false); setDlg('archive') }}>보관</button>}
          <button type="button" data-rp="reapply" disabled={!!L.reapply || reapply.isPending} title={L.reapply || ''} onClick={() => { setOp(false); reapply.mutate() }}>준비 다시 적용</button>
          <div className="m-sep" />
          <button type="button" data-rp="delete" disabled={!!L.del} title={L.del || ''} style={L.del ? undefined : { color: 'var(--c-err)' }} onClick={() => { setOp(false); setDlg('delete') }}>삭제</button>
          {why.map((w) => <div key={w} className="xsmall muted rp-lock" style={{ padding: '4px 10px 6px', maxWidth: 260, whiteSpace: 'normal' }}>{w}</div>)}
        </div>
      )}
      {(dlg === 'archive' || dlg === 'delete') && <LifeDialog p={p} kind={dlg} onClose={() => setDlg(null)} onDone={done} />}
      {(dlg === 'req-archive' || dlg === 'req-delete') && <LifeRequestDialog p={p} kind={dlg === 'req-delete' ? 'delete' : 'archive'} onClose={() => setDlg(null)} onDone={done} />}
    </span>
  )
}

function LifeDialog({ p, kind, onClose, onDone }: { p: ProjectView; kind: 'archive' | 'delete'; onClose: () => void; onDone: (m: string) => void }) {
  const [why, setWhy] = useState('')
  const [confirm, setConfirm] = useState('')
  const del = kind === 'delete'
  const m = useMutation({
    mutationFn: () => api(`/api/projects/${p.key}/${kind}`, { method: 'POST', json: { why: why.trim(), confirm } }),
    onSuccess: () => { onDone(del ? `"${p.name}" 과제를 목록에서 뺐습니다 — 감사에 남겼습니다` : `"${p.name}" 과제를 보관했습니다 — 되살릴 수 있습니다`); onClose() },
  })
  const rows: [string, string][] = [
    ['에이전트', p.agents ? `${p.agents}개 — 지금처럼 동작합니다` : '없음'],
    ['Databricks 자원', '그룹 · 저장 공간 · 모델 서비스 · 예산 · 실험 폴더는 그대로 둡니다'],
    [del ? '삭제 뒤' : '보관 뒤', del ? '과제 목록 · 검색에서 사라지고 되살릴 수 없습니다 — 처리 기록은 감사에 남습니다' : '목록에 "보관됨"으로 보이고, 구성원 · 설정 · 한도를 바꿀 수 없습니다'],
  ]
  return (
    <Modal title={del ? `"${p.name}" 과제 삭제` : `"${p.name}" 과제 보관`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button>
        <Button variant="primary" className={del ? 'pj-del-ok' : 'pj-arch-ok'} disabled={!why.trim() || (del && confirm !== p.key) || m.isPending} onClick={() => m.mutate()}>
          {m.isPending ? '처리하는 중…' : del ? '삭제' : '보관'}</Button></>}>
      <table className="tbl"><tbody>{rows.map(([k, v]) => <tr key={k}><td className="small muted" style={{ width: 130 }}>{k}</td><td className="small">{v}</td></tr>)}</tbody></table>
      <Field label="사유"><textarea className="textarea" rows={2} value={why} onChange={(e) => setWhy(e.target.value)} placeholder={del ? '예) 시험으로 만든 과제' : '예) 시범 기간이 끝남'} /></Field>
      {del && <Field label={`확인 — 과제 키 ${p.key} 를 그대로 적으세요`}><input className="input mono pj-del-key" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>}
      {del && <Note tone="warn">Databricks 자원을 지우려면 플랫폼 관리자가 Databricks 에서 직접 지웁니다.</Note>}
      {m.error && <ErrorState error={m.error} compact />}
    </Modal>
  )
}

/** 과제 오너 → 관리자 작업함 요청 창 (목업 pjEndAsk · pjDelReq). 승인 전까지 과제는 지금처럼 씀. */
export function LifeRequestDialog({ p, kind, onClose, onDone }: { p: ProjectView; kind: 'archive' | 'delete'; onClose: () => void; onDone: (m: string) => void }) {
  const [why, setWhy] = useState('')
  const del = kind === 'delete'
  const m = useMutation({
    mutationFn: () => api(`/api/projects/${p.key}/life-request`, { method: 'POST', json: { action: kind, why: why.trim() } }),
    onSuccess: () => {
      onDone(del ? '삭제를 요청했습니다 — 관리자가 작업함에서 승인하면 과제를 목록에서 뺍니다'
        : '종료를 요청했습니다 — 관리자가 작업함 "과제 종료 · 삭제"에서 승인하면 과제가 보관됨으로 바뀝니다')
      onClose()
    },
  })
  const rows: [string, string][] = [
    ['에이전트', p.agents ? `${p.agents}개 — 지금처럼 동작합니다` : '없음'],
    ['승인자', '플랫폼 관리자'],
    ['승인하면', del ? '과제 목록 · 검색에서 사라지고 되살릴 수 없습니다 — 처리 기록은 감사에 남습니다'
      : '과제가 "보관됨"으로 바뀌고 구성원 · 설정 · 한도를 바꿀 수 없습니다 — 관리자가 되살릴 수 있습니다'],
    ['Databricks 자원', '그룹 · 저장 공간 · 모델 서비스 · 예산 · 실험 폴더는 그대로 둡니다'],
  ]
  return (
    <Modal title={del ? `"${p.name}" 과제 삭제 요청` : `"${p.name}" 과제 종료 요청`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button>
        <Button variant="primary" className="pj-req-ok" disabled={!why.trim() || m.isPending} onClick={() => m.mutate()}>
          {m.isPending ? '보내는 중…' : del ? '삭제 요청' : '종료 요청'}</Button></>}>
      <div className="small muted mb12">관리자가 승인하기 전까지는 지금처럼 쓰고, 반려되면 그대로입니다</div>
      <table className="tbl"><tbody>{rows.map(([k, v]) => <tr key={k}><td className="small muted" style={{ width: 130 }}>{k}</td><td className="small">{v}</td></tr>)}</tbody></table>
      <Field label="사유"><textarea className="textarea pj-req-why" rows={2} value={why} onChange={(e) => setWhy(e.target.value)}
        placeholder={del ? '예) 시험으로 만든 과제' : '예) 내년부터 이 업무를 다른 과제에서 함께 다룹니다'} /></Field>
      {m.error && <ErrorState error={m.error} compact />}
    </Modal>
  )
}

/** 과제 › 설정 맨 아래 "과제 종료" 칸 (목업 PjEndCard) — 과제 오너만. 열린 요청 · 지난 반려 · 요청 단추 · 취소. */
export function LifeEndCard({ p, onChanged }: { p: ProjectView; onChanged?: () => void }) {
  const qc = useQueryClient()
  const nav = useNavigate()
  const [dlg, setDlg] = useState<'archive' | 'delete' | null>(null)
  const r: LifeRequest | null | undefined = p.life_request
  const R = reqLocks(p, true)
  const done = (msg: string) => { toast(msg); qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['inbox'] }); onChanged?.() }
  const cancel = useMutation({ mutationFn: () => api(`/api/projects/${p.key}/life-request/cancel`, { method: 'POST' }),
    onSuccess: () => done('요청을 취소했습니다'), onError: (e: any) => toast(e?.message || '취소하지 못했습니다', 'err') })
  const waiting = r?.state === 'waiting'
  return (
    <Card className="pj-end mt16">
      <b className="strong">과제 종료</b>
      {p.life === 'archived' && !waiting
        ? <div className="small mt8 pj-end-done"><b>보관됨</b> — {p.life_detail?.by ? `${p.life_detail.by} 님이 처리` : '관리자가 보관함'}{p.life_detail?.why ? ` · ${p.life_detail.why}` : ''}</div>
        : waiting
          ? <div className="between mt8" style={{ gap: 12 }}>
              <div style={{ minWidth: 0 }}><b className="pj-end-wait">{lifeReqWaiting(r)}</b>
                <div className="small muted mt4">사유: {r!.why}{r!.at ? ` · ${fmtTime(r!.at)}` : ''}</div>
                <div className="small muted mt4">승인 전까지 지금처럼 씁니다 — 반려되면 그대로입니다</div></div>
              <span className="row" style={{ gap: 6, flex: 'none' }}>
                <Button size="sm" onClick={() => cancel.mutate()} disabled={cancel.isPending}>요청 취소</Button>
                <Button size="sm" onClick={() => nav('/inbox?tab=mine')}>내 요청 보기</Button></span>
            </div>
          : <div className="between mt8" style={{ gap: 12 }}>
              <div style={{ minWidth: 0 }}><b>이 과제를 끝내려면 종료를 요청합니다</b>
                <div className="small muted mt4">관리자가 승인하면 과제가 보관됨으로 바뀝니다 — 에이전트는 지금처럼 동작하고, Databricks 자원은 그대로 둡니다</div>
                {r?.state === 'rejected' && <div className="small mt4 pj-end-ret" style={{ color: 'var(--c-err)' }}>지난 {r.label} 요청 반려됨 — {r.decided_by}{r.comment ? ` · 사유: ${r.comment}` : ''}</div>}
                {(R.archive || R.del) && <div className="xsmall muted mt4">{[...new Set([R.archive, R.del].filter(Boolean))].join(' · ')}</div>}</div>
              <span className="row" style={{ gap: 6, flex: 'none' }}>
                <Button size="sm" className="pj-end-req" disabled={!!R.archive} title={R.archive || ''} onClick={() => setDlg('archive')}>과제 종료 요청</Button>
                <Button size="sm" variant="ghost" className="pj-del-req" disabled={!!R.del} title={R.del || ''} onClick={() => setDlg('delete')}>관리자에게 삭제 요청</Button></span>
            </div>}
      {dlg && <LifeRequestDialog p={p} kind={dlg} onClose={() => setDlg(null)} onDone={done} />}
    </Card>
  )
}

/** 관리 › 과제 승인 상세 · 작업함 이동 주소에서 — 열린 종료 · 삭제 요청 + 승인 · 반려 (작업함 처리와 같은 /api/inbox/decide). */
export function LifeReqAdmin({ p }: { p: ProjectView }) {
  const who = useWho()
  const qc = useQueryClient()
  const decide = useDecide()
  const [rej, setRej] = useState<string | null>(null)
  const r = p.life_request
  if (!who.isAdmin || !r || r.state !== 'waiting') return null
  const self = who.selfReqWhy(r.by)
  const go = (action: 'approved' | 'rejected', comment?: string) => decide.mutate({ ids: [`project_life:${p.key}:${r.id}`], action, comment }, {
    onSuccess: () => { toast(action === 'approved' ? (r.action === 'delete' ? `"${p.name}" 과제를 목록에서 뺐습니다` : `"${p.name}" 과제를 보관했습니다`) : '요청을 반려했습니다 — 과제는 그대로입니다'); setRej(null); qc.invalidateQueries({ queryKey: ['projects'] }) },
    onError: (e: any) => toast(e?.message || '처리하지 못했습니다', 'err') })
  return (
    <div className="mb16 pj-lifereq"><Note tone="warn" actions={<span className="row" style={{ gap: 6 }}>
      <Button size="sm" className="pj-lifereq-rej" disabled={!!self || decide.isPending} title={self || ''} onClick={() => setRej('')}>반려</Button>
      <Button size="sm" variant="primary" className="pj-lifereq-ok" disabled={!!self || decide.isPending} title={self || ''} onClick={() => go('approved')}>승인</Button></span>}>
      <b>{r.label} 요청</b> — {r.by} · 과제 오너 · 사유: {r.why}{r.at ? ` · ${fmtTime(r.at)}` : ''}
      <div className="small muted mt4">{r.action === 'delete' ? '승인하면 과제 목록 · 검색에서 사라집니다' : '승인하면 과제가 보관됨으로 바뀝니다'} — Databricks 자원은 그대로 둡니다</div>
    </Note>
      {rej != null && <Modal title={`"${p.name}" ${r.label} 요청 반려`} onClose={() => setRej(null)}
        footer={<><Button onClick={() => setRej(null)}>닫기</Button><Button variant="primary" disabled={!rej.trim() || decide.isPending} onClick={() => go('rejected', rej.trim())}>반려</Button></>}>
        <Field label="반려 사유"><textarea className="textarea" rows={2} value={rej} onChange={(e) => setRej(e.target.value)} placeholder="예) 다음 달까지 쓰는 에이전트가 있습니다" /></Field>
      </Modal>}
    </div>
  )
}
