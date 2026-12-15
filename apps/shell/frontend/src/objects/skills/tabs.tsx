// 스킬 상세 탭 — 내용 · 시험 · 인증 · 버전 · 사용처 (spec 4.4). API = skills 모듈 그대로.
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import {
  Badge, Button, Card, Details, EmptyState, ErrorState, Note, Pagination, fmtTime, paginate, toast, usePageParams,
} from '../../shared/kit'
import type { TabDef } from '../define'
import { EMPTY, SkillEditor, ValidationCard, useValidation, type SkillFields } from './Editor'
import { RISK_HINT, RISK_LABEL, RISK_TONE, pct, section, type Risk } from './logic'
import type { SkillCtx } from './SkillDetail'
import { SkillStatusBadge } from './SkillsList'
import { AgentAttachModal } from '../connections/AgentAttach'
import { MetricsTab, TryTab } from './E2Tabs'
import '../connections/e.css'

interface TestCase { question: string; should_trigger: boolean }

function ContentTab({ ctx }: { ctx: SkillCtx }) {
  const nav = useNavigate()
  const { data } = ctx
  const draft = data.draft || {}
  const initial: SkillFields = { ...EMPTY, ...draft, name: data.skill.name, files: draft.files || {}, requires_tools: draft.requires_tools || [] }
  const [f, setF] = useState<SkillFields>(initial)
  const [savedAt, setSavedAt] = useState<string | null>(null)
  const [ask, setAsk] = useState('')
  useEffect(() => setF(initial), [data.skill.updated_at]) // eslint-disable-line react-hooks/exhaustive-deps
  const v = useValidation(f, data.skill.project_key)
  const canEdit = !!data.can_edit && !ctx.standard
  const save = useMutation({
    mutationFn: (fields: SkillFields) => api<any>(`/api/skills/${data.skill.id}/draft`, {
      method: 'PUT', json: { description: fields.description, body: fields.body, risk: fields.risk, requires_tools: fields.requires_tools,
        files: fields.files, test_cases: draft.test_cases || [] } }),
    onSuccess: () => setSavedAt(new Date().toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })),
  })
  // auto save: 2 s after the last change, only when something changed and the required fields are filled
  useEffect(() => {
    if (!canEdit || JSON.stringify(f) === JSON.stringify(initial) || !f.description.trim() || !f.body.trim()) return
    const t = setTimeout(() => save.mutate(f), 2000)
    return () => clearTimeout(t)
  }, [f]) // eslint-disable-line react-hooks/exhaustive-deps
  const freeze = useMutation({
    mutationFn: async () => { await save.mutateAsync(f); return api<any>(`/api/skills/${data.skill.id}/versions`, { method: 'POST' }) },
    onSuccess: () => { toast('버전을 확정했습니다 — 이제 시험할 수 있습니다'); ctx.refresh() },
  })
  const fix = useMutation({
    mutationFn: () => api<any>('/api/skills/ai-draft', { method: 'POST', json: {
      project_key: data.skill.project_key, messages: [{ role: 'user', content: ask }], current: f } }),
    onSuccess: (r) => { const d = r.draft; setF({ ...f, description: d.description, body: d.body, risk: d.risk, requires_tools: d.requires_tools }); setAsk(''); toast('AI 가 고친 내용을 넣었습니다 — 확인 후 저장됩니다') },
  })
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1fr) 300px', alignItems: 'start' }}>
      <div className="stack">
        <div className="between xsmall muted">
          <span>{ctx.standard ? '표준 스킬 — 읽기 전용 (고치려면 복제해 새 스킬로)' : canEdit ? '초안 · 바꾸면 자동 저장' : '읽기 전용 — 과제 개발자 이상만 고칩니다'}</span>
          <span>{save.isPending ? '저장 중…' : savedAt ? `자동 저장됨 ${savedAt}` : ''}</span>
        </div>
        <SkillEditor value={f} onChange={setF} nameLocked validation={v.data} projectKey={data.skill.project_key} readOnly={!canEdit} />
      </div>
      <div className="stack">
        <ValidationCard v={v.data || data.validation} loading={v.isFetching} />
        {canEdit && data.skill.project_key && (
          <Card>
            <b className="strong">AI 도움</b>
            <textarea className="textarea mt8" style={{ minHeight: 80 }} value={ask} onChange={(e) => setAsk(e.target.value)}
              placeholder="예: 예외 조항을 먼저 확인하는 단계를 넣어 줘" />
            <Button size="sm" className="mt8" disabled={!ask.trim() || fix.isPending} onClick={() => fix.mutate()}>{fix.isPending ? '고치는 중… (10~40초)' : '고쳐 쓰기'}</Button>
            {fix.error && <ErrorState error={fix.error} compact />}
          </Card>
        )}
        {canEdit && (
          <Card>
            <b className="strong">버전 확정</b>
            <p className="xsmall muted">확정한 버전은 바뀌지 않습니다. 같은 내용이면 기존 버전을 그대로 씁니다.</p>
            <Button variant="primary" block disabled={!(v.data?.ok ?? data.validation?.ok) || freeze.isPending} onClick={() => freeze.mutate()}>
              {freeze.isPending ? '확정 중…' : '이 내용으로 버전 확정'}</Button>
            {(save.error || freeze.error) && <ErrorState error={save.error || freeze.error} compact />}
          </Card>
        )}
        {ctx.standard && <Button onClick={() => nav(`/skills/new?start=clone&from=${encodeURIComponent(data.skill.name)}`)}>복제해 새 스킬 만들기</Button>}
      </div>
    </div>
  )
}

