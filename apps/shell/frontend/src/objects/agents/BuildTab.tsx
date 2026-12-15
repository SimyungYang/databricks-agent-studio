// 구성 탭 — 3분할 작업 공간 (spec 5.6): 왼쪽 부품 카드(핵심 = 지침 · 스킬, 나머지는 "더하기") · 가운데 초안 미리보기 대화 · 오른쪽 점검.
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Route, Routes, useNavigate } from 'react-router-dom'
import { api } from '../../api/client'
import {
  Badge, Button, Chip, Details, Drawer, ErrorState, Icon, Loading, Modal, Note, Progress, Ring, SkillPicker, Toggle, toast,
  type SkillPick,
} from '../../shared/kit'
import { ChatPanel } from '../hub/ChatPanel'
import type { AgentCtx } from './AgentDetail'
import { leaf, readiness, spec, useGate, usePreview, type BuilderAgent } from './api'
import { dataSpec, specModelService, withModelService, type DataPick } from '../create/draft'
import { AiFill, LangChips, RunModeLine, type FillCtx } from '../create/ai'
import { DataPickModal, ModelLine, ToolPickModal, modelOfService, useModels, useServices } from '../create/pickers'
import { MemorySetting, type MemoryValue } from '../knowledge/MemorySetting'

const SpecForm = lazy(async () => ({ default: (await import('../../modules/build/SpecForm')).SpecForm }))
const RISK = [['read', '조회만'], ['write', '변경까지']] as const

function useSave(id: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { kind: 'form'; prompt: string; skills: string[] } | { kind: 'draft'; spec: any }) =>
      body.kind === 'form'
        ? api<any>(`/api/builder/agents/${id}/form`, { method: 'PUT', json: { prompt: body.prompt, skills: body.skills } })
        : api<any>(`/api/builder/agents/${id}/draft`, { method: 'PUT', json: { spec: body.spec } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['builder', 'agent', id] }); qc.invalidateQueries({ queryKey: ['builder', 'preview', id] }) },
  })
}

function Sec({ title, summary, status, open, onToggle, bad, children }:
  { title: string; summary: ReactNode; status?: ReactNode; open: boolean; onToggle: () => void; bad?: boolean; children?: ReactNode }) {
  return (
    <div className={`sec ${open ? 'open' : ''} ${bad ? 'bad' : ''}`}>
      <button type="button" className="sec-h" onClick={onToggle} aria-expanded={open}>
        <div style={{ minWidth: 0 }}><div className="tt">{title}</div><div className="ss">{summary}</div></div>
        <span className="st">{status}<Icon name={open ? 'chevron-down' : 'chevron-right'} size={16} /></span>
      </button>
      {open && <div className="sec-b">{children}</div>}
    </div>
  )
}

function fillCtxOf(d: BuilderAgent, names: Record<string, string> = {}): FillCtx {
  const s = spec(d)
  const tools: any[] = s.tools || []
  return { project_key: d.agent.project_key, name: d.agent.display_name, instructions: s.instructions?.text || '',
    data: [...(s.knowledge || []).map((k: any) => names[k.block] || leaf(k.block)), ...tools.filter((t) => t.kind === 'genie_agent').map((t) => names[t.space_id] || t.description || '데이터 질문')],
    tools: tools.filter((t) => t.kind !== 'genie_agent').map((t) => t.description || t.id), skills: (s.skills || []).map((x: any) => leaf(x.ref)) }
}

/** 소개(허브 카드) · 답 언어 — 초안 Spec metadata.description · metadata.language. 게시 전에는 목록 · 허브 카드 소개도 같이 바뀜. */
function IntroBlock({ d, names }: { d: BuilderAgent; names: Record<string, string> }) {
  const md = d.agent.draft_spec?.metadata || {}
  const [text, setText] = useState<string>(md.description || '')
  const { save, put } = useDraftSave(d)
  useEffect(() => { setText(md.description || '') }, [d.agent.draft_updated_at]) // eslint-disable-line
  const dirty = text !== (md.description || '')
  return (
    <div className="mt12">
      <div className="between"><span className="small strong">소개 <span className="muted" style={{ fontWeight: 400 }}>— 허브 카드 · 목록에 보임</span></span>
        <AiFill field="intro" ctx={fillCtxOf(d, names)} onFill={(v) => v.text && setText(v.text)} /></div>
      <div className="row mt8" style={{ gap: 6 }}>
        <input className="input grow" value={text} maxLength={300} onChange={(e) => setText(e.target.value)} aria-label="소개"
          placeholder="누가 무엇을 물으면 무엇을 근거로 어떻게 답하는지 한두 문장" />
        <Button size="xs" disabled={!dirty || save.isPending} onClick={() => put((n) => { n.metadata.description = text.trim() }, '소개를 저장했습니다')}>저장</Button>
      </div>
      <LangChips value={md.language} disabled={save.isPending}
        onChange={(v) => v !== (md.language || 'ko') && put((n) => { n.metadata.language = v }, `답 언어: ${v === 'multi' ? '질문 언어 따름' : v === 'en' ? '영어' : '한국어'}`)} />
      <ErrorState error={save.error} compact />
    </div>
  )
}

