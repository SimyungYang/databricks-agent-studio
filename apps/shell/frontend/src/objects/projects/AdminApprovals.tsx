// 관리 콘솔 › 과제 승인 (트랙 B 소유 화면 — 목업 ProjAdmin · PjReqDetail · pjApprove · pjReject).
//   /admin/projects          신청 목록 (H 의 관리 화면 묶음이 이 부품을 씀 — ProjectAdmin)
//   /admin/projects/list     과제 목록
//   /admin/projects/:key     신청 상세 — 신청 내용 · 자동 준비 상태 · 처리 기록 · 승인 / 돌려보내기
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Chip, EmptyState, ErrorState, Field, Loading, Modal, Note, Pagination, fmtAgo, fmtTime, paginate, toast, usePageParams,
} from '../../shared/kit'
import { PrepSteps } from './PrepSteps'
import { LifeReqAdmin, ProjectMenu } from './ProjectMenu'
import {
  type ApproveOptions, COND_LABEL, GSET_LABEL, type ProjectView, REQ_TONE, type ReqState, SENS, lifeReqWaiting, pjKeys, statusText, useProject, useWho, usd,
} from './api'

const REASONS = ['목적이 분명하지 않음', '이미 있는 과제와 겹침', '다룰 데이터 권한 확인 필요']
const FILTERS: [string, string, ReqState[] | null][] = [
  ['all', '전체', null], ['waiting', '대기', ['waiting']], ['returned', '보완 요청', ['returned']],
  ['preparing', '준비 중', ['preparing', 'failed']], ['done', '승인', ['done']], ['rejected', '반려 · 취소', ['rejected', 'canceled']],
]

const PREP_SUM: Partial<Record<ReqState, string>> = { preparing: '진행 중', done: '모두 끝남', failed: '실패 — 상세에서 확인' }

function Head({ sub }: { sub?: string }) {
  const nav = useNavigate()
  return (
    <div className="chips mb12">
      <Chip on={!sub || (sub !== 'list')} onClick={() => nav('/admin/projects')}>신청</Chip>
      <Chip on={sub === 'list'} onClick={() => nav('/admin/projects/list')}>과제 목록</Chip>
    </div>
  )
}

function useRequests() {
  return useQuery({ queryKey: pjKeys.requests, queryFn: () => api<{ items: ProjectView[]; counts: Record<string, number> }>('/api/projects/requests'),
    refetchInterval: (q) => ((q.state.data as any)?.items?.some((p: ProjectView) => p.request.state === 'preparing') ? 8000 : false) })
}

/** 관리 › 과제 승인 — sub 없음 = 신청 목록, 'list' = 과제 목록, 그 밖 = 과제 키(신청 상세). */
export function ProjectAdmin({ sub: sub0 }: { sub?: string }) {
  const { sub: subP } = useParams()
  const sub = sub0 ?? subP
  const who = useWho()
  if (who.ready && !who.isAdmin) return <div className="page"><EmptyState icon="lock" title="플랫폼 관리자만 봅니다" /></div>
  return (
    <div className="page">
      <div className="page-head"><h1 className="page-title">과제 승인</h1></div>
      <Head sub={sub} />
      {!sub ? <Requests /> : sub === 'list' ? <AllProjects /> : <RequestDetail k={sub} />}
    </div>
  )
}