function TestTab({ ctx }: { ctx: SkillCtx }) {
  const nav = useNavigate()
  const { data } = ctx
  const sid = data.skill.id
  const [cases, setCases] = useState<TestCase[]>(data.draft?.test_cases?.length ? data.draft.test_cases : [])
  const [vid, setVid] = useState<string>(data.versions[0]?.id || '')
  const [repeats, setRepeats] = useState(1)
  const [open, setOpen] = useState<string | null>(data.tests[0]?.id || null)
  const run = useMutation({
    mutationFn: () => api<any>(`/api/skills/${sid}/versions/${vid}/tests`, { method: 'POST', json: { cases: cases.filter((c) => c.question.trim()), repeats } }),
    onSuccess: (r) => { setOpen(r.test_id); ctx.refresh(); toast('시험을 시작했습니다 — 보통 1~3분 걸립니다') },
  })
  if (ctx.standard) return <EmptyState title="표준 스킬의 시험 결과는 플랫폼 담당이 관리합니다">복제해 새 스킬로 만들면 직접 시험할 수 있습니다.</EmptyState>
  if (!data.versions.length) return <EmptyState title="시험할 버전이 없습니다" action={<Button onClick={() => nav(`${ctx.base}/settings`)}>내용 편집 탭에서 버전 확정</Button>} />
  const test = data.tests.find((t: any) => t.id === open)
  const set = (i: number, patch: Partial<TestCase>) => setCases(cases.map((c, n) => (n === i ? { ...c, ...patch } : c)))
  return (
    <div className="stack">
      <Card>
        <div className="between"><b className="strong">시험 질문</b><span className="xsmall muted">불러야 할 질문 · 부르지 말아야 할 질문을 섞으세요</span></div>
        <p className="xsmall muted">에이전트와 같은 방식(스킬 목록 + 불러오기 도구)으로 과제 모델에 물어 이 스킬을 부르는지 봅니다. "불러야 함" 질문은 스킬이 있을 때와 없을 때 답을 비교합니다.</p>
        {!cases.length && <div className="small muted mb8">아직 질문이 없습니다. 아래에서 더하세요.</div>}
        {cases.map((c, i) => (
          <div key={i} className="row nowrap mb8">
            <select className="select" style={{ width: 150 }} value={c.should_trigger ? 'y' : 'n'} onChange={(e) => set(i, { should_trigger: e.target.value === 'y' })}>
              <option value="y">불러야 함</option><option value="n">부르면 안 됨</option>
            </select>
            <input className="input" value={c.question} onChange={(e) => set(i, { question: e.target.value })} placeholder="예: 3호기 프레스 소음이 커졌는데 점검 순서 알려 줘" />
            <Button size="sm" variant="ghost" onClick={() => setCases(cases.filter((_, n) => n !== i))}>빼기</Button>
          </div>
        ))}
        <div className="row">
          <Button size="sm" onClick={() => setCases([...cases, { question: '', should_trigger: true }])}>질문 더하기</Button>
          <span className="grow" />
          <select className="select" style={{ width: 120 }} value={vid} onChange={(e) => setVid(e.target.value)} aria-label="버전">
            {data.versions.map((v: any) => <option key={v.id} value={v.id}>v{v.semver}</option>)}
          </select>
          <select className="select" style={{ width: 120 }} value={repeats} onChange={(e) => setRepeats(Number(e.target.value))} aria-label="반복">
            {[1, 2, 3].map((n) => <option key={n} value={n}>{n}회 반복</option>)}
          </select>
          <Button variant="primary" disabled={!data.can_edit || run.isPending || !cases.some((c) => c.question.trim())} onClick={() => run.mutate()}>시험 실행</Button>
        </div>
        {run.error && <ErrorState error={run.error} />}
      </Card>
      {!!data.tests.length && (
        <Card pad={false}>
          <table className="tbl">
            <thead><tr><th>시작</th><th>결과</th><th>부를지 판정</th><th>불러야 할 때</th><th>부르면 안 될 때</th><th>스킬 효과</th><th /></tr></thead>
            <tbody>{data.tests.map((t: any) => {
              const s = t.result?.summary || {}
              return (
                <tr key={t.id} className="click" onClick={() => setOpen(t.id)}>
                  <td className="small">{fmtTime(t.created_at)}</td>
                  <td>{t.status === 'succeeded' ? <Badge tone={s.passed ? 'ok' : 'err'}>{s.passed ? '통과' : '기준 미달'}</Badge> : <SkillStatusBadge value={t.status === 'failed' ? 'failed' : 'publishing'} />}</td>
                  <td>{pct(s.trigger_accuracy)}</td>
                  <td className="small">{s.should_trigger_total != null ? `${s.should_trigger_hit}/${s.should_trigger_total} 부름` : '—'}</td>
                  <td className="small">{s.should_not_trigger_total != null ? `${s.should_not_trigger_false}/${s.should_not_trigger_total} 잘못 부름` : '—'}</td>
                  <td className="small">{s.with_skill_wins != null ? `있을 때 ${s.with_skill_wins} · 없을 때 ${s.without_skill_wins} · 비김 ${s.ties}` : '—'}</td>
                  <td><Button size="xs" variant="ghost">보기</Button></td>
                </tr>
              )
            })}</tbody>
          </table>
        </Card>
      )}
      {test?.status === 'failed' && <Note tone="err">{test.result?.error || '시험이 끝나지 못했습니다 — 다시 실행하세요'}</Note>}
      {test?.result?.rows && (
        <Card>
          <b className="strong">질문별 결과</b>
          {test.result.rows.map((r: any, i: number) => {
            const ok = r.triggered === r.should_trigger && !r.error
            return (
              <div key={i} className="stack tight" style={{ borderBottom: '1px solid var(--c-line-soft)', padding: '10px 0' }}>
                <div className="row"><Badge tone={ok ? 'ok' : 'err'}>{ok ? '맞음' : '틀림'}</Badge><Badge tone="outline">{r.should_trigger ? '불러야 함' : '부르면 안 됨'}</Badge>
                  <span className="small">{r.question}</span><span className="xsmall muted">→ {r.called?.length ? `불러온 스킬: ${r.called.join(', ')}` : '스킬 안 부름'}</span></div>
                {r.error && <span className="xsmall" style={{ color: 'var(--c-err)' }}>{r.error}</span>}
                {r.quality && (
                  <Details title={`스킬 효과: ${r.quality.winner === 'with' ? '스킬이 있을 때 더 나음' : r.quality.winner === 'without' ? '스킬이 없을 때 더 나음' : '차이 없음'}`} open={false}>
                    <div className="grid g2"><div><b className="xsmall">스킬 있음</b><div className="pre xsmall">{r.quality.with_answer}</div></div>
                      <div><b className="xsmall">스킬 없음</b><div className="pre xsmall">{r.quality.without_answer}</div></div></div>
                    <div className="xsmall muted mt8">{r.quality.reason}</div>
                  </Details>
                )}
              </div>
            )
          })}
        </Card>
      )}
    </div>
  )
}

