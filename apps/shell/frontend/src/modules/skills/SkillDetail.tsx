import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, ProblemAlert, Skeleton, fmtTime } from '../../shared/ui'
import { SkillEditor, ValidationPanel, useValidation } from './SkillEditor'
import { SkillStatus } from './SkillsLibrary'
import { EMPTY_FIELDS, RISK_LABEL, lifecycleStep, pct, versionActions, type Risk, type SkillFields, type TestCase } from './util'

const STEPS = ['초안', '버전 확정', '시험', '인증', '게시']
type Tab = 'edit' | 'versions' | 'tests' | 'usage'

export function SkillDetail() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const [tab, setTab] = useState<Tab>('edit')
  const d = useQuery({
    queryKey: ['skills', 'detail', id],
    queryFn: () => api<any>(`/api/skills/${id}`),
    refetchInterval: (q) => {
      const data = q.state.data as any
      const busy = data?.versions?.some((v: any) => v.status === 'publishing') || data?.tests?.some((t: any) => ['queued', 'running'].includes(t.status))
      return busy ? 4000 : false
    },
  })
  const refresh = () => qc.invalidateQueries({ queryKey: ['skills'] })
  if (d.isLoading) return <Skeleton />
  if (d.error || !d.data) return <ProblemAlert error={d.error || new Error('스킬을 찾지 못했습니다')} />
  const { skill, versions } = d.data
  const step = lifecycleStep(versions)
  return (
    <>
      <div className="crumb"><Link to="/skills">스킬</Link> › {skill.name}</div>
      <div className="row between">
        <h1>{skill.name}</h1>
        <div className="row">
          <SkillStatus value={skill.status} />
          <span className="badge info">{RISK_LABEL[skill.risk as Risk]}</span>
          {skill.published_version && <span className="badge ok">게시 v{skill.published_version}</span>}
        </div>
      </div>
      <p className="lead">{skill.description}</p>
      <div className="small muted" style={{ marginTop: -10, marginBottom: 12 }}>
        {skill.scope === 'standard' ? '표준 스킬' : `과제 ${skill.project_key}`} · <span className="mono">{skill.uc_name}</span> · 오너 {skill.owner_group}
        {' · '}<a href={d.data.links.uc} target="_blank" rel="noreferrer">원본 위치 열기</a>
      </div>
      <div className="steps">
        {STEPS.map((s, i) => <div key={s} className={`step ${i < step ? 'done' : i === step ? 'on' : ''}`}>{i + 1}. {s}</div>)}
      </div>
      <div className="row" style={{ marginBottom: 14 }}>
        {([['edit', '편집'], ['versions', `버전 (${versions.length})`], ['tests', `시험 (${d.data.tests.length})`], ['usage', `사용처 (${d.data.usage.length})`]] as [Tab, string][]).map(([k, l]) => (
          <button key={k} className={`btn small ${tab === k ? 'dark' : ''}`} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      {tab === 'edit' && <EditTab data={d.data} onSaved={refresh} goVersions={() => setTab('versions')} />}
      {tab === 'versions' && <VersionsTab data={d.data} onChange={refresh} goTests={() => setTab('tests')} />}
      {tab === 'tests' && <TestsTab data={d.data} onChange={refresh} />}
      {tab === 'usage' && <UsageTab data={d.data} />}
    </>
  )
}

function EditTab({ data, onSaved, goVersions }: { data: any; onSaved: () => void; goVersions: () => void }) {
  const draft = data.draft || {}
  const initial: SkillFields = { ...EMPTY_FIELDS, ...draft, name: data.skill.name, files: draft.files || {}, requires_tools: draft.requires_tools || [] }
  const [f, setF] = useState<SkillFields>(initial)
  useEffect(() => setF(initial), [data.skill.updated_at]) // eslint-disable-line react-hooks/exhaustive-deps
  const v = useValidation(f, data.skill.project_key)
  const save = useMutation({
    mutationFn: () => api<any>(`/api/skills/${data.skill.id}/draft`, {
      method: 'PUT', json: { description: f.description, body: f.body, risk: f.risk, requires_tools: f.requires_tools, files: f.files, test_cases: draft.test_cases || [] },
    }),
    onSuccess: onSaved,
  })
  const freeze = useMutation({
    mutationFn: async () => {
      await save.mutateAsync()
      return api<any>(`/api/skills/${data.skill.id}/versions`, { method: 'POST' })
    },
    onSuccess: () => { onSaved(); goVersions() },
  })
  if (!data.can_edit) {
    return <div className="card"><pre className="small" style={{ whiteSpace: 'pre-wrap' }}>{draft.body}</pre></div>
  }
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) 300px', gap: 16, alignItems: 'start' }}>
      <div className="card"><SkillEditor value={f} onChange={setF} nameLocked validation={v.data} projectKey={data.skill.project_key} /></div>
      <div className="vpanel stack">
        <ValidationPanel v={v.data} loading={v.isFetching} />
        <ProblemAlert error={save.error || freeze.error} />
        <button className="btn" disabled={save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : '초안 저장'}</button>
        <button className="btn primary" disabled={!v.data?.ok || freeze.isPending} onClick={() => freeze.mutate()}>{freeze.isPending ? '확정 중…' : '이 내용으로 버전 확정'}</button>
        <span className="small muted">버전은 확정하면 바뀌지 않습니다. 같은 내용이면 기존 버전을 그대로 씁니다.</span>
      </div>
    </div>
  )
}

