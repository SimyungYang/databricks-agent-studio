// 품질 탭 빈칸 (T190F2) — 가드레일 걸림 · 문제 찾기 예약 · 문서로 시험 문제 · 전문가 검토(라벨링 세션) · 판정 기준 맞추기 · 알림.
// 원본: Unity AI Gateway 가드레일 판정(동적 뷰) · Lakeflow Jobs 일정 · MLflow(합성 평가 · Review App · judge.align) · Databricks SQL 알림.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../../api/client'
import { Badge, Button, Card, ErrorState, Field, Loading, Modal, Note, Toggle, UserPicker, fmtTime, toast, type DirEntry } from '../../../shared/kit'
import { ALERT_ST, alignState, guardCard, pct, reviewName, splitDocs, valText, valTone } from './logic'

const Q = (id: string) => `/api/quality/agents/${id}`
const enc = encodeURIComponent

// ── 요약 카드: 가드레일 걸림 ─────────────────────────────────────────────────────────
export function useGuard(projectKey?: string, agent?: string) {
  return useQuery({
    queryKey: ['quality', 'guard', projectKey, agent], enabled: !!projectKey, retry: 0, staleTime: 120_000,
    queryFn: () => api<any>(`/api/ops/dash/guardrails?days=7&project=${enc(projectKey!)}${agent ? `&agent=${enc(agent)}` : ''}`),
  })
}

export function GuardCard({ q, onClick }: { q: ReturnType<typeof useGuard>; onClick: () => void }) {
  const c = guardCard(q.data, q.error)
  return <Card onClick={onClick}><b>{c.title}</b><div className="small muted mt8">{c.sub}</div></Card>
}

export function GuardModal({ q, onClose }: { q: ReturnType<typeof useGuard>; onClose: () => void }) {
  const d = q.data
  return (
    <Modal title="가드레일 걸림 — 최근 7일" wide onClose={onClose}>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : (
        <div className="stack">
          <div className="small muted">Unity AI Gateway 가 이 과제 모델 서비스 요청을 막거나(막음) 가리거나 바꾼(가림) 기록입니다. 에이전트 태그가 붙은 요청만 에이전트별로 나뉩니다.</div>
          {!d.recent.length ? <Note tone="ok">최근 7일 걸린 요청이 없습니다.</Note> : <>
            <table className="tbl"><thead><tr><th>가드레일</th><th>단계</th><th>판정</th><th>건수</th><th>마지막</th></tr></thead>
              <tbody>{d.by_policy.map((p: any, i: number) => <tr key={i}><td className="name">{p.policy}</td><td className="small">{p.phase === 'pre_call' ? '요청 전' : p.phase === 'post_call' ? '답 뒤' : p.phase}</td>
                <td><Badge tone={p.decision === 'deny' ? 'err' : 'warn'}>{p.decision_label}</Badge></td><td className="small">{p.n}건</td><td className="small muted">{fmtTime(p.last_at)}</td></tr>)}</tbody></table>
            <b className="small">최근 기록</b>
            <table className="tbl"><thead><tr><th>때</th><th>요청한 사람</th><th>모델 서비스</th><th>가드레일</th><th>판정</th></tr></thead>
              <tbody>{d.recent.slice(0, 15).map((e: any, i: number) => <tr key={i}><td className="small muted">{fmtTime(e.event_time)}</td><td className="small">{e.requester}</td>
                <td className="small mono">{(e.service_name || '').split('.').slice(1).join('.')}</td><td className="small">{e.policy}</td><td><Badge tone={e.decision === 'deny' ? 'err' : 'warn'}>{e.decision_label}</Badge></td></tr>)}</tbody></table>
          </>}
          <div className="small muted">원천 {d.source?.origin} · {d.source?.guardrails}</div>
        </div>)}
    </Modal>
  )
}