function ReviewTab({ ctx }: { ctx: SkillCtx }) {
  const { data } = ctx
  const [comment, setComment] = useState('')
  const review = useMutation({
    mutationFn: (vid: string) => api<any>(`/api/skills/${data.skill.id}/versions/${vid}/review`, { method: 'POST', json: {} }),
    onSuccess: (r) => { toast(r.status === 'in_review' ? `인증 요청을 보냈습니다 — ${r.approver_group} 이 결정합니다` : '인증했습니다'); ctx.refresh() },
  })
  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: string }) => api(`/api/skills/reviews/${id}/decide`, { method: 'POST', json: { decision, comment: comment || null } }),
    onSuccess: () => { toast('결정을 남겼습니다'); setComment(''); ctx.refresh() },
  })
  if (ctx.standard) return <Note tone="info">표준 스킬은 플랫폼 관리자가 인증해 게시합니다. 이 스킬은 인증된 상태입니다.</Note>
  const v = data.versions[0]
  const risk = (v?.risk || data.skill.risk) as Risk
  const pending = (data.reviews || []).filter((r: any) => !r.decision)
  return (
    <div className="grid g2" style={{ alignItems: 'start' }}>
      <Card>
        <b className="strong">위험도 판정</b>
        <div className="row mt8"><Badge tone={RISK_TONE[risk]}>{RISK_LABEL[risk]}</Badge></div>
        <p className="small muted mt8">{risk === 'read' ? '조회 스킬은 시험을 통과하면 만든 사람이 바로 인증합니다.'
          : '변경 · 사외 전송 스킬은 과제 오너(표준 스킬은 플랫폼 관리자)가 승인합니다. 직접 만든 버전은 다른 오너가 승인합니다.'}</p>
        {!v && <Note tone="info">버전을 확정하고 시험한 뒤 인증할 수 있습니다.</Note>}
        {v && ['draft', 'rejected'].includes(v.status) && (
          v.test_summary
            ? <Button variant="primary" className="mt8" disabled={!data.can_edit || review.isPending} onClick={() => review.mutate(v.id)}>v{v.semver} {risk === 'read' ? '인증하기' : '인증 요청'}</Button>
            : <Note tone="info">v{v.semver} 은 아직 시험하지 않았습니다 — 호출 시험 탭에서 한 번 돌리세요.</Note>
        )}
        {v && v.status === 'in_review' && <Note tone="warn">v{v.semver} 인증을 기다리는 중입니다.</Note>}
        {v && ['certified', 'published', 'publishing'].includes(v.status) && <Note tone="ok">v{v.semver} 인증됨{v.certified_by ? ` · ${v.certified_by} · ${fmtTime(v.certified_at)}` : ''}</Note>}
        {review.error && <ErrorState error={review.error} />}
      </Card>
      <Card>
        <b className="strong">검토 의견 · 결정 이력</b>
        {!(data.reviews || []).length && <div className="small muted mt8">아직 인증 요청이 없습니다.</div>}
        <div className="stack tight mt8">
          {(data.reviews || []).map((r: any) => {
            const ver = data.versions.find((x: any) => x.id === r.subject_id)
            return (
              <div key={r.id} className="small" style={{ borderBottom: '1px solid var(--c-line-soft)', paddingBottom: 6 }}>
                <b>v{ver?.semver || '?'}</b> · {r.decision ? `${r.decision === 'approved' ? '승인' : '반려'} · ${r.decided_by} · ${fmtTime(r.decided_at)}` : '결정 대기'}
                {r.comment && <div className="muted">“{r.comment}”</div>}
              </div>
            )
          })}
        </div>
        {data.can_approve && !!pending.length && (
          <div className="stack mt12">
            <input className="input" placeholder="의견 (선택)" value={comment} onChange={(e) => setComment(e.target.value)} />
            <div className="row">
              <Button disabled={decide.isPending} onClick={() => decide.mutate({ id: pending[0].id, decision: 'rejected' })}>반려</Button>
              <Button variant="primary" disabled={decide.isPending} onClick={() => decide.mutate({ id: pending[0].id, decision: 'approved' })}>승인</Button>
            </div>
            {decide.error && <ErrorState error={decide.error} />}
          </div>
        )}
      </Card>
    </div>
  )
}