function InstructionsCard({ d, open, onToggle, names }: { d: BuilderAgent; open: boolean; onToggle: () => void; names: Record<string, string> }) {
  const s = spec(d)
  const [text, setText] = useState<string>(s.instructions?.text || '')
  const [state, setState] = useState<'idle' | 'dirty' | 'saved' | 'error'>('idle')
  const save = useSave(d.agent.id)
  const first = useRef(true)
  useEffect(() => { setText(s.instructions?.text || '') }, [d.agent.draft_updated_at]) // eslint-disable-line
  useEffect(() => {
    if (first.current) { first.current = false; return }
    if (text === (s.instructions?.text || '')) return
    setState('dirty')
    const t = setTimeout(() => save.mutate({ kind: 'form', prompt: text || ' ', skills: (s.skills || []).map((x: any) => x.ref) },
      { onSuccess: () => setState('saved'), onError: () => setState('error') }), 1200)
    return () => clearTimeout(t)
  }, [text]) // eslint-disable-line
  const empty = !text.trim()
  return (
    <Sec title="지침" summary="무엇을 · 어떤 말투로 · 어디까지" open={open} onToggle={onToggle} bad={empty}
      status={empty ? <Badge tone="warn">비었음</Badge> : <Badge tone="ok">작성됨</Badge>}>
      <div className="between mt8"><span className="xsmall muted">역할 · 근거 · 답 형식 · 하지 말 것</span>
        <AiFill field="instructions" ctx={fillCtxOf(d, names)} onFill={(v) => v.text && setText(v.text)} /></div>
      <textarea className="textarea mt8" rows={9} value={text} onChange={(e) => setText(e.target.value)}
        placeholder="역할 · 답 형식 · 하지 말아야 할 일을 적어 주세요" />
      {empty && <div className="chips mt8">{['답은 3문장 이내로, 근거 문서와 조항을 붙인다', '모르면 추측하지 말고 담당 부서를 안내한다', '금액 · 날짜는 표로 정리한다']
        .map((e) => <button type="button" key={e} className="chip sm" onClick={() => setText((t) => (t ? `${t}\n- ${e}` : `- ${e}`))}>{e}</button>)}</div>}
      <div className="between mt8 xsmall muted">
        <span>{{ idle: '버전 기록은 게시 탭에서 봅니다', dirty: '고치는 중 — 곧 자동 저장', saved: '자동 저장됨', error: '저장하지 못했습니다' }[state]}</span>
      </div>
      <IntroBlock d={d} names={names} />
    </Sec>
  )
}

function SkillsCard({ c, open, onToggle }: { c: AgentCtx; open: boolean; onToggle: () => void }) {
  const d = c.data
  const s = spec(d)
  const pinned: SkillPick[] = (s.skills || []).map((x: any) => ({ ref: x.ref, name: leaf(x.ref) }))
  const ad = s.skills_auto_discover || { enabled: false, scope: ['project', 'standard'], certified_only: true, risk_max: 'read', max_loads: 3 }
  const [picker, setPicker] = useState(false)
  const save = useSave(d.agent.id)
  const setPinned = (list: SkillPick[]) => save.mutate({ kind: 'form', prompt: s.instructions?.text || ' ', skills: list.map((x) => x.ref) })
  const setAd = (patch: any) => {
    const next = JSON.parse(JSON.stringify(d.agent.draft_spec))
    next.spec.skills_auto_discover = { ...ad, ...patch }
    save.mutate({ kind: 'draft', spec: next })
  }
  const move = (i: number) => { const n = [...pinned];[n[i - 1], n[i]] = [n[i], n[i - 1]]; setPinned(n) }
  return (
    <Sec title="스킬" summary={`고정 ${pinned.length}개${ad.enabled ? ' · 자동 찾기 켬' : ''}`} open={open} onToggle={onToggle}
      status={<Badge tone="outline">{pinned.length}</Badge>}>
      <div className="small strong mt8">고정 스킬 <span className="muted" style={{ fontWeight: 400 }}>— 늘 쓰는 핵심, 위에서부터 먼저</span></div>
      {pinned.length === 0 && <div className="small muted mt8">고정 스킬이 없습니다. 지침을 읽고 맞는 스킬을 추천해 드립니다.</div>}
      {pinned.map((p, i) => (
        <div className="att" key={p.ref}>
          <span className="strong">{i + 1}</span>
          <div style={{ minWidth: 0 }}><div className="an ellipsis">{p.name}</div></div>
          <span className="x row">
            {i > 0 && <button type="button" className="btn ghost xs" aria-label="앞으로" onClick={() => move(i)}>↑</button>}
            <button type="button" className="btn ghost xs" aria-label="빼기" onClick={() => setPinned(pinned.filter((x) => x.ref !== p.ref))}>×</button>
          </span>
        </div>
      ))}
      {pinned.length > 8 && <Note tone="warn">고정 스킬은 8개 이하를 권장합니다. 나머지는 자동 찾기로 두세요.</Note>}
      <button type="button" className="add-line" onClick={() => setPicker(true)}>스킬 더하기 — 추천 · 묶음 · 검색</button>
      <div className="between mt16">
        <div><div className="small strong">자동 찾기</div><div className="xsmall muted">고정하지 않은 스킬도 질문에 맞으면 실행 중 찾아 씁니다</div></div>
        <Toggle on={!!ad.enabled} onChange={(v) => setAd({ enabled: v })} label="자동 찾기" disabled={save.isPending} />
      </div>
      {ad.enabled && (
        <div className="stack tight mt8">
          <div className="xsmall muted">찾을 범위</div>
          <div className="chips">
            {(['project', 'standard'] as const).map((k) => (
              <Chip key={k} size="sm" on={(ad.scope || []).includes(k)}
                onClick={() => { const cur: string[] = ad.scope || []; const n = cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]; if (n.length) setAd({ scope: n }) }}>
                {k === 'project' ? '내 과제' : '표준'}</Chip>
            ))}
            <Badge tone="ok">인증된 것만</Badge>
          </div>
          <div className="grid g2">
            <label className="xsmall muted">위험도 상한
              <select className="select mt8" value={ad.risk_max} onChange={(e) => setAd({ risk_max: e.target.value })}>{RISK.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
            <label className="xsmall muted">한 답에 최대
              <select className="select mt8" value={ad.max_loads} onChange={(e) => setAd({ max_loads: Number(e.target.value) })}>{[1, 2, 3, 5].map((n) => <option key={n} value={n}>{n}개</option>)}</select></label>
          </div>
        </div>
      )}
      <ErrorState error={save.error} compact />
      {picker && <SkillPicker projectKey={d.agent.project_key} instruction={s.instructions?.text || ''} value={pinned}
        onClose={() => setPicker(false)} onApply={(v) => { setPinned(v); setPicker(false) }} />}
    </Sec>
  )
}