function Requests() {
  const nav = useNavigate()
  const q = useRequests()
  const [f, setF] = useState('all')
  const [dlg, setDlg] = useState<{ kind: 'approve' | 'return'; p: ProjectView } | null>(null)
  const pg = usePageParams(20, 'r')
  if (q.isLoading) return <Loading rows={4} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const all = q.data!.items
  const sel = FILTERS.find((x) => x[0] === f)![2]
  const list = sel ? all.filter((p) => sel.includes(p.request.state)) : all
  const { rows, total } = paginate(list, pg.page, pg.size)
  return (
    <>
      <div className="chips mb12" role="group" aria-label="상태">
        {FILTERS.map(([k, l, st]) => <Chip key={k} size="sm" on={f === k} onClick={() => setF(k)}>{`${l} ${st ? all.filter((p) => st.includes(p.request.state)).length : all.length}`}</Chip>)}
      </div>
      <Card pad={false}>
        <table className="tbl"><thead><tr><th>과제</th><th>신청자</th><th>부서</th><th>민감도</th><th>신청</th><th>상태</th><th>자동 준비</th><th /></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.key} className="click pja-row" data-key={p.key} onClick={() => nav(`/admin/projects/${p.key}`)}>
                <td><div className="name">{p.name}</div><div className="desc ellipsis" style={{ maxWidth: 360 }}>{p.purpose}</div></td>
                <td className="small">{p.created_by}</td><td className="small">{p.dept || '—'}</td>
                <td><Badge tone={['confidential', 'restricted'].includes(p.data_class) ? 'warn' : 'outline'}>{p.sens_label}</Badge></td>
                <td className="small muted">{fmtAgo(p.created_at)}</td>
                <td><Badge tone={REQ_TONE[p.request.state]}>{p.request.label}</Badge></td>
                <td className="small">{PREP_SUM[p.request.state] || '—'}</td>
                <td onClick={(e) => e.stopPropagation()}>{p.request.state === 'waiting' && p.can_decide && (
                  <span className="row nowrap" style={{ gap: 6 }}>
                    <Button size="xs" variant="primary" className="pja-row-approve" onClick={() => setDlg({ kind: 'approve', p })}>승인</Button>
                    <Button size="xs" className="pja-row-return" onClick={() => setDlg({ kind: 'return', p })}>돌려보내기</Button>
                  </span>)}</td>
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={8}><EmptyState title={f === 'waiting' ? '기다리는 신청이 없습니다' : '항목이 없습니다'} /></td></tr>}
          </tbody></table>
      </Card>
      {total > 0 && <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />}
      {dlg?.kind === 'approve' && <ApproveDialog p={dlg.p} onClose={() => setDlg(null)} />}
      {dlg?.kind === 'return' && <ReturnDialog p={dlg.p} onClose={() => setDlg(null)} />}
    </>
  )
}

function AllProjects() {
  const nav = useNavigate()
  const q = useRequests()
  const [arch, setArch] = useState(false)
  const pg = usePageParams(20, 'l')
  if (q.isLoading) return <Loading rows={4} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const all = q.data!.items.filter((p) => ['done', 'preparing', 'failed'].includes(p.request.state))
  const list = all.filter((p) => (arch ? p.life === 'archived' : p.life !== 'archived'))
  const { rows, total } = paginate(list, pg.page, pg.size)
  return (
    <>
      <div className="chips mb12" role="group" aria-label="보기">
        <Chip size="sm" on={!arch} onClick={() => setArch(false)}>{`사용 중 · 준비 ${all.filter((p) => p.life !== 'archived').length}`}</Chip>
        <Chip size="sm" on={arch} onClick={() => setArch(true)}>{`보관됨 ${all.filter((p) => p.life === 'archived').length}`}</Chip>
      </div>
      <Card pad={false}>
        <table className="tbl"><thead><tr><th>과제</th><th>과제 오너</th><th>부서</th><th>에이전트</th><th>월 예산</th><th>상태</th><th /></tr></thead>
          <tbody>{rows.map((p) => (
            <tr key={p.key} className="click" onClick={() => nav(`/projects/${p.key}/overview`)}>
              <td className="name">{p.name}<div className="desc mono">{p.key}</div></td><td className="small">{p.owner_email}</td><td className="small">{p.dept || '—'}</td>
              <td className="small">{p.agents}</td><td className="small">{usd(p.approval_values?.budget_usd ?? p.budget_usd)}</td>
              <td><Badge tone={statusText(p)[1]}>{statusText(p)[0]}</Badge>{lifeReqWaiting(p.life_request) && <div className="mt4"><Badge tone="warn">{lifeReqWaiting(p.life_request)}</Badge></div>}</td>
              <td onClick={(e) => e.stopPropagation()}><ProjectMenu p={p} /></td>
            </tr>
          ))}
            {!rows.length && <tr><td colSpan={7}><EmptyState title={arch ? '보관된 과제가 없습니다' : '항목이 없습니다'} /></td></tr>}</tbody></table>
      </Card>
      {total > 0 && <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />}
    </>
  )
}

