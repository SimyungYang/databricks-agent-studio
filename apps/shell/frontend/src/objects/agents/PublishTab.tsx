// 에이전트 › 게시 탭 (트랙 D, 목업 Publish · ScopeCard · PublishApprove · OfficialApprove).
// 공개 범위 3단계(나만 → 과제 · 팀 → 허브 공식) · 버전별 게시 요청 → 과제 오너 승인 → 게시 Job(에이전트 전용 앱) · 공식 기준 점검.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Details, EmptyState, ErrorState, Field, JobProgress, Loading, Modal, Note, StatusBadge, Toggle, fmtAgo, fmtTime, toast,
} from '../../shared/kit'
import type { AgentCtx } from './AgentDetail'
import { useGate } from './api'
import {
  SCOPE_LABEL, SCOPE_STEPS, deployLine, officialSteps, usePublishState, versionAction, type Check, type PubReq, type PublishState, type Scope,
} from './release'

const CHANNELS: [string, string, string][] = [
  ['hub', '허브', '공식 에이전트 카드 · 대화'], ['teams', 'Teams', '다음 단계에서 연결'], ['slack', 'Slack', '다음 단계에서 연결'],
  ['api', 'API', '사내 포털 연동'], ['a2a', 'A2A 공개', '다른 에이전트가 부를 수 있음'],
]

function useInvalidate(id: string) {
  const qc = useQueryClient()
  return () => {
    qc.invalidateQueries({ queryKey: ['release'] }); qc.invalidateQueries({ queryKey: ['builder', 'agent', id] })
    qc.invalidateQueries({ queryKey: ['inbox'] }); qc.invalidateQueries({ queryKey: ['hub'] })
  }
}

export function CheckList({ items }: { items: Check[] }) {
  return <>{items.map((c) => (
    <div key={c.id} className="check"><span className={`ci ${c.ok ? 'ok' : 'warn'}`}>{c.ok ? '✓' : '!'}</span>
      <div className="grow"><div>{c.label}</div><div className="cd">{c.detail}</div></div></div>
  ))}</>
}

export function PublishTab({ c }: { c: AgentCtx }) {
  const { '*': rest = '' } = useParams()
  const sub = rest.split('/')[1]
  if (sub === 'approve') return <PublishApprove c={c} />
  if (sub === 'official') return <OfficialApprove c={c} />
  return <PublishMain c={c} />
}