// ── 예시 질문 (metadata.example_questions — 허브 카드 · 대화 시작 칩 · 첫 평가) ───────────────────────────────
function ExamplesCard({ d, open, onToggle, names }: { d: BuilderAgent; open: boolean; onToggle: () => void; names: Record<string, string> }) {
  const cur: string[] = d.agent.draft_spec?.metadata?.example_questions || []
  const [qs, setQs] = useState<string[]>(cur)
  const { save, put } = useDraftSave(d)
  useEffect(() => { setQs(cur) }, [d.agent.draft_updated_at]) // eslint-disable-line
  const clean = qs.map((q) => q.trim()).filter(Boolean).slice(0, 5)
  const dirty = JSON.stringify(clean) !== JSON.stringify(cur)
  return (
    <Sec title="예시 질문" summary={cur.length ? cur.slice(0, 2).join(' · ') : '없음 — 템플릿 예시를 씀'} open={open} onToggle={onToggle}
      status={<Badge tone="outline">{cur.length}</Badge>}>
      <div className="between mt8"><span className="xsmall muted">허브 카드 · 대화 시작 칩 · 첫 품질 평가에 씁니다 (5개까지)</span>
        <AiFill field="questions" ctx={fillCtxOf(d, names)} onFill={(v) => v.questions?.length && setQs(v.questions.slice(0, 5))} /></div>
      {qs.map((q, i) => (
        <div className="row mt8" key={i} style={{ gap: 6 }}>
          <input className="input grow" value={q} maxLength={200} aria-label={`예시 질문 ${i + 1}`} onChange={(e) => setQs(qs.map((x, j) => (j === i ? e.target.value : x)))} />
          <button type="button" className="btn ghost xs" aria-label="빼기" onClick={() => setQs(qs.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <div className="between mt8">
        {qs.length < 5 ? <button type="button" className="link small" onClick={() => setQs([...qs, ''])}>질문 더하기</button> : <span />}
        <Button size="xs" variant="primary" disabled={!dirty || save.isPending} onClick={() => put((n) => { n.metadata.example_questions = clean }, '예시 질문을 저장했습니다')}>저장</Button>
      </div>
      <ErrorState error={save.error} compact />
    </Sec>
  )
}

// ── 모델 · 도구 · 데이터 (T190C — 실제 편집) ─────────────────────────────────────────────
function useDraftSave(d: BuilderAgent) {
  const save = useSave(d.agent.id)
  const put = (fn: (next: any) => void, done?: string) => {
    const next = JSON.parse(JSON.stringify(d.agent.draft_spec))
    fn(next)
    save.mutate({ kind: 'draft', spec: next }, { onSuccess: () => done && toast(done) })
  }
  return { save, put }
}

function ModelCard({ d, open, onToggle }: { d: BuilderAgent; open: boolean; onToggle: () => void }) {
  const pk = d.agent.project_key
  const ms = useModels(pk)
  const sv = useServices(pk)
  const qc = useQueryClient()
  const { save, put } = useDraftSave(d)
  const svc = specModelService(d.agent.draft_spec)
  const model = modelOfService(svc, sv.data, ms.data?.items)
  const ensure = useMutation({
    mutationFn: (m: string | null) => m ? api<any>(`/api/model/services/${pk}/models`, { method: 'POST', json: { model: m } }) : Promise.resolve({ service: sv.data?.base_service, state: 'base' }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['create', 'services', pk] })
      const next = withModelService(d.agent.draft_spec, r.service)
      put((n) => { n.spec.model = next.spec.model }, r.state === 'created' ? `모델 서비스 ${String(r.service).split('.').slice(1).join('.')}를 만들고 바꿨습니다` : '모델을 바꿨습니다')
    },
  })
  const label = (ms.data?.items || []).find((m) => m.name === (model || sv.data?.base_model))?.label
  return (
    <Sec title="모델" summary={svc ? `${label || ''}${model ? '' : ' · 과제 기본'}` : '과제 기본 모델'} open={open} onToggle={onToggle}
      status={model ? <Badge tone="outline">직접 고름</Badge> : null}>
      <ModelLine project={pk} model={model} disabled={ensure.isPending || save.isPending} onPick={(m) => ensure.mutate(m)} />
      {ensure.isPending && <div className="xsmall muted mt8">과제 모델 서비스를 확인하는 중…</div>}
      <ErrorState error={ensure.error || save.error} compact />
    </Sec>
  )
}

function ToolsCard({ d, open, onToggle }: { d: BuilderAgent; open: boolean; onToggle: () => void }) {
  const s = spec(d)
  const tools: any[] = (s.tools || []).filter((t: any) => ['mcp_service', 'uc_function', 'app_mcp', 'sandbox'].includes(t.kind))
  const [pick, setPick] = useState(false)
  const { save, put } = useDraftSave(d)
  const qc = useQueryClient()
  return (
    <Sec title="도구" summary={tools.length ? tools.map((t) => t.description || t.id).slice(0, 2).join(' · ') : '도구 없음'} open={open} onToggle={onToggle}
      status={<Badge tone="outline">{tools.length}</Badge>}>
      {tools.map((t) => (
        <div className="att" key={t.id}>
          <div style={{ minWidth: 0 }}><div className="an ellipsis" title={t.description || t.id}>{t.description || t.id}</div>
            <div className="xsmall muted">{(t.service || t.function || t.kind).split('.').pop()} · {t.approval === 'ask' ? '실행 전 확인' : '확인 없이 실행'}
              {' · '}<button type="button" className="link xsmall" disabled={save.isPending} title="실행하기 전에 쓰는 사람에게 확인 카드를 띄웁니다"
                onClick={() => put((n) => { const x = n.spec.tools.find((y: any) => y.id === t.id); x.approval = x.approval === 'ask' ? 'none' : 'ask' },
                  t.approval === 'ask' ? '확인 없이 실행합니다' : '실행 전에 확인을 받습니다')}>{t.approval === 'ask' ? '확인 끄기' : '확인 받기'}</button></div></div>
          <span className="x"><button type="button" className="btn ghost xs" aria-label="떼기" disabled={save.isPending}
            onClick={() => put((n) => { n.spec.tools = n.spec.tools.filter((x: any) => x.id !== t.id) }, '도구를 뗐습니다')}>×</button></span>
        </div>
      ))}
      <button type="button" className="add-line" onClick={() => setPick(true)}>도구 더하기 — UC 함수 · HTTP 연결 · MCP 서버 · 에이전트</button>
      <div className="xsmall muted mt8">쓰기 · 외부 전송 도구도 '나만' 초안에는 바로 붙여 시험합니다 — 부를 때 확인 카드, 공개 · 게시 때 과제 오너 승인.</div>
      <ErrorState error={save.error} compact />
      {pick && <ToolPickModal project={d.agent.project_key} agentId={d.agent.id} taken={[]}
        onClose={() => { setPick(false); qc.invalidateQueries({ queryKey: ['builder', 'preview', d.agent.id] }); qc.invalidateQueries({ queryKey: ['workflows', 'members', d.agent.id] }) }} />}
    </Sec>
  )
}

function DataCard({ d, open, onToggle, names }: { d: BuilderAgent; open: boolean; onToggle: () => void; names: Record<string, string> }) {
  const s = spec(d)
  const kn: any[] = s.knowledge || []
  const genie: any[] = (s.tools || []).filter((t: any) => t.kind === 'genie_agent')
  const [pick, setPick] = useState(false)
  const { save, put } = useDraftSave(d)
  const rows = [...kn.map((k) => ({ key: k.block, label: names[k.block] || leaf(k.block), kind: '문서 검색', rm: (n: any) => { n.spec.knowledge = n.spec.knowledge.filter((x: any) => x.block !== k.block) } })),
    ...genie.map((t) => ({ key: t.space_id, label: names[t.space_id] || t.description || '데이터 질문', kind: '데이터 질문', rm: (n: any) => { n.spec.tools = n.spec.tools.filter((x: any) => x.id !== t.id) } }))]
  return (
    <Sec title="데이터 · 지식" summary={rows.length ? rows.slice(0, 2).map((r) => r.label).join(' · ') : '연결한 데이터 · 문서가 없습니다'} open={open} onToggle={onToggle}
      status={<Badge tone="outline">{rows.length}</Badge>}>
      {rows.map((r) => (
        <div className="att" key={r.key}>
          <div style={{ minWidth: 0 }}><div className="an ellipsis">{r.label}</div><div className="xsmall muted">{r.kind}</div></div>
          <span className="x"><button type="button" className="btn ghost xs" aria-label="떼기" disabled={save.isPending} onClick={() => put(r.rm, '데이터를 뗐습니다')}>×</button></span>
        </div>
      ))}
      <button type="button" className="add-line" onClick={() => setPick(true)}>데이터 더하기 — 데이터 질문 · 문서 검색 · 지표</button>
      <div className="xsmall muted mt8">문서 · 표는 질문한 사람 권한으로 읽습니다.</div>
      <ErrorState error={save.error} compact />
      {pick && <DataPickModal project={d.agent.project_key} taken={rows.map((r) => r.key)} onClose={() => setPick(false)}
        onAdd={(x: DataPick) => put((n) => {
          const r = dataSpec(x, (n.spec.tools || []).map((t: any) => t.id))
          if (r.tool) n.spec.tools = [...(n.spec.tools || []), r.tool]
          if (r.knowledge) n.spec.knowledge = [...(n.spec.knowledge || []), r.knowledge]
        }, `"${x.label}"을 붙였습니다`)} />}
    </Sec>
  )
}

function VersionButton({ id }: { id: string }) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () => api<any>(`/api/builder/agents/${id}/versions`, { method: 'POST' }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['builder', 'agent', id] }); toast(r.reused ? `바뀐 곳이 없어 v${r.version.semver} 그대로입니다` : `v${r.version.semver}로 저장했습니다`) },
    onError: (e: any) => toast(e?.message || '버전을 저장하지 못했습니다', 'err'),
  })
  return <Button size="xs" disabled={m.isPending} onClick={() => m.mutate()}>{m.isPending ? '저장 중…' : '버전으로 저장'}</Button>
}