function VersionsTab({ ctx }: { ctx: SkillCtx }) {
  const { data } = ctx
  const sid = data.skill.id
  const [mcp, setMcp] = useState<any>(null)
  const [diff, setDiff] = useState<string | null>(null)
  const publish = useMutation({
    mutationFn: (vid: string) => api<any>(`/api/skills/${sid}/versions/${vid}/publish`, { method: 'POST' }),
    onSuccess: () => { toast('게시를 시작했습니다 — 보통 1~2분 걸립니다'); ctx.refresh() },
  })
  const check = useMutation({ mutationFn: () => api<any>(`/api/skills/${sid}/mcp-check`), onSuccess: setMcp })
  const ver = useQuery({ queryKey: ['skills', 'version', sid, diff], enabled: !!diff, queryFn: () => api<any>(`/api/skills/${sid}/versions/${diff}`) })
  if (ctx.standard) return <Note tone="info">표준 스킬 v{data.skill.version || '—'} · 사내 스킬 저장소에 게시된 버전입니다.</Note>
  if (!data.versions.length) return <EmptyState title="확정한 버전이 없습니다">내용 편집 탭에서 "버전 확정"을 누르세요.</EmptyState>
  return (
    <div className="stack">
      <Card pad={false}>
        <table className="tbl">
          <thead><tr><th>버전</th><th>상태</th><th>위험도</th><th>시험</th><th>게시</th><th /></tr></thead>
          <tbody>{data.versions.map((v: any) => {
            const pub = v.publish_result || {}
            return (
              <tr key={v.id}>
                <td><div className="name">v{v.semver}</div><div className="desc">{fmtTime(v.created_at)} · {v.created_by}</div></td>
                <td><SkillStatusBadge value={v.status} /></td>
                <td><Badge tone={RISK_TONE[v.risk as Risk]}>{RISK_LABEL[v.risk as Risk]}</Badge></td>
                <td className="small">{v.test_summary ? `부를지 판정 ${pct(v.test_summary.trigger_accuracy)}` : '—'}</td>
                <td className="small">{v.published_at ? fmtTime(v.published_at) : '—'}
                  {v.status === 'failed' && pub.error && <div className="xsmall" style={{ color: 'var(--c-err)' }}>게시 실패 — 다시 게시하세요</div>}
                  {pub.uc_name && <div className="xsmall muted">{pub.mcp_visible ? '에이전트에서 보임' : '보이는지 확인 필요'}</div>}</td>
                <td><div className="row nowrap">
                  <Button size="xs" variant="ghost" onClick={() => setDiff(diff === v.id ? null : v.id)}>내용 보기</Button>
                  {data.can_edit && ['certified', 'failed', 'published'].includes(v.status) && (
                    <Button size="xs" disabled={publish.isPending} onClick={() => publish.mutate(v.id)}>{v.status === 'published' ? '다시 게시' : '게시'}</Button>)}
                  {v.status === 'published' && <Button size="xs" variant="ghost" disabled={check.isPending} onClick={() => check.mutate()}>게시 확인</Button>}
                </div></td>
              </tr>
            )
          })}</tbody>
        </table>
      </Card>
      {publish.error && <ErrorState error={publish.error} />}
      {mcp && <Note tone={mcp.visible ? 'ok' : 'warn'}>{mcp.visible ? '에이전트가 내 권한으로 이 스킬을 불러올 수 있습니다.' : '아직 에이전트 목록에 보이지 않습니다 — 게시가 끝난 뒤 다시 확인하세요.'}</Note>}
      {diff && ver.data && (
        <Card>
          <div className="between"><b className="strong">v{ver.data.version?.semver} 내용</b>
            <span className="xsmall muted">지금 초안과 다른 줄 {diffLines(ver.data.version?.content?.body || '', data.draft?.body || '')}개</span></div>
          <pre className="pre xsmall mt8" style={{ fontFamily: 'var(--font-mono)', background: 'var(--c-surface-2)', padding: 12, borderRadius: 8, maxHeight: 360, overflow: 'auto' }}>
            {ver.data.version?.content?.body || ver.data.version?.content?.files?.['SKILL.md'] || ''}</pre>
        </Card>
      )}
      <Details rows={[['UC 이름', data.skill.uc_name], ['오너 그룹', data.skill.owner_group]]} />
    </div>
  )
}

