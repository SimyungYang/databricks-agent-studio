// 에이전트 › 구성원 · 흐름 탭 (목업 MembersFlow · 설계 결정 '여러 에이전트 화면'):
// 부르는 방식 5 · 구성원 목록 ↔ 디자이너 · 그 자리에서 서브에이전트 만들기 · 실행 방식(대화형 · 예약 · 배치).
// 원본 = 에이전트 Spec 초안 (workflow + 감독형은 tools 로 접힘). 저장 = PUT /api/workflows/agents/:id/members.
import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { Badge, Button, Card, Chip, ErrorState, Loading, Modal, Note, Toggle, toast } from '../../shared/kit'
import type { AgentCtx } from '../agents/AgentDetail'
import { flowApi, useFlow, useMembers, type Candidate, type Member, type MembersView } from './api'
import { Designer } from './Designer'
import { Editor } from './FlowTab'
import { batchBlocked, normalize } from './logic'
import { MemberPicker } from './MemberPicker'
import { RunDetailView, RunsList } from './RunsView'
import './workflows.css'

type RunMode = 'chat' | 'sched' | 'rows'
const CHAT_ONLY = new Set(['supervisor', 'handoff'])

export function memberCount(n: number): string {
  return n ? `서브에이전트 ${n} + 대표` : '서브에이전트 없음 — 혼자 답함'
}

export function MembersFlow({ c }: { c: AgentCtx }) {
  const { '*': rest = '' } = useParams()
  const parts = rest.split('/').slice(1)
  const m = useMembers(c.id)
  if (parts[0] === 'runs') return <RunsSection c={c} runId={parts[1]} />
  if (m.isLoading) return <Loading rows={6} />
  if (m.error || !m.data) return <ErrorState error={m.error} onRetry={() => m.refetch()} />
  return <Body c={c} v={m.data} />
}

function RunsSection({ c, runId }: { c: AgentCtx; runId?: string }) {
  const nav = useNavigate()
  const q = useFlow(c.id)
  return (
    <div className="mf">
      <div className="row gap8"><Button size="sm" icon="flow" onClick={() => nav(`/agents/${c.id}/flow?mode=sched`)}>캔버스로</Button></div>
      {runId ? <RunDetailView agentId={c.id} runId={runId} flow={q.data?.workflow ? normalize(q.data.workflow) : null} /> : <RunsList agentId={c.id} />}
    </div>
  )
}