function PublishMain({ c }: { c: AgentCtx }) {
  const id = c.id
  const d = c.data
  const nav = useNavigate()
  const s = usePublishState(id)
  const gate = useGate(id)
  const refresh = useInvalidate(id)
  const [reqFor, setReqFor] = useState<{ vid: string; semver: string } | null>(null)
  const version = useMutation({ mutationFn: () => api<any>(`/api/builder/agents/${id}/versions`, { method: 'POST' }),
    onSuccess: (r) => { toast(r.reused ? '바뀐 것이 없어 지난 버전을 씁니다' : `${r.version.semver} 버전을 만들었습니다`); refresh() } })
  const cancel = useMutation({ mutationFn: (rid: string) => api<any>(`/api/release/requests/${rid}/cancel`, { method: 'POST' }),
    onSuccess: () => { toast('게시 요청을 취소했습니다 — 초안은 그대로입니다'); refresh() } })
  if (s.isLoading) return <Loading rows={4} />
  if (s.error) return <ErrorState error={s.error} onRetry={() => s.refetch()} />
  const st = s.data!
  const rejected = st.requests.find((r) => r.kind === 'publish' && r.status === 'rejected' && !st.open_publish)
  const blocked = gate.data?.evaluated && !gate.data.passed
  const op = st.open_publish
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.35fr) minmax(0, 1fr)', alignItems: 'start' }}>
      <div className="stack">
        {rejected && rejected === st.requests[0] && <Note tone="warn" actions={<Button size="sm" onClick={() => nav(`/agents/${id}/build`)}>고치러 가기</Button>}>
          <b>{rejected.semver} 반려</b> — {rejected.comment}</Note>}
        {op && <Note actions={<>{!op.block && <Button size="sm" variant="primary" onClick={() => nav(`/agents/${id}/publish/approve`)}>승인 화면</Button>}
          {op.can_cancel && <Button size="sm" disabled={cancel.isPending} onClick={() => cancel.mutate(op.id)}>요청 취소</Button>}</>}>
          <b>{op.semver} 게시 요청</b> · {op.requester} 님 · {op.status_label}{op.block ? ` — ${st.approver}` : ''}</Note>}
        <Card pad={false}>
          <div className="between" style={{ padding: '14px 18px' }}><b>버전</b>
            <Button size="sm" disabled={version.isPending || !d.validation?.ok || !!st.can.request_publish} title={st.can.request_publish || undefined}
              onClick={() => version.mutate()}>지금 초안으로 버전 만들기</Button></div>
          {!d.validation?.ok && <div style={{ padding: '0 18px 12px' }}><Note tone="warn">구성에 고칠 곳이 있어 버전을 만들 수 없습니다 — 구성 탭 점검을 보세요.</Note></div>}
          {d.versions.length === 0 ? <EmptyState title="아직 버전이 없습니다">초안을 버전으로 저장하면 게시를 요청할 수 있습니다.</EmptyState> : (
            <table className="tbl">
              <thead><tr><th>버전</th><th>만든 때</th><th>상태</th><th /></tr></thead>
              <tbody>{d.versions.map((v, i) => {
                const act = versionAction(v, i, st)
                return (
                  <tr key={v.id}>
                    <td className="name">{v.semver}</td><td className="small muted">{fmtTime(v.created_at)}</td>
                    <td>{act === 'open' ? <Badge tone="warn">{op!.status_label}</Badge> : <StatusBadge value={v.status === 'validated' || v.status === 'draft' ? 'pending' : v.status} />}</td>
                    <td style={{ textAlign: 'right' }}>
                      {act === 'request' && <Button size="sm" variant="primary" disabled={!!blocked || !!st.can.request_publish}
                        title={blocked ? '게시 기준 미달' : st.can.request_publish || undefined} onClick={() => setReqFor({ vid: v.id, semver: v.semver })}>게시 요청</Button>}
                      {act === 'open' && <span className="row nowrap" style={{ justifyContent: 'flex-end' }}>
                        {!op!.block && <Button size="sm" onClick={() => nav(`/agents/${id}/publish/approve`)}>승인 화면</Button>}
                        {op!.can_cancel && <Button size="sm" disabled={cancel.isPending} onClick={() => cancel.mutate(op!.id)}>요청 취소</Button>}</span>}
                      {act === 'revert' && <Button size="sm" variant="ghost" disabled={!!st.can.request_publish} onClick={() => setReqFor({ vid: v.id, semver: v.semver })}>되돌리기 요청</Button>}
                    </td>
                  </tr>
                )
              })}</tbody>
            </table>
          )}
          <ErrorState error={version.error || cancel.error} />
        </Card>
        <Card>
          <h3>게시 기준</h3>
          <div className="sub mb8">품질 탭 6단계 평가 결과로 판정합니다. 게시 요청 때 같은 기준을 다시 확인합니다.</div>
          {gate.isLoading && <Loading rows={1} />}
          {gate.data && <div className="check"><span className={`ci ${gate.data.evaluated ? (gate.data.passed ? 'ok' : 'warn') : 'todo'}`}>{gate.data.passed ? '✓' : gate.data.evaluated ? '!' : ''}</span>
            <div className="grow"><div>{gate.data.evaluated ? (gate.data.passed ? '게시 기준 통과' : '게시 기준 미달') : '평가 전'}</div>
              <div className="cd">{gate.data.reason || (gate.data.evaluated ? '' : '첫 게시는 평가 없이 요청할 수 있고, 다음 버전부터 평가 결과로 판정합니다')}</div></div>
            {blocked && <a className="fix link" href={`/agents/${id}/quality/evals`}>고칠 곳 ›</a>}</div>}
          {gate.error && <div className="small muted">평가 기록이 아직 없습니다 — 게시한 뒤 품질 탭에서 평가합니다.</div>}
        </Card>
      </div>
      <div className="stack">
        <ScopeCard c={c} st={st} onRequestTeam={() => { const v = d.versions[0]; if (v) setReqFor({ vid: v.id, semver: v.semver }) }} />
        <Card>
          <h3>게시 대상</h3>
          <div className="small muted mb8">MCP · A2A 공개 설정은 연결 › 내 에이전트 공개에서 합니다</div>
          {CHANNELS.map(([k, n, sub]) => {
            const why = k === 'hub' && st.scope !== 'official' ? '공식 전' : st.scope === 'private' ? '게시 전' : (k === 'teams' || k === 'slack') ? '준비 중' : null
            return (
              <div key={k} className="between" style={{ padding: '9px 0', borderBottom: '1px solid var(--c-line-soft)' }}>
                <div><div className="strong small">{n}</div><div className="xsmall muted">{k === 'hub' && st.scope !== 'official' ? '공식이 되면 허브에 보입니다 — 위 공개 범위' : sub}</div></div>
                {why ? <span className="small muted">{why}</span> : <Toggle on disabled label={n} />}
              </div>
            )
          })}
        </Card>
        <DeployCard c={c} st={st} />
      </div>
      {reqFor && <PublishRequestModal c={c} st={st} target={reqFor} onClose={() => setReqFor(null)} onDone={refresh} />}
    </div>
  )
}