/** Lines that differ between two texts (simple line-set comparison for the version view). */
export function diffLines(a: string, b: string): number {
  const A = a.split('\n'), B = b.split('\n')
  const sa = new Set(A), sb = new Set(B)
  return A.filter((l) => !sb.has(l)).length + B.filter((l) => !sa.has(l)).length
}

function UsageTab({ ctx }: { ctx: SkillCtx }) {
  const nav = useNavigate()
  const { data } = ctx
  const pg = usePageParams(20, 'u')
  const usage: any[] = data.usage || []
  const { rows, total } = paginate(usage, pg.page, pg.size)
  const origin = data.draft?.origin
  const [attach, setAttach] = useState(false)
  return (
    <div className="stack">
      {origin?.kind === 'agent_instructions' && (
        <Note tone="brand" actions={origin.builder_url && <Button size="sm" onClick={() => nav(`/agents/${origin.agent_id}/build`)}>에이전트에서 적용</Button>}>
          에이전트 {origin.agent_name} 의 지시문에서 옮긴 스킬입니다. 게시한 뒤 그 에이전트에 붙이고 지시문을 줄이세요.
        </Note>
      )}
      {!usage.length ? (
        <EmptyState title="아직 이 스킬을 쓰는 에이전트가 없습니다" action={(ctx.standard || data.skill.published_version) && <Button onClick={() => setAttach(true)}>에이전트에 붙이기</Button>}>
          {attach && <AgentAttachModal what={data.skill.title || data.skill.name} skill={data.skill.uc_name || data.skill.ref} project={data.skill.project_key} onClose={() => setAttach(false)} />}
        </EmptyState>
      ) : (
        <>
          <Card pad={false}>
            <table className="tbl">
              <thead><tr><th>에이전트</th><th>과제</th><th>초안에 붙음</th><th>게시된 버전</th></tr></thead>
              <tbody>{rows.map((u: any) => (
                <tr key={u.agent_id} className="click" onClick={() => nav(`/agents/${u.agent_id}/build`)}>
                  <td className="name">{u.display_name || u.name || '이름 없음'}</td><td className="small">{u.project_key || '—'}</td>
                  <td className="small">{u.in_draft ? '예' : '—'}</td>
                  <td className="small">{u.published_versions?.length ? u.published_versions.map((v: string) => `v${v}`).join(', ') : '—'}</td>
                </tr>
              ))}</tbody>
            </table>
          </Card>
          <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />
        </>
      )}
    </div>
  )
}

