// 관리 콘솔 추가 화면 5개 — 템플릿 · 부품 엔진 · 표준 스킬 · 승인 규칙 · 품질 현황 (사용자 피드백 2026-12-10).
// 읽기 API 가 있는 것은 실제 목록, 쓰기 API 가 아직 없는 것(템플릿 · 엔진 정책 편집)은 그 사실을 화면에 적습니다.
import { type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Card, Details, EmptyState, ErrorState, Kpi, Loading, Note, PageHead, Pagination, StatusBadge, Toggle, paginate, usePageParams } from '../../shared/kit'
import { useWho } from '../../shared/role'

function Page({ title, sub, children }: { title: string; sub: string; children: ReactNode }) {
  const who = useWho()
  return (
    <div className="page"><PageHead title={title} sub={sub} />
      {!who.ready ? <Loading rows={3} /> : !who.isAdmin ? <EmptyState icon="lock" title="플랫폼 관리자만 볼 수 있습니다" /> : children}</div>
  )
}

export function AdminTemplates() {
  const q = useQuery({ queryKey: ['builder', 'templates'], queryFn: () => api<any>('/api/builder/templates') })
  const pg = usePageParams(20)
  const { rows, total } = paginate(q.data?.items || [], pg.page, pg.size)
  return (
    <Page title="템플릿" sub="새 에이전트를 시작할 때 고르는 업무 유형별 출발점입니다. 기본 지침 · 고정 스킬 · 데이터 자리 · 실행 규칙을 미리 정해 둡니다.">
      <Note tone="info">지금은 앱과 함께 배포된 템플릿을 보여 줍니다. 만들기 · 편집 · 버전 · 공개 범위는 템플릿 쓰기 기능이 준비되면 이 화면에서 합니다.</Note>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {!!rows.length && <><Card pad={false} className="mt12"><table className="tbl"><thead><tr><th>템플릿</th><th>분류</th><th>작성 방식</th><th>고정 스킬</th><th>상태</th></tr></thead>
        <tbody>{rows.map((t: any) => (
          <tr key={t.id}><td><div className="name">{t.name}</div><div className="desc ellipsis">{t.description}</div></td><td className="small">{t.category || '—'}</td>
            <td className="small">{({ nocode: '노코드', skill: '스킬 기반', code: '코드' } as any)[t.authoring_mode] || '노코드'}</td>
            <td className="small">{(t.default_skills || []).length}개</td><td><Badge tone="outline">{t.status_badge || '공개'}</Badge></td></tr>
        ))}</tbody></table></Card>
        <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>}
    </Page>
  )
}

export function AdminEngines() {
  const q = useQuery({ queryKey: ['admin', 'engine-policy'], retry: false, queryFn: () => api<any>('/api/admin/engine-policy') })
  const parts: any[] = q.data?.items || q.data?.parts || []
  return (
    <Page title="부품 엔진" sub="문서 검색 · 기억 같은 부품마다 어떤 Databricks 기능으로 돌릴지 정합니다. Beta 기능은 관리자가 켜기 전에는 꺼져 있습니다.">
      <Note tone="info">대용량 문서 색인 · 실시간 데이터 검색 · 여러 원천 함께 찾기 등 엔진별 허용 · 기본값을 둡니다. 실시간 데이터 검색은 검색 전용 Lakebase 프로젝트에서 켭니다.</Note>
      {q.isLoading && <Loading rows={3} />}
      {(q.error || !parts.length) && !q.isLoading && <EmptyState title="엔진 정책을 아직 불러올 수 없습니다">엔진 정책 서비스가 준비되면 여기에 부품별 엔진이 나옵니다.</EmptyState>}
      {!!parts.length && <Card pad={false} className="mt12"><table className="tbl"><thead><tr><th>부품</th><th>엔진</th><th>허용</th><th>기본</th></tr></thead>
        <tbody>{parts.map((p: any, i: number) => (
          <tr key={i}><td className="name">{p.part_label || p.part}</td><td className="small">{p.label || p.engine}{p.beta && <Badge tone="warn">Beta</Badge>}</td>
            <td><Toggle on={p.allowed !== false && p.allow !== 'off'} label="허용" disabled /></td><td className="small">{p.default ? '기본' : '—'}</td></tr>
        ))}</tbody></table></Card>}
      <Details rows={parts.map((p: any) => [p.label || p.engine, p.feature || p.databricks || ''])} />
    </Page>
  )
}