function PublishRequestModal({ c, st, target, onClose, onDone }: { c: AgentCtx; st: PublishState; target: { vid: string; semver: string }; onClose: () => void; onDone: () => void }) {
  const [memo, setMemo] = useState('')
  const m = useMutation({
    mutationFn: () => api<any>(`/api/release/agents/${c.id}/requests`, { method: 'POST', json: { kind: 'publish', version_id: target.vid, memo: memo || null } }),
    onSuccess: (r) => { toast(`${target.semver} 게시를 요청했습니다 — ${r.approver} 승인 뒤 배포됩니다`); onDone(); onClose() },
  })
  return (
    <Modal title={`${target.semver} 게시 요청`} onClose={onClose} footer={<>
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={m.isPending} onClick={() => m.mutate()}>요청 보내기</Button></>}>
      <Details title="요청 내용" open rows={[
        ['버전', target.semver], ['공개 범위', st.scope === 'private' ? '나만 → 과제 · 팀 (과제 그룹)' : SCOPE_LABEL[st.scope]],
        ['승인', st.approver], ['승인 뒤', '게시 Job 이 에이전트 전용 앱을 만들거나 갱신합니다'],
      ]} />
      <Field label="요청 메모 (선택)"><textarea className="textarea" rows={2} value={memo} onChange={(e) => setMemo(e.target.value)} placeholder="예) 근거 없는 답을 줄였습니다" /></Field>
      <ErrorState error={m.error} />
    </Modal>
  )
}

