// 품질 · 설정 탭 (게시 · 사용량 · 신원 · 접근은 PublishTab · ActivityTab · AccessTab) — 기존 quality · observe · release · policy · authoring API 재사용 (spec 5.7~5.9).
import { lazy, Suspense, useState, type ComponentType } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { NavLink, Navigate, Outlet, Route, Routes, useOutletContext } from 'react-router-dom'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Loading, Modal, toast } from '../../shared/kit'
import type { AgentCtx } from './AgentDetail'

const Q = () => import('../../modules/quality/QualityPages')
const lz = (name: string) => lazy(async () => ({ default: (await Q() as any)[name] }))
const StepTrace = lz('StepTrace'), StepIssues = lz('StepIssues'), StepDataset = lz('StepDataset'), StepScorers = lz('StepScorers')
const StepFix = lz('StepFix'), StepEvals = lz('StepEvals'), EvalDetail = lz('EvalDetail'), Compare = lz('Compare'), StepMonitor = lz('StepMonitor')
const ChangeModeDialog = lazy(async () => ({ default: (await import('../../modules/build/AuthoringPages')).ChangeModeDialog as ComponentType<any> }))

// ── 품질 7단계 ─────────────────────────────────────────────────────────────────────────────
const STEPS = [
  { id: 'trace', n: 1, label: '추적' }, { id: 'issues', n: 2, label: '문제함' }, { id: 'dataset', n: 3, label: '정답 · 시험 문제' },
  { id: 'scorers', n: 4, label: '채점 기준' }, { id: 'fix', n: 5, label: '수정' }, { id: 'evals', n: 6, label: '수정 평가' },
  { id: 'monitor', n: 7, label: '운영 모니터링' },
]

function QualityFrame({ c }: { c: AgentCtx }) {
  const ov = useQuery({ queryKey: ['quality', 'overview', c.id], queryFn: () => api<any>(`/api/quality/agents/${c.id}/overview`), retry: 0 })
  const cat = useQuery({ queryKey: ['quality', 'catalog'], queryFn: () => api<any>('/api/quality/catalog'), staleTime: 3600_000 })
  if (ov.isLoading || cat.isLoading) return <Loading rows={3} />
  if (ov.error) {
    const notPub = !c.data.versions.some((v) => v.status === 'published')
    return notPub
      ? <Card><EmptyState title="게시한 뒤 품질 고리가 시작됩니다" action={<a className="btn" href={`/agents/${c.id}/publish`}>게시 탭으로</a>}>미리보기 대화는 구성 탭에서 바로 해 볼 수 있습니다.</EmptyState></Card>
      : <ErrorState error={ov.error} onRetry={() => ov.refetch()} />
  }
  const st = ov.data.steps || {}
  const sv: Record<string, string> = {
    trace: st.trace ? '기록 중' : '꺼짐', issues: `${Object.values(st.issues || {}).reduce((a: number, b: any) => a + Number(b || 0), 0)}건`,
    dataset: `${st.dataset_rows || 0}문항`, scorers: `${st.scorers || 0}개`, fix: '지침 버전', evals: `${(st.evals || []).length}회`, monitor: st.monitored ? '켜짐' : '꺼짐',
  }
  return (
    <>
      <div className="stepper" style={{ ['--steps' as any]: 7 }}>
        {STEPS.map((s) => (
          <NavLink key={s.id} to={`/agents/${c.id}/quality/${s.id}`} className={({ isActive }) => `stp ${isActive ? 'on' : ''}`}>
            <div className="no">{s.n}</div><div className="nm">{s.label}</div><div className="sv">{sv[s.id]}</div>
          </NavLink>
        ))}
      </div>
      <div className="legacy"><Suspense fallback={<Loading />}><Outlet context={{ agent: ov.data.agent, catalog: cat.data }} /></Suspense></div>
    </>
  )
}

function SkillLoads({ id }: { id: string }) {
  const q = useQuery({ queryKey: ['quality', 'skill-loads', id], queryFn: () => api<any>(`/api/quality/agents/${id}/skill-loads`), retry: 0 })
  if (!q.data || !q.data.traces) return null
  return (
    <Card className="mb16">
      <div className="between"><b>스킬 자동 찾기 — 최근 {q.data.days}일</b><span className="small muted">실행 기록 {q.data.traces}건 중 {q.data.with_auto}건 ({Math.round(q.data.ratio * 100)}%)</span></div>
      {q.data.skills.length === 0 && <div className="small muted mt8">자동으로 찾은 스킬이 없습니다.</div>}
      {q.data.skills.map((s: any) => (
        <div key={s.ref} className="between small mt8"><span>{s.name}</span><span className="row">{s.count}회{s.suggest_pin && <Badge tone="info">고정 스킬로 옮기기 권장</Badge>}</span></div>
      ))}
    </Card>
  )
}

function TraceStep() {
  const { agent } = useOutletContext<any>()
  return <><SkillLoads id={String(agent.id)} /><StepTrace /></>
}

