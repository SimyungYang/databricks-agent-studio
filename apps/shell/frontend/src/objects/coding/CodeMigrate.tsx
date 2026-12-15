// 코드로 만들기 › 기존 코드 옮기기 (T190K · K2 · K3, 목업 '코드로 만들기' import 탭). 저장소 안 에이전트를 찾아 LLM 으로
// Databricks 방식에 맞게 옮김 — ① 원본 ② 에이전트 찾기(원래 기능표 · 옮기기에 쓸 모델) ③ 옮길 계획(모델 · 도구 교체 ·
// 세션 · 기억 · 비밀 값 · 평가 변환 미리보기) ④ 옮기기(여럿 · 실패 다시) ⑤ 바꿀 코드 · 받기(파일별 차이 → 확인 뒤
// 워크스페이스 폴더 · zip · Git) ⑥ 확인(시험 실행 · 트레이스 · 초안 등록 · 남은 일).
// 다른 탭(바로 만들기 · 다른 프레임워크로 만들기)은 트랙 C 의 /new/code — 그쪽이 이 화면으로 링크하거나 <CodeMigrate /> 를 넣음.
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Crumb, Details, Field, Loading, Note, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import {
  checklist, choiceOf, choiceValue, DIFF_KIND, diffTotals, FEATURE_STATES, FEATURE_TONE, lineKind, MATCH_LABEL, MEM_LABEL,
  mergeFeatures, MIGRATE_STEPS, planCounts, renameCalls, runtimeBody, runtimeLater, scorerSnippet, SEC_LABEL, SES_LABEL,
  stepTones, stripDataUrl, taskText, TEST_LABEL, toolsBody, where,
  type Choice, type Feature, type FileDiff, type Match, type Runtime, type ToolSlot,
} from './logic'

type Src = 'workspace' | 'zip'
const SRC: [Src, string, string][] = [
  ['workspace', 'Git 폴더', 'Databricks Git 폴더로 연결한 저장소 · 브랜치, 또는 워크스페이스 폴더'],
  ['zip', 'zip 올리기', '저장소를 묶은 파일 (10MB 까지)'],
]
const STEPS = ['원본', '에이전트 찾기', '옮길 계획', '옮기기', '바꿀 코드 · 받기', '확인']
const short = (m?: string) => (m || '').split('.').slice(-2).join('.')

export function CodeMigratePage() {
  return (
    <div className="page" style={{ maxWidth: 1160 }}>
      <Crumb items={[['새 에이전트', '/new'], ['코드로 만들기', '/new/code'], ['기존 코드 옮기기']]} />
      <div className="page-head"><div><h1 className="page-title">기존 코드 옮기기</h1>
        <p className="page-sub">저장소 안 에이전트를 찾아 LLM 으로 Databricks 방식(MLflow 규격 · Unity AI Gateway 모델 서비스 · 에이전트 앱)에 맞게 옮깁니다</p></div></div>
      <CodeMigrate />
    </div>
  )
}