function Body({ c, v }: { c: AgentCtx; v: MembersView }) {
  const qc = useQueryClient()
  const nav = useNavigate()
  const [sp, setSp] = useSearchParams()
  const [view, setView] = useState<'list' | 'graph'>(sp.get('view') === 'graph' ? 'graph' : 'list')
  const [mode, setMode] = useState<RunMode>(() => (sp.get('mode') as RunMode) || (v.mode === 'interactive' ? 'chat' : 'sched'))
  const [picker, setPicker] = useState(false)
  const [edit, setEdit] = useState<Member | null>(null)
  const [confirm, setConfirm] = useState<string | null>(null)
  const pattern = v.pattern || 'supervisor'
  const ms = v.members
  const save = useMutation({
    mutationFn: (b: { pattern: string; members: Partial<Member>[]; rebuild?: boolean }) => flowApi.saveMembers(c.id, b),
    onSuccess: (r) => {
      qc.setQueryData(['workflows', c.id, 'members'], r)
      qc.invalidateQueries({ queryKey: ['workflows', c.id] })
      qc.invalidateQueries({ queryKey: ['builder', 'agent', c.id] })
    },
    onError: (e: any) => toast(e?.message || '저장하지 못했습니다', 'err'),
  })
  const put = (members: Member[], p = pattern, rebuild = false, msg?: string) =>
    save.mutate({ pattern: p, members: members.map(({ id, source, ref, name, when, on }) => ({ id, source, ref, name, when, on })), rebuild },
      { onSuccess: () => msg && toast(msg) })

  // 새 서브에이전트 만들기에서 돌아오면(?added=<id>) 바로 구성원으로 넣음
  const added = sp.get('added')
  const took = useRef(false)
  useEffect(() => {
    if (!added || took.current) return
    took.current = true
    flowApi.candidates(c.id, '', 'draft').then((r) => {
      const hit = r.items.find((x) => x.ref === `hub://${added}`)
      if (hit && !ms.some((x) => x.ref === hit.ref)) put([...ms, { id: '', source: 'hub', ref: hit.ref, name: hit.name, when: '', on: true }], pattern, false, `"${hit.name}" 서브에이전트를 넣었습니다 — 언제 맡기나를 채우세요`)
      sp.delete('added'); setSp(sp, { replace: true })
    }).catch(() => undefined)
  }, [added]) // eslint-disable-line

  const addMs = (cs: Candidate[]) => {
    const nx = cs.filter((x) => !ms.some((m) => m.ref === x.ref)).map((x) => ({ id: '', source: x.source, ref: x.ref, name: x.name, when: '', on: true }) as Member)
    setPicker(false)
    if (nx.length) put([...ms, ...nx], pattern, false, `${nx.map((x) => x.name).join(' · ')} 을(를) 넣었습니다 — 언제 맡기나를 채우세요`)
  }
  const upd = (i: number, ch: Partial<Member>) => put(ms.map((m, j) => (j === i ? { ...m, ...ch } : m)))
  const mv = (i: number, d: number) => { const j = i + d; if (j < 0 || j >= ms.length) return; const x = ms.slice(); [x[i], x[j]] = [x[j], x[i]]; put(x) }
  const rm = (i: number) => put(ms.filter((_, j) => j !== i), pattern, false, `"${ms[i].name}" 을(를) 뺐습니다`)
  const pick = (p: string) => {
    if (p === pattern && v.has_flow) return
    if (v.designed) { setConfirm(p); return }
    put(ms, p, true, `${v.call_patterns.find((x) => x.id === p)?.label} — 그 모양으로 다시 놓았습니다`)
  }
  const newSub = () => {
    const ret = `/agents/${c.id}/flow`
    nav(`/new?project=${encodeURIComponent(c.data.agent.project_key)}&parent=${c.id}&return=${encodeURIComponent(ret)}`)
  }
  const designedLabel = v.designed ? v.rule : null
  const health = useQuery({ queryKey: ['workflows', c.id, 'members', 'health'], queryFn: () => flowApi.membersHealth(c.id), enabled: ms.length > 0, staleTime: 300_000, retry: 0 })
  const alerts = [...(v.alerts || []), ...(health.data?.alerts || [])]
  const rate = (id: string) => health.data?.health?.[id]
  return (
    <div className="mf">
      <Card className="mf-how">
        <div className="mf-head"><h3 style={{ margin: 0 }}>부르는 방식</h3><span className="small muted mf-rule">{designedLabel || `규칙 — ${v.rule}`}</span></div>
        {v.designed && <div className="small muted mt8">만든 방식 — 그래프 · 노드 · 갈래 · 반복은 디자이너에서 정합니다. 아래 방식을 고르면 그 모양으로 다시 놓습니다.</div>}
        <div className="mf-pats" role="radiogroup" aria-label="부르는 방식">
          {v.call_patterns.map((p) => (
            <button key={p.id} type="button" role="radio" aria-checked={pattern === p.id && !v.designed && v.has_flow}
              className={`mf-pat ${pattern === p.id && !v.designed && v.has_flow ? 'on' : ''}`} onClick={() => pick(p.id)} disabled={save.isPending}>
              <b>{p.label}</b><span className="pic">{p.pic}</span><span className="small muted">{p.summary}</span>
            </button>
          ))}
        </div>
      </Card>

      {alerts.length > 0 && (
        <Card className="mf-notes" aria-label="구성원 알림">
          <div className="row gap8"><b>구성원 알림</b><Badge tone="warn">{alerts.length}</Badge></div>
          {alerts.map((a) => (
            <Note key={a.kind + a.member} tone={a.kind === 'failure_rate' ? 'err' : a.kind === 'draft' ? 'warn' : 'info'}
              actions={a.kind === 'new_version' || a.kind === 'failure_rate' ? <Button size="xs" onClick={() => setView('graph')}>미리보기로 확인</Button> : undefined}>{a.text}</Note>
          ))}
          {health.data?.source && <div className="small muted">실패율 — {health.data.source}</div>}
        </Card>
      )}

      <div className="mf-head">
        <div className="row gap8"><h3 style={{ margin: 0 }}>구성원</h3><Badge tone="info">{memberCount(ms.filter((m) => m.on).length)}</Badge></div>
        <div className="seg mf-view" role="group" aria-label="보기">
          {([['list', '목록'], ['graph', '디자이너']] as const).map(([k, l]) => <button key={k} type="button" className={view === k ? 'on' : ''} onClick={() => setView(k)}>{l}</button>)}
        </div>
      </div>

      {view === 'graph'
        ? <Designer c={c} onSaved={() => qc.invalidateQueries({ queryKey: ['workflows', c.id, 'members'] })} />
        : <div className="mf-grid">
            <Card className="mf-card lead">
              <div className="row between"><span className="mf-n">{v.lead.name}</span><Badge tone="neutral">초안</Badge></div>
              <Badge tone="brand">대표 (이 에이전트)</Badge>
              <Kv k="하는 일" v={v.lead.description || '—'} />
              <Kv k="쓰는 도구" v={v.lead.tools.join(' · ') || '없음'} />
              <Kv k="모델" v={modelLabel(v.lead.model)} />
            </Card>
            {ms.map((m, i) => (
              <Card key={m.id || m.ref} className={`mf-card ${m.on ? '' : 'off'}`}>
                <div className="row between"><span className="mf-n">{m.name || m.ref}</span>
                  <Toggle on={m.on} onChange={(on) => upd(i, { on })} label={`${m.name} 켜기`} /></div>
                <div className="row gap8"><Badge tone={m.draft ? 'warn' : 'outline'}>{m.kind_label}</Badge><span className="small muted">{m.status}{m.semver ? ` ${m.semver}` : ''}</span></div>
                {m.draft && <div className="small" style={{ color: 'var(--c-warn)' }}>게시 전 — 이 에이전트를 먼저 게시해야 대표가 부를 수 있습니다{pattern !== 'supervisor' ? ' (흐름 미리보기는 초안으로 부름)' : ''}</div>}
                {m.usable === false && <div className="small" style={{ color: 'var(--c-err)' }}>지금 이 에이전트를 쓸 권한이 없습니다 — 허브에서 접근을 요청하세요</div>}
                {v.mode !== 'interactive' && batchBlocked({ source: m.source, ref: m.ref, name: m.name }) && <div className="small muted">예약 · 배치에서는 부르지 않음 — 대화형에서만</div>}
                {rate(m.id) && <div className="small muted">최근 7일 {rate(m.id)!.calls}회 · 실패 {(rate(m.id)!.rate * 100).toFixed(1)}%</div>}
                <Kv k="하는 일" v={m.description || '—'} />
                <Kv k="언제 맡기나" v={m.when || '비어 있음 — 채워야 대표가 고릅니다'} empty={!m.when} />
                <Kv k="쓰는 도구" v={(m.tools || []).join(' · ') || '없음'} />
                <Kv k="모델" v={modelLabel(m.model)} />
                <div className="mf-acts">
                  <Button size="xs" disabled={!i} onClick={() => mv(i, -1)} aria-label="위로">↑</Button>
                  <Button size="xs" disabled={i === ms.length - 1} onClick={() => mv(i, 1)} aria-label="아래로">↓</Button>
                  <Button size="xs" onClick={() => setEdit(m)}>고치기</Button>
                  <Button size="xs" variant="danger" onClick={() => rm(i)}>빼기</Button>
                  {m.agent_id && <Button size="xs" onClick={() => nav(`/agents/${m.agent_id}`)}>열기</Button>}
                </div>
              </Card>
            ))}
            <Card className="mf-card add">
              <b>서브에이전트 더하기</b>
              <Button size="sm" onClick={() => setPicker(true)}>기존 에이전트 넣기</Button>
              <Button size="sm" variant="primary" onClick={newSub}>새 서브에이전트 만들기</Button>
              <div className="small muted">사내 게시본 · 이 과제 초안 · Genie 에이전트 · 외부 (A2A) — 내가 쓸 수 있는 것만</div>
            </Card>
          </div>}

      <RunBox c={c} v={v} mode={mode} setMode={(x) => { setMode(x); sp.set('mode', x); setSp(sp, { replace: true }) }} />

      {picker && <MemberPicker agentId={c.id} exclude={ms.map((m) => m.ref)} onClose={() => setPicker(false)} onAdd={addMs} />}
      {edit && <EditMember m={edit} onClose={() => setEdit(null)} onSave={(ch) => { const i = ms.findIndex((x) => x === edit); setEdit(null); upd(i, ch) }} />}
      {confirm && (
        <Modal title="부르는 방식 바꾸기" onClose={() => setConfirm(null)}
          footer={<><Button onClick={() => setConfirm(null)}>취소</Button><Button variant="primary" onClick={() => { put(ms, confirm, true, '그 모양으로 다시 놓았습니다'); setConfirm(null) }}>바꾸기</Button></>}>
          디자이너에서 그린 노드 · 갈래가 "{v.call_patterns.find((x) => x.id === confirm)?.label}" 모양으로 바뀝니다. 구성원은 그대로 둡니다.
        </Modal>
      )}
    </div>
  )
}