const PROFILE_LABEL: Record<string, string> = { 'readonly@1': '조회형', 'action@1': '행동형', 'external@1': '대외 서비스형' }

function partSummary(s: any, names: Record<string, string> = {}) {
  const tools: any[] = s.tools || []
  const data = [...(s.knowledge || []).map((k: any) => names[k.block] || '문서 지식'),
    ...tools.filter((t) => t.kind === 'genie_agent').map((t) => names[t.space_id] || t.description || '데이터 질문')]
  return {
    knowledge: { n: data.length, text: data.length ? data.slice(0, 2).join(' · ') : '연결한 데이터 · 문서가 없습니다' },
    tools: { n: tools.filter((t) => ['mcp_service', 'uc_function'].includes(t.kind)).length, text: tools.filter((t) => ['mcp_service', 'uc_function'].includes(t.kind)).map((t) => t.description || '도구').slice(0, 2).join(' · ') || '도구 없음' },
    subagents: { n: tools.filter((t) => t.kind === 'a2a').length, text: tools.filter((t) => t.kind === 'a2a').map((t) => t.description || '협업 에이전트').join(' · ') || '맡기는 에이전트 없음' },
    memory: { n: s.memory?.long_term && s.memory.long_term !== 'off' ? 1 : 0, text: `대화 이어 가기 ${s.memory?.session === false ? '끔' : '켬'} · 장기 기억 ${s.memory?.long_term && s.memory.long_term !== 'off' ? '켬' : '끔'}` },
    safety: { n: tools.filter((t) => t.approval === 'ask').length, text: `실행 규칙 ${PROFILE_LABEL[s.harness?.profile || 'readonly@1'] || '기본'} · 확인 받는 도구 ${tools.filter((t) => t.approval === 'ask').length}개` },
    model: { n: 0, text: s.model?.tier ? `${s.model.tier}` : '과제 기본 모델' },
  }
}