export function QualityTab({ c }: { c: AgentCtx }) {
  return (
    <Routes>
      <Route path="quality" element={<QualityFrame c={c} />}>
        <Route index element={<Navigate to="issues" replace />} />
        <Route path="trace" element={<TraceStep />} />
        <Route path="issues" element={<StepIssues />} />
        <Route path="dataset" element={<StepDataset />} />
        <Route path="scorers" element={<StepScorers />} />
        <Route path="fix" element={<StepFix />} />
        <Route path="evals" element={<StepEvals />} />
        <Route path="evals/:evalId" element={<EvalDetail />} />
        <Route path="compare" element={<Compare />} />
        <Route path="monitor" element={<StepMonitor />} />
      </Route>
    </Routes>
  )
}

// ── 게시 · 사용량 · 신원 · 접근 — 트랙 D 소유 파일로 옮김 (index.ts 는 여기서 가져감) ───────────────────────────────
export { PublishTab } from './PublishTab'
export { ActivityTab } from './ActivityTab'
export { AccessTab } from './AccessTab'

// ── 설정 ───────────────────────────────────────────────────────────────────────────────────
export function SettingsTab({ c }: { c: AgentCtx }) {
  const qc = useQueryClient()
  const a = c.data.agent
  const [f, setF] = useState({ display_name: a.display_name, description: a.description || '' })
  const [mode, setMode] = useState(false)
  const [confirmArchive, setConfirmArchive] = useState(false)
  const meta = useMutation({ mutationFn: () => api(`/api/builder/agents/${a.id}/meta`, { method: 'PUT', json: f }), onSuccess: () => { toast('저장했습니다'); qc.invalidateQueries({ queryKey: ['builder'] }) } })
  const archive = useMutation({ mutationFn: () => api(`/api/builder/agents/${a.id}/archive`, { method: 'POST' }), onSuccess: () => { toast('보관했습니다'); setConfirmArchive(false); qc.invalidateQueries({ queryKey: ['builder'] }) } })
  const dedicated = useMutation({ mutationFn: () => api(`/api/runtime/dedicated-requests`, { method: 'POST', json: { agent_id: a.id, reason: '사용량이 늘어 전용 실행 서버가 필요합니다' } }), onSuccess: () => toast('전용 실행 서버를 요청했습니다') })
  return (
    <div className="grid g2" style={{ alignItems: 'start' }}>
      <Card>
        <h3>허브 카드</h3>
        <Field label="표시 이름"><input className="input" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} /></Field>
        <Field label="한 줄 소개" hint="허브 카드와 소개 탭에 보입니다"><textarea className="textarea" rows={3} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        <Button variant="primary" disabled={meta.isPending || !f.display_name.trim()} onClick={() => meta.mutate()}>저장</Button>
        <ErrorState error={meta.error} />
      </Card>
      <div className="stack">
        <Card>
          <h3>작성 방식 바꾸기</h3>
          <div className="sub">코드로 내보내기 · 스킬로 추출 · 실행 위치 바꾸기. 어느 방식이든 허브 · 권한 · 평가가 같게 적용됩니다.</div>
          <Button className="mt12" onClick={() => setMode(true)}>다른 방식으로 바꾸기</Button>
          <a className="btn ghost mt12" href={`/skills/new?from_agent=${a.id}`}>지침에서 스킬 추출</a>
        </Card>
        <Card>
          <h3>실행 위치</h3>
          <div className="sub">지금은 공용 실행 서버에서 돕니다. 사용량이 많으면 전용 실행 서버를 요청하세요(플랫폼 관리자가 처리).</div>
          <Button className="mt12" disabled={dedicated.isPending} onClick={() => dedicated.mutate()}>전용 실행 서버 요청</Button>
          <ErrorState error={dedicated.error} />
        </Card>
        <Card>
          <h3>보관</h3>
          <div className="sub">허브에서 내립니다. 버전 · 실행 기록 · 대화는 감사용으로 남습니다.</div>
          <Button className="mt12" variant="danger" onClick={() => setConfirmArchive(true)}>보관하기</Button>
        </Card>
        <Details rows={[['에이전트 ID', a.id], ['이름', a.name], ['실험', a.experiment_id || '—'], ['템플릿', a.template_id || '—']]} />
      </div>
      {mode && <Suspense fallback={null}><div className="legacy"><ChangeModeDialog agent={a} onClose={() => setMode(false)} /></div></Suspense>}
      {confirmArchive && <Modal title="보관할까요?" onClose={() => setConfirmArchive(false)} footer={<>
        <Button variant="ghost" onClick={() => setConfirmArchive(false)}>취소</Button>
        <Button variant="danger" disabled={archive.isPending} onClick={() => archive.mutate()}>보관</Button></>}>
        <div className="small">허브에서 바로 사라집니다. 필요하면 다시 게시할 수 있습니다.</div><ErrorState error={archive.error} /></Modal>}
    </div>
  )
}