// ── 2 문제함: 예약 ──────────────────────────────────────────────────────────────────
export function ScheduleModal({ id, nativeLink, onClose }: { id: string; nativeLink?: string | null; onClose: () => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'schedule', id], queryFn: () => api<any>(`${Q(id)}/issues/schedule`) })
  const set = useMutation({ mutationFn: (receive: boolean) => api(`${Q(id)}/issues/schedule`, { method: 'PUT', json: { receive } }),
    onSuccess: (_r, v) => { toast(v ? '정기 실행 결과를 문제함에 받습니다' : '정기 실행 결과를 받지 않습니다 — 직접 찾기는 그대로'); qc.invalidateQueries({ queryKey: ['quality', 'schedule', id] }) } })
  const d = q.data
  return (
    <Modal title="문제 찾기 예약" onClose={onClose}>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : (
        <div className="stack">
          <Field label="앱 규칙 정기 실행" hint="오류 · 느림 · 토큰 급증 · 싫어요 · 운영 채점 실패를 찾아 원인 라벨을 붙임 — 모든 게시 에이전트 공통 일정">
            {d.job ? <div className="small">{d.job.paused ? <Badge tone="warn">멈춤</Badge> : <Badge tone="ok">켜짐</Badge>}{' '}
              {d.job.label || d.job.cron} ({d.job.timezone}) · 최근 {d.job.window_h || 2}시간 기록
              {' · '}<a className="link" href={d.job.url} target="_blank" rel="noreferrer">Lakeflow Jobs 일정 ↗</a></div>
              : <Note tone="warn">정기 실행 작업을 읽지 못했습니다 — {d.job_error || '연결 전'}</Note>}
          </Field>
          {!!d.recent?.length && <table className="tbl"><thead><tr><th>최근 실행</th><th>방식</th><th>결과</th></tr></thead>
            <tbody>{d.recent.slice(0, 4).map((r: any) => <tr key={r.run_id}><td className="small">{r.start_ms ? fmtTime(new Date(r.start_ms).toISOString()) : '—'}</td>
              <td className="small">{r.trigger === 'PERIODIC' ? '예약' : '직접'}</td><td><Badge tone={r.state === 'SUCCESS' ? 'ok' : r.state === 'FAILED' ? 'err' : 'info'}>{r.state === 'SUCCESS' ? '성공' : r.state === 'FAILED' ? '실패' : r.state || '—'}</Badge></td></tr>)}</tbody></table>}
          <div className="between"><div><b className="small">이 에이전트 결과를 문제함에 받기</b><div className="small muted">끄면 정기 실행 결과가 이 문제함에 들어오지 않습니다 (직접 찾기는 그대로)</div></div>
            <Toggle on={!!d.receive} disabled={set.isPending} label="정기 결과 받기" onChange={(v) => set.mutate(v)} /></div>
          <Note>문제 찾기(Issue Detection) 실행 · 예약은 Databricks 실험 › Issues 에서 정합니다 (5~30분 · Genie Code 사용량).
            {nativeLink && <> <a className="link" href={nativeLink} target="_blank" rel="noreferrer">실험 › Issues ↗</a></>}</Note>
        </div>)}
    </Modal>
  )
}