// ── 개요 · 내용 · 감사 (목업 SK_TABS, T190E) ─────────────────────────────────────────────
function OverviewTab({ ctx }: { ctx: SkillCtx }) {
  const { data } = ctx
  const body: string = data.draft?.body || ''
  const when = section(body, '언제 쓰나', '언제')
  const does = data.skill.description || ''
  const good = section(body, '좋은 답', '좋은 답 기준', '체크리스트', '확인')
  const avoid = section(body, '하지 말 것', '쓰지 않는', '하지 않는')
  const tests: TestCase[] = data.draft?.test_cases || []
  const yes = tests.find((t) => t.should_trigger), no = tests.find((t) => !t.should_trigger)
  const risk = (data.skill.risk || 'read') as Risk
  const v = data.versions?.[0]
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.3fr) minmax(0, 1fr)', gap: 16, alignItems: 'start' }}>
      <Card>
        <h3>언제 쓰나</h3><div className="small pre" style={{ lineHeight: 1.7 }}>{when || does || '—'}</div>
        <h3 style={{ marginTop: 18 }}>하는 일</h3><div className="small" style={{ lineHeight: 1.7 }}>{does || '—'}</div>
        {(yes || no) && <><h3 style={{ marginTop: 18 }}>예시 질문</h3>
          {yes && <div className="small">부르는 질문: {yes.question}</div>}
          {no && <div className="small muted mt4">부르지 않는 질문: {no.question}</div>}</>}
        {good && <><h3 style={{ marginTop: 18 }}>좋은 답 기준</h3><div className="small pre" style={{ lineHeight: 1.7 }}>{good}</div></>}
        {avoid && <><h3 style={{ marginTop: 18 }}>하지 말 것</h3><div className="small pre" style={{ lineHeight: 1.7 }}>{avoid}</div></>}
      </Card>
      <div className="stack">
        <Card>{([['종류', ctx.standard || data.skill.scope === 'standard' ? '표준 스킬' : `과제 스킬 · ${data.skill.project_key || ''}`],
          ['분류', data.skill.category || data.draft?.category || '—'], ['위험도', RISK_LABEL[risk]],
          ['쓰는 도구', (data.draft?.requires_tools || []).join(' · ') || '없음'], ['버전', data.skill.published_version || data.skill.version || v?.semver ? `v${data.skill.published_version || data.skill.version || v?.semver}` : '—'],
          ['시험', ctx.standard ? '플랫폼 담당이 시험 · 인증' : v?.test_summary ? `부를지 판정 ${pct(v.test_summary.trigger_accuracy)}` : '아직 안 함'], ['쓰는 에이전트', `${(data.usage || []).length}개`],
          ['만든 사람', data.skill.created_by || data.skill.owner_group || '—']] as [string, string][]).map(([k, val]) => (
          <div key={k} className="kv-row"><span className="k">{k}</span><span className="v">{val}</span></div>))}</Card>
        <Note tone={risk === 'read' ? 'info' : 'warn'}>{RISK_HINT[risk]}</Note>
        <Details title="연결 방법 (코드로 만든 에이전트)" rows={[
          ['불러오기', `Skills MCP — load_skill("${data.skill.uc_name || data.skill.ref}")`],
          ['주소', `/ai-gateway/skills/?schema=${(data.skill.uc_name || data.skill.ref || '').split('.').slice(0, 2).join('.')}`],
          ['허용 도구', 'load_skill · get_skill_files (스킬을 바꾸는 도구는 줄 수 없음)']]} />
      </div>
    </div>
  )
}