function ScopeCard({ c, st, onRequestTeam }: { c: AgentCtx; st: PublishState; onRequestTeam: () => void }) {
  const nav = useNavigate()
  const refresh = useInvalidate(c.id)
  const [sel, setSel] = useState<Scope>(st.open_official ? 'official' : st.scope)
  const [m, setM] = useState<'official' | 'retire' | null>(null)
  const off = st.official
  const okN = st.checks.filter((x) => x.ok).length
  const oo = st.open_official
  return (
    <Card>
      <div className="between"><h3>공개 범위</h3><span className="small"><span className="muted">지금 범위: </span>
        {st.scope === 'official' ? <Badge tone="info">공식</Badge> : <b>{SCOPE_LABEL[st.scope]}</b>}</span></div>
      <div className="grid g3 mt12" style={{ gap: 8 }}>
        {SCOPE_STEPS.map(([k, t, dsc], i) => (
          <button key={k} type="button" className="btn block" style={{ flexDirection: 'column', height: 'auto', padding: '8px 6px', gap: 2,
            ...(sel === k ? { borderColor: 'var(--c-primary)', boxShadow: 'inset 0 0 0 1px var(--c-primary)', background: 'var(--c-selected-bg)' } : {}) }}
            aria-pressed={sel === k} onClick={() => setSel(k)}><b>{i + 1}. {t}</b><span className="xsmall" style={{ fontWeight: 400 }}>{dsc}</span></button>
        ))}
      </div>
      {sel === 'private' && <div className="mt12 small muted">
        {st.scope === 'private' ? '지금 나만 씁니다 — 허브 · 과제 사용자에게 보이지 않고, 미리보기 대화는 구성 탭에서 합니다.' : '게시본을 나만으로 되돌리는 기능은 다음 단계에서 엽니다.'}</div>}
      {sel === 'team' && <div className="mt12">
        <div className="small">쓸 수 있는 그룹: <b>과제 {c.projectName}</b> 오너 · 만드는 사람 · 쓰는 사람</div>
        {st.scope === 'private' ? (st.open_publish
          ? <Note>넓히기 요청됨 · {st.open_publish.status_label} — {st.approver}</Note>
          : <div className="row mt8"><Button size="sm" variant="primary" disabled={!!st.can.request_publish || !c.data.versions.length}
              title={st.can.request_publish || (!c.data.versions.length ? '먼저 버전을 만드세요' : undefined)} onClick={onRequestTeam}>과제 · 팀으로 넓히기 요청</Button>
            <span className="small muted">{st.approver} 승인 뒤 전용 앱 배포</span></div>)
          : <div className="row mt8"><Button size="sm" disabled={!!st.can.request_official || st.scope === 'official' || !!oo}
              title={st.can.request_official || undefined} onClick={() => { setSel('official'); setM('official') }}>공식으로 올리기 요청</Button>
            <span className="small muted">{st.can.request_official || '공식 기준 점검 · 과제 오너 · 관리자 승인 뒤 허브에 보임'}</span></div>}
      </div>}
      {sel === 'official' && <div className="mt12">
        {off ? <>
          <Details open title="공식 정보" rows={[['담당', `${off.team}${off.contact ? ` · ${off.contact}` : ''}`], ['공식 기간', `${off.since || ''} ~ ${off.until || ''}`],
            ['기준', okN === st.checks.length ? `기준 충족 ${okN}/${st.checks.length}` : `기준 이탈 ${st.checks.length - okN}건`]]} />
          <div className="row mt8"><Button size="sm" onClick={() => nav(`/hub/${c.id}/about`)}>허브에서 보기</Button>
            <Button size="sm" variant="ghost" disabled={!!st.can.retire_official} title={st.can.retire_official || undefined} onClick={() => setM('retire')}>공식 내리기</Button></div>
        </> : oo ? <>
          {officialSteps(oo, false).map(([l, s, sub]) => <div key={l} className="check"><span className={`ci ${s}`}>{s === 'ok' ? '✓' : ''}</span><div><div>{l}</div><div className="cd">{sub}</div></div></div>)}
          <div className="row mt8">{!oo.block && <Button size="sm" variant="primary" onClick={() => nav(`/agents/${c.id}/publish/official`)}>승인 화면 보기</Button>}
            {oo.block && <span className="small muted">{oo.block}</span>}</div>
        </> : <>
          <div className="small muted">공식 기준 자동 점검 — {okN}/{st.checks.length} 통과{st.published ? ` · 게시본 ${st.published.semver}` : ''}</div>
          <CheckList items={st.checks} />
          <div className="row mt8"><Button size="sm" variant="primary" disabled={!!st.can.request_official || !st.published}
            title={st.can.request_official || (!st.published ? '먼저 과제 · 팀으로 게시하세요' : undefined)} onClick={() => setM('official')}>공식으로 올리기 요청</Button>
            <a className="link small" href="/hub">허브 보기</a></div>
          {st.can.request_official && <div className="small muted mt4">{st.can.request_official}</div>}
        </>}
      </div>}
      {m === 'official' && <OfficialRequestModal c={c} st={st} onClose={() => setM(null)} onDone={refresh} />}
      {m === 'retire' && <RetireModal c={c} onClose={() => setM(null)} onDone={() => { refresh(); setSel('team') }} />}
    </Card>
  )
}