// ── 3 시험 문제: 문서로 만들기 ────────────────────────────────────────────────────────
export function SynthModal({ id, onClose, onDone }: { id: string; onClose: () => void; onDone: () => void }) {
  const [text, setText] = useState('')
  const [n, setN] = useState(10)
  const [gl, setGl] = useState('')
  const [pick, setPick] = useState<number[]>([])
  const docs = splitDocs(text)
  const gen = useMutation({ mutationFn: () => api<any>(`${Q(id)}/dataset/synthesize`, { method: 'POST', json: { documents: docs, num_evals: n, guidelines: gl } }),
    onSuccess: (r) => setPick((r.candidates || []).map((_: any, i: number) => i)) })
  const cands: any[] = gen.data?.candidates || []
  const save = useMutation({
    mutationFn: () => api<any>(`${Q(id)}/dataset/records`, { method: 'POST', json: { records: pick.map((i) => cands[i]).map((c) => ({
      question: c.question, expected_response: c.expected_response || null, expected_facts: c.expected_facts || [], source: 'document', tags: { topic: '문서에서 생성' } })) } }),
    onSuccess: (r) => { toast(`문서에서 만든 ${pick.length}개를 넣었습니다 — 지금 ${r.rows}개`); onDone() },
  })
  const readFile = async (f: File) => { const body = await f.text(); setText((t) => (t ? t + '\n\n\n' : '') + body) }
  return (
    <Modal title="문서로 시험 문제 만들기" wide onClose={onClose} footer={!cands.length
      ? <Button variant="primary" disabled={!docs.length || gen.isPending} onClick={() => gen.mutate()}>{gen.isPending ? '만드는 중… (1~3분)' : '후보 만들기'}</Button>
      : <><Button onClick={() => gen.reset()}>다시 설정</Button><Button variant="primary" disabled={!pick.length || save.isPending} onClick={() => save.mutate()}>고른 {pick.length}개 담기</Button></>}>
      {!cands.length ? <div className="stack">
        <Field label="문서 내용" hint="문서 본문을 붙여 넣거나 글 파일(.txt · .md)을 고르세요 — 빈 줄 두 개로 문서를 나눕니다 · 최대 20개">
          <textarea className="textarea" rows={9} value={text} onChange={(e) => setText(e.target.value)} placeholder="제14조 (숙박비) 국내 출장 숙박비는 1박 10만 원 한도로 실비 정산한다 …" />
          <input type="file" accept=".txt,.md,text/plain,text/markdown" className="mt8" onChange={(e) => { const f = e.target.files?.[0]; if (f) readFile(f) }} />
        </Field>
        <div className="small muted">문서 {docs.length}개 인식</div>
        <Field label="만들 문제 수"><input className="input" type="number" min={1} max={30} style={{ width: 100 }} value={n} onChange={(e) => setN(Math.max(1, Math.min(30, Number(e.target.value) || 1)))} /></Field>
        <Field label="질문 작성 지침" hint="비워도 됩니다"><textarea className="textarea" rows={2} value={gl} onChange={(e) => setGl(e.target.value)} placeholder="현업 직원 말투로 짧게, 숫자를 묻는 질문 위주" /></Field>
        {gen.error && <ErrorState error={gen.error} compact />}
      </div> : <div className="stack">
        <div className="small muted">후보 {cands.length}개 — 담을 것을 고르세요. 담은 행의 출처는 "문서에서 생성"입니다.</div>
        <table className="tbl"><thead><tr><th /><th>질문</th><th>꼭 들어갈 사실</th></tr></thead>
          <tbody>{cands.map((c, i) => <tr key={i} className="click" onClick={() => setPick(pick.includes(i) ? pick.filter((x) => x !== i) : [...pick, i])}>
            <td><input type="checkbox" readOnly checked={pick.includes(i)} /></td><td className="name">{c.question}</td>
            <td className="small">{(c.expected_facts || []).join(' · ') || '—'}</td></tr>)}</tbody></table>
        {save.error && <ErrorState error={save.error} compact />}
      </div>}
    </Modal>
  )
}