function RequestDetail({ k }: { k: string }) {
  const nav = useNavigate()
  const who = useWho()
  const q = useProject(k)
  const [dlg, setDlg] = useState<'approve' | 'return' | null>(null)
  if (q.isLoading) return <Loading rows={5} />
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const p = q.data
  const st = p.request.state
  const self = p.can_decide ? null : who.selfReqWhy(p.created_by) || '플랫폼 관리자만 처리합니다'
  const a = p.approval_values || {}
  const rows: [string, string][] = [
    ['과제 키', p.key], ['목적', p.purpose], ['신청자', p.created_by], ['과제 오너', p.owner_email], ['부서', p.dept || '—'],
    ['다룰 데이터 민감도', p.sens_label], ['예상 사용자', p.expected_users || '—'],
    ['신청 월 예산', p.budget_usd ? usd(p.budget_usd) : '비움 — 과제 기본값'], ['함께 만들 사람', (p.invite || []).join(' · ') || '—'],
    ['신청일', fmtTime(p.created_at)],
    ...(a.model ? [['기본 모델', String(a.model).replace('system.ai.', '')], ['정책 등급', a.tier || '민감도 기본'],
      ['하네스 프로필', a.profile_label ? `${a.profile_label} (${a.profile})` : a.profile || '—'],
      ['가드레일 세트', a.guard_set ? `${a.guard_set_label || GSET_LABEL[a.guard_set] || a.guard_set} — 과제 저장 공간에 걸림` : '—'],
      ['승인 조건', (a.conditions || []).map((c: string) => COND_LABEL[c] || c).join(' · ') + (a.trial_until ? ` (시범 끝 ${a.trial_until})` : '') || '조건 없음'],
      ['월 예산', a.budget_usd ? `${usd(a.budget_usd)} · 넘으면 ${a.budget_action === 'block' ? '새 호출 막기' : '알림만'}` : '—']] as [string, string][] : []),
    ...(p.request.comment ? [[st === 'returned' ? '고칠 점' : st === 'rejected' ? '반려 사유' : '남긴 말', p.request.comment]] as [string, string][] : []),
  ]
  return (
    <div className="pja-detail">
      <div className="between mb12">
        <div><button type="button" className="link small" onClick={() => nav('/admin/projects')}>‹ 과제 승인</button>
          <div className="row mt8" style={{ gap: 8 }}><h2 style={{ margin: 0 }}>{p.name}</h2><Badge tone={REQ_TONE[st]}>{p.request.label}</Badge></div></div>
        <div className="row">
          {st === 'waiting' && <>
            <Button className="pja-return" disabled={!!self} onClick={() => setDlg('return')}>돌려보내기</Button>
            <Button variant="primary" className="pja-approve" disabled={!!self} onClick={() => setDlg('approve')}>승인</Button>
          </>}
          {['preparing', 'done', 'failed'].includes(st) && <Button className="pj-open" onClick={() => nav(`/projects/${p.key}/overview`)}>과제 열기</Button>}
          {['done', 'failed'].includes(st) && <ProjectMenu p={p} />}
        </div>
      </div>
      {self && st === 'waiting' && <Note tone="info">{self}</Note>}
      <LifeReqAdmin p={p} />
      <div className="grid g2" style={{ alignItems: 'start' }}>
        <Card><b className="strong">신청 내용</b>
          <table className="tbl mt8"><tbody>{rows.map(([kk, v]) => <tr key={kk}><td className="small muted" style={{ width: 150 }}>{kk}</td><td className={`small${kk === '과제 키' ? ' mono' : ''}`}>{v}</td></tr>)}</tbody></table>
        </Card>
        <Card><div className="between"><b className="strong">자동 준비 상태</b><span className="xsmall muted">과제 준비 Job</span></div>
          <div className="mt8"><PrepSteps p={p} admin /></div>
          {p.job?.error && <Note tone="err"><span className="xsmall mono">{p.job.error.slice(0, 300)}</span></Note>}</Card>
      </div>
      <Card pad={false} className="mt16">
        <div style={{ padding: '14px 16px 4px' }}><b className="strong">처리 기록</b></div>
        <table className="tbl"><tbody>{[...(p.log || [])].reverse().map((r, i) => (
          <tr key={i}><td className="small muted" style={{ width: 150 }}>{fmtTime(r.at)}</td><td className="small" style={{ width: 220 }}>{r.by}</td><td className="small">{r.text}</td></tr>
        ))}</tbody></table>
      </Card>
      {dlg === 'approve' && <ApproveDialog p={p} onClose={() => setDlg(null)} />}
      {dlg === 'return' && <ReturnDialog p={p} onClose={() => setDlg(null)} />}
    </div>
  )
}