function VersionsTab({ data, onChange, goTests }: { data: any; onChange: () => void; goTests: () => void }) {
  const sid = data.skill.id
  const [mcp, setMcp] = useState<any>(null)
  const review = useMutation({
    mutationFn: (vid: string) => api<any>(`/api/skills/${sid}/versions/${vid}/review`, { method: 'POST', json: {} }),
    onSuccess: onChange,
  })
  const publish = useMutation({
    mutationFn: (vid: string) => api<any>(`/api/skills/${sid}/versions/${vid}/publish`, { method: 'POST' }),
    onSuccess: onChange,
  })
  const check = useMutation({ mutationFn: () => api<any>(`/api/skills/${sid}/mcp-check`), onSuccess: setMcp })
  if (!data.versions.length) return <EmptyState title="확정한 버전이 없습니다"><p>편집 탭에서 "버전 확정"을 누르세요.</p></EmptyState>
  const reviewsOf = (vid: string) => data.reviews.filter((r: any) => r.subject_id === vid)
  return (
    <div className="stack">
      <ProblemAlert error={review.error || publish.error || check.error} />
      <table className="t">
        <thead><tr><th>버전</th><th>상태</th><th>위험도</th><th>시험</th><th>인증</th><th>게시</th><th>다음 할 일</th></tr></thead>
        <tbody>{data.versions.map((v: any) => {
          const acts = versionActions(v, data.can_edit)
          const pub = v.publish_result || {}
          return (
            <tr key={v.id}>
              <td><b>v{v.semver}</b><div className="small muted">{fmtTime(v.created_at)} · {v.created_by}</div></td>
              <td><SkillStatus value={v.status} />{v.status === 'publishing' && <div className="progress" style={{ marginTop: 6 }}><div /></div>}</td>
              <td>{RISK_LABEL[v.risk as Risk]}</td>
              <td className="small">{v.test_summary ? <>정확도 {pct(v.test_summary.trigger_accuracy)}<br />스킬 효과 {v.test_summary.with_skill_wins}/{(v.test_summary.with_skill_wins || 0) + (v.test_summary.without_skill_wins || 0) + (v.test_summary.ties || 0)}</> : '—'}</td>
              <td className="small">
                {v.certified_by ? <>{v.certified_by}<br />{fmtTime(v.certified_at)}</> : '—'}
                {reviewsOf(v.id).map((r: any) => (
                  <div key={r.id} className="muted">{r.decision ? `${r.decision === 'approved' ? '승인' : '반려'} · ${r.decided_by}${r.comment ? ` — ${r.comment}` : ''}` : `${r.approver_group} 승인 대기`}</div>
                ))}
              </td>
              <td className="small">
                {v.published_at ? fmtTime(v.published_at) : '—'}
                {pub.uc_name && <div className="muted">{pub.mcp_visible ? '에이전트에서 보임' : '목록 확인 필요'}</div>}
                {v.status === 'failed' && pub.error && <div style={{ color: 'var(--err)' }}>{String(pub.error).slice(0, 200)}</div>}
              </td>
              <td>
                <div className="row">
                  {acts.includes('test') && <button className="btn small" onClick={goTests}>시험</button>}
                  {acts.includes('review') && <button className="btn small primary" disabled={review.isPending} onClick={() => review.mutate(v.id)}>{v.risk === 'read' ? '인증' : '인증 요청'}</button>}
                  {acts.includes('publish') && <button className="btn small primary" disabled={publish.isPending} onClick={() => publish.mutate(v.id)}>{v.status === 'published' ? '다시 게시' : '게시'}</button>}
                  {acts.includes('mcp_check') && <button className="btn small" disabled={check.isPending} onClick={() => check.mutate()}>에이전트에서 보이는지 확인</button>}
                </div>
                {v.status === 'draft' && !v.test_summary && <span className="small muted">시험을 한 번 돌리면 인증할 수 있습니다</span>}
                {v.status === 'in_review' && <span className="small muted">과제 오너가 승인하면 게시할 수 있습니다</span>}
              </td>
            </tr>
          )
        })}</tbody>
      </table>
      {review.data?.status === 'in_review' && <div className="alert info">인증 요청을 보냈습니다 — {review.data.approver_group} 구성원이 승인합니다.</div>}
      {mcp && (
        <div className={`alert ${mcp.visible ? 'ok' : 'warn'}`}>
          {mcp.visible ? '에이전트가 내 권한으로 이 스킬을 불러올 수 있습니다.' : `아직 보이지 않습니다${mcp.error ? ` — ${mcp.error}` : ''}`}
          {mcp.read_tools?.length > 0 && <div className="small">읽기 도구: {mcp.read_tools.join(', ')}</div>}
        </div>
      )}
      <div className="card small muted">
        조회 스킬은 시험을 통과하면 만든 사람이 인증합니다. 변경 · 사외 전송 스킬은 과제 오너(표준 스킬은 플랫폼 관리자)의 승인이 필요하고,
        직접 만든 버전은 다른 오너가 승인합니다. 게시하면 원본 저장소에 올리고, 과제 사용자 그룹에 읽기 권한을 준 뒤 에이전트 목록에 보이는지 확인합니다.
      </div>
    </div>
  )
}

