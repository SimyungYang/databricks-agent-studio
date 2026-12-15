// 관리 콘솔 하위 화면 15개 (spec 5.14 · 관리 콘솔 모드). 왼쪽 메뉴는 셸(adminNav)이 그리고, 여기서는 화면만.
// 새로 짠 화면: 개요 · 과제 승인 · 사용자 · 그룹 · 모델 서비스 · 커넥터 승인 · 플랫폼 설정.
// 나머지(정책 · 실행 서버 · 하네스 프로필 · 도구 카탈로그 · 기억 저장소 · 비용 · 감사 · 배포)는 기존 화면을 v2 틀 안에 엽니다.
import { lazy, Suspense, useState, type ComponentType, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, idemKey } from '../../api/client'
import {
  Badge, Button, Card, Details, EmptyState, ErrorState, JobProgress, Kpi, Loading, PageHead, Pagination, StatusBadge,
  fmtAgo, toast, usePageParams,
} from '../../shared/kit'
import { useWho } from '../../shared/role'
import { PoolApprovals } from '../connections/Pools'

export const DATA_CLASS_LABEL: Record<string, string> = { public: '공개', internal: '사내', confidential: '대외비', restricted: '극비' }

function AdminOnly({ children }: { children: ReactNode }) {
  const who = useWho()
  if (!who.ready) return <Loading rows={3} />
  if (!who.isAdmin) return <EmptyState icon="lock" title="플랫폼 관리자만 볼 수 있습니다">필요하면 플랫폼 담당에게 요청하세요.</EmptyState>
  return <>{children}</>
}
function Page({ title, sub, actions, children }: { title: string; sub?: string; actions?: ReactNode; children: ReactNode }) {
  return <div className="page"><PageHead title={title} sub={sub} actions={actions} /><AdminOnly>{children}</AdminOnly></div>
}

// ── 개요 ──────────────────────────────────────────────────────────────────────────
export function AdminOverview() {
  const nav = useNavigate()
  // 과제 승인 대기 = 과제 상태 기준 (B 의 신청 목록 — 과제 목록 · 작업함과 같은 원본, L-05)
  const rq = useQuery({ queryKey: ['projects', 'requests'], queryFn: () => api<any>('/api/projects/requests') })
  const waiting: number | undefined = rq.data ? (rq.data.counts?.waiting || 0) : undefined
  const pj = useQuery({ queryKey: ['console', 'projects'], queryFn: () => api<any>('/api/console/projects') })
  const req = useQuery({ queryKey: ['connectors', 'requests', 'pending'], queryFn: () => api<any>('/api/connectors/requests?status=pending') })
  const rt = useQuery({ queryKey: ['runtime', 'status'], retry: false, queryFn: () => api<any>('/api/runtime/status') })
  const apps = useQuery({ queryKey: ['admin', 'apps'], retry: false, queryFn: () => api<any>('/api/admin/apps') })
  const ql = useQuery({ queryKey: ['quality', 'summary', 'all'], retry: false, queryFn: () => api<any>('/api/quality/summary') })
  const projects: any[] = pj.data?.items || []
  const qItems: any[] = ql.data?.items || ql.data?.agents || []
  const buckets = [['90점 이상', (s: number) => s >= 90], ['80~89점', (s: number) => s >= 80 && s < 90], ['70~79점', (s: number) => s >= 70 && s < 80], ['70점 미만', (s: number) => s < 70]] as const
  return (
    <Page title="개요">
      <div className="grid g4 mb16">
        <Kpi k="과제 승인 대기" v={`${waiting ?? '—'}건`} />
        <Kpi k="원천 연결 요청" v={`${req.data?.total ?? '—'}건`} />
        <Kpi k="사용 중 과제" v={`${projects.filter((p) => p.status === 'active').length}개`} d={`전체 ${projects.length}개`} />
        <Kpi k="공용 실행 서버" v={rt.data ? (rt.data.ok === false ? '응답 없음' : '정상') : '—'} />
      </div>
      <div className="grid g2" style={{ alignItems: 'start' }}>
        <Card>
          <div className="between"><b className="strong">처리할 일</b></div>
          <div className="stack tight mt8">
            <div className="between small"><span>과제 등록 신청</span><Button size="xs" variant="ghost" onClick={() => nav('/admin/projects')}>{waiting || 0}건 보기</Button></div>
            <div className="between small"><span>원천 연결 요청</span><Button size="xs" variant="ghost" onClick={() => nav('/admin/connectors')}>{req.data?.total || 0}건 보기</Button></div>
            <div className="between small"><span>에이전트 앱 오류</span><Button size="xs" variant="ghost" onClick={() => nav('/admin/runtime')}>{apps.data?.counts?.error ?? 0}건 보기</Button></div>
          </div>
        </Card>
        <Card>
          <b className="strong">플랫폼 품질 현황</b>
          {!qItems.length ? <div className="small muted mt8">평가한 에이전트가 아직 없습니다.</div> : (
            <div className="stack tight mt8">
              {buckets.map(([l, f]) => {
                const n = qItems.filter((a) => a.score != null && f(a.score)).length
                return <div key={l} className="between small"><span>{l}</span><span>{n}개</span></div>
              })}
              <div className="between small"><span>새 문제 합계</span><span>{qItems.reduce((s, a) => s + (a.open_issues || 0), 0)}건</span></div>
            </div>
          )}
        </Card>
      </div>
    </Page>
  )
}