function ApproveDialog({ p, onClose }: { p: ProjectView; onClose: () => void }) {
  const qc = useQueryClient()
  const tiers = useQuery({ queryKey: ['policy', 'tiers'], retry: false, queryFn: () => api<any>('/api/policy/tiers') })
  const cat = useQuery({ queryKey: ['model', 'catalog'], retry: false, queryFn: () => api<any>('/api/model/catalog') })
  const opt = useQuery({ queryKey: pjKeys.options(p.key), retry: false, queryFn: () => api<ApproveOptions>(`/api/projects/${p.key}/approve-options`) })
  const defTier = ['confidential', 'restricted'].includes(p.data_class) ? 'strict' : 'std'
  const [v, setV] = useState({ tier: '', dept: p.dept, model: '', budget: p.budget_usd ? String(p.budget_usd) : '', block: false, memo: '',
    profile: '', gset: '', conds: null as string[] | null })
  const o = opt.data
  const tierId = v.tier || defTier
  const tier = (tiers.data?.items || []).find((t: any) => t.id === tierId)
  const models: string[] = (cat.data?.items || []).map((m: any) => m.name).filter((m: string) => !tier?.allowed_models?.length || tier.allowed_models.includes(m))
  const budgetN = v.budget ? Number(v.budget) : null
  const profile = v.profile || o?.defaults.profile || ''
  const gset = v.gset || o?.defaults.guard_set || ''
  const conds = v.conds ?? (o?.defaults.conditions || []).filter((c) => c !== 'budget_cap' || budgetN)
  const cap = conds.includes('budget_cap')
  const block = cap || v.block
  const toggle = (c: string) => setV({ ...v, conds: conds.includes(c) ? conds.filter((x) => x !== c) : [...conds, c] })
  const m = useMutation({
    mutationFn: () => api<any>(`/api/projects/${p.key}/decide`, { method: 'POST', json: {
      decision: 'approved', tier: tierId, dept: v.dept.trim(), model: v.model || null, budget_usd: budgetN,
      budget_action: block ? 'block' : 'alert', memo: v.memo, profile: profile || null, guard_set: gset || null, conditions: conds } }),
    onSuccess: (r) => {
      toast(`승인했습니다 — 과제 준비 Job 이 7단계를 시작했습니다${r.guard_state === 'off' ? ' (가드레일 세트는 관리자 승인 뒤 걸림)' : ''}${r.invite_missing?.length ? ` (작업 공간에 없는 사람 ${r.invite_missing.length}명은 빼고)` : ''}`)
      qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['inbox'] }); onClose()
    },
  })
  const sensLabel = SENS.find((s) => s[0] === p.data_class)?.[1]
  const gs = o?.guard_state
  const prof = o?.profiles.find((x) => x.ref === profile)
  const setInfo = o?.guard_sets.find((x) => x.id === gset)
  const selfRule = p.self_approve === 'rule'  // 단독 관리자 자기 승인 (관리 › 승인 규칙) — 사유 필수 · 감사에 표시
  const ready = (!selfRule || !!v.memo.trim()) && !!v.dept.trim() && !(budgetN != null && budgetN < 10) && !(cap && !budgetN) && (!o || (!!gset && (!o.profiles.length || !!profile)))
  return (
    <Modal wide title={`"${p.name}" 승인`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button><Button variant="primary" className="pja-approve-ok" disabled={m.isPending || !ready} onClick={() => m.mutate()}>{m.isPending ? '시작하는 중…' : '승인하고 준비 시작'}</Button></>}>
      <div className="small muted mb12">처음 값은 관리 › 기본값 — 이 과제만 바꿉니다</div>
      {selfRule && <Note tone="warn"><span className="pja-self">단독 관리자 자기 승인 — 관리 › 승인 규칙에서 켜져 있습니다. 아래 '남길 말'에 사유를 꼭 적으세요 · 감사에 자기 승인으로 남습니다</span></Note>}
      <Field label="정책 등급" hint={tierId === defTier ? `신청한 민감도(${sensLabel}) 기본 등급` : `신청한 민감도(${sensLabel})와 다름 — 신청자에게 남길 말에 이유를 적어 주세요`}>
        <select className="select" value={tierId} onChange={(e) => setV({ ...v, tier: e.target.value, model: '' })}>
          {(tiers.data?.items || [{ id: defTier, label: defTier }]).map((t: any) => <option key={t.id} value={t.id}>{t.label}</option>)}
        </select>
      </Field>
      <Field label="부서" hint="부서 칩 · 비용 태그에 씀 — 신청 값, 고치면 그 값으로 태그" error={!v.dept.trim() ? '부서를 넣으세요' : null}>
        <input className="input" value={v.dept} onChange={(e) => setV({ ...v, dept: e.target.value })} />
      </Field>
      <Field label="하네스 프로필" hint={prof ? `${prof.description || prof.label} — 이 과제 에이전트의 기본 프로필 (에이전트마다 바꿀 수 있음)` : opt.isLoading ? '읽는 중…' : '관리 › 하네스 프로필에 게시된 프로필이 없습니다'}
        error={o && o.profiles.length && !profile ? '프로필을 고르세요' : null}>
        <select className="select pja-profile" value={profile} onChange={(e) => setV({ ...v, profile: e.target.value })}>
          {!o?.profiles.length && <option value="">—</option>}
          {(o?.profiles || []).map((x) => <option key={x.ref} value={x.ref}>{x.label}{x.limited ? ' · 허용 과제 한정' : ''}</option>)}
        </select>
      </Field>
      <Field label="기본 모델" hint={`모델 서비스 agt_${p.key.replace(/-/g, '_')}.llm 이 이 모델로 만들어집니다`}>
        <select className="select" value={v.model} onChange={(e) => setV({ ...v, model: e.target.value })}>
          <option value="">플랫폼 기본 모델</option>{models.map((mm) => <option key={mm} value={mm}>{mm.replace('system.ai.', '')}</option>)}
        </select>
      </Field>
      <Field label="가드레일 세트" hint={setInfo?.desc}>
        <select className="select pja-gset" value={gset} onChange={(e) => setV({ ...v, gset: e.target.value })}>
          {(o?.guard_sets || []).map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
        </select>
        {gs && <div className={`xsmall mt4 pja-gset-state ${gs.state}`}>
          <Badge tone={gs.state === 'on' ? 'ok' : gs.state === 'partial' ? 'warn' : 'plain'}>{gs.label}</Badge> <span className="muted">{gs.detail}</span></div>}
      </Field>
      <Field label="승인 조건" error={cap && !budgetN ? '월 예산 상한을 걸려면 월 예산을 넣으세요' : null}>
        <div className="chips pja-conds">{(o?.conditions || []).map((c) => <Chip key={c.id} size="sm" on={conds.includes(c.id)} onClick={() => toggle(c.id)}><span title={c.how}>{c.label}</span></Chip>)}</div>
        {!!conds.length && <div className="xsmall muted mt4">{(o?.conditions || []).filter((c) => conds.includes(c.id)).map((c) => `${c.label}: ${c.how}`).join(' · ')}</div>}
      </Field>
      <Field label="월 예산 (USD)" hint={p.budget_usd ? (budgetN === p.budget_usd ? '신청한 예산 그대로' : `신청한 예산(${usd(p.budget_usd)})과 다름`) : '신청 때 비움 — 비우면 예산 없이 시작'}
        error={budgetN != null && budgetN < 10 ? '$10 이상으로 넣으세요' : null}>
        <div className="row"><input className="input" style={{ width: 160 }} inputMode="decimal" value={v.budget} onChange={(e) => setV({ ...v, budget: e.target.value.replace(/[^0-9.]/g, '') })} />
          <label className="small row" style={{ gap: 6 }}><input type="checkbox" checked={block} disabled={cap} onChange={(e) => setV({ ...v, block: e.target.checked })} />100% 도달 시 새 호출 막기</label></div>
      </Field>
      <Field label={selfRule ? '사유 (필수 — 자기 승인)' : '신청자에게 남길 말'}><input className="input" value={v.memo} onChange={(e) => setV({ ...v, memo: e.target.value })} placeholder="예) 시범 기간 뒤 사용량을 보고 다시 정합니다" /></Field>
      <div className="xsmall muted">승인하면 그룹 3개 · 서비스 주체 · UC 스키마 · 볼륨 · 모델 서비스 · 예산 태그 · 실험 폴더를 만듭니다. 이미 있으면 건너뜁니다.</div>
      {opt.error && <ErrorState error={opt.error} compact />}
      {m.error && <ErrorState error={m.error} compact />}
    </Modal>
  )
}