function OfficialRequestModal({ c, st, onClose, onDone }: { c: AgentCtx; st: PublishState; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ team: '', contact: '', months: 6, memo: '' })
  const checks = st.checks.map((x) => x.id === 'owner' ? { ...x, ok: !!(f.team.trim() && f.contact.trim()), detail: f.team && f.contact ? `${f.team} · ${f.contact}` : '담당 팀 · 담당자를 지정하세요' } : x)
  const allOk = checks.every((x) => x.ok)
  const m = useMutation({
    mutationFn: () => api<any>(`/api/release/agents/${c.id}/requests`, { method: 'POST', json: { kind: 'official', team: f.team.trim(), contact: f.contact.trim(), months: f.months, memo: f.memo || null } }),
    onSuccess: (r) => { toast(`공식 게시를 요청했습니다 — ${r.approver}, 관리자 순서로 승인`); onDone(); onClose() },
  })
  const why = !allOk ? '미달 — 공식 기준을 모두 통과해야 요청할 수 있습니다' : ''
  return (
    <Modal wide title={`허브 공식 게시 요청 — ${c.data.agent.display_name}`} onClose={onClose} footer={<>
      {why && <span className="small muted" style={{ marginRight: 'auto' }}>{why}</span>}
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!allOk || m.isPending} title={why || undefined} onClick={() => m.mutate()}>요청 보내기</Button></>}>
      <div className="small muted mb8">공식 기준 자동 점검 — {checks.filter((x) => x.ok).length}/{checks.length} 통과{st.published ? ` · 게시본 ${st.published.semver}` : ''}</div>
      <CheckList items={checks} />
      <div className="grid g2 mt12" style={{ gap: 12 }}>
        <Field label="담당 팀"><input className="input" value={f.team} onChange={(e) => setF({ ...f, team: e.target.value })} placeholder="예) 인사팀" /></Field>
        <Field label="담당자"><input className="input" value={f.contact} onChange={(e) => setF({ ...f, contact: e.target.value })} placeholder="이메일" /></Field>
      </div>
      <div className="grid g2" style={{ gap: 12 }}>
        <Field label="공식 기간"><div className="seg">{[6, 12].map((n) => <button key={n} type="button" className={f.months === n ? 'on' : ''} onClick={() => setF({ ...f, months: n })}>{n}개월</button>)}</div></Field>
        <Field label="승인 순서"><div className="small" style={{ paddingTop: 7 }}>{st.approver} 다음 플랫폼 관리자</div></Field>
      </div>
      <Field label="요청 메모 (선택)"><textarea className="textarea" rows={2} value={f.memo} onChange={(e) => setF({ ...f, memo: e.target.value })} placeholder="예) 전사에서 쓰도록 공식으로 올립니다" /></Field>
      <ErrorState error={m.error} />
    </Modal>
  )
}