function SkillMdTab({ ctx }: { ctx: SkillCtx }) {
  const nav = useNavigate()
  const { data } = ctx
  const d = data.draft || {}
  const md = `---\nname: ${data.skill.name}\ndescription: ${d.description || data.skill.description || ''}\n---\n\n${d.body || ''}`
  const files = Object.keys(d.files || {})
  return (
    <div className="stack">
      <Card pad={false}>
        <div className="between pad" style={{ paddingBottom: 8 }}><b className="mono small">SKILL.md</b>
          <span className="row" style={{ gap: 6 }}>
            <Button size="xs" onClick={() => { navigator.clipboard?.writeText(md); toast('SKILL.md 를 복사했습니다') }}>복사</Button>
            {!ctx.standard && data.can_edit && <Button size="xs" onClick={() => nav(`${ctx.base}/settings`)}>내용 편집</Button>}
            {ctx.standard && <Button size="xs" onClick={() => nav(`/skills/new?start=clone&from=${encodeURIComponent(data.skill.name)}`)}>복제해 새 스킬</Button>}
          </span></div>
        <div className="sk-md" style={{ margin: '0 14px 14px' }}>{md}</div>
      </Card>
      {!!files.length && <Card><b className="strong">함께 든 파일</b><div className="small mt8">{files.join(' · ')}</div></Card>}
      {data.published && <div className="xsmall muted">지금 게시된 내용(UC Skills) — 설명 · 소유자는 UC 원본 기준, 위 본문은 앱의 버전 사본입니다.</div>}
    </div>
  )
}