// ── 과제 승인 ─────────────────────────────────────────────────────────────────────
export function AdminProjects() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['console', 'approvals'], queryFn: () => api<any>('/api/console/approvals') })
  const all = useQuery({ queryKey: ['console', 'projects'], queryFn: () => api<any>('/api/console/projects') })
  const [last, setLast] = useState<{ key: string; job: string } | null>(null)
  const m = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string; key: string }) => api<any>(`/api/core/approvals/${id}/decide`, { method: 'POST', json: { decision }, headers: { 'Idempotency-Key': idemKey(decision, id) } }),
    onSuccess: (r, v) => { toast(v.decision === 'approved' ? '승인했습니다 — 준비를 시작합니다' : '반려했습니다'); if (r.job_run) setLast({ key: v.key, job: r.job_run }); qc.invalidateQueries({ queryKey: ['console'] }) },
  })
  const pending: any[] = q.data?.items || []
  const decided = (all.data?.items || []).filter((p: any) => !['pending_approval', 'draft'].includes(p.status)).slice(0, 10)
  return (
    <Page title="과제 승인" sub="등록 신청을 승인하면 그룹 · 권한 · 저장 공간 · 모델 서비스 준비를 바로 시작합니다.">
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {last && <JobProgress jobRunId={last.job} label={`과제 준비 · ${last.key}`} hint="보통 2~5분 걸립니다." />}
      <Card pad={false}>
        <table className="tbl"><thead><tr><th>과제</th><th>신청자</th><th>민감도</th><th>신청일</th><th /></tr></thead>
          <tbody>
            {pending.map((a) => (
              <tr key={a.id}><td><div className="name">{a.name}</div><div className="desc">{a.purpose}</div></td><td className="small">{a.owner_email}</td>
                <td><Badge tone={['confidential', 'restricted'].includes(a.data_class) ? 'warn' : 'outline'}>{DATA_CLASS_LABEL[a.data_class] || a.data_class}</Badge></td>
                <td className="small muted">{fmtAgo(a.created_at)}</td>
                <td><div className="row nowrap"><Button size="sm" disabled={m.isPending} onClick={() => m.mutate({ id: a.id, decision: 'approved', key: a.key })}>승인</Button>
                  <Button size="sm" variant="ghost" disabled={m.isPending} onClick={() => m.mutate({ id: a.id, decision: 'rejected', key: a.key })}>반려</Button></div></td></tr>
            ))}
            {decided.map((p: any) => (
              <tr key={p.key}><td><div className="name">{p.name}</div><div className="desc">{p.purpose}</div></td><td className="small">{p.owner_email}</td>
                <td><Badge tone="outline">{DATA_CLASS_LABEL[p.data_class] || p.data_class}</Badge></td><td className="small muted">{fmtAgo(p.created_at)}</td><td><StatusBadge value={p.status} /></td></tr>
            ))}
            {!pending.length && !decided.length && <tr><td colSpan={5}><EmptyState title="승인할 과제가 없습니다" /></td></tr>}
          </tbody></table>
      </Card>
      {m.error && <ErrorState error={m.error} />}
    </Page>
  )
}