function RetireModal({ c, onClose, onDone }: { c: AgentCtx; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState('')
  const m = useMutation({ mutationFn: () => api<any>(`/api/release/agents/${c.id}/official/retire`, { method: 'POST', json: { reason } }),
    onSuccess: () => { toast('공식에서 내렸습니다 — 허브에서 빠지고 과제 · 팀 범위로 남습니다'); onDone(); onClose() } })
  return (
    <Modal title="공식 내리기" onClose={onClose} footer={<>
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="danger" disabled={reason.trim().length < 2 || m.isPending} onClick={() => m.mutate()}>내리기</Button></>}>
      <Details open title="바뀌는 것" rows={[['에이전트', c.data.agent.display_name], ['바뀌면', '허브에서 빠지고 과제 · 팀 범위로 남음'], ['앱 권한', '전사 그룹 사용 권한을 뺌']]} />
      <Field label="내리는 이유"><textarea className="textarea" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="예) 품질 기준 이탈" /></Field>
      <ErrorState error={m.error} />
    </Modal>
  )
}

function DeployCard({ c, st }: { c: AgentCtx; st: PublishState }) {
  const refresh = useInvalidate(c.id)
  const deps = useQuery({ queryKey: ['release', 'deployments', c.data.agent.project_key], queryFn: () => api<any>(`/api/release/deployments?project=${c.data.agent.project_key}`), retry: 0 })
  const republish = useMutation({ mutationFn: () => api<any>(`/api/release/agents/${c.id}/republish`, { method: 'POST' }), onSuccess: () => { toast('다시 게시를 시작했습니다'); refresh() } })
  const job = st.requests.find((r) => r.job)?.job
  const running = job && ['queued', 'running'].includes(job.state)
  const line = deployLine(st)
  const a = st.app
  const mine = (deps.data?.items || []).filter((x: any) => String(x.agent_id) === c.id).slice(0, 4)
  const isOwner = st.my_role.includes('owners') || st.my_role.includes('admin')
  return (
    <Card className="dep-card">
      <div className="between"><h3>배포 상태</h3>{running ? <Badge tone="info">게시 작업 진행 중</Badge> : <span className="small muted">{st.published ? `게시본 ${st.published.semver}` : '게시 전'}</span>}</div>
      {!st.published && !running ? <div className="small mt8"><span className="muted">앱 주소 · 서비스 주체</span> 게시하면 만들어집니다 — 지금은 공용 미리보기 앱으로 시험</div>
        : a ? <div className="row mt8" style={{ flexWrap: 'wrap', gap: 8 }}>
          {a.url && <><span className="mono small ellipsis" style={{ maxWidth: 260 }} title={a.url}>{a.url.replace('https://', '')}</span>
            <Button size="xs" variant="ghost" onClick={() => { navigator.clipboard?.writeText(a.url!); toast('앱 주소를 복사했습니다') }}>복사</Button></>}
          {a.sp_name && <span className="small"><span className="muted">서비스 주체</span> <span className="mono">{a.sp_name}</span></span>}
          <Badge tone={line.tone}>{line.label}</Badge>{a.size && <span className="small"><span className="muted">크기</span> {a.size}</span>}</div>
          : st.published && <div className="small mt8"><Badge tone={line.tone}>{line.label}</Badge></div>}
      {running && job && <div className="mt12"><JobProgress jobRunId={job.id} label="게시 작업" onDone={refresh} /></div>}
      {job?.state === 'failed' && <Note tone="err">게시 작업이 실패했습니다 — 게시본은 그대로입니다. 다시 요청하거나 담당 관리자에게 알려 주세요
        {job.run_url && <> · <a className="link" href={job.run_url} target="_blank" rel="noreferrer">Job 실행 보기</a></>}</Note>}
      {mine.map((x: any) => <div key={x.id} className="between small" style={{ padding: '6px 0' }}><span>{x.semver} 게시</span>
        <span className="row"><StatusBadge value={x.job_state || x.status} /><span className="faint">{fmtAgo(x.finished_at || x.created_at)}</span></span></div>)}
      {st.published && isOwner && <Button size="sm" className="mt8" disabled={!!running || republish.isPending} onClick={() => republish.mutate()}>다시 게시</Button>}
      <ErrorState error={republish.error} />
      <Details rows={[
        ['게시 Job', `agent_publish${job?.run_id ? ` · run ${job.run_id}` : ''}`], ['실행 앱', `${a?.name || st.published?.compiled.app_name || '—'} (Databricks Apps · 에이전트 전용)`],
        ['앱 권한', st.scope === 'official' ? 'CAN USE = 전사 그룹 · 과제 그룹' : 'CAN USE = 과제 그룹 · CAN MANAGE = 셸 앱'],
        ['실험', st.published?.compiled.experiment_id || '—'], ...(job?.state === 'failed' && job.error ? [['실패 내용', job.error.split('\n')[0].slice(0, 200)] as [string, string]] : []),
      ]} />
    </Card>
  )
}

function ReqHead({ title, r, actions }: { title: string; r: PubReq; actions: React.ReactNode }) {
  return (
    <div className="between mb12"><div><div className="row"><h2 style={{ margin: 0, fontSize: 18 }}>{title}</h2>
      <Badge tone={r.status === 'approved' ? 'ok' : r.status === 'rejected' ? 'err' : r.status === 'cancelled' ? 'plain' : 'warn'}>{r.status_label}</Badge></div>
      <div className="small muted mt4">{r.requester} 님 요청 · {fmtTime(r.created_at)}{r.semver ? ` · ${r.semver}` : ''}</div></div>
      <div className="row">{actions}</div></div>
  )
}

function useDecide(c: AgentCtx, rid: string | undefined) {
  const refresh = useInvalidate(c.id)
  return useMutation({
    mutationFn: (b: { decision: 'approve' | 'reject'; comment?: string }) => api<any>(`/api/release/requests/${rid}/decide`, { method: 'POST', json: b }),
    onSuccess: (r) => {
      toast(r.status === 'approved' ? (r.kind === 'publish' ? '승인했습니다 — 게시 작업이 에이전트 앱을 배포합니다' : '공식으로 게시했습니다 — 허브에 공식 배지로 보입니다')
        : r.status === 'pending_admin' ? '과제 오너 승인 — 플랫폼 관리자 작업함으로 넘겼습니다' : '반려했습니다 — 요청한 사람에게 알림')
      refresh()
    },
  })
}

function RejectModal({ onClose, onOk, pending }: { onClose: () => void; onOk: (why: string) => void; pending: boolean }) {
  const [why, setWhy] = useState('')
  return (
    <Modal title="반려" onClose={onClose} footer={<><Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!why.trim() || pending} onClick={() => onOk(why.trim())}>반려</Button></>}>
      <Field label="반려 사유 (요청자에게 보임)"><textarea className="textarea" rows={3} value={why} onChange={(e) => setWhy(e.target.value)} placeholder="예) 예시 질문을 더해 주세요" /></Field>
    </Modal>
  )
}