// ── 3 시험 문제: 전문가 검토 요청 = MLflow 라벨링 세션 ───────────────────────────────────
export function ReviewModal({ id, agentName, traceIds, rows, onClose }: { id: string; agentName: string; traceIds: string[]; rows: number; onClose: () => void }) {
  const q = useQuery({ queryKey: ['quality', 'labeling', id], queryFn: () => api<any>(`${Q(id)}/labeling`) })
  const [qs, setQs] = useState<string[]>(['fact'])
  const [custom, setCustom] = useState({ on: false, name: '', title: '', input: 'yes_no' })
  const [name, setName] = useState(reviewName(agentName))
  const [target, setTarget] = useState('new')
  const [users, setUsers] = useState<DirEntry[]>([])
  const [useDs, setUseDs] = useState(rows > 0)
  const [useTr, setUseTr] = useState(traceIds.length > 0)
  const questions = [...qs.map((p) => ({ preset: p })), ...(custom.on ? [{ name: custom.name, title: custom.title, input: custom.input, kind: custom.input === 'text' ? 'expectation' : 'feedback' }] : [])]
  const items = { trace_ids: useTr ? traceIds : [], dataset: useDs }
  const send = useMutation({
    mutationFn: () => target === 'new'
      ? api<any>(`${Q(id)}/labeling`, { method: 'POST', json: { name, users: users.map((u) => u.email || u.name), questions, ...items } })
      : api<any>(`${Q(id)}/labeling/${target}/items`, { method: 'POST', json: items }),
    onSuccess: (r) => { toast(`검토 요청을 보냈습니다 — ${r.added}건${r.skipped_rows ? ` · 원래 대화가 없는 시험 문제 ${r.skipped_rows}행은 빠짐` : ''}`); onClose() },
  })
  const scorers: string[] = q.data?.scorers || []
  const nameOk = !custom.on || (/^[a-z][a-z0-9_]{1,39}$/.test(custom.name) && !!custom.title.trim())
  const ok = (useDs || (useTr && traceIds.length > 0)) && (target !== 'new' || (!!name.trim() && questions.length > 0 && nameOk))
  return (
    <Modal title="전문가 검토 요청" wide onClose={onClose} footer={<Button variant="primary" disabled={!ok || send.isPending} onClick={() => send.mutate()}>{send.isPending ? '보내는 중…' : '검토 요청 보내기'}</Button>}>
      {q.isLoading ? <Loading /> : <div className="stack">
        {q.data && !q.data.available && <Note tone="warn">검토 세션을 읽지 못했습니다 — {q.data.reason}</Note>}
        <Field label="보낼 곳"><select className="select" value={target} onChange={(e) => setTarget(e.target.value)}>
          <option value="new">새 검토 세션</option>{(q.data?.sessions || []).map((s: any) => <option key={s.id} value={s.id}>{s.name} · 검토자 {s.assigned_users.length}명</option>)}</select></Field>
        {target === 'new' && <>
          <Field label="세션 이름"><input className="input" value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="검토 질문" hint="검토자가 항목마다 답하는 질문 — 답은 그 트레이스의 피드백 · 정답으로 남습니다">
            <div className="stack" style={{ gap: 4 }}>
              {[['fact', '답이 사실과 맞나요?', '예/아니오'], ['expected_response', '맞는 답을 적어 주세요', '정답 쓰기'], ['expected_facts', '꼭 들어갈 사실을 적어 주세요', '정답 쓰기']].map(([k, t, d]) => (
                <label key={k} className="row small"><input type="checkbox" checked={qs.includes(k)} onChange={(e) => setQs(e.target.checked ? [...qs, k] : qs.filter((x) => x !== k))} /><b>{t}</b><span className="muted">{d}</span></label>))}
              <label className="row small"><input type="checkbox" checked={custom.on} onChange={(e) => setCustom({ ...custom, on: e.target.checked })} /><b>새 질문 만들기</b><span className="muted">채점 기준 이름과 같게 하면 판정 기준 맞추기에 쓰입니다</span></label>
              {custom.on && <div className="stack" style={{ marginLeft: 22 }}>
                <input className="input" placeholder="질문 제목 — 예) 근거 조항이 맞나요?" value={custom.title} onChange={(e) => setCustom({ ...custom, title: e.target.value })} />
                <div className="row">
                  <input className="input" list="f2-scorers" placeholder="이름 (예: cites_source)" value={custom.name} onChange={(e) => setCustom({ ...custom, name: e.target.value })} />
                  <datalist id="f2-scorers">{scorers.map((s) => <option key={s} value={s} />)}</datalist>
                  <select className="select" value={custom.input} onChange={(e) => setCustom({ ...custom, input: e.target.value })}>
                    <option value="yes_no">예/아니오</option><option value="category">범주 고르기</option><option value="number">점수 1~5</option><option value="text">글 (정답 쓰기)</option></select>
                </div></div>}
            </div>
          </Field>
          <Field label="검토자" hint="지정한 사람은 이 에이전트 실험의 쓰기 권한을 자동으로 받습니다 (MLflow 동작)">
            <UserPicker value={users} onChange={setUsers} placeholder="이름 · 이메일로 찾기" /></Field>
        </>}
        <Field label="검토할 항목">
          <label className="row small"><input type="checkbox" checked={useDs} disabled={!rows} onChange={(e) => setUseDs(e.target.checked)} />시험 문제 {rows}행 — 트레이스에서 온 행만 들어갑니다</label>
          <label className="row small"><input type="checkbox" checked={useTr} disabled={!traceIds.length} onChange={(e) => setUseTr(e.target.checked)} />미해결 문제 · "아니오" 평가 트레이스 {traceIds.length}건</label>
        </Field>
        {send.error && <ErrorState error={send.error} compact />}
        {q.data?.link && <div className="small"><a className="link" href={q.data.link} target="_blank" rel="noreferrer">Databricks 에서 검토 세션 보기 ↗</a></div>}
      </div>}
    </Modal>
  )
}