/** 모델 서비스 이름 → 화면 글자 (과제 모델 서비스 agt_<과제>.<키> 는 '과제 모델 · 키'). */
export function modelLabel(svc?: string | null): string {
  if (!svc) return '과제 기본 모델'
  const p = svc.split('.')
  if (p.length === 3 && p[1].startsWith('agt_')) return `과제 모델 · ${p[2]}`
  return p[p.length - 1]
}

function Kv({ k, v, empty }: { k: string; v: string; empty?: boolean }) {
  return <div className={`mf-kv ${empty ? 'empty' : ''}`}><span className="k">{k}</span><span className="v">{v}</span></div>
}

function EditMember({ m, onClose, onSave }: { m: Member; onClose: () => void; onSave: (ch: Partial<Member>) => void }) {
  const [when, setWhen] = useState(m.when)
  const [name, setName] = useState(m.name)
  return (
    <Modal title={`${m.name} — 언제 맡기나`} onClose={onClose} footer={<Button variant="primary" onClick={() => onSave({ when: when.trim(), name: name.trim() || m.name })}>저장</Button>}>
      <div className="small muted mb8">대표 · 분류가 이 문장을 보고 맡길 곳을 고릅니다</div>
      <label className="label">언제 맡기나</label>
      <input className="input" autoFocus value={when} placeholder="예) 실적 · 달성률 질문이 오면" onChange={(e) => setWhen(e.target.value)} />
      <label className="label mt8">흐름에 보일 이름</label>
      <input className="input" value={name} onChange={(e) => setName(e.target.value)} />
    </Modal>
  )
}