export function CodeMigrate({ project: project0 }: { project?: string }) {
  const [sp] = useSearchParams()
  const me = useMe()
  const mine = (me.data?.projects || []).filter((p: any) => p.status === 'active' && ['owner', 'builder'].includes(p.role))
  const [project, setProject] = useState(project0 || sp.get('project') || '')
  const pj = project || mine[0]?.key || ''
  const pjName = mine.find((p: any) => p.key === pj)?.name || pj
  const [s, setS] = useState(1)
  const [src, setSrc] = useState<Src>('workspace')
  const [path, setPath] = useState('')
  const [zip, setZip] = useState<{ name: string; b64: string; size: number } | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [choice, setChoice] = useState<Record<string, Record<string, Choice>>>({})
  const [evSel, setEvSel] = useState<Record<string, string[]>>({})
  const [evRows, setEvRows] = useState<Record<string, string[]>>({})  // 고친 에이전트만 보냄 (안 고치면 고른 파일의 모든 행)
  const [scorer, setScorer] = useState<{ match: Match; args: boolean }>({ match: 'order', args: false })
  const [rt, setRt] = useState<Record<string, Runtime>>({})
  const [llm, setLlm] = useState('')
  const [agentModel, setAgentModel] = useState('')
  const [pa, setPa] = useState('')
  const [task, setTask] = useState<string | null>(null)

  const scan = useMutation({
    mutationFn: () => api<any>('/api/coding/migrate/scan', { method: 'POST', json: src === 'workspace'
      ? { project_key: pj, source: 'workspace', path: path.trim() }
      : { project_key: pj, source: 'zip', zip_b64: zip?.b64, zip_name: zip?.name } }),
    onSuccess: (r) => {
      setPicked(r.agents.map((a: any) => a.id)); setTask(null); setChoice({}); setEvRows({}); setRt({}); setLlm(''); setAgentModel('')
      setEvSel(Object.fromEntries(r.agents.map((a: any) => [a.id, a.evals.filter((e: any) => e.assigned).map((e: any) => e.path)])))
      if (r.agents.length) setS(2); else toast('에이전트를 찾지 못했습니다', 'err')
    },
    onError: (e: any) => toast(e?.message || '찾지 못했습니다', 'err'),
  })
  const scanId = scan.data?.scan_id
  const plan = useQuery({ queryKey: ['coding', 'plan', scanId], enabled: !!scanId,
    queryFn: () => api<any>(`/api/coding/migrate/scans/${scanId}/plan`), staleTime: 60_000 })
  const planOf = (id: string) => (plan.data?.agents || []).find((a: any) => a.id === id)
  const slots: Record<string, ToolSlot[]> = useMemo(() => Object.fromEntries((plan.data?.agents || []).map((a: any) => [a.id, a.slots])), [plan.data])
  useEffect(() => {  // 계획이 오면 세션 · 기억 · 비밀 값 · 모델 기본값
    if (!plan.data) return
    setRt(Object.fromEntries(plan.data.agents.map((a: any) => [a.id, a.runtime])))
    setLlm((v) => v || plan.data.model); setAgentModel((v) => v || plan.data.model)
  }, [plan.data])

  const convert = useMutation({
    mutationFn: () => api<any>('/api/coding/migrate/convert', { method: 'POST', json: {
      scan_id: scanId, agent_ids: picked, tools: toolsBody(slots, choice, picked), evals: evSel,
      eval_rows: Object.fromEntries(Object.entries(evRows).filter(([k]) => picked.includes(k))), scorer,
      model: llm || null, agent_model: agentModel || null,
      runtime: Object.fromEntries(picked.filter((id) => rt[id]).map((id) => [id, runtimeBody(rt[id])])) } }),
    onSuccess: (r) => { setTask(r.task_id); setS(4) },
    onError: (e: any) => toast(e?.message || '옮기기를 시작하지 못했습니다', 'err'),
  })
  const t = useQuery({ queryKey: ['coding', 'migrate', task], enabled: !!task,
    queryFn: () => api<any>(`/api/coding/migrate/tasks/${task}`),
    refetchInterval: (q) => ((q.state.data as any)?.state === 'done' ? false : 2500) })

  const pickZip = (f?: File | null) => {
    if (!f) return
    if (f.size > 10 * 1024 * 1024) { toast('10MB 까지 올릴 수 있습니다', 'err'); return }
    const r = new FileReader()
    r.onload = () => setZip({ name: f.name, size: f.size, b64: stripDataUrl(String(r.result || '')) })
    r.readAsDataURL(f)
  }
  const agents: any[] = scan.data?.agents || []
  const AG = agents.filter((a) => picked.includes(a.id))
  const items: any[] = t.data?.items || []
  const done = items.filter((i) => i.state === 'done')
  const allDone = !!task && t.data?.state === 'done'
  const laterN = AG.reduce((n, a) => n + planCounts(slots[a.id] || [], choice[a.id]).later, 0)
  const rtLater = AG.reduce((n, a) => n + runtimeLater(rt[a.id]), 0)
  const canScan = !!pj && (src === 'workspace' ? path.trim().length > 3 : !!zip)
  const models: any[] = plan.data?.models || []
  const sv = [src === 'workspace' ? 'Git 폴더' : 'zip', scan.data ? `${agents.length}개 중 ${picked.length}개` : '전',
    plan.data ? `바꿈 ${AG.reduce((n, a) => n + planCounts(slots[a.id] || [], choice[a.id]).replace, 0)} · 나중에 ${laterN + rtLater}` : '전',
    task ? (allDone ? taskText(items) : '진행 중') : '전',
    done.length ? `확인 ${done.filter((i) => i.reviewed).length} · 저장 ${done.filter((i) => i.saved).length}` : '전',
    done.some((i) => i.draft) ? `초안 ${done.filter((i) => i.draft).length}` : '전']
  const reach = [true, !!scan.data, !!scan.data && picked.length > 0, !!task, allDone && done.length > 0, allDone && done.length > 0]
  const modelSelect = (value: string, onChange: (v: string) => void, label: string) => (
    <select className="input" style={{ width: 240 }} aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} disabled={!models.length}>
      {!models.length && <option value="">{plan.data ? '과제 모델 서비스가 없습니다' : '불러오는 중…'}</option>}
      {models.map((m) => <option key={m.name} value={m.name}>{m.short}{m.model ? ` · ${m.model}` : ''}</option>)}
    </select>)

  return (
    <div className="stack">
      <div className="stepper" style={{ ['--steps' as any]: 6 }}>{STEPS.map((nm, i) =>
        <button key={nm} type="button" className={`stp ${s === i + 1 ? 'on' : ''}`} disabled={!reach[i]} onClick={() => setS(i + 1)}>
          <div className="no">{i + 1}</div><div className="nm">{nm}</div><div className="sv">{sv[i]}</div></button>)}</div>

      {s === 1 && <Card>
        <div className="between"><b className="strong">옮길 저장소</b>
          <label className="row small" style={{ gap: 8 }}>소속 과제
            <select className="input" style={{ width: 220 }} value={pj} onChange={(e) => setProject(e.target.value)}>
              {!mine.length && <option value="">만드는 사람 이상인 과제가 없습니다</option>}
              {mine.map((p: any) => <option key={p.key} value={p.key}>{p.name}</option>)}
            </select></label></div>
        <div className="grid g2 mt12" style={{ gap: 10 }}>{SRC.map(([k, l, d]) =>
          <div key={k} role="button" tabIndex={0} className={`card pad kind-card ${src === k ? 'on' : ''}`} aria-pressed={src === k}
            onClick={() => { setSrc(k); scan.reset() }}>
            <b className="kt">{l}</b><div className="kd">{d}</div></div>)}</div>
        {src === 'workspace' && <Field label="Git 폴더 · 워크스페이스 폴더 경로" hint="예: /Workspace/Users/<나>/<저장소> — 내 읽기 권한으로 읽습니다. Git 폴더면 결과를 PR 로 올릴 수 있습니다">
          <input className="input mono" value={path} placeholder="/Workspace/Users/me@company.com/cs-agents" onChange={(e) => { setPath(e.target.value); scan.reset() }} /></Field>}
        {src === 'zip' && <Field label="zip 파일">
          <input type="file" accept=".zip" onChange={(e) => { pickZip(e.target.files?.[0]); scan.reset() }} />
          {zip && <div className="small mt8"><span className="mono">{zip.name}</span> <span className="muted">· {(zip.size / 1024).toFixed(0)}KB</span></div>}</Field>}
        <div className="row mt12" style={{ justifyContent: 'flex-end' }}>
          <Button variant="primary" disabled={!canScan || scan.isPending} onClick={() => scan.mutate()}>{scan.isPending ? '찾는 중…' : '에이전트 찾기'}</Button></div>
      </Card>}

      {s === 2 && scan.data && <>
        <Card pad={false}>
          <div className="between" style={{ padding: '12px 14px' }}><b className="strong">저장소에서 찾은 에이전트</b>
            <span className="small muted">{scan.data.source} · 파일 {scan.data.files}개 · {agents.length}개 · 고른 것 {picked.length} · 옮길 과제 <b>{pjName}</b></span></div>
          <table className="tbl"><thead><tr><th style={{ width: 36 }} /><th>에이전트</th><th>원래 프레임워크</th><th>진입 파일</th><th>지금 모델</th><th>도구</th><th>평가 세트</th></tr></thead>
            <tbody>{agents.map((a) => { const pl = planOf(a.id); return <tr key={a.id} className="click mig-ag" onClick={() => setPicked(picked.includes(a.id) ? picked.filter((x) => x !== a.id) : [...picked, a.id])}>
              <td><input type="checkbox" readOnly checked={picked.includes(a.id)} aria-label={a.name} /></td>
              <td className="small strong">{a.name}{pl?.dup && <> <Badge tone="warn">같은 이름 있음</Badge></>}</td>
              <td><Badge tone="outline">{a.framework_label}</Badge></td>
              <td className="small mono">{a.entry}</td>
              <td className="xsmall mono muted">{a.models.join(' · ') || '—'}</td>
              <td className="small">{a.tools_found.length ? `${a.tools_found.length}개` : '—'}{a.tools_found.some((x: any) => x.kind === 'vendor') && <span className="muted"> · 바꿀 것 {a.tools_found.filter((x: any) => x.kind === 'vendor').length}</span>}</td>
              <td className="small">{a.evals.length ? a.evals.map((e: any) => `${e.rows}건`).join(' · ') : '—'}</td></tr> })}</tbody></table>
          {AG.filter((a) => planOf(a.id)?.dup).map((a) => { const d = planOf(a.id).dup; return <div key={a.id} className="small mig-dup" style={{ padding: '9px 14px', borderTop: '1px solid var(--c-line)' }}>
            "{a.name}" — {pjName} 과제에 "{d.display_name || d.name}" 이 이미 있어 새 초안 이름 <span className="mono">{planOf(a.id).draft_name}</span> · 보이는 이름 뒤 '(옮김)' 으로 등록합니다</div> })}
        </Card>
        <FeatureCard features={mergeFeatures(AG.map((a) => a.features || []))} n={AG.length} />
        <div className="between">
          <span className="small muted mig-llm-note">옮기기 호출도 이 과제 모델 서비스{llm ? ` ${short(llm)}` : ''} 로 · 내 권한 · 비용 = {pjName} 예산</span>
          <span className="row" style={{ gap: 8 }}><span className="small muted">옮기기에 쓸 모델</span>
            {modelSelect(llm, setLlm, '옮기기에 쓸 모델')}
            <Button onClick={() => setS(1)}>원본 다시 고르기</Button>
            <Button variant="primary" disabled={!picked.length} onClick={() => { setPa(picked[0]); setS(3) }}>옮길 계획 만들기</Button></span></div>
      </>}

      {s === 3 && <>
        <div className="between">
          <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>{AG.map((a) => { const n = planCounts(slots[a.id] || [], choice[a.id]); const l = n.later + runtimeLater(rt[a.id]); return <button key={a.id} type="button"
            className={`chip ${pa === a.id ? 'on' : ''}`} onClick={() => setPa(a.id)}>{a.name} · {a.framework_label}{l ? ` · 나중에 ${l}` : ''}</button> })}</div>
          <span className="row" style={{ gap: 8 }}><span className="small muted">옮긴 에이전트가 쓸 모델</span>
            {modelSelect(agentModel, setAgentModel, '옮긴 에이전트가 쓸 모델')}</span></div>
        {!plan.data && <Loading rows={3} />}
        {plan.data && AG.filter((a) => a.id === (pa || picked[0])).map((a) => <PlanCard key={a.id} a={a} slots={slots[a.id] || []}
          picked={choice[a.id] || {}} onPick={(slot, c) => setChoice({ ...choice, [a.id]: { ...(choice[a.id] || {}), [slot]: c } })}
          pl={planOf(a.id)} evOn={evSel[a.id] || []} onEv={(v) => setEvSel({ ...evSel, [a.id]: v })}
          rows={evRows[a.id]} onRows={(v) => setEvRows({ ...evRows, [a.id]: v })} scorer={scorer} onScorer={setScorer}
          rt={rt[a.id]} onRt={(v) => setRt({ ...rt, [a.id]: v })} stores={plan.data.stores} scopes={plan.data.scopes || []}
          counts={plan.data.tools} />)}
        <div className="row" style={{ justifyContent: 'flex-end', gap: 8 }}><Button onClick={() => setS(2)}>이전</Button>
          <Button variant="primary" disabled={!picked.length || convert.isPending || !plan.data || (!!task && !allDone)} onClick={() => convert.mutate()}>
            {convert.isPending ? '시작 중…' : `에이전트 ${picked.length}개 옮기기`}</Button></div>
      </>}

      {s === 4 && task && <RunCard task={task} t={t} onNext={() => setS(5)} />}
      {s === 5 && task && <><ReviewCard task={task} t={t} /><DestCard task={task} t={t} onNext={() => setS(6)} /></>}
      {s === 6 && task && <CheckCard task={task} t={t} laterN={laterN} rtLater={rtLater} pjName={pjName} />}

      <Details rows={[['찾기', '파일 안 프레임워크 import + 에이전트를 만드는 줄 · 도구 목록 · 세션 · 기억 · 환경 변수 이름 · 평가 파일 (LLM 없음, .env 값은 읽지 않음)'],
        ['원래 기능표', '원래 코드에서 찾은 기능마다 여기서 쓸 것 · 되는 것 / 바꿔야 함 / 아직 없음 — 찾은 것만'],
        ['도구 교체', '고르기 API(/api/pick/tools)의 UC 함수 · MCP 서비스 중 내가 쓸 수 있는 것 — MCP 는 MCP 서비스로, UC 함수는 그 함수로'],
        ['옮기기', '고른 과제 모델 서비스(Unity AI Gateway)가 agent.py(MLflow ResponsesAgent) · 바꾼 점 · 확인할 일을 만듦, 내 권한으로 호출 · 동시에 3개'],
        ['세션 · 기억', '관리형 세션 · 기억 저장소(Lakebase, Beta) — 환경 변수 AGENT_SESSION_STORE · AGENT_MEMORY_STORE, LangGraph · OpenAI Agents SDK 는 Agent Bricks 어댑터'],
        ['비밀 값', '앱 시크릿 리소스(읽기) → app.yaml valueFrom, 값은 databricks secrets put-secret 으로 직접 넣음'],
        ['평가 세트', 'ADK 평가 세트 · 시험 파일 · JSON/JSONL/CSV 행 → eval/dataset.jsonl (inputs = 옮긴 에이전트 요청 모양) + 고른 채점 방법 eval/scorers.py'],
        ['바꿀 코드', '파일마다 원래 파일과 차이(agent.py ↔ 원래 진입 파일) — 확인한 에이전트만 저장 · zip · Git'],
        ['시험 실행', '저장한 폴더의 smoke_test.py 를 서버리스 1회 (실행한 사람 권한) — 못 하면 내 PC · CLI 명령, 또는 구성 탭 Spec 판 미리보기'],
        ['API', 'POST /api/coding/migrate/scan · /convert · tasks/{id}/retry · /review · /save · tasks/{id}/test · /register · /git, GET scans/{id}/plan · tasks/{id}/zip']]} />
    </div>
  )
}