function AuditTab({ ctx }: { ctx: SkillCtx }) {
  const rows: any[] = ctx.data.audit || []
  const pg = usePageParams(20, 'a')
  const { rows: part, total } = paginate(rows, pg.page, pg.size)
  if (!rows.length) return <EmptyState title="아직 기록이 없습니다" />
  return (
    <>
      <Card pad={false}><table className="tbl"><thead><tr><th>때</th><th>누가</th><th>무엇을</th></tr></thead>
        <tbody>{part.map((r, i) => <tr key={i}><td className="small">{fmtTime(r.at)}</td><td className="small">{r.actor === 'system:skills' ? '플랫폼 (게시 작업)' : r.actor}</td>
          <td className="small">{r.label}{r.detail?.uc_name ? ` · ${r.detail.uc_name}` : ''}</td></tr>)}</tbody></table></Card>
      <Pagination page={pg.page} size={pg.size} total={total} onPage={pg.setPage} onSize={pg.setSize} />
      <div className="xsmall muted mt8">앱에서 한 일만 보입니다 — Databricks 원본 감사 로그는 관리 › 감사</div>
    </>
  )
}

function VersionsAndReview({ ctx }: { ctx: SkillCtx }) {
  const v = ctx.data.versions?.[0]
  const needs = !ctx.standard && v && (['draft', 'rejected', 'in_review'].includes(v.status) || (ctx.data.reviews || []).some((r: any) => !r.decision))
  return <div className="stack">{needs && <ReviewTab ctx={ctx} />}<VersionsTab ctx={ctx} /></div>
}

const pendingReview = (c: SkillCtx) => (c.data.reviews || []).some((r: any) => !r.decision)

export const SKILL_TABS: TabDef<SkillCtx>[] = [
  { kind: 'skill', id: 'overview', label: '개요', order: 10, render: (c) => <OverviewTab ctx={c} /> },
  { kind: 'skill', id: 'skillmd', label: '내용', order: 20, render: (c) => <SkillMdTab ctx={c} /> },
  { kind: 'skill', id: 'try', label: '바로 시험', order: 25, render: (c) => <TryTab ctx={c} /> },
  { kind: 'skill', id: 'test', label: '호출 시험', order: 30, render: (c) => <TestTab ctx={c} />, count: (c) => c.data.tests?.length || null },
  { kind: 'skill', id: 'uses', label: '쓰는 에이전트', order: 40, render: (c) => <UsageTab ctx={c} />, count: (c) => c.data.usage?.length ?? null },
  { kind: 'skill', id: 'metrics', label: '사용 지표', order: 45, render: (c) => <MetricsTab ctx={c} /> },
  { kind: 'skill', id: 'versions', label: '버전', order: 50, render: (c) => <VersionsAndReview ctx={c} />, count: (c) => c.data.versions?.length || null,
    alert: (c) => pendingReview(c) && !!c.data.can_approve },
  { kind: 'skill', id: 'settings', label: '내용 편집', order: 60, render: (c) => <ContentTab ctx={c} />, visible: (c) => !c.standard },
  { kind: 'skill', id: 'review', label: '인증', order: 65, render: (c) => <ReviewTab ctx={c} />, visible: (c) => pendingReview(c) && !!c.data.can_approve,
    count: (c) => ((c.data.reviews || []).filter((r: any) => !r.decision).length || null) },
  { kind: 'skill', id: 'audit', label: '감사', order: 70, render: (c) => <AuditTab ctx={c} />, count: (c) => c.data.audit?.length || null },
]