const STARTS: { id: string; label: string; desc: string; modes: RunMode[] }[] = [
  { id: 'from-members', label: '구성원을 순서대로', desc: '지금 구성원 중 Genie 에이전트를 순차로 이어 정한 때에 돌립니다', modes: ['sched'] },
  { id: 'rows', label: '표의 행마다 처리', desc: 'SQL 로 행을 읽어 행마다 같은 일을 맡기고 결과를 모읍니다', modes: ['rows'] },
  { id: 'fan', label: '나눠 돌리고 합치기', desc: '여러 에이전트를 동시에 돌리고 결과를 묶습니다', modes: ['sched'] },
  { id: 'blank', label: '빈 캔버스', desc: '노드를 하나씩 더해 직접 그립니다', modes: ['sched', 'rows'] },
]

function RunBox({ c, v, mode, setMode }: { c: AgentCtx; v: MembersView; mode: RunMode; setMode: (m: RunMode) => void }) {
  const qc = useQueryClient()
  const nav = useNavigate()
  const flow = useFlow(c.id)
  const wf = flow.data?.workflow ? normalize(flow.data.workflow) : null
  const chatOnly = !wf || CHAT_ONLY.has(wf.pattern)
  const scheduled = !!wf && wf.run.mode !== 'interactive'
  const hasRows = !!wf?.nodes.some((n) => n.kind === 'loop' && n.loop?.mode === 'for_each')
  const [busy, setBusy] = useState(false)
  const setRun = async (m: 'interactive' | 'both') => {
    if (!wf) return
    setBusy(true)
    try {
      await flowApi.save(c.id, { ...wf, run: { ...wf.run, mode: m } })
      await qc.invalidateQueries({ queryKey: ['workflows', c.id] })
      qc.invalidateQueries({ queryKey: ['builder', 'agent', c.id] })
    } catch (e: any) { toast(e?.message || '저장하지 못했습니다', 'err') } finally { setBusy(false) }
  }
  const start = async (id: string) => {
    setBusy(true)
    try {
      if (id === 'from-members' || id === 'fan') {
        // 예약 · 배치는 게시 에이전트를 못 부름(리드 결정) — Genie 구성원만으로 흐름을 놓고, 뺀 구성원은 알림
        const ok = v.members.filter((m) => !batchBlocked({ source: m.source, ref: m.ref, name: m.name }))
        const out = v.members.filter((m) => !ok.includes(m))
        if (!ok.length) { toast('예약 · 배치로 부를 수 있는 구성원(Genie 에이전트)이 없습니다 — 빈 캔버스에서 모델 호출 · SQL · UC 함수 노드로 만드세요', 'err'); return }
        if (out.length) toast(`${out.map((m) => m.name).join(' · ')} 은(는) 예약 · 배치에서 부를 수 없어 뺐습니다 — 대화형 흐름에는 그대로 남습니다`)
        await flowApi.saveMembers(c.id, { pattern: id === 'fan' ? 'parallel' : 'sequential', members: ok, rebuild: true })
        const f = normalize((await flowApi.get(c.id)).workflow)
        await flowApi.save(c.id, { ...f, run: { ...f.run, mode: 'both' } })
      } else {
        const base = (await flowApi.pattern('custom')).workflow!
        const f = normalize(base)
        if (id === 'rows') {
          const first = v.members.find((m) => !batchBlocked({ source: m.source, ref: m.ref, name: m.name })) // Genie 만 (예약 · 배치 규칙)
          f.nodes = [
            { id: 'start', kind: 'input', name: '시작', ui: { x: 60, y: 200 } },
            { id: 'rows', kind: 'code', name: '행 읽기', lang: 'sql', code: 'SELECT * FROM 카탈로그.스키마.표 LIMIT 20', ui: { x: 300, y: 200 } },
            { id: 'each', kind: 'loop', name: '행마다', ui: { x: 540, y: 200 }, loop: { mode: 'for_each', items: '{{nodes.rows.output}}', body: ['work'], max_iterations: 3, concurrency: 2 } },
            first
              ? { id: 'work', kind: 'agent', name: first.name, ui: { x: 780, y: 320 }, input: '{{item}}', target: { source: first.source, ref: first.ref, name: first.name } }
              : { id: 'work', kind: 'llm', name: '행 처리', ui: { x: 780, y: 320 }, input: '{{item}}', instructions: '이 행을 읽고 한 줄로 정리합니다', tools: [] },
            { id: 'finish', kind: 'output', name: '끝', template: '{{nodes.each.output}}', ui: { x: 1020, y: 200 } },
          ]
          f.edges = [{ from: 'start', to: 'rows' }, { from: 'rows', to: 'each' }, { from: 'each', to: 'finish' }]
        }
        await flowApi.save(c.id, { ...f, run: { ...f.run, mode: 'both' } })
      }
      await qc.invalidateQueries({ queryKey: ['workflows', c.id] })
      qc.invalidateQueries({ queryKey: ['workflows', c.id, 'members'] })
      toast('예약 · 배치 흐름을 만들었습니다 — 일정을 정하고 배치 작업을 만드세요')
    } catch (e: any) { toast(e?.message || '만들지 못했습니다', 'err') } finally { setBusy(false) }
  }
  const desc = mode === 'chat' ? '질문이 올 때마다 대표가 부르는 방식대로 서브에이전트를 부릅니다'
    : mode === 'sched' ? '정한 때에 정한 순서로 돌고 결과 · 알림으로 끝납니다 — Lakeflow Jobs 로 돕니다. 사내 게시 에이전트는 부르지 않고 Genie · UC 함수 · 모델 호출 · 코드 노드만 돕니다'
      : '표의 행마다 같은 흐름을 돌려 결과를 모읍니다 — Lakeflow Jobs 의 For each 로 돕니다. 사내 게시 에이전트는 부르지 않고 Genie · UC 함수 · 모델 호출 · 코드 노드만 돕니다'
  return (
    <>
      <Card className="mf-run">
        <div className="mf-head"><h3 style={{ margin: 0 }}>실행 방식</h3>
          <div className="seg" role="group" aria-label="실행 방식">
            {([['chat', '대화형'], ['sched', '예약 실행'], ['rows', '배치 (표의 행마다)']] as const).map(([k, l]) =>
              <button key={k} type="button" className={mode === k ? 'on' : ''} onClick={() => setMode(k)}>{l}</button>)}
          </div></div>
        <div className="small muted mt8">{desc}</div>
        {mode === 'chat' && scheduled && <div className="row gap8 mt8"><span className="small">이 흐름은 예약 · 배치로도 돕니다</span>
          <Button size="xs" disabled={busy} onClick={() => setRun('interactive')}>대화형만 쓰기</Button></div>}
      </Card>
      {mode !== 'chat' && (
        wf && scheduled && !chatOnly && (mode === 'sched' || hasRows)
          ? <div className="mf-sched">
              <div className="row gap8 mb8"><Chip on icon="flow">캔버스</Chip><Chip icon="history" onClick={() => nav(`/agents/${c.id}/flow/runs`)}>실행 이력</Chip></div>
              <Editor key={JSON.stringify(wf.run.mode) + wf.nodes.length} c={c} initial={wf} serverIssues={flow.data?.issues || []} />
            </div>
          : <>
              {wf && chatOnly && <Note tone="info">지금 부르는 방식({v.call_patterns.find((p) => p.id === wf.pattern)?.label})은 대화형으로만 돕니다 — 예약 · 배치는 아래 시작점에서 정한 순서의 흐름을 만듭니다</Note>}
              {wf && !chatOnly && !scheduled && mode === 'sched' && <Note tone="info" actions={<Button size="sm" variant="primary" disabled={busy} onClick={() => setRun('both')}>예약으로도 돌리기</Button>}>지금 흐름을 그대로 정한 때에도 돌릴 수 있습니다</Note>}
              <div className="mf-grid">
                {STARTS.filter((s) => s.modes.includes(mode)).map((s) => (
                  <Card key={s.id} className="mf-card" onClick={() => !busy && start(s.id)}>
                    <b>{s.label}</b><span className="small muted">{s.desc}</span><span className="small muted">Lakeflow Jobs</span>
                  </Card>
                ))}
              </div>
            </>
      )}
    </>
  )
}