const MORE: { id: string; title: string; section: string }[] = [
  { id: 'safety', title: '안전', section: 'harness' },
]

// ── 서브에이전트 요약 (트랙 J 구성원 API — 고치기는 구성원 · 흐름 탭) ─────────────────────────────────
interface MemberRow { id: string; source: string; ref: string; name: string; when?: string; on?: boolean; status?: string; usable?: boolean }
const SRC_L: Record<string, string> = { hub: '에이전트', code: '코드 에이전트', genie: 'Genie 에이전트', a2a: '외부 에이전트' }

function SubagentsCard({ c, open, onToggle }: { c: AgentCtx; open: boolean; onToggle: () => void }) {
  const nav = useNavigate()
  const id = c.id
  const q = useQuery({ queryKey: ['workflows', 'members', id], retry: 0,
    queryFn: () => api<{ members: MemberRow[]; rule: string; pattern: string | null }>(`/api/workflows/agents/${id}/members`) })
  const ms = q.data?.members || []
  const on = ms.filter((m) => m.on !== false)
  const ret = `/agents/${id}/flow`
  const make = () => nav(`/new?project=${encodeURIComponent(c.data.agent.project_key)}&parent=${id}&return=${encodeURIComponent(ret)}`)
  return (
    <Sec title="서브에이전트" summary={q.isLoading ? '읽는 중…' : on.length ? `${on.length}개 · ${on.slice(0, 2).map((m) => m.name).join(' · ')}` : '맡길 에이전트 없음'}
      open={open} onToggle={onToggle} status={<Badge tone="outline">{on.length}</Badge>}>
      {q.error && <ErrorState error={q.error} compact />}
      {q.data?.rule && <div className="xsmall muted mt8">{q.data.rule}</div>}
      {ms.map((m) => (
        <div className="att" key={m.id || m.ref}>
          <div style={{ minWidth: 0 }}><div className="an ellipsis">{m.name}{m.on === false && <span className="muted"> · 꺼짐</span>}</div>
            <div className="xsmall muted ellipsis">{[SRC_L[m.source] || m.source, m.when ? `언제: ${m.when}` : null, m.status].filter(Boolean).join(' · ')}</div></div>
        </div>
      ))}
      <div className="row mt8" style={{ gap: 6 }}>
        <Button size="xs" onClick={() => nav(ret)}>구성원 · 흐름 탭에서 고치기</Button>
        <Button size="xs" variant="ghost" onClick={make}>새 서브에이전트 만들기</Button>
      </div>
    </Sec>
  )
}

