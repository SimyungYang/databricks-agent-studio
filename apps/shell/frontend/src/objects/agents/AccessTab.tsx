// 에이전트 › 신원 · 접근 탭 (트랙 D, 목업 AccessIdentity · AccessShare).
// 신원 = 에이전트 앱 서비스 주체(Databricks Apps), 대신 실행 범위 = 앱 user_api_scopes, 쓸 수 있는 사람 = 앱 CAN_USE (Apps 권한),
// 공유 = 접근 요청(허브 공식이 아닌 것 · 권한 없는 사람) 승인 → 과제 사용자 그룹.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, QueryState, StatusBadge, fmtAgo, toast } from '../../shared/kit'
import type { AgentCtx } from './AgentDetail'
import { SCOPE_LABEL, SCOPE_TEXT, usePublishState } from './release'

export function AccessTab({ c }: { c: AgentCtx }) {
  const [sub, setSub] = useState<'id' | 'share'>('id')
  const reqs = useQuery({ queryKey: ['hub', 'access', 'agent', c.id], queryFn: () => api<{ items: any[] }>(`/api/hub/access-requests?scope=all&agent_id=${c.id}`) })
  const pending = (reqs.data?.items || []).filter((r) => r.status === 'pending').length
  return (
    <div className="stack">
      <div className="seg" style={{ alignSelf: 'flex-start' }}>
        <button type="button" className={sub === 'id' ? 'on' : ''} onClick={() => setSub('id')}>신원 · 접근</button>
        <button type="button" className={sub === 'share' ? 'on' : ''} onClick={() => setSub('share')}>공유{pending ? ` (요청 ${pending})` : ''}</button>
      </div>
      {sub === 'id' ? <Identity c={c} /> : <Share c={c} reqs={reqs} />}
    </div>
  )
}

function Identity({ c }: { c: AgentCtx }) {
  const s = usePublishState(c.id)
  const spec = c.data.agent.draft_spec?.spec || {}
  const objs: [string, string, string][] = [
    ...(spec.model?.service ? [[spec.model.service, '모델 서비스', '질문한 사람 권한 (EXECUTE)'] as [string, string, string]] : []),
    ...(spec.knowledge || []).map((k: any) => [k.block || k.index || '문서 지식', '검색 색인', '질문한 사람 권한'] as [string, string, string]),
    ...(spec.tools || []).map((t: any) => [t.description || t.id, t.kind === 'genie_agent' ? 'Genie 에이전트' : t.kind === 'uc_function' ? 'UC 함수' : '도구',
      t.auth === 'app' ? '앱 권한' : '질문한 사람 권한'] as [string, string, string]),
    ...(spec.skills || []).map((k: any) => [k.ref, '스킬', '앱 권한 (읽기)'] as [string, string, string]),
  ]
  if (s.isLoading) return <QueryState q={s}>{() => null}</QueryState>
  const st = s.data
  const a = st?.app
  if (!st?.published || !a) {
    return (
      <Card><h3>신원</h3>
        <div className="small mt8">{st?.published ? '공용 실행 서버에서 돕니다 — 다시 게시하면 에이전트 전용 앱과 서비스 주체가 생깁니다.'
          : '게시하면 에이전트 전용 앱과 서비스 주체가 만들어집니다 — 지금은 공용 미리보기 앱으로 시험'}</div>
        <div className="small muted mt8">미리보기에서 데이터는 질문한 사람의 권한으로 읽습니다.</div>
        <ErrorState error={s.error} /></Card>
    )
  }
  const scopes = a.scopes || []
  return (
    <div className="stack">
      <Card><div className="grid g4">
        <div><div className="xsmall muted">신원</div><div className="strong small mt4">{a.name} <span className="muted">서비스 주체</span></div></div>
        <div><div className="xsmall muted">데이터 읽기</div><div className="strong small mt4">질문한 사람 권한 <span className="muted">(대신 실행)</span></div></div>
        <div><div className="xsmall muted">접근 객체</div><div className="strong small mt4">{objs.length}개</div></div>
        <div><div className="xsmall muted">공개 범위</div><div className="strong small mt4">{SCOPE_LABEL[st.scope]}</div></div>
      </div></Card>
      <div className="grid g2" style={{ alignItems: 'start' }}>
        <Card><div className="between"><h3>1 신원 — 에이전트 앱 서비스 주체</h3>{a.links && <a className="link small" href={a.links.app} target="_blank" rel="noreferrer">Databricks 에서 열기</a>}</div>
          <Details open title="앱" rows={[['서비스 주체', a.sp_name || '—'], ['애플리케이션 ID', a.sp_client_id || '—'], ['OAuth 비밀', '없음 — 앱이 자동으로 토큰을 받음'],
            ['소유', `${c.projectName} 과제`], ['앱 권한으로 하는 일', '트레이스 쓰기 · 대화 기록 저장 · 스킬 읽기']]} /></Card>
        <Card pad={false}><div className="between" style={{ padding: '14px 18px' }}><h3 style={{ margin: 0 }}>2 대신 실행 범위</h3><span className="small muted">{scopes.length}개 허용</span></div>
          {scopes.length === 0 ? <div className="small muted" style={{ padding: '0 18px 14px' }}>사용자 권한 대행 범위가 없습니다</div> :
            <table className="tbl"><thead><tr><th>범위</th><th>하는 일</th></tr></thead>
              <tbody>{scopes.map((sc) => <tr key={sc}><td className="mono small">{sc}</td><td className="small">{SCOPE_TEXT[sc] || '—'}</td></tr>)}</tbody></table>}</Card>
      </div>
      <Card pad={false}><div className="between" style={{ padding: '14px 18px' }}><h3 style={{ margin: 0 }}>3 접근하는 UC 객체</h3><span className="small muted">게시본 설계도 기준</span></div>
        {objs.length === 0 ? <div className="small muted" style={{ padding: '0 18px 14px' }}>데이터 · 도구를 쓰지 않습니다</div> :
          <table className="tbl"><thead><tr><th>객체</th><th>종류</th><th>누구 권한으로</th></tr></thead>
            <tbody>{objs.map(([o, k, w]) => <tr key={o + k}><td className="small mono ellipsis" style={{ maxWidth: 420 }}>{o}</td><td className="small">{k}</td><td className="small">{w}</td></tr>)}</tbody></table>}</Card>
    </div>
  )
}

