// 관리 콘솔 › 코딩 에이전트 — 내용 패널 (T190K). 화면 틀 · 메뉴는 트랙 H(objects/admin/Platform.tsx AdminCoding) · A(adminNav).
// 계약: H 의 AdminCoding 안에 <AdminCodingPanel /> 를 넣는다. 원본 = GET /api/coding/admin.
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Card, Chip, ErrorState, Loading, Note, fmtAgo } from '../../shared/kit'
import { AGENT_LABEL, ROLE_LABEL, fmtNum, type AgentId, type RoleId } from './logic'

export function AdminCodingPanel() {
  const nav = useNavigate()
  const [days, setDays] = useState(30)
  const q = useQuery({ queryKey: ['coding', 'admin', days], queryFn: () => api<any>(`/api/coding/admin?days=${days}`) })
  if (q.isLoading) return <Loading rows={4} />
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const d = q.data
  const cfg = d.config || {}
  const set = (d.projects as any[]).filter((p) => p.set)
  const used = (d.projects as any[]).filter((p) => !p.set && p.requests > 0)
  return (
    <div className="stack mt12 coding-admin">
      <Card>
        <div className="between"><b className="strong">워크스페이스 기본 설정 (Agent configuration)</b>
          {cfg.published === true && <Badge tone="ok">게시됨</Badge>}
          {cfg.published === false && <Badge tone="neutral">게시된 설정 없음</Badge>}
          {cfg.published == null && <Badge tone="warn">읽지 못함</Badge>}</div>
        {cfg.published === false && <div className="small mt8">개발자가 ug 로 열면 각자 고른 모델 · MCP · 스킬을 씁니다. 과제별 허용은 과제 › 코딩 에이전트 탭 값과 Unity Catalog 권한으로 정해집니다.</div>}
        {cfg.published && <div className="stack tight mt8">
          {(cfg.agents || []).map((a: any) => <div key={a.agent} className="between small">
            <span className="strong">{a.label}{cfg.default_agent === a.agent ? ' · 기본' : ''}</span>
            <span className="muted">{a.default_model || '기본 모델 없음'} · Smart Router {a.smart_routing ? '켜짐' : '꺼짐'} · 기록 {a.tracing ? '켜짐' : '꺼짐'}</span></div>)}
          {cfg.updated_at && <div className="xsmall muted">바뀐 때 {fmtAgo(cfg.updated_at)}</div>}</div>}
        {d.config_error && <div className="xsmall muted mt8">설정을 읽지 못했습니다 — {d.config_error}</div>}
        <div className="row mt12" style={{ gap: 12 }}>
          <a className="btn sm primary" href={d.links?.gateway} target="_blank" rel="noreferrer">Unity Gateway 열기 ↗</a>
          <span className="xsmall muted">Govern › Agent configuration 에서 바꾸고 게시합니다 (미리 보기 Unity Gateway Managed Configuration 필요)</span>
        </div>
      </Card>
      <Card pad={false}>
        <div className="between" style={{ padding: '12px 16px' }}><b className="strong">과제별 코딩 에이전트</b>
          <div className="chips">{[7, 30, 90].map((n) => <Chip key={n} size="sm" on={days === n} onClick={() => setDays(n)}>{n}일</Chip>)}</div></div>
        <table className="tbl"><thead><tr><th>과제</th><th>허용 에이전트</th><th>쓸 수 있는 역할</th><th>요청 ({d.days}일)</th><th>토큰</th></tr></thead>
          <tbody>
            {[...set, ...used].map((p) => <tr key={p.key} className="click" onClick={() => nav(`/projects/${p.key}/coding`)}>
              <td className="small strong">{p.name}</td>
              <td className="small">{p.set ? p.agents.map((a: AgentId) => AGENT_LABEL[a] || a).join(' · ') : <span className="muted">정하지 않음</span>}</td>
              <td className="small">{p.set ? p.roles.map((r: RoleId) => ROLE_LABEL[r] || r).join(' · ') : '—'}</td>
              <td className="small">{fmtNum(p.requests)}{Object.keys(p.by_agent || {}).length > 0 && <span className="xsmall muted"> · {Object.entries(p.by_agent).map(([a, n]) => `${AGENT_LABEL[a as AgentId] || a} ${fmtNum(n as number)}`).join(' · ')}</span>}</td>
              <td className="small">{fmtNum(p.tokens)}</td></tr>)}
            {!set.length && !used.length && <tr><td colSpan={5} className="small muted">아직 코딩 에이전트를 정한 과제가 없습니다.</td></tr>}
          </tbody></table>
      </Card>
      {d.usage_error && <Note tone="warn">사용량을 읽지 못했습니다 — 시스템 표(system.ai_gateway.usage) 읽기 권한이 필요합니다.</Note>}
    </div>
  )
}