function MemoryCard({ d, open, onToggle }: { d: BuilderAgent; open: boolean; onToggle: () => void }) {
  const qc = useQueryClient()
  const m = spec(d).memory || {}
  const v: MemoryValue = { session: m.session !== false, long_term: m.long_term || 'off', retention_days: m.retention_days || 30 }
  return (
    <Sec title="기억" summary={`대화 이어 가기 ${v.session ? '켬' : '끔'} · 장기 기억 ${v.long_term === 'off' ? '끔' : '켬'}`} open={open} onToggle={onToggle}>
      <div className="mt8"><MemorySetting agentId={d.agent.id} value={v}
        onSaved={() => { qc.invalidateQueries({ queryKey: ['builder', 'agent', d.agent.id] }); qc.invalidateQueries({ queryKey: ['builder', 'preview', d.agent.id] }) }} /></div>
    </Sec>
  )
}

function NlEdit({ id }: { id: string }) {
  const [req, setReq] = useState('')
  const [prop, setProp] = useState<any>(null)
  const qc = useQueryClient()
  const ask = useMutation({ mutationFn: () => api<any>(`/api/builder/agents/${id}/nl-edit`, { method: 'POST', json: { request: req } }), onSuccess: setProp })
  const apply = useMutation({
    mutationFn: () => api(`/api/builder/agents/${id}/form`, { method: 'PUT', json: { prompt: prop.after.instructions, skills: prop.after.skills } }),
    onSuccess: () => { setProp(null); setReq(''); toast('적용했습니다'); qc.invalidateQueries({ queryKey: ['builder', 'agent', id] }); qc.invalidateQueries({ queryKey: ['builder', 'preview', id] }) },
  })
  return (
    <>
      <div className="nl-edit">
        <input value={req} onChange={(e) => setReq(e.target.value)} placeholder="말로 고치기 — 예) 금액은 표로 정리해 줘" onKeyDown={(e) => e.key === 'Enter' && req.trim().length > 1 && ask.mutate()} />
        <Button size="xs" variant="dark" disabled={req.trim().length < 2 || ask.isPending} onClick={() => ask.mutate()}>{ask.isPending ? '생각 중…' : '제안 받기'}</Button>
      </div>
      {ask.error && <ErrorState error={ask.error} compact />}
      {prop && (
        <Modal title="바꿀 내용 확인" wide onClose={() => setProp(null)} footer={<>
          <Button variant="ghost" onClick={() => setProp(null)}>그만두기</Button>
          <Button variant="primary" disabled={apply.isPending} onClick={() => apply.mutate()}>적용</Button></>}>
          {prop.summary && <Note tone="info">{prop.summary}</Note>}
          <div className="grid g2 mt12">
            <div><div className="small strong mb8">지금</div><pre className="card pad small pre" style={{ margin: 0, maxHeight: 320, overflow: 'auto' }}>{prop.before.instructions}</pre></div>
            <div><div className="small strong mb8">바꾼 뒤</div><pre className="card pad small pre" style={{ margin: 0, maxHeight: 320, overflow: 'auto' }}>{prop.after.instructions}</pre></div>
          </div>
          {JSON.stringify(prop.before.skills) !== JSON.stringify(prop.after.skills) && (
            <div className="small mt12">스킬: {prop.before.skills.map(leaf).join(', ') || '없음'} → <b>{prop.after.skills.map(leaf).join(', ') || '없음'}</b></div>
          )}
          <ErrorState error={apply.error} />
        </Modal>
      )}
    </>
  )
}