function FeatureCard({ features, n }: { features: Feature[]; n: number }) {
  return (
    <Card pad={false} className="mig-feat">
      <div className="between" style={{ padding: '12px 14px' }}><b className="strong">원래 쓰던 기능이 여기서 되나</b>
        <span className="row small" style={{ gap: 6 }}>{FEATURE_STATES.map(([k, l]) => <Badge key={k} tone={FEATURE_TONE[k]}>{l} {features.filter((f) => f.state === k).length}</Badge>)}</span></div>
      {!features.length && <div className="small muted" style={{ padding: '0 14px 12px' }}>{n ? '원래 코드에서 따로 옮길 기능을 찾지 못했습니다 — 모델 호출만 바꿉니다' : '옮길 에이전트를 고르세요'}</div>}
      {!!features.length && <table className="tbl"><thead><tr><th>기능</th><th>찾은 곳</th><th>여기서</th><th>옮길 때</th><th>상태</th></tr></thead>
        <tbody>{features.map((f) => <tr key={f.id} className="mig-feat-row">
          <td className="small strong">{f.label}</td>
          <td className="xsmall mono muted found">{f.found.map(where).join(' · ')}{f.count > f.found.length ? ` 외 ${f.count - f.found.length}` : ''}</td>
          <td className="small">{f.here}{f.stage && <> <Badge tone="info">{f.stage}</Badge></>}</td>
          <td className="small muted">{{ 자동: '자동으로 바꿈', 고르기: '계획에서 고름', 직접: '확인할 일로', 없음: '—' }[f.how] || f.how}</td>
          <td><Badge tone={FEATURE_TONE[f.state]}>{f.state_label}</Badge></td></tr>)}</tbody></table>}
      <div className="xsmall muted" style={{ padding: '8px 14px 12px' }}>늘 넣는 것: MLflow 추적 · 에이전트 앱 배포 파일 · 시험 실행 파일. 에이전트 로직 · 지침 · 함수 도구 코드는 그대로 감쌉니다</div>
    </Card>
  )
}