// ── 커넥터 승인 ───────────────────────────────────────────────────────────────────
export function AdminConnectors() {
  const qc = useQueryClient()
  const [status, setStatus] = useState('pending')
  const pg = usePageParams(20)
  const q = useQuery({ queryKey: ['connectors', 'requests', status, pg.page, pg.size], queryFn: () => api<any>(`/api/connectors/requests?status=${status}&page=${pg.page}&size=${pg.size}`) })
  const g = useQuery({ queryKey: ['connectors', 'gated'], queryFn: () => api<any>('/api/connectors?size=100') })
  const [comment, setComment] = useState<Record<string, string>>({})
  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string }) => api(`/api/connectors/requests/${id}/decide`, { method: 'POST', json: { decision, comment: comment[id] || null } }),
    onSuccess: () => { toast('결정을 남겼습니다'); qc.invalidateQueries({ queryKey: ['connectors'] }) },
  })
  const gated = (g.data?.items || []).filter((c: any) => c.gated)
  return (
    <Page title="커넥터 승인" sub="갤러리에 없는 원천 요청과, 관리자가 열어 줘야 하는 원천의 사용 요청을 처리합니다.">
      <div className="chips mb16">{[['pending', '대기'], ['approved', '승인'], ['done', '연결 완료'], ['rejected', '반려']].map(([k, l]) => (
        <button key={k} type="button" className={`chip sm ${status === k ? 'on' : ''}`} onClick={() => { setStatus(k); pg.setPage(1) }}>{l}</button>))}</div>
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !q.data.items.length && <EmptyState title="처리할 요청이 없습니다" />}
      {!!q.data?.items.length && (
        <><Card pad={false}><table className="tbl"><thead><tr><th>원천</th><th>요청한 사람</th><th>과제</th><th>쓰려는 곳</th><th>요청일</th><th /></tr></thead>
          <tbody>{q.data.items.map((r: any) => (
            <tr key={r.id}><td className="name">{r.source_name}{r.connector_id && <div className="desc">갤러리 원천 열기 요청</div>}</td><td className="small">{r.requested_by}</td>
              <td className="small">{r.project_key || '—'}</td><td className="small" style={{ maxWidth: 280 }}>{r.purpose}</td><td className="small muted">{fmtAgo(r.created_at)}</td>
              <td>{r.status === 'pending' ? (
                <div className="stack tight"><input className="input" placeholder="의견 (선택)" value={comment[r.id] || ''} onChange={(e) => setComment({ ...comment, [r.id]: e.target.value })} />
                  <div className="row nowrap"><Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, decision: 'approved' })}>승인</Button>
                    <Button size="sm" variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, decision: 'rejected' })}>반려</Button></div></div>
              ) : r.status === 'approved' ? <Button size="sm" variant="ghost" onClick={() => decide.mutate({ id: r.id, decision: 'done' })}>연결 완료로</Button> : <StatusBadge value={r.status} />}</td></tr>
          ))}</tbody></table></Card>
          <Pagination page={q.data.page} size={pg.size} total={q.data.total} onPage={pg.setPage} onSize={pg.setSize} /></>
      )}
      <Card className="mt16">
        <b className="strong">관리자가 열어 주는 원천 {gated.length}개</b>
        <p className="xsmall muted">아직 정식 출시 전이거나 확인이 필요한 원천입니다. 요청을 승인하면 그 과제에서 연결할 수 있습니다.</p>
        <div className="chips">{gated.map((c: any) => <span key={c.id} className="badge outline" title={c.release}>{c.name}</span>)}</div>
        <Details rows={gated.map((c: any) => [c.name, c.release])} />
      </Card>
      {decide.error && <ErrorState error={decide.error} />}
      <PoolApprovals />
    </Page>
  )
}

// ── 기존 화면을 v2 틀 안에 (legacy 스타일 범위) ─────────────────────────────────────────
function legacy<T extends Record<string, any>>(title: string, sub: string, load: () => Promise<T>, name: keyof T) {
  const C = lazy(async () => ({ default: (await load())[name] as ComponentType }))
  return function LegacyPage() {
    return <Page title={title} sub={sub}><div className="legacy"><Suspense fallback={<Loading />}><C /></Suspense></div></Page>
  }
}
export const AdminPolicy = legacy('정책', '모델 허용 등급 · 위험 등급 · 사외 전송 규칙 · 승인이 필요한 도구', () => import('../../modules/policy/PolicyPage'), 'PolicyPage')
export const AdminProfiles = legacy('하네스 프로필', '표준 실행 규칙 (단계 상한 · 시간 · 승인 · 기록)', () => import('../../modules/profiles/ProfilesPage'), 'ProfilesPage')
export const AdminTools = legacy('도구 카탈로그', '기본 제공 도구 · 공용 외부 도구 · 허용 목록', () => import('../../modules/tools/ToolsCatalog'), 'ToolsCatalog')
export const AdminMemory = legacy('기억 저장소', '저장소 규칙 · 보존 기간 · 삭제 이력', () => import('../../modules/memory/MemoryPage'), 'MemoryHome')
export const AdminDeploy = legacy('배포', '플랫폼 Job · 앱 배포 상태', () => import('../../modules/release/DeployPage'), 'DeployPage')