/** 자기 요청 승인 (공용 자기 승인 규칙이 켜진 단독 관리자) — 사유 필수, 감사에 자기 승인으로 남음. */
function SelfApproveModal({ onClose, onOk, pending }: { onClose: () => void; onOk: (why: string) => void; pending: boolean }) {
  const [why, setWhy] = useState('')
  return (
    <Modal title="자기 요청 승인" onClose={onClose} footer={<><Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!why.trim() || pending} onClick={() => onOk(why.trim())}>사유를 남기고 승인</Button></>}>
      <Note>다른 승인자가 없어 자기 요청을 직접 승인합니다. 사유와 함께 감사 기록에 자기 승인으로 남습니다.</Note>
      <Field label="승인 사유"><textarea className="textarea" rows={3} value={why} onChange={(e) => setWhy(e.target.value)} placeholder="예) 시험 과제 · 다른 오너 없음" /></Field>
    </Modal>
  )
}

function latest(st: PublishState | undefined, kind: 'publish' | 'official'): PubReq | undefined {
  return (kind === 'publish' ? st?.open_publish : st?.open_official) || st?.requests.find((r) => r.kind === kind)
}

function PublishApprove({ c }: { c: AgentCtx }) {
  const nav = useNavigate()
  const s = usePublishState(c.id)
  const r = latest(s.data, 'publish')
  const dec = useDecide(c, r?.id)
  const [rej, setRej] = useState(false)
  const [self, setSelf] = useState(false)
  if (s.isLoading) return <Loading rows={3} />
  if (!r) return <Card><EmptyState title="승인할 게시 요청이 없습니다" action={<Button onClick={() => nav(`/agents/${c.id}/publish`)}>게시 탭으로</Button>} /></Card>
  const open = r.status === 'pending_owner'
  const live = s.data?.published
  return (
    <div style={{ maxWidth: 1040 }}>
      <ReqHead title="게시 승인" r={r} actions={<>
        <Button variant="ghost" onClick={() => nav(`/agents/${c.id}/publish`)}>게시 탭으로</Button>
        {open && <><Button disabled={!!r.block || dec.isPending} onClick={() => setRej(true)}>반려</Button>
          <Button variant="primary" disabled={!!r.block || dec.isPending} onClick={() => r.self_approve ? setSelf(true) : dec.mutate({ decision: 'approve' })}>승인하고 게시</Button></>}</>} />
      {open && r.block && <Note>{r.block}</Note>}
      <ErrorState error={dec.error} />
      <div className="grid g2" style={{ alignItems: 'start' }}>
        <Card><h3>요청 내용</h3>
          <Details open title="버전" rows={[['요청 버전', r.semver || '—'], ['지금 게시본', live?.semver || '없음 (나만)'], ['공개 범위', live ? SCOPE_LABEL[s.data!.scope] : '나만 → 과제 · 팀'],
            ['요청 메모', r.memo || '—'], ['승인 뒤', '게시 Job → 에이전트 전용 앱 생성 · 갱신 (같은 앱 이름, 다시 실행해도 같은 결과)']]} />
          {r.comment && <Note tone={r.status === 'rejected' ? 'warn' : 'info'}>{r.status === 'rejected' ? '반려 사유' : '메모'} — {r.comment}</Note>}</Card>
        <Card><h3>게시 기준</h3><CheckList items={r.checks || []} />
          {r.job && <div className="mt12"><div className="small"><b>게시 작업</b> <StatusBadge value={r.job.state} /></div>
            {['queued', 'running'].includes(r.job.state) && <JobProgress jobRunId={r.job.id} label="게시 작업" onDone={() => s.refetch()} />}
            {r.job.run_url && <a className="link small" href={r.job.run_url} target="_blank" rel="noreferrer">Databricks 에서 Job 실행 보기</a>}</div>}</Card>
      </div>
      {rej && <RejectModal pending={dec.isPending} onClose={() => setRej(false)} onOk={(why) => { dec.mutate({ decision: 'reject', comment: why }); setRej(false) }} />}
      {self && <SelfApproveModal pending={dec.isPending} onClose={() => setSelf(false)} onOk={(why) => { dec.mutate({ decision: 'approve', comment: why }); setSelf(false) }} />}
    </div>
  )
}