// ── 4 채점 기준: 사람 판단에 맞추기 ─────────────────────────────────────────────────────
export function AlignModal({ id, name, onClose }: { id: string; name: string; onClose: () => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'align', id, name], queryFn: () => api<any>(`${Q(id)}/scorers/${enc(name)}/align`),
    refetchInterval: (qq) => { const r = (qq.state.data as any)?.run; return r && !r.applied && ['queued', 'running'].includes(r.state) ? 10_000 : false } })
  const run = useMutation({ mutationFn: () => api<any>(`${Q(id)}/scorers/${enc(name)}/align`, { method: 'POST' }),
    onSuccess: () => { toast('맞추기를 시작했습니다 — 사람 판단으로 판정 지시를 다시 씁니다 (몇 분)'); q.refetch() } })
  const d = q.data
  const st = alignState(d)
  const done = d?.run?.applied && d.run.state === 'succeeded'
  if (done) qc.invalidateQueries({ queryKey: ['quality', 'scorers', id] })
  return (
    <Modal title={`사람 판단에 맞추기 — ${name}`} wide onClose={onClose} footer={<Button variant="primary" disabled={!st.can || run.isPending} onClick={() => run.mutate()}>맞추기 실행</Button>}>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : <div className="stack">
        <div className="grid g3">
          <Card><div className="small muted">사람 피드백</div><b style={{ fontSize: 20 }}>{d.human_n}건</b><div className="small muted">판정과 짝 {d.judged_n}건</div></Card>
          <Card><div className="small muted">지금 일치율</div><b style={{ fontSize: 20 }}>{pct(d.agreement)}</b></Card>
          <Card><div className="small muted">판정 지시 버전</div><b style={{ fontSize: 20 }}>v{d.version}</b>{d.run?.agreement_before != null && <div className="small muted">맞추기 전 일치율 {pct(d.run.agreement_before)}</div>}</Card>
        </div>
        {st.why && <Note tone={d.alignable ? 'info' : 'warn'}>{st.why}</Note>}
        {d.run?.state === 'failed' && <Note tone="err">지난 맞추기 실패 — {d.run.error || '작업 실패'}</Note>}
        {done && !d.run.version && <Note tone="ok">사람 판단 {d.run.n}건을 살폈고 판정과 어긋나는 곳이 없어 판정 지시를 바꾸지 않았습니다.</Note>}
        {done && !!d.run.version && <Note tone="ok">v{d.run.version} 을 만들었습니다 — 사람 판단 {d.run.n}건에서 얻은 기준 {(d.run.added || []).length}줄을 판정 지시에 더했습니다. 다음 평가 · 운영 채점부터 씁니다.</Note>}
        {!!(d.run?.added || []).length && <ul className="small">{d.run.added.slice(0, 8).map((g: string, i: number) => <li key={i}>{g}</li>)}</ul>}
        <b className="small">판정과 사람이 다른 곳 {d.disagreements.length}건</b>
        {!d.disagreements.length ? <div className="small muted">다른 곳이 없습니다.</div> : (
          <table className="tbl"><thead><tr><th>질문</th><th>판정</th><th>사람</th><th>사람 근거</th></tr></thead>
            <tbody>{d.disagreements.map((p: any) => <tr key={p.trace_id}><td className="small" style={{ maxWidth: 240 }}>{p.question}</td>
              <td><Badge tone={valTone(p.judge)}>{valText(p.judge)}</Badge></td><td><Badge tone={valTone(p.human)}>{valText(p.human)}</Badge></td><td className="small muted">{p.human_rationale || '—'}</td></tr>)}</tbody></table>)}
        <div className="small muted">{d.how}</div>
      </div>}
    </Modal>
  )
}

// ── 7 운영 모니터링: 기준 아래면 알림 = Databricks SQL 알림 ──────────────────────────────────
export function AlertsCard({ id, scorers }: { id: string; scorers: any[] }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['quality', 'alerts', id], queryFn: () => api<any>(`${Q(id)}/alerts`), retry: 0 })
  const [open, setOpen] = useState(false)
  const del = useMutation({ mutationFn: (s: string) => api(`${Q(id)}/alerts/${enc(s)}`, { method: 'DELETE' }),
    onSuccess: () => { toast('알림을 뺐습니다'); qc.invalidateQueries({ queryKey: ['quality', 'alerts', id] }) } })
  const items: any[] = q.data?.items || []
  const have = new Set(items.map((i) => i.scorer))
  return (
    <Card pad={false}>
      <div className="between" style={{ padding: '12px 16px' }}><b>기준 아래면 알림</b>
        <Button size="sm" disabled={!scorers.some((s) => !have.has(s.name))} onClick={() => setOpen(true)}>알림 규칙 추가</Button></div>
      {q.isLoading ? <div style={{ padding: 16 }}><Loading /></div> : q.error ? <ErrorState error={q.error} /> : !items.length
        ? <div className="small muted" style={{ padding: '0 16px 12px' }}>알림 규칙이 없습니다. 운영 채점 통과율이 정한 값 아래로 떨어지면 받는 곳에 알립니다.</div> : (
          <table className="tbl"><thead><tr><th>채점 기준</th><th>조건</th><th>받는 곳</th><th>상태</th><th /></tr></thead>
            <tbody>{items.map((i) => { const s = ALERT_ST[i.state] || ALERT_ST.UNKNOWN; return (
              <tr key={i.scorer}><td className="name">{i.scorer}</td><td className="small">{q.data.windows[i.window]} {i.threshold_pct}% 아래</td>
                <td className="small muted">{(i.receivers || []).map((r: string) => (r.startsWith('dest:') ? '알림 대상' : r)).join(' · ')}</td>
                <td><Badge tone={s[1]}>{s[0]}</Badge>{' '}<a className="link small" href={i.url} target="_blank" rel="noreferrer">SQL 알림 ↗</a></td>
                <td><Button size="xs" variant="ghost" disabled={del.isPending} onClick={() => del.mutate(i.scorer)}>빼기</Button></td></tr>) })}</tbody></table>)}
      <div className="small muted" style={{ padding: '0 16px 12px' }}>{q.data?.how} · 원천 {q.data?.source}</div>
      {open && <AlertModal id={id} scorers={scorers.filter((s) => !have.has(s.name))} dest={q.data?.destinations || []} onClose={() => setOpen(false)}
        onDone={() => { setOpen(false); qc.invalidateQueries({ queryKey: ['quality', 'alerts', id] }) }} />}
    </Card>
  )
}