function TestsTab({ data, onChange }: { data: any; onChange: () => void }) {
  const sid = data.skill.id
  const [cases, setCases] = useState<TestCase[]>(data.draft?.test_cases?.length ? data.draft.test_cases : [{ question: '', should_trigger: true }])
  const [vid, setVid] = useState<string>(data.versions[0]?.id || '')
  const [repeats, setRepeats] = useState(1)
  const [open, setOpen] = useState<string | null>(data.tests[0]?.id || null)
  const run = useMutation({
    mutationFn: () => api<any>(`/api/skills/${sid}/versions/${vid}/tests`, { method: 'POST', json: { cases: cases.filter((c) => c.question.trim()), repeats } }),
    onSuccess: (r) => { setOpen(r.test_id); onChange() },
  })
  const test = data.tests.find((t: any) => t.id === open)
  if (!data.versions.length) return <EmptyState title="시험할 버전이 없습니다"><p>편집 탭에서 버전을 먼저 확정하세요.</p></EmptyState>
  const set = (i: number, patch: Partial<TestCase>) => setCases(cases.map((c, n) => (n === i ? { ...c, ...patch } : c)))
  return (
    <div className="stack">
      <div className="card stack">
        <b>시험 질문</b>
        <span className="small muted">각 질문을 에이전트와 같은 방식(스킬 목록 + 불러오기 도구)으로 과제 모델에 던져, 이 스킬을 부르는지 봅니다.
          "부름" 질문은 스킬을 붙였을 때와 뗐을 때의 답을 비교해 어느 쪽이 스킬의 요령을 더 잘 따르는지도 평가합니다.</span>
        {cases.map((c, i) => (
          <div key={i} className="row">
            <select className="in" value={c.should_trigger ? 'y' : 'n'} onChange={(e) => set(i, { should_trigger: e.target.value === 'y' })}>
              <option value="y">불러야 함</option><option value="n">부르면 안 됨</option>
            </select>
            <input style={{ flex: 1 }} value={c.question} onChange={(e) => set(i, { question: e.target.value })} placeholder="질문" />
            <button className="btn small ghost" onClick={() => setCases(cases.filter((_, n) => n !== i))}>삭제</button>
          </div>
        ))}
        <div className="row">
          <button className="btn small" onClick={() => setCases([...cases, { question: '', should_trigger: true }])}>질문 추가</button>
          <span className="spacer" style={{ flex: 1 }} />
          <select className="in" value={vid} onChange={(e) => setVid(e.target.value)}>
            {data.versions.map((v: any) => <option key={v.id} value={v.id}>v{v.semver}</option>)}
          </select>
          <select className="in" value={repeats} onChange={(e) => setRepeats(Number(e.target.value))}>
            {[1, 2, 3].map((n) => <option key={n} value={n}>{n}회 반복</option>)}
          </select>
          <button className="btn primary" disabled={!data.can_edit || run.isPending || !cases.some((c) => c.question.trim())} onClick={() => run.mutate()}>시험 실행</button>
        </div>
        <ProblemAlert error={run.error} />
      </div>
      {data.tests.length > 0 && (
        <table className="t">
          <thead><tr><th>시작</th><th>상태</th><th>호출 정확도</th><th>불러야 할 때</th><th>부르면 안 될 때</th><th>스킬 효과</th><th /></tr></thead>
          <tbody>{data.tests.map((t: any) => {
            const s = t.result?.summary || {}
            return (
              <tr key={t.id}>
                <td className="small">{fmtTime(t.created_at)}<div className="muted">{t.created_by}</div></td>
                <td>{t.status === 'succeeded' ? <span className={`badge ${s.passed ? 'ok' : 'err'}`}>{s.passed ? '통과' : '기준 미달'}</span>
                  : <span className={`badge ${t.status === 'failed' ? 'err' : 'warn'}`}>{t.status === 'failed' ? '실패' : t.status === 'running' ? '실행 중' : '대기'}</span>}
                  {['queued', 'running'].includes(t.status) && <div className="progress" style={{ marginTop: 6 }}><div /></div>}</td>
                <td>{pct(s.trigger_accuracy)}</td>
                <td className="small">{s.should_trigger_total != null ? `${s.should_trigger_hit}/${s.should_trigger_total} 부름` : '—'}</td>
                <td className="small">{s.should_not_trigger_total != null ? `${s.should_not_trigger_false}/${s.should_not_trigger_total} 잘못 부름` : '—'}</td>
                <td className="small">{s.with_skill_wins != null ? `있을 때 ${s.with_skill_wins} · 없을 때 ${s.without_skill_wins} · 비김 ${s.ties}` : '—'}</td>
                <td><button className="btn small" onClick={() => setOpen(t.id)}>보기</button></td>
              </tr>
            )
          })}</tbody>
        </table>
      )}
      {test && test.status === 'failed' && <div className="alert err">{test.result?.error || '시험이 실패했습니다'}</div>}
      {test?.result?.rows && (
        <div className="card stack">
          <b>질문별 결과</b>
          {test.result.rows.map((r: any, i: number) => {
            const ok = r.triggered === r.should_trigger && !r.error
            return (
              <div key={i} className="stack" style={{ borderBottom: '1px solid var(--line)', paddingBottom: 8 }}>
                <div className="row">
                  <span className={`badge ${ok ? 'ok' : 'err'}`}>{ok ? '맞음' : '틀림'}</span>
                  <span className="badge info">{r.should_trigger ? '불러야 함' : '부르면 안 됨'}</span>
                  <span>{r.question}</span>
                  <span className="small muted">→ {r.called?.length ? `불러온 스킬: ${r.called.join(', ')}` : '스킬 안 부름'}</span>
                </div>
                {r.error && <span className="small" style={{ color: 'var(--err)' }}>{r.error}</span>}
                {r.quality && (
                  <details className="adv">
                    <summary>스킬 효과: {r.quality.winner === 'with' ? '스킬이 있을 때 더 나음' : r.quality.winner === 'without' ? '스킬이 없을 때 더 나음' : '차이 없음'} — {r.quality.reason}</summary>
                    <div className="grid cols-2" style={{ marginTop: 8 }}>
                      <div><b className="small">스킬 있음</b><div className="msg bot small">{r.quality.with_answer}</div></div>
                      <div><b className="small">스킬 없음</b><div className="msg bot small">{r.quality.without_answer}</div></div>
                    </div>
                  </details>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

function UsageTab({ data }: { data: any }) {
  const origin = data.draft?.origin
  return (
    <div className="stack">
      {origin?.kind === 'agent_instructions' && (
        <div className="card stack">
          <b>지시문에서 추출한 스킬</b>
          <span className="small muted">에이전트 {origin.agent_name} 의 지시문에서 옮겼습니다. 게시한 뒤 그 에이전트에 이 스킬을 붙이고, 지시문은 아래처럼 줄이는 것을 제안합니다.</span>
          {origin.remaining_instructions && <textarea readOnly style={{ minHeight: 90, fontSize: 12.5 }} value={origin.remaining_instructions} />}
          <div className="row"><Link className="btn small primary" to={origin.builder_url}>빌더에서 적용하기</Link></div>
        </div>
      )}
      <div className="card row between">
        <span className="small">게시된 스킬은 빌더의 에이전트 편집 화면 ③ 스킬에서 고르면 붙습니다. 에이전트를 다시 게시하면 대화에 쓰입니다.</span>
        <Link className="btn small" to="/build">빌더로 가기</Link>
      </div>
      {!data.usage.length ? <EmptyState title="아직 이 스킬을 쓰는 에이전트가 없습니다" /> : (
        <table className="t">
          <thead><tr><th>에이전트</th><th>과제</th><th>초안에 붙음</th><th>게시된 버전</th></tr></thead>
          <tbody>{data.usage.map((u: any) => (
            <tr key={u.agent_id}>
              <td><Link to={`/build/agents/${u.agent_id}/spec`}>{u.display_name || u.name || u.agent_id}</Link></td>
              <td>{u.project_key || '—'}</td><td>{u.in_draft ? '예' : '—'}</td>
              <td>{u.published_versions?.length ? u.published_versions.map((v: string) => `v${v}`).join(', ') : '—'}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </div>
  )
}