export function AdminSkills() {
  const nav = useNavigate()
  const pg = usePageParams(20)
  const q = useQuery({ queryKey: ['skills', 'browse', 'admin-std', pg.page, pg.size], queryFn: () => api<any>(`/api/skills/browse?tab=standard&page=${pg.page}&size=${pg.size}`) })
  return (
    <Page title="표준 스킬" sub="모든 과제가 같이 쓰는 범용 스킬입니다. 플랫폼 관리자가 인증하고 게시합니다.">
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && <><Card pad={false}><table className="tbl"><thead><tr><th>스킬</th><th>분류</th><th>상태</th><th>쓰는 에이전트</th></tr></thead>
        <tbody>{q.data.items.map((s: any) => (
          <tr key={s.ref} className="click" onClick={() => nav(s.id ? `/skills/${s.id}` : `/skills/std/${encodeURIComponent(s.name)}`)}>
            <td><div className="name">{s.name}</div><div className="desc ellipsis">{s.description}</div></td><td className="small">{s.category || '—'}</td>
            <td><StatusBadge value={s.status} /></td><td className="small">{s.used_by}개</td></tr>
        ))}</tbody></table></Card>
        <Pagination page={q.data.page} size={pg.size} total={q.data.total} onPage={pg.setPage} onSize={pg.setSize} /></>}
    </Page>
  )
}

export function AdminApprovalRules() {
  const q = useQuery({ queryKey: ['approvals', 'policies'], queryFn: () => api<any>('/api/approvals/policies') })
  const pg = usePageParams(20)
  const { rows, total } = paginate(q.data?.items || [], pg.page, pg.size)
  return (
    <Page title="승인 규칙" sub="게시된 에이전트마다 사람 확인을 받는 도구와 대기 시간입니다. 규칙은 에이전트 구성의 안전 설정과 정책 등급에서 옵니다.">
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !total && <EmptyState title="사람 확인을 받는 에이전트가 없습니다" />}
      {!!total && <><Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>과제</th><th>확인받는 도구</th><th>대기</th></tr></thead>
        <tbody>{rows.map((r: any) => (
          <tr key={r.agent_id}><td className="name">{r.agent}</td><td className="small">{r.project_key}</td>
            <td className="small">{(r.gated_tools || []).length ? `${r.gated_tools.length}개` : '없음'}</td><td className="small">{r.expires_min ? `${r.expires_min}분` : '—'}</td></tr>
        ))}</tbody></table></Card>
        <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} /></>}
      <Details rows={(q.data?.items || []).slice(0, 20).map((r: any) => [r.agent, (r.gated_tools || []).join(', ')])} />
    </Page>
  )
}

export function AdminQuality() {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['quality', 'summary', 'all'], queryFn: () => api<any>('/api/quality/summary') })
  const items: any[] = q.data?.items || []
  return (
    <Page title="품질 현황" sub="허브에 게시된 에이전트의 품질 기준 통과 여부와 새 문제입니다.">
      <div className="grid g3 mb16">
        <Kpi k="게시 에이전트" v={`${q.data?.totals?.agents ?? '—'}개`} />
        <Kpi k="새 문제" v={`${q.data?.totals?.new_issues ?? '—'}건`} />
        <Kpi k="기준 미달" v={`${q.data?.totals?.failing ?? '—'}개`} />
      </div>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !items.length && <EmptyState icon="quality" title="게시된 에이전트가 없습니다" />}
      {!!items.length && <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>과제</th><th>기준</th><th>새 문제</th></tr></thead>
        <tbody>{items.map((a: any) => (
          <tr key={a.agent_id || a.display_name} className="click" onClick={() => a.agent_id && nav(`/agents/${a.agent_id}/quality`)}>
            <td className="name">{a.display_name}</td><td className="small">{a.project_key}</td>
            <td>{a.gate?.evaluated ? <Badge tone={a.gate.passed ? 'ok' : 'err'}>{a.gate.passed ? '통과' : '미달'}</Badge> : <Badge tone="plain">평가 전</Badge>}</td>
            <td className="small">{a.new_issues ?? 0}건</td></tr>
        ))}</tbody></table></Card>}
    </Page>
  )
}