function AlertModal({ id, scorers, dest, onClose, onDone }: { id: string; scorers: any[]; dest: any[]; onClose: () => void; onDone: () => void }) {
  const mon = scorers.filter((s) => s.monitor_state === 'active')
  const [sc, setSc] = useState((mon[0] || scorers[0])?.name || '')
  const [th, setTh] = useState(90)
  const [win, setWin] = useState('day')
  const [me, setMe] = useState(true)
  const [owners, setOwners] = useState(true)
  const [ds, setDs] = useState<string[]>([])
  const save = useMutation({ mutationFn: () => api<any>(`${Q(id)}/alerts`, { method: 'POST', json: { scorer: sc, threshold_pct: th, window: win, notify_me: me, notify_owners: owners, destinations: ds } }),
    onSuccess: () => { toast('알림 규칙을 저장했습니다 — Databricks SQL 알림이 정한 주기마다 계산합니다'); onDone() } })
  return (
    <Modal title="기준 아래면 알림" onClose={onClose} footer={<Button variant="primary" disabled={!sc || (!me && !owners && !ds.length) || save.isPending} onClick={() => save.mutate()}>저장</Button>}>
      <div className="stack">
        <Field label="채점 기준" hint={mon.length ? '운영 감시 중인 기준이 먼저 보입니다' : '운영 감시를 켠 기준이어야 운영 기록에 점수가 생깁니다'}>
          <select className="select" value={sc} onChange={(e) => setSc(e.target.value)}>{scorers.map((s) => <option key={s.name} value={s.name}>{s.name}{s.monitor_state === 'active' ? ' · 감시 중' : ''}</option>)}</select></Field>
        <Field label="조건"><div className="row">
          <select className="select" style={{ width: 150 }} value={win} onChange={(e) => setWin(e.target.value)}><option value="day">하루 통과율 (매일 09:00)</option><option value="hour">1시간 통과율 (매시)</option></select>
          <input className="input" type="number" min={1} max={100} style={{ width: 80 }} value={th} onChange={(e) => setTh(Math.max(1, Math.min(100, Number(e.target.value) || 1)))} /><span className="small muted">% 아래</span></div></Field>
        <Field label="받는 곳">
          <label className="row small"><input type="checkbox" checked={me} onChange={(e) => setMe(e.target.checked)} />나 (이메일)</label>
          <label className="row small"><input type="checkbox" checked={owners} onChange={(e) => setOwners(e.target.checked)} />과제 오너 (이메일)</label>
          {dest.map((d) => <label key={d.id} className="row small"><input type="checkbox" checked={ds.includes(d.id)} onChange={(e) => setDs(e.target.checked ? [...ds, d.id] : ds.filter((x) => x !== d.id))} />{d.name} <span className="muted">{d.type}</span></label>)}
          {!dest.length && <div className="small muted">Teams · Slack 채널은 관리자가 알림 대상을 등록하면 고를 수 있습니다</div>}
        </Field>
        <Note>통과율은 UC 트레이스 표에 쌓인 운영 채점 결과로 계산합니다 — 결과가 없는 기간은 알리지 않습니다.</Note>
        {save.error && <ErrorState error={save.error} compact />}
      </div>
    </Modal>
  )
}