function PreviewPane({ c, onTurn }: { c: AgentCtx; onTurn: () => void }) {
  const id = c.id
  const pv = usePreview(id)
  const qc = useQueryClient()
  const sync = useMutation({ mutationFn: () => api<any>(`/api/builder/agents/${id}/preview`, { method: 'POST' }), onSuccess: (r) => qc.setQueryData(['builder', 'preview', id], r) })
  const st = pv.data?.state
  const ready = st === 'ready' || st === 'stale' || st === 'stale_syncing'
  const auto = useRef(false)
  useEffect(() => { // first visit: bring the preview to the current draft once
    if (pv.data && !auto.current && pv.data.valid && pv.data.supported && (st === 'none' || st === 'stale')) { auto.current = true; sync.mutate() }
  }, [pv.data?.state]) // eslint-disable-line
  const examples = c.data.agent.draft_spec?.metadata?.example_questions || []
  const header = (
    <div className="panel-head">미리보기
      <Badge tone={st === 'ready' ? 'ok' : st?.includes('syncing') ? 'info' : 'neutral'}>{st === 'ready' ? '초안 반영됨' : st?.includes('syncing') ? '초안 반영 중' : st === 'stale' ? '이전 초안' : st === 'failed' ? '반영 실패' : '준비 전'}</Badge>
      <span className="r">{(st === 'stale' || st === 'failed' || st === 'none') && pv.data?.valid && <Button size="xs" onClick={() => sync.mutate()} disabled={sync.isPending}>지금 초안 반영</Button>}</span>
    </div>
  )
  if (pv.isLoading) return <div className="panel"><Loading /></div>
  if (pv.error) return <div className="panel">{header}<div className="panel-body"><ErrorState error={pv.error} onRetry={() => pv.refetch()} /></div></div>
  const p = pv.data!
  if (!p.supported) return <div className="panel">{header}<div className="panel-body"><Note>코드 에이전트는 게시한 뒤 허브 대화로 시험합니다.</Note></div></div>
  return (
    <div className="panel">
      <ChatPanel key={`${p.state === 'ready' ? 'r' : 'x'}`} endpoint={`/api/builder/agents/${id}/preview-chat`} examples={examples}
        placeholder={`${c.data.agent.display_name}에게 물어보세요`} header={header} onTurnDone={onTurn}
        disabled={!ready} disabledReason={
          !p.valid ? <span>구성에 고칠 곳이 있어 미리보기를 준비할 수 없습니다 — 오른쪽 점검을 보세요.</span>
            : st === 'failed' ? <span>미리보기 준비가 실패했습니다. "지금 초안 반영"으로 다시 시도하세요.</span>
              : <span className="stack tight"><span>초안을 미리보기에 반영하는 중입니다 (보통 1분). 끝나면 바로 물어볼 수 있습니다.</span><Progress indeterminate /></span>} />
      {st === 'stale_syncing' && <div className="xsmall muted" style={{ padding: '0 16px 8px' }}>바뀐 초안을 반영하는 동안 이전 초안으로 답합니다.</div>}
      {sync.error && <div style={{ padding: '0 12px 10px' }}><ErrorState error={sync.error} compact /></div>}
    </div>
  )
}

function CheckPanel({ c, turns }: { c: AgentCtx; turns: number }) {
  const d = c.data
  const pv = usePreview(c.id)
  const gate = useGate(c.id)
  const nav = useNavigate()
  const s = spec(d)
  const items = readiness(d, { previewReady: pv.data?.state === 'ready', previewTurns: turns, gate: gate.data, knowledgeCount: partSummary(s).knowledge.n })
  const done = items.filter((i) => i.state === 'ok').length
  const errs = d.validation?.errors || []
  return (
    <div className="panel">
      <div className="panel-head">점검</div>
      <div className="panel-body">
        <div className="score-ring"><Ring value={Math.round((done / items.length) * 100)} label={`${done}/${items.length}`} />
          <div><div className="strong">게시 준비 {done}/{items.length}</div><div className="xsmall muted">{items.length - done ? `남은 ${items.length - done}개를 마치면 게시할 수 있어요` : '게시할 준비가 됐습니다'}</div></div></div>
        {errs.length > 0 && <Note tone="err">{errs.length}곳을 고쳐야 합니다: {errs[0].message}</Note>}
        {items.map((i) => (
          <div className="check" key={i.id}>
            <span className={`ci ${i.state}`}>{i.state === 'ok' ? '✓' : i.state === 'warn' ? '!' : ''}</span>
            <div className="grow"><div>{i.label}</div><div className="cd">{i.detail}</div></div>
            {i.state !== 'ok' && i.go && <button type="button" className="fix link" onClick={() => nav(i.go!)}>하러 가기</button>}
          </div>
        ))}
        <div className="small strong mt16">쓰는 사람에게 필요한 것</div>
        <ul className="small muted" style={{ paddingLeft: 18, margin: '6px 0' }}>
          <li>과제 사용자 그룹에 속해 있어야 합니다</li>
          <li>데이터 · 문서는 질문한 사람이 볼 수 있는 것만 근거로 씁니다</li>
          {(s.tools || []).some((t: any) => t.approval === 'ask') && <li>변경하는 도구는 실행 전에 본인 확인을 받습니다</li>}
        </ul>
        <Details rows={[['에이전트 ID', d.agent.id], ['이름', d.agent.name], ['과제', d.agent.project_key], ['설계도 해시', d.validation?.spec_hash?.slice(0, 16) || '—'],
          ['미리보기 대상', pv.data?.agent_ref || '—']]} />
      </div>
    </div>
  )
}