function Share({ c, reqs }: { c: AgentCtx; reqs: any }) {
  const qc = useQueryClient()
  const s = usePublishState(c.id)
  const decide = useMutation({
    mutationFn: ({ rid, decision }: { rid: string; decision: 'approve' | 'reject' }) => api<any>(`/api/hub/access-requests/${rid}/decide`, { method: 'POST', json: { decision } }),
    onSuccess: (r) => { toast(r.status === 'approved' ? '승인했습니다 — 과제 사용자 그룹에 넣는 중입니다' : '반려했습니다'); qc.invalidateQueries({ queryKey: ['hub', 'access'] }); qc.invalidateQueries({ queryKey: ['inbox'] }) },
  })
  const canDecide = (s.data?.my_role || []).some((r) => r === 'owners' || r === 'admin')
  const acl = (s.data?.app_acl || []).filter((x) => x.levels.includes('CAN_USE') || x.levels.includes('CAN_MANAGE'))
  return (
    <div className="grid g2" style={{ alignItems: 'start' }}>
      <Card pad={false}>
        <div style={{ padding: '14px 18px' }}><b>접근 요청</b> <span className="small muted">이 에이전트를 쓰고 싶다는 요청</span></div>
        <QueryState q={reqs} empty={<EmptyState title="기다리는 요청이 없습니다" />} isEmpty={(d: any) => !d.items.length}>{(d: any) => (
          <>{d.items.slice(0, 30).map((r: any) => (
            <div className="todo" key={r.id}>
              <div className="t-main"><div className="t-title">{r.requester}</div><div className="t-sub">"{r.reason}"{r.period_days ? ` · ${r.period_days}일` : ''} · {fmtAgo(r.created_at)}</div></div>
              {r.status === 'pending'
                ? <span className="row"><Button size="sm" disabled={decide.isPending || !canDecide} title={canDecide ? undefined : '과제 오너가 결정합니다'} onClick={() => decide.mutate({ rid: r.id, decision: 'approve' })}>승인</Button>
                  <Button size="sm" disabled={decide.isPending || !canDecide} onClick={() => decide.mutate({ rid: r.id, decision: 'reject' })}>반려</Button></span>
                : <StatusBadge value={r.status === 'approved' ? 'approved' : r.status === 'rejected' ? 'rejected' : 'retired'} />}
            </div>
          ))}</>
        )}</QueryState>
        <ErrorState error={decide.error} />
        <div className="xsmall muted" style={{ padding: '0 18px 12px' }}>승인하면 그 사람이 과제 사용자 그룹에 들어가 이 과제의 게시된 에이전트를 씁니다. 데이터 권한은 Unity Catalog 접근 요청으로 따로 받습니다.</div>
      </Card>
      <Card>
        <h3>쓸 수 있는 사람</h3>
        {s.data?.scope === 'official' && <div className="small mb8"><Badge tone="info">공식</Badge> 모든 사용자가 허브에서 씁니다</div>}
        {acl.length === 0 ? <div className="small">과제 <b>{c.projectName}</b> 의 오너 · 만드는 사람 · 쓰는 사람 그룹</div> :
          <table className="tbl"><thead><tr><th>누구</th><th>권한</th></tr></thead>
            <tbody>{acl.map((x) => <tr key={(x.group_name || x.user_name || x.service_principal_name)!}>
              <td className="small">{x.group_name ? `그룹 ${x.group_name}` : x.user_name || `서비스 주체 ${x.service_principal_name}`}</td>
              <td className="small">{x.levels.includes('CAN_MANAGE') ? '관리' : '사용'}</td></tr>)}</tbody></table>}
        <div className="small muted mt8">원본: 에이전트 앱 권한 (Databricks Apps)</div>
        <a className="link small mt12" style={{ display: 'inline-block' }} href={`/projects/${c.data.agent.project_key}/members`}>구성원은 과제 › 구성원에서 바꿉니다</a>
      </Card>
    </div>
  )
}