function ReturnDialog({ p, onClose }: { p: ProjectView; onClose: () => void }) {
  const qc = useQueryClient()
  const [how, setHow] = useState<'returned' | 'rejected'>('returned')
  const [why, setWhy] = useState('')
  const [txt, setTxt] = useState('')
  const [memo, setMemo] = useState('')
  const reason = why === '직접 쓰기' ? txt.trim() : why
  const m = useMutation({
    mutationFn: () => api(`/api/projects/${p.key}/decide`, { method: 'POST', json: { decision: how, reason, memo } }),
    onSuccess: () => { toast(how === 'returned' ? '돌려보냈습니다 — 신청자에게 사유를 알렸습니다' : '반려했습니다 — 신청자에게 사유를 알렸습니다'); qc.invalidateQueries({ queryKey: ['projects'] }); qc.invalidateQueries({ queryKey: ['inbox'] }); onClose() },
  })
  const ok = reason && (how === 'rejected' || memo.trim())
  return (
    <Modal title={`"${p.name}" 돌려보내기`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button><Button variant="primary" className="pja-return-ok" disabled={!ok || m.isPending} onClick={() => m.mutate()}>보내기</Button></>}>
      <Field label="처리" hint={how === 'rejected' ? '신청을 닫습니다 — 다시 하려면 새로 신청합니다' : '신청자가 고쳐 다시 내면 대기로 돌아옵니다'}>
        <div className="chips"><Chip on={how === 'returned'} onClick={() => setHow('returned')}>고쳐서 다시 요청</Chip><Chip on={how === 'rejected'} onClick={() => setHow('rejected')}>반려</Chip></div>
      </Field>
      <Field label="사유"><div className="chips">{[...REASONS, '직접 쓰기'].map((r) => <Chip key={r} size="sm" on={why === r} onClick={() => setWhy(r)}>{r}</Chip>)}</div></Field>
      {why === '직접 쓰기' && <Field label="사유 직접 쓰기"><textarea className="textarea" rows={2} value={txt} onChange={(e) => setTxt(e.target.value)} /></Field>}
      <Field label="고칠 점 (신청자에게 보냄)" error={how === 'returned' && why && !memo.trim() ? '무엇을 고칠지 적어 주세요' : null}>
        <input className="input" value={memo} onChange={(e) => setMemo(e.target.value)} placeholder="예) 쓰려는 데이터 읽기 권한 요청을 먼저 넣어 주세요" />
      </Field>
      {m.error && <ErrorState error={m.error} compact />}
    </Modal>
  )
}