export function BuildTab({ c }: { c: AgentCtx }) {
  const d = c.data
  const s = spec(d)
  const [open, setOpen] = useState<string>(s.instructions?.text ? 'skills' : 'instructions')
  const [more, setMore] = useState(false)
  const [editor, setEditor] = useState<string | null>(null)
  const [turns, setTurns] = useState(0)
  const names = useQuery({ queryKey: ['hub', 'connection-names', d.agent.project_key], queryFn: () => api<{ items: Record<string, string> }>(`/api/hub/connection-names?project=${d.agent.project_key}`), staleTime: 300_000, retry: 0 })
  const parts = useMemo(() => partSummary(s, names.data?.items), [s, names.data])
  const toggle = (id: string) => setOpen(open === id ? '' : id)
  if (s.runtime?.kind && s.runtime.kind !== 'shared-harness') {
    return <Note>코드로 실행되는 에이전트입니다. 코드 원본은 설정 탭에서 내려받고, 게시 후 허브 대화로 시험합니다.</Note>
  }
  return (
    <div className="ws">
      <div className="panel">
        <div className="panel-head">구성<span className="r row"><span className="xsmall muted">변경 자동 저장</span><VersionButton id={c.id} /></span></div>
        <div className="panel-body">
          <NlEdit id={c.id} />
          <CodeSourceLine d={d} />
          <div className="sec-cap">지침 · 스킬 · 모델 · 데이터 · 도구</div>
          <InstructionsCard d={d} open={open === 'instructions'} onToggle={() => toggle('instructions')} names={names.data?.items || {}} />
          <ExamplesCard d={d} open={open === 'examples'} onToggle={() => toggle('examples')} names={names.data?.items || {}} />
          <SkillsCard c={c} open={open === 'skills'} onToggle={() => toggle('skills')} />
          <ModelCard d={d} open={open === 'model'} onToggle={() => toggle('model')} />
          <DataCard d={d} open={open === 'knowledge'} onToggle={() => toggle('knowledge')} names={names.data?.items || {}} />
          <ToolsCard d={d} open={open === 'tools'} onToggle={() => toggle('tools')} />
          <button type="button" className="sec-cap link" style={{ background: 'none', border: 0, padding: 0 }} onClick={() => setMore(!more)}>
            {more ? '더하기 접기' : '더하기 — 필요할 때 펼치세요'}</button>
          {more && <SubagentsCard c={c} open={open === 'subagents'} onToggle={() => toggle('subagents')} />}
          {more && <MemoryCard d={d} open={open === 'memory'} onToggle={() => toggle('memory')} />}
          {more && <Sec title="실행 방식" summary="대화형 — 질문 하나에 답하면 끝" open={open === 'run'} onToggle={() => toggle('run')}><RunModeLine /></Sec>}
          {more && MORE.map((m) => {
            const p = (parts as any)[m.id]
            return (
              <Sec key={m.id} title={m.title} summary={p.text} open={open === m.id} onToggle={() => toggle(m.id)} status={p.n ? <Badge tone="outline">{p.n}</Badge> : null}>
                <div className="small muted mt8">{p.text}</div>
                <Button size="sm" className="mt8" onClick={() => setEditor(m.section)}>고르기 · 바꾸기</Button>
              </Sec>
            )
          })}
          <Button size="sm" variant="ghost" className="mt8" onClick={() => setEditor('instructions')}>설계도 전체 편집</Button>
        </div>
      </div>
      <PreviewPane c={c} onTurn={() => setTurns((n) => n + 1)} />
      <CheckPanel c={c} turns={turns} />
      {editor && (
        <Drawer title="설계도 편집" wide onClose={() => setEditor(null)}>
          <div className="legacy">
            <Suspense fallback={<Loading />}>
              <Routes><Route path="*" element={<SpecAt section={editor} />} /></Routes>
            </Suspense>
          </div>
        </Drawer>
      )}
    </div>
  )
}

/** 코드로 만든 · 옮긴 에이전트의 코드 위치 (Spec metadata.code_source) — 코드는 그 폴더에서 고치고, 여기서는 지침 · 도구를 공용 실행 서버로 시험. */
const CODE_KIND: Record<string, string> = { workspace: '워크스페이스 폴더', git: 'Git 폴더', zip: '내려받은 zip' }
export function CodeSourceLine({ d }: { d: BuilderAgent }) {
  const cs = d.agent.draft_spec?.metadata?.code_source
  if (!cs?.folder) return null
  return (
    <div className="card pad mt8" style={{ boxShadow: 'none' }}>
      <div className="small strong">코드 위치</div>
      <div className="small mt8 mono ellipsis" title={cs.folder}>{cs.folder}</div>
      <div className="xsmall muted mt8">{[CODE_KIND[cs.kind || 'workspace'], cs.framework && `원래 ${cs.framework}`, cs.entry && `진입 ${cs.entry}`].filter(Boolean).join(' · ')}
        {cs.git_url && <> · <a className="link" href={cs.git_url} target="_blank" rel="noreferrer">저장소</a></>}</div>
      <div className="xsmall muted mt8">코드는 그 폴더에서 고칩니다. 이 화면은 옮긴 지침 · 도구를 공용 실행 서버로 미리 시험합니다.</div>
    </div>
  )
}

function SpecAt({ section }: { section: string }) {
  useEffect(() => { const t = setTimeout(() => document.getElementById(`sec-${section}`)?.scrollIntoView(), 400); return () => clearTimeout(t) }, [section])
  return <SpecForm />
}