function PlanCard({ a, slots, picked, onPick, pl, evOn, onEv, rows, onRows, scorer, onScorer, rt, onRt, stores, scopes, counts }: {
  a: any; slots: ToolSlot[]; picked: Record<string, Choice>; onPick: (slot: string, c: Choice) => void; pl: any
  evOn: string[]; onEv: (v: string[]) => void; rows?: string[]; onRows: (v: string[]) => void
  scorer: { match: Match; args: boolean }; onScorer: (v: { match: Match; args: boolean }) => void
  rt?: Runtime; onRt: (v: Runtime) => void; stores: { session: string[]; memory: string[] }; scopes: string[]; counts: { fn: number; mcp: number }
}) {
  const n = planCounts(slots, picked)
  const previews: any[] = (pl?.eval_preview || []).filter((e: any) => evOn.includes(e.path))
  const allRids = previews.flatMap((e) => e.rows.map((r: any) => r.rid))
  const on = rows ?? allRids
  const total = previews.reduce((k, e) => k + e.rows_total, 0)
  const found = pl?.runtime_found || {}
  return (
    <div className="stack">
      <Card pad={false}>
        <div className="between" style={{ padding: '12px 14px' }}><b className="strong">{a.name} — 원래 도구 {slots.length}개</b>
          <span className="small muted">바꿈 {n.replace} · 그대로 {n.keep} · 나중에 {n.later} · 고를 수 있는 Databricks 도구: UC 함수 {counts.fn} · MCP 서비스 {counts.mcp}</span></div>
        {!slots.length && <div className="small muted" style={{ padding: '0 14px 12px' }}>도구 목록을 찾지 못했습니다 — 코드 안 도구는 그대로 옮깁니다</div>}
        {!!slots.length && <table className="tbl mig-tools"><thead><tr><th>도구</th><th>갈래</th><th>찾은 곳</th><th style={{ minWidth: 300 }}>여기서</th></tr></thead>
          <tbody>{slots.map((s) => { const c = picked[s.slot] || s.choice; return <tr key={s.slot}>
            <td className="small mono strong">{s.slot}{s.desc && <div className="xsmall muted" style={{ fontFamily: 'inherit', fontWeight: 400 }}>{s.desc}</div>}</td>
            <td><Badge tone={s.kind === 'vendor' ? 'warn' : 'outline'}>{s.label}</Badge></td>
            <td className="xsmall mono muted">{s.file}{s.line ? `:${s.line}` : ''}</td>
            <td><select className="input" style={{ width: '100%' }} aria-label={`${s.slot} 바꿀 도구`} value={choiceValue(c)} onChange={(e) => onPick(s.slot, choiceOf(e.target.value, s))}>
              {s.kind === 'function' && <option value="keep">코드 그대로 (함수 도구)</option>}
              <option value="later">나중에 — 확인할 일로 남김</option>
              {s.kind === 'vendor' && <option value="keep">그대로 두기</option>}
              {s.options.map((o) => <option key={`${o.kind}:${o.key}`} value={`${o.kind}:${o.key}`}>
                {o.fit ? '추천 · ' : ''}{o.kind_label} · {o.name}{o.source_label ? ` (${o.source_label})` : ''}{o.risk_label ? ` · ${o.risk_label}` : ''}</option>)}
            </select>{c.action === 'replace' && <div className="xsmall muted mt4"><span className="mono">{c.key}</span>
              {c.kind === 'mcp' ? ' · MCP 서비스' : ' · UC 함수'}</div>}</td></tr> })}</tbody></table>}
      </Card>

      <Card className="mig-rt">
        <div className="between"><b className="strong">세션 · 기억 · 비밀 값</b><span className="small muted">원래 코드에서 찾은 것만 · 고른 대로 코드 · app.yaml · databricks.yml 을 바꿉니다</span></div>
        {!rt?.session && !rt?.memory && !(rt?.secrets || []).length && <div className="small muted mt8">원래 코드에 세션 · 기억 · 비밀 값이 없습니다 — 한 번 묻고 답하는 에이전트로 옮깁니다</div>}
        {rt?.session && <div className="grid g2 mt12 mig-ses" style={{ gap: 10, alignItems: 'end' }}>
          <Field label="대화 세션" hint={`찾은 곳 ${where(found.session)} · ${found.session?.name}${found.session?.durable ? ' (오래 남는 저장소)' : ' (메모리)'}`}>
            <select className="input" aria-label="대화 세션" value={rt.session.mode} onChange={(e) => onRt({ ...rt, session: { ...rt.session!, mode: e.target.value as any } })}>
              {SES_LABEL.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
          {rt.session.mode === 'managed' && <Field label="세션 저장소" hint={stores.session.length ? 'Beta · 배포 뒤 앱 서비스 주체에게 쓰기 권한' : '저장소가 없습니다 — 관리 › 기억에서 만든 뒤 고릅니다'}>
            <select className="input" aria-label="세션 저장소" value={rt.session.store || ''} onChange={(e) => onRt({ ...rt, session: { ...rt.session!, store: e.target.value || undefined } })}>
              <option value="">고르기</option>{stores.session.map((x) => <option key={x} value={x}>{x}</option>)}</select></Field>}
        </div>}
        {rt?.memory && <div className="grid g2 mt12 mig-mem" style={{ gap: 10, alignItems: 'end' }}>
          <Field label="장기 기억" hint={`찾은 곳 ${where(found.memory)} · ${found.memory?.name}`}>
            <select className="input" aria-label="장기 기억" value={rt.memory.mode} onChange={(e) => onRt({ ...rt, memory: { ...rt.memory!, mode: e.target.value as any } })}>
              {MEM_LABEL.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
          {rt.memory.mode === 'managed' && <Field label="기억 저장소" hint={stores.memory.length ? 'Beta · 사람마다 따로(요청의 user_id) · 배포 뒤 앱 서비스 주체에게 쓰기 권한' : '저장소가 없습니다 — 관리 › 기억에서 만든 뒤 고릅니다'}>
            <select className="input" aria-label="기억 저장소" value={rt.memory.store || ''} onChange={(e) => onRt({ ...rt, memory: { ...rt.memory!, store: e.target.value || undefined } })}>
              <option value="">고르기</option>{stores.memory.map((x) => <option key={x} value={x}>{x}</option>)}</select></Field>}
        </div>}
        {!!(rt?.secrets || []).length && <table className="tbl mt12 mig-sec"><thead><tr><th>환경 변수</th><th>찾은 곳</th><th style={{ width: 170 }}>여기서</th><th>시크릿 범위 · 키</th></tr></thead>
          <tbody>{rt!.secrets.map((x, i) => { const f = (found.secrets || []).find((y: any) => y.name === x.name)
            const set = (p: Partial<typeof x>) => onRt({ ...rt!, secrets: rt!.secrets.map((y, j) => (j === i ? { ...y, ...p } : y)) })
            return <tr key={x.name}>
              <td className="small mono strong">{x.name}</td>
              <td className="xsmall mono muted">{f ? where(f) : ''}</td>
              <td><select className="input" aria-label={`${x.name} 처리`} value={x.action} onChange={(e) => set({ action: e.target.value as any,
                ...(e.target.value === 'secret' && !x.scope ? { scope: scopes[0], key: x.name.toLowerCase() } : {}) })}>
                {SEC_LABEL.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></td>
              <td>{x.action === 'secret' ? <span className="row" style={{ gap: 6 }}>
                <input className="input mono" style={{ width: 160 }} list="mig-scopes" aria-label={`${x.name} 시크릿 범위`} placeholder="범위" value={x.scope || ''} onChange={(e) => set({ scope: e.target.value.trim() || undefined })} />
                <input className="input mono" style={{ width: 150 }} aria-label={`${x.name} 시크릿 키`} placeholder="키" value={x.key || ''} onChange={(e) => set({ key: e.target.value.trim() || undefined })} /></span>
                : <span className="xsmall muted">{x.action === 'drop' ? '모델 호출 · 인증은 Databricks 쪽으로 — 코드에서 뺌' : '확인할 일 · MIGRATION.md 에 남김'}</span>}</td></tr> })}</tbody></table>}
        <datalist id="mig-scopes">{scopes.map((x) => <option key={x} value={x} />)}</datalist>
        {!!(rt?.secrets || []).some((x) => x.action === 'secret') && <div className="xsmall muted mt8">앱 시크릿 리소스(읽기)로 넣고 app.yaml 이 환경 변수로 넘깁니다. 값은 옮긴 뒤 내가 직접 넣습니다 — databricks secrets put-secret &lt;범위&gt; &lt;키&gt;</div>}
      </Card>

      <Card className="mig-ev">
        <div className="between"><b className="strong">평가 세트</b><span className="small muted">MLflow 평가 데이터셋 모양으로 바꿔 함께 옮깁니다</span></div>
        {!pl?.evals?.length && <div className="small muted mt8">원래 코드에 평가 파일이 없습니다 — 옮긴 뒤 시험 질문으로 시작합니다</div>}
        {(pl?.evals || []).map((e: any) => <label key={e.path} className="row small mt8" style={{ gap: 8, cursor: 'pointer' }}>
          <input type="checkbox" checked={evOn.includes(e.path)} onChange={() => onEv(evOn.includes(e.path) ? evOn.filter((x) => x !== e.path) : [...evOn, e.path])} />
          <span className="mono">{e.path}</span><Badge tone="outline">{e.format_label}</Badge>
          <span className="muted">{e.rows}건{e.multi_turn ? ` · 여러 턴 ${e.multi_turn}` : ''}{!e.assigned ? ' · 어느 에이전트 것인지 몰라 꺼 둠' : ''}</span></label>)}
        {!!previews.length && <>
          <div className="between mt12"><span className="small strong">변환 미리보기 <span className="muted" style={{ fontWeight: 400 }}>· {on.length} / {total}행 고름{total > allRids.length ? ` · 앞 ${allRids.length}행 표시` : ''}</span></span>
            <span className="xsmall muted">기대 도구 호출은 바꾼 도구 이름으로</span></div>
          <table className="tbl mt8 mig-ev-tbl"><thead><tr><th style={{ width: 30 }}><input type="checkbox" aria-label="모두 고르기" checked={on.length === allRids.length} onChange={() => onRows(on.length === allRids.length ? [] : allRids)} /></th>
            <th>질문</th><th>기대 답</th><th>기대 도구 호출</th><th>턴</th></tr></thead>
            <tbody>{previews.flatMap((e) => e.rows).map((r: any) => <tr key={r.rid} className="click mig-ev-row" onClick={() => onRows(on.includes(r.rid) ? on.filter((x) => x !== r.rid) : [...on, r.rid])}>
              <td><input type="checkbox" readOnly checked={on.includes(r.rid)} aria-label={r.question} /></td>
              <td className="small" style={{ maxWidth: 240 }}>{r.question}</td>
              <td className="small muted" style={{ maxWidth: 200 }}>{r.expected_response || '—'}</td>
              <td className="xsmall mono">{renameCalls(r.expected_tool_calls, slots, picked).map((c, i) => <div key={i}>{i + 1}. {c.name}{c.was && <span className="muted"> ← {c.was}</span>}</div>)}{!r.expected_tool_calls.length && '—'}</td>
              <td className="small">{r.turns}</td></tr>)}</tbody></table>
          <div className="grid g2 mt12" style={{ gap: 12, alignItems: 'start' }}>
            <div><div className="small strong">기대 도구 호출 맞추는 방법 <span className="muted" style={{ fontWeight: 400 }}>· 모든 에이전트 같음</span></div>
              <div className="row mt8" style={{ gap: 6 }}>{MATCH_LABEL.map(([k, l]) => <button key={k} type="button" className={`chip ${scorer.match === k ? 'on' : ''}`} onClick={() => onScorer({ ...scorer, match: k })}>{l}</button>)}</div>
              <label className="row small mt8" style={{ gap: 6 }}><input type="checkbox" checked={scorer.args} onChange={() => onScorer({ ...scorer, args: !scorer.args })} />인자 값까지 비교</label>
              <div className="xsmall muted mt8">질문 → inputs (앞선 턴은 대화로) · 기대 답 → expected_response · 기대 도구 호출 → expected_tool_calls · 판정 모델 없이 코드로 채점</div></div>
            <pre className="code-block xsmall mig-scorer" style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{scorerSnippet(scorer.match, scorer.args)}</pre>
          </div></>}
      </Card>
      {pl?.draft_name && <div className="small muted">초안 이름: <span className="mono">{pl.draft_name}</span> — 확인 단계에서 '나만' 초안으로 등록합니다{pl.dup ? ' (같은 이름이 있어 새 이름)' : ''}</div>}
    </div>
  )
}

function RunCard({ task, t, onNext }: { task: string; t: any; onNext: () => void }) {
  const items: any[] = t.data?.items || []
  const allDone = t.data?.state === 'done'
  const failed = items.filter((i) => i.state === 'failed')
  const retry = useMutation({
    mutationFn: (ids?: string[]) => api<any>(`/api/coding/migrate/tasks/${task}/retry`, { method: 'POST', json: { agent_ids: ids || null } }),
    onSuccess: () => { toast('실패한 에이전트를 다시 옮깁니다'); t.refetch() },
    onError: (e: any) => toast(e?.message || '다시 시작하지 못했습니다', 'err'),
  })
  return (
    <>
      <Card pad={false}>
        <div className="between" style={{ padding: '12px 14px' }}><b className="strong">옮기기</b>
          <span className="small muted">{t.data ? taskText(items) : ''}{t.data?.model ? ` · 옮기기 모델 ${short(t.data.model)} · 에이전트 모델 ${short(t.data.agent_model)}` : ''} · 동시에 3개</span></div>
        {!t.data && <div style={{ padding: 14 }}><Loading rows={2} /></div>}
        {items.map((it) => <div key={it.id} className="between mig-row" style={{ padding: '11px 14px', borderTop: '1px solid var(--c-line)', gap: 12 }}>
          <div style={{ minWidth: 180 }}><b className="strong small">{it.name}</b><div className="xsmall muted mono">{it.entry}</div></div>
          <div className="row" style={{ gap: 6, flex: 1 }}>{stepTones(it).map((tone, k) => <Badge key={k} tone={tone}>{MIGRATE_STEPS[k]}</Badge>)}</div>
          <span className="small muted" style={{ minWidth: 70, textAlign: 'right' }}>{{ queued: '대기', running: '진행 중', done: '끝', failed: '실패' }[it.state as string]}{it.seconds != null ? ` · ${it.seconds}초` : ''}</span>
          {it.state === 'failed' && <Button size="xs" disabled={retry.isPending || !allDone} onClick={() => retry.mutate([it.id])}>다시</Button>}
        </div>)}
        {failed.length > 0 && allDone && <div style={{ padding: '10px 14px', borderTop: '1px solid var(--c-line)' }}>
          {failed.map((f) => <div key={f.id} className="small"><b>{f.name}</b> — <span className="muted">{f.error}</span></div>)}
          {failed.length > 1 && <Button size="sm" className="mt8" onClick={() => retry.mutate(undefined)}>실패한 것 모두 다시 ({failed.length})</Button>}</div>}
        {items.filter((i) => i.state === 'done').map((it) => <div key={`s-${it.id}`} className="xsmall muted" style={{ padding: '6px 14px', borderTop: '1px solid var(--c-line-soft)' }}>
          <b>{it.name}</b> — {it.summary || '옮김'} · 바뀜 {diffTotals(it.diffs || []).changed} · 새 파일 {diffTotals(it.diffs || []).added}{it.eval_count ? ` · 평가 세트 ${it.eval_count}행` : ''}</div>)}
      </Card>
      <div className="row" style={{ justifyContent: 'flex-end' }}><Button variant="primary" disabled={!allDone || !items.some((i) => i.state === 'done')} onClick={onNext}>바꿀 코드 보기</Button></div>
    </>
  )
}

function ReviewCard({ task, t }: { task: string; t: any }) {
  const items: any[] = (t.data?.items || []).filter((i: any) => i.state === 'done')
  const [pa, setPa] = useState(items[0]?.id || '')
  const it = items.find((i) => i.id === pa) || items[0]
  const review = useMutation({
    mutationFn: (b: { ids: string[]; ok: boolean }) => api<any>(`/api/coding/migrate/tasks/${task}/review`, { method: 'POST', json: { agent_ids: b.ids, ok: b.ok } }),
    onSuccess: () => t.refetch(),
    onError: (e: any) => toast(e?.message || '확인을 남기지 못했습니다', 'err'),
  })
  const left = items.filter((i) => !i.reviewed)
  if (!it) return null
  return (
    <Card pad={false} className="mig-review">
      <div className="between" style={{ padding: '12px 14px' }}>
        <span className="row" style={{ gap: 6, flexWrap: 'wrap' }}>{items.map((i) => <button key={i.id} type="button" className={`chip ${it.id === i.id ? 'on' : ''}`} onClick={() => setPa(i.id)}>
          {i.name} · {diffTotals(i.diffs || []).files}개 파일{i.reviewed ? ' · 확인함' : ''}</button>)}</span>
        {left.length > 1 && <Button size="sm" disabled={review.isPending} onClick={() => review.mutate({ ids: left.map((i) => i.id), ok: true })}>남은 {left.length}개 모두 확인</Button>}</div>
      <DiffView key={it.id} it={it} />
      <div className="between" style={{ padding: '10px 14px', borderTop: '1px solid var(--c-line)' }}>
        <span className="small muted">{it.reviewed ? '확인함 — 아래에서 저장 · zip · Git 으로 받을 수 있습니다' : '파일마다 차이를 보고 확인하세요 — 확인한 에이전트만 받습니다'}{(it.todo || []).length ? ` · 확인할 일 ${it.todo.length}개` : ''}</span>
        {it.reviewed
          ? <span className="row" style={{ gap: 6 }}><Badge tone="ok">확인함</Badge>{!it.saved && <Button size="sm" disabled={review.isPending} onClick={() => review.mutate({ ids: [it.id], ok: false })}>확인 풀기</Button>}</span>
          : <Button variant="primary" size="sm" className="mig-review-ok" disabled={review.isPending} onClick={() => review.mutate({ ids: [it.id], ok: true })}>차이를 확인했습니다</Button>}</div>
    </Card>
  )
}

function DiffView({ it }: { it: any }) {
  const diffs: FileDiff[] = it.diffs || []
  const [f, setF] = useState(diffs[0]?.path || 'agent.py')
  const [full, setFull] = useState(false)
  const d = diffs.find((x) => x.path === f) || diffs[0]
  const tot = diffTotals(diffs)
  const text: string = (it.files || {})[d?.path || ''] || ''
  return (
    <div style={{ padding: '0 14px 12px' }}>
      <div className="xsmall muted">{it.framework_label} · 바뀜 {tot.changed} · 새로 {tot.added} · 그대로 {tot.same} · +{tot.add} −{tot.del}{it.summary ? ` · ${it.summary}` : ''}</div>
      <div className="tabs mt8" role="tablist">{diffs.map((x) => (
        <button key={x.path} type="button" className={`tab mig-diff-file ${d?.path === x.path ? 'on' : ''}`} onClick={() => { setF(x.path); setFull(false) }}>
          {x.path} <span className="muted">{x.kind === 'same' ? DIFF_KIND.same[0] : `+${x.add}${x.del ? ` −${x.del}` : ''}`}</span></button>))}</div>
      {d && <div className="cd-diff mig-diff">
        <div className="cd-diff-h mig-diff-h"><span>{d.was && d.was !== d.path ? `${d.was} → ${d.path}` : d.path} · {DIFF_KIND[d.kind][0]}</span>
          <span className="row" style={{ gap: 8 }}>{d.kind !== 'same' && <a className="tp-link" onClick={() => setFull(!full)}>{full ? '차이만' : '파일 전체'}</a>}
            <a className="tp-link" onClick={() => navigator.clipboard?.writeText(text).then(() => toast('복사했습니다'))}>복사</a></span></div>
        <div className="mig-diff-view" style={{ maxHeight: 460, overflow: 'auto' }}>
          {full || d.kind === 'same'
            ? <pre className="code-block" style={{ margin: 0 }}>{text}</pre>
            : <>{d.lines.map((l, i) => { const k = lineKind(l); return <div key={i} className={`cd-dl ${k === 'add' || k === 'del' ? k : ''}`}>
              <span className="cd-mk">{k === 'add' ? '+' : k === 'del' ? '−' : ''}</span>{k === 'hunk' ? l : l.slice(1)}</div> })}
              {d.cut > 0 && <div className="cd-dl muted">… {d.cut}줄 더 — '파일 전체'로 보기</div>}</>}
        </div></div>}
      {(it.changes?.length || it.todo?.length) ? <div className="grid g2 mt12" style={{ gap: 12 }}>
        <div><div className="small strong">바꾼 점</div><ul className="small" style={{ margin: '4px 0', paddingLeft: 18 }}>{(it.changes || []).map((c: string, i: number) => <li key={i}>{c}</li>)}</ul></div>
        <div><div className="small strong">확인할 일</div><ul className="small" style={{ margin: '4px 0', paddingLeft: 18 }}>{(it.todo || []).map((c: string, i: number) => <li key={i}>{c}</li>)}</ul></div>
      </div> : null}
    </div>
  )
}

function DestCard({ task, t, onNext }: { task: string; t: any; onNext: () => void }) {
  const items: any[] = t.data?.items || []
  const [folder, setFolder] = useState('')
  const [branch, setBranch] = useState('migrate-to-databricks')
  const reviewed = items.filter((i) => i.state === 'done' && i.reviewed)
  const unsaved = reviewed.filter((i) => !i.saved).length
  const save = useMutation({
    mutationFn: () => api<any>('/api/coding/migrate/save', { method: 'POST', json: { task_id: task, folder: folder.trim() || null } }),
    onSuccess: (r) => { toast(`${r.saved.length}개 에이전트를 워크스페이스 폴더에 저장했습니다`); t.refetch() },
    onError: (e: any) => toast(e?.message || '저장하지 못했습니다', 'err'),
  })
  const git = useQuery({ queryKey: ['coding', 'git', task], queryFn: () => api<any>(`/api/coding/migrate/tasks/${task}/git`), staleTime: 60_000 })
  const put = useMutation({
    mutationFn: () => api<any>(`/api/coding/migrate/tasks/${task}/git`, { method: 'POST', json: { branch } }),
    onSuccess: () => toast('Git 폴더에 옮긴 파일을 넣었습니다 — 브랜치 · 커밋 · 푸시는 Git 폴더 화면에서'),
    onError: (e: any) => toast(e?.message || 'Git 폴더에 넣지 못했습니다', 'err'),
  })
  const g = git.data
  const host = t.data?.host || ''
  const none = !reviewed.length
  return (
    <>
      {none && <Note tone="info">위에서 바꿀 코드를 확인하면 받을 수 있습니다 — 확인한 에이전트만 저장 · zip · Git 으로 넘깁니다</Note>}
      <div className="grid g3" style={{ gap: 12, alignItems: 'start' }}>
        <Card className="mig-ws"><b className="strong">워크스페이스 폴더</b>
          <div className="small muted mt4">에이전트마다 새 폴더 — 덮어쓰지 않습니다. 시험 실행은 이 폴더의 코드를 씁니다</div>
          <Field label="저장할 곳" hint="비우면 /Users/<나>/agents"><input className="input mono" value={folder} placeholder="/Workspace/Users/me@company.com/agents" onChange={(e) => setFolder(e.target.value)} /></Field>
          <Button variant="primary" disabled={save.isPending || !unsaved} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : unsaved ? `확인한 ${unsaved}개 저장` : reviewed.length ? '저장함' : '확인 전'}</Button>
          {items.filter((i) => i.saved).map((i) => <div key={i.id} className="small mt8"><a className="tp-link" target="_blank" rel="noreferrer" href={`${host}/#workspace${i.saved}`}>{i.saved}</a></div>)}
        </Card>
        <Card className="mig-zip"><b className="strong">zip 받기</b>
          <div className="small muted mt4">확인한 에이전트마다 폴더 하나 · agent.py · 배포 파일 · 평가 세트 · 시험 실행 파일</div>
          {none ? <button type="button" className="btn mt12" disabled>zip 내려받기</button> : <a className="btn mt12" href={`/api/coding/migrate/tasks/${task}/zip`} download>zip 내려받기</a>}
          <div className="xsmall muted mt8">저장소에 올리려면</div>
          <pre className="code-block xsmall" style={{ whiteSpace: 'pre-wrap' }}>{`git checkout -b ${branch}\nunzip -o <받은 zip>\ngit add . && git commit -m "Databricks 로 옮기기"\ngit push -u origin ${branch}`}</pre>
        </Card>
        <Card className="mig-git"><b className="strong">Git 저장소로 PR</b>
          {!g && <Loading rows={2} />}
          {g && !g.can_pr && <><Note tone="info">{g.reason}</Note>
            <ul className="small" style={{ margin: '6px 0', paddingLeft: 18 }}>{g.guide.map((x: string) => <li key={x}>{x}</li>)}</ul></>}
          {g?.can_pr && <>
            <div className="small mt4">Git 폴더 <span className="mono">{g.repo.path}</span> · 지금 브랜치 <span className="mono">{g.repo.branch}</span> · 연결 {g.credentials.map((c: any) => c.provider).join(' · ')}</div>
            <Field label="새 브랜치"><input className="input mono" value={branch} onChange={(e) => setBranch(e.target.value)} /></Field>
            <Button variant="primary" disabled={put.isPending || !!put.data || none} onClick={() => put.mutate()}>{put.isPending ? '넣는 중…' : put.data ? '넣음' : 'Git 폴더에 넣기'}</Button>
            {put.data && <div className="small mt8"><ol style={{ margin: '4px 0', paddingLeft: 18 }}>{put.data.steps.map((x: string) => <li key={x}>{x}</li>)}</ol>
              <a className="tp-link" target="_blank" rel="noreferrer" href={put.data.folder_url}>Git 폴더 열기 ↗</a>
              {put.data.pr_url && <> · <a className="tp-link" target="_blank" rel="noreferrer" href={put.data.pr_url}>PR 열기 ↗</a></>}</div>}
          </>}
        </Card>
      </div>
      <div className="row" style={{ justifyContent: 'flex-end' }}><Button variant="primary" disabled={none} onClick={onNext}>확인으로</Button></div>
    </>
  )
}

function CheckCard({ task, t, laterN, rtLater, pjName }: { task: string; t: any; laterN: number; rtLater: number; pjName: string }) {
  const nav = useNavigate()
  const items: any[] = (t.data?.items || []).filter((i: any) => i.state === 'done')
  const [qs, setQs] = useState<Record<string, string>>({})
  const [names, setNames] = useState<Record<string, string>>({})
  const qOf = (it: any) => (qs[it.id] ?? (it.test_defaults || []).join('\n'))
  const running = items.some((i) => i.test?.state === 'running')
  const poll = useQuery({ queryKey: ['coding', 'test', task], enabled: running, refetchInterval: 6000,
    queryFn: () => api<any>(`/api/coding/migrate/tasks/${task}/test`) })
  useEffect(() => { if (poll.data) t.refetch() }, [poll.data])  // eslint-disable-line react-hooks/exhaustive-deps
  const test = useMutation({
    mutationFn: () => api<any>(`/api/coding/migrate/tasks/${task}/test`, { method: 'POST', json: {
      agent_ids: items.filter((i) => i.saved).map((i) => i.id),
      questions: Object.fromEntries(items.map((i) => [i.id, qOf(i).split('\n').map((x: string) => x.trim()).filter(Boolean)])) } }),
    onSuccess: () => { toast('옮긴 코드를 서버리스에서 실행합니다 — 보통 3~6분'); t.refetch() },
    onError: (e: any) => toast(e?.message || '시험 실행을 시작하지 못했습니다', 'err'),
  })
  const reg = useMutation({
    mutationFn: () => api<any>(`/api/coding/migrate/tasks/${task}/register`, { method: 'POST', json: { names } }),
    onSuccess: (r) => { const ok = r.registered.filter((x: any) => x.agent_id).length; toast(`초안 에이전트 ${ok}개를 등록했습니다`, ok ? 'ok' : 'err'); t.refetch() },
    onError: (e: any) => toast(e?.message || '등록하지 못했습니다', 'err'),
  })
  const ev = useMutation({
    mutationFn: (id: string) => api<any>(`/api/coding/migrate/tasks/${task}/eval/${id}`, { method: 'POST' }),
    onSuccess: (r) => { toast(r.eval?.state === 'saved' ? '평가 세트를 넣었습니다' : r.eval?.reason || '아직 넣지 못했습니다', r.eval?.state === 'saved' ? 'ok' : 'err'); t.refetch() },
  })
  const saved = items.filter((i) => i.saved)
  const left = checklist(items, laterN, rtLater)
  return (
    <>
      <Card pad={false} className="mig-try">
        <div className="between" style={{ padding: '12px 14px 4px' }}><b className="strong">시험 실행</b>
          <Button variant="primary" size="sm" disabled={!saved.length || running || test.isPending} title={!saved.length ? '먼저 바꿀 코드 · 받기에서 워크스페이스 폴더에 저장하세요' : undefined}
            onClick={() => test.mutate()}>{running ? '실행 중…' : test.isPending ? '시작 중…' : '시험 실행'}</Button></div>
        <div className="small muted" style={{ padding: '0 14px 8px' }}>저장한 폴더의 옮긴 코드로 서버리스 1회 — 내 권한으로 실행, 트레이스는 폴더 옆 실험에 남습니다{!saved.length ? ' · 먼저 워크스페이스 폴더에 저장하세요' : ''}</div>
        {items.map((it) => { const r = it.test; const [lab, tone] = r ? TEST_LABEL[r.state] || [r.state, 'neutral'] : [it.saved ? '전' : '저장 전', 'outline' as const]; return (
          <div key={it.id} style={{ padding: '10px 14px', borderTop: '1px solid var(--c-line)' }} className="mig-test">
            <div className="between"><b className="strong small">{it.name}</b>
              <span className="row" style={{ gap: 6 }}><Badge tone={tone as any}>{lab}</Badge>
                {r?.run_url && <a className="tp-link small" target="_blank" rel="noreferrer" href={r.run_url}>실행 기록 ↗</a>}
                {r?.experiment_url && <a className="tp-link small" target="_blank" rel="noreferrer" href={r.experiment_url}>실험 ↗</a>}</span></div>
            {!r?.results && it.saved && r?.state !== 'blocked' && <textarea className="input mt8" rows={Math.max(2, qOf(it).split('\n').length)} value={qOf(it)} aria-label={`${it.name} 시험 질문`}
              onChange={(e) => setQs({ ...qs, [it.id]: e.target.value })} disabled={r?.state === 'running'} />}
            {r?.import_error && <Note tone="err">불러오기 실패 — {r.import_error}</Note>}
            {r?.state === 'failed' && !r?.results && r?.message && <div className="small muted mt4">{r.message}</div>}
            {r?.state === 'blocked' && <Blocked r={r} draft={it.draft} onPreview={() => nav(it.draft.build_url)} />}
            {(r?.results || []).map((x: any, i: number) => <div key={i} className="small mt8">
              <div>{x.question}</div>
              <div className={x.error ? '' : 'muted'}>→ {x.error ? `오류 — ${x.error}` : x.answer || '(빈 답)'} <span className="xsmall muted">· {x.seconds}초</span>
                {x.trace_url && <> · <a className="tp-link" target="_blank" rel="noreferrer" href={x.trace_url}>트레이스 ↗</a></>}</div></div>)}
          </div>) })}
      </Card>

      <Card pad={false} className="mig-drafts">
        <div className="between" style={{ padding: '12px 14px 4px' }}><b className="strong">새 초안 에이전트 {items.length}개 <span className="small muted" style={{ fontWeight: 400 }}>· {pjName} 과제 · 나만</span></b>
          <Button variant="primary" size="sm" disabled={reg.isPending || items.every((i) => i.draft)} onClick={() => reg.mutate()}>{reg.isPending ? '등록 중…' : items.every((i) => i.draft) ? '등록함' : '초안으로 등록'}</Button></div>
        <div className="small muted" style={{ padding: '0 14px 8px' }}>지침 · 바꾼 도구 · 세션 · 기억 · 시험 질문 · 평가 세트를 이어받은 코드 방식 초안 — 게시 전까지 나만 봅니다. 같은 이름이 있으면 새 이름으로 넣습니다</div>
        {items.map((it) => { const d = it.draft; return <div key={it.id} className="between" style={{ padding: '10px 14px', borderTop: '1px solid var(--c-line)', gap: 10 }}>
          <div style={{ flex: 1 }}>{d ? <b className="strong small">{d.display_name}</b>
            : <input className="input" style={{ maxWidth: 320 }} aria-label={`${it.name} 초안 이름`} value={names[it.id] ?? it.name.replace(/[_-]+/g, ' ')} onChange={(e) => setNames({ ...names, [it.id]: e.target.value })} />}
            <div className="xsmall muted mt4">{it.framework_label} · 모델 {short(it.model)} · 코드 {it.saved || '저장 전'}{d ? ` · 도구 ${d.tools} · 시험 질문 ${d.questions}` : ''}{d?.renamed ? ` · 같은 이름이 있어 ${d.name}` : ''}</div>
            {d?.eval && d.eval.state !== 'none' && <div className="xsmall mt4">평가 세트 {d.eval.rows}행 — {d.eval.state === 'saved' ? '평가 데이터셋에 넣음' : d.eval.reason}
              {d.eval.state === 'pending' && <> · <a className="tp-link" onClick={() => ev.mutate(it.id)}>다시 넣기</a></>}</div>}</div>
          {d ? <span className="row" style={{ gap: 6 }}><Button size="sm" onClick={() => nav(d.quality_url)}>품질</Button><Button size="sm" variant="primary" onClick={() => nav(d.build_url)}>구성 보기</Button></span>
            : <Badge tone="outline">등록 전</Badge>}</div> })}
        {(reg.data?.registered || []).filter((x: any) => x.error).map((x: any) => <div key={x.id} className="small" style={{ padding: '6px 14px' }}><Note tone="err">{x.error}</Note></div>)}
      </Card>

      <Card pad={false} className="mig-left">
        <div style={{ padding: '12px 14px 4px' }}><b className="strong">남은 수동 작업</b></div>
        {left.map(([title, ok, d], i) => <div key={title} className="between" style={{ padding: '9px 14px', borderTop: '1px solid var(--c-line)' }}>
          <div className="row" style={{ gap: 10 }}><span className="mono xsmall muted">{i + 1}</span><div><b className="strong small">{title}</b><div className="xsmall muted">{d}</div></div></div>
          <Badge tone={ok ? 'ok' : 'warn'}>{ok ? '통과' : '남음'}</Badge></div>)}
        {items.some((i) => (i.todo || []).length) && <div style={{ padding: '9px 14px', borderTop: '1px solid var(--c-line)' }}>
          <div className="small strong">에이전트별 확인할 일</div>
          {items.map((i) => (i.todo || []).length ? <div key={i.id} className="xsmall mt4"><b>{i.name}</b> — {(i.todo || []).join(' · ')}</div> : null)}</div>}
      </Card>
    </>
  )
}

/** 여기서 시험 실행을 못 할 때 — ① 내 PC · Databricks CLI (내 권한) ② 같은 지침 · 도구로 만든 Spec 판을 구성 탭에서 미리보기 */
function Blocked({ r, draft, onPreview }: { r: any; draft?: any; onPreview: () => void }) {
  const alt = r.alternatives || {}
  return (
    <div className="mig-blocked mt8">
      <Note tone="info">{r.message}</Note>
      <div className="grid g2 mt8" style={{ gap: 12, alignItems: 'start' }}>
        <div><div className="small strong">1. 내 PC · CLI 로 시험</div>
          <pre className="code-block xsmall" style={{ whiteSpace: 'pre-wrap' }}>{[...(alt.local || []), '', ...(alt.cli || [])].join('\n')}</pre>
          {alt.run_json && <details className="details"><summary className="xsmall">smoke_run.json</summary>
            <pre className="code-block xsmall" style={{ whiteSpace: 'pre-wrap', maxHeight: 220, overflow: 'auto' }}>{JSON.stringify(alt.run_json, null, 2)}</pre>
            <Button size="xs" icon="copy" onClick={() => navigator.clipboard?.writeText(JSON.stringify(alt.run_json, null, 2)).then(() => toast('복사했습니다'))}>복사</Button></details>}</div>
        <div><div className="small strong">2. 같은 지침 · 도구로 미리보기</div>
          <div className="small muted mt4">옮긴 코드 대신 그 지침 · 바꾼 도구 · 세션 · 기억으로 만든 Spec 판을 공용 런타임에서 내 권한으로 대화해 봅니다</div>
          {draft ? <Button size="sm" variant="primary" className="mt8" onClick={onPreview}>구성 탭에서 미리보기</Button>
            : <div className="xsmall muted mt8">아래 '초안으로 등록' 뒤 이 단추가 생깁니다</div>}</div>
      </div>
    </div>
  )
}