function OfficialApprove({ c }: { c: AgentCtx }) {
  const nav = useNavigate()
  const s = usePublishState(c.id)
  const r = latest(s.data, 'official')
  const dec = useDecide(c, r?.id)
  const [rej, setRej] = useState(false)
  const [self, setSelf] = useState(false)
  if (s.isLoading) return <Loading rows={3} />
  if (!r) return <Card><EmptyState title="승인할 공식 게시 요청이 없습니다" action={<Button onClick={() => nav(`/agents/${c.id}/publish`)}>게시 탭으로</Button>} /></Card>
  const open = r.status === 'pending_owner' || r.status === 'pending_admin'
  const who = r.status === 'pending_owner' ? '과제 오너' : '플랫폼 관리자'
  const a = c.data.agent
  const ex: string[] = a.draft_spec?.metadata?.example_questions || []
  return (
    <div style={{ maxWidth: 1040 }}>
      <ReqHead title="허브 공식 게시 승인" r={r} actions={<>
        <Button variant="ghost" onClick={() => nav(`/agents/${c.id}/publish`)}>게시 탭으로</Button>
        {open && <><Button disabled={!!r.block || dec.isPending} onClick={() => setRej(true)}>반려</Button>
          <Button variant="primary" disabled={!!r.block || dec.isPending} onClick={() => r.self_approve ? setSelf(true) : dec.mutate({ decision: 'approve' })}>{who} 승인</Button></>}
        {s.data?.scope === 'official' && <Button variant="primary" onClick={() => nav(`/hub/${c.id}/about`)}>허브에서 보기</Button>}</>} />
      {open && r.block && <Note>{r.block}</Note>}
      <ErrorState error={dec.error} />
      <div className="grid g2" style={{ alignItems: 'start' }}>
        <Card><h3>승인 순서</h3>{officialSteps(r, s.data?.scope === 'official').map(([l, st, sub]) => (
          <div key={l} className="check"><span className={`ci ${st}`}>{st === 'ok' ? '✓' : ''}</span><div><div>{l}</div><div className="cd">{sub}</div></div></div>))}
          {r.status === 'rejected' && <Note tone="warn">반려 — {r.comment}</Note>}</Card>
        <Card><h3>공식 기준 결과</h3><div className="small muted mb8">요청 때 점검한 값</div><CheckList items={r.checks || []} /></Card>
      </div>
      <Card className="mt16"><h3>허브에 보일 소개</h3><div className="mt8 small" style={{ lineHeight: 1.7 }}>{a.description || '소개가 없습니다'}</div>
        {ex.length > 0 && <><div className="small muted mt12">예시 질문</div><div className="chips mt4">{ex.map((q) => <span key={q} className="badge outline">{q}</span>)}</div></>}
        {r.memo && <><div className="small muted mt12">요청 메모</div><div className="mt4 small">{r.memo}</div></>}
        <Details rows={[['담당', `${r.meta?.team || '—'} · ${r.meta?.contact || '—'}`], ['기간', `${r.meta?.months || 6}개월`],
          ['공개 범위', '전사 계정 그룹에 에이전트 앱 CAN USE (Apps 권한)'], ['품질 · 가드레일', 'MLflow 평가 실행 결과']]} /></Card>
      {rej && <RejectModal pending={dec.isPending} onClose={() => setRej(false)} onOk={(why) => { dec.mutate({ decision: 'reject', comment: why }); setRej(false) }} />}
      {self && <SelfApproveModal pending={dec.isPending} onClose={() => setSelf(false)} onOk={(why) => { dec.mutate({ decision: 'approve', comment: why }); setSelf(false) }} />}
    </div>
  )
}
