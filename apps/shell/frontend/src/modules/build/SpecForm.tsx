import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { errorText } from '../../api/errors'
import type { HarnessField, HarnessProfile, Validation } from '../../api/types'
import { Field, Skeleton } from '../../shared/ui'
import { useBuilderAgent } from './BuildPages'
import { diffOverrides, getPath, linesToList, normalizeTool, pinIdentity, pruneOverrides, sectionOf, setPath } from './specPaths'

const SECTIONS = [
  ['instructions', '① 지침'], ['model', '② 모델'], ['skills', '③ 스킬'], ['knowledge', '④ 데이터 연결'],
  ['tools', '⑤ 도구'], ['memory', '⑥ 메모리'], ['harness', '⑦ 하네스 프로필'], ['policy', '⑧ 정책 · 가드레일'],
  ['evaluation', '⑨ 평가 · 품질 게이트'], ['channels', '⑩ 채널 · 배포'],
] as const

const KNOWN_MCP_TOOLS: Record<string, string[]> = {
  'system.ai.genie_one_mcp': ['genie_ask', 'genie_poll_response', 'genie_get_query_result', 'genie_cancel_response'],
}

export function SpecForm() {
  const { agentId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const q = useBuilderAgent(agentId)
  const qc = useQueryClient()
  const projectKey = q.data?.agent?.project_key || ''
  const skills = useQuery({ queryKey: ['skills', 'catalog', projectKey], queryFn: () => api<any>(`/api/skills/catalog?project=${projectKey}`), enabled: !!projectKey, staleTime: 5 * 60_000 })
  const memAvail = useQuery({ queryKey: ['memory', 'availability'], queryFn: () => api<any>('/api/memory/availability'), staleTime: 10 * 60_000, retry: false })
  const profiles = useQuery({ queryKey: ['harnessProfiles'], queryFn: () => api<{ items: HarnessProfile[]; fields: HarnessField[] }>('/api/builder/harness-profiles'), staleTime: 30 * 60_000 })
  const [spec, setSpec] = useState<any>(null)
  const [validation, setValidation] = useState<Validation | null>(null)
  const [saving, setSaving] = useState<'idle' | 'dirty' | 'saving' | 'saved' | 'error'>('idle')
  const [saveErr, setSaveErr] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const original = useRef<any>(null)
  const timer = useRef<number | undefined>()
  const ctrl = useRef<AbortController | null>(null)

  useEffect(() => {
    if (q.data && !original.current) {
      original.current = q.data.agent.draft_spec
      setSpec(q.data.agent.draft_spec)
      setValidation(q.data.validation)
    }
  }, [q.data])

  // 1.5 s debounced full-Spec PUT; only the last value is sent (spec 5.3)
  function update(path: string, value: unknown) {
    setSpec((cur: any) => {
      const next = setPath(cur, path, value)
      setSaving('dirty')
      window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => save(next), 1500)
      return next
    })
  }
  async function save(next: any) {
    ctrl.current?.abort()
    ctrl.current = new AbortController()
    setSaving('saving')
    try {
      const body = pinIdentity(next, original.current)
      const r = await api<{ validation: Validation }>(`/api/builder/agents/${agentId}/draft`, { method: 'PUT', json: { spec: body }, signal: ctrl.current.signal })
      setValidation(r.validation)
      setSaving('saved')
      setSaveErr(null)
      qc.invalidateQueries({ queryKey: ['builder', 'agent', agentId] })
    } catch (e: any) {
      if (e?.name === 'AbortError') return
      setSaving('error')
      setSaveErr(errorText(e))
    }
  }
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (saving === 'dirty' || saving === 'saving') e.preventDefault() }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [saving])

  const active = params.get('section') || 'instructions'
  const errCount = useMemo(() => {
    const m: Record<string, number> = {}
    for (const e of validation?.errors || []) m[sectionOf(e)] = (m[sectionOf(e)] || 0) + 1
    return m
  }, [validation])

  if (!spec || !profiles.data) return <Skeleton />
  const s = spec.spec
  const profId = s.harness?.profile || 'readonly@1'
  const prof = profiles.data.items.find((p) => p.id === profId)!
  const effective = { ...prof.values, ...(s.harness?.overrides || {}) }
  const go = (id: string) => { setParams({ section: id }, { replace: true }); document.getElementById(`sec-${id}`)?.scrollIntoView({ behavior: 'smooth' }) }

  return (
    <div className="specform">
      <nav className="secnav">
        {SECTIONS.map(([id, label]) => (
          <a key={id} href={`#${id}`} className={active === id ? 'active' : ''} onClick={(e) => { e.preventDefault(); go(id) }}>
            <span>{label}</span>{errCount[id] ? <span className="badge err">{errCount[id]}</span> : null}
          </a>
        ))}
        <div className="small muted" style={{ padding: 8 }}>
          {{ idle: '', dirty: '변경됨 — 곧 저장', saving: '저장 중…', saved: '저장됨', error: '저장 실패' }[saving]}
        </div>
      </nav>

      <div className="stack">
        <Section id="instructions" title="지침" num="①" lead="에이전트에게 주는 고정 지시와 업무 범위입니다.">
          <Field label="지시문 (프롬프트)" hint="게시할 때 프롬프트 저장소에 새 버전으로 등록되어 운영 별칭으로 연결됩니다">
            <textarea value={s.instructions?.text || ''} onChange={(e) => update('spec.instructions', { ...s.instructions, text: e.target.value, prompt_ref: null })} />
          </Field>
          <div className="grid cols-2">
            <Field label="이 에이전트가 하는 일" hint="한 줄에 하나">
              <textarea style={{ minHeight: 70 }} value={(spec.metadata.scope?.allowed || []).join('\n')}
                onChange={(e) => update('metadata.scope', { ...(spec.metadata.scope || {}), allowed: linesToList(e.target.value) })} />
            </Field>
            <Field label="하지 않는 일" hint="요청받으면 거절하고 담당 창구를 안내합니다">
              <textarea style={{ minHeight: 70 }} value={(spec.metadata.scope?.forbidden || []).join('\n')}
                onChange={(e) => update('metadata.scope', { ...(spec.metadata.scope || {}), forbidden: linesToList(e.target.value) })} />
            </Field>
          </div>
          <div className="grid cols-2">
            <Field label="이름 (변경 불가)"><input readOnly value={spec.metadata.name} /></Field>
            <Field label="표시 이름"><input value={spec.metadata.display_name} onChange={(e) => update('metadata.display_name', e.target.value)} /></Field>
          </div>
          <Field label="설명"><input value={spec.metadata.description || ''} onChange={(e) => update('metadata.description', e.target.value)} /></Field>
        </Section>

        <Section id="model" title="모델" num="②" lead="과제 모델 서비스로 호출합니다. 한도 · 예산이 서비스 단위로 걸립니다.">
          <div className="grid cols-2">
            <Field label="모델 서비스"><input readOnly value={s.model.service} /></Field>
            <Field label="최대 출력 토큰">
              <input type="number" min={64} max={32000} value={s.model.max_tokens ?? 2048} onChange={(e) => update('spec.model.max_tokens', Number(e.target.value))} />
            </Field>
          </div>
          <label className="row small">
            <input type="checkbox" checked={s.model.temperature == null} onChange={(e) => update('spec.model.temperature', e.target.checked ? null : 0.2)} />
            온도는 모델 기본값 사용 (일부 모델은 온도 값을 받지 않습니다)
          </label>
          {s.model.temperature != null && (
            <Slider label="온도" min={0} max={2} step={0.1} value={s.model.temperature} onChange={(v) => update('spec.model.temperature', v)} />
          )}
        </Section>

        <Section id="skills" title="스킬" num="③" lead="목록(이름 · 설명)만 지시문 뒤에 붙고, 모델이 필요할 때 본문을 불러옵니다. 순서 = 노출 순서.">
          {(skills.data?.items || []).map((sk: any) => {
            const on = (s.skills || []).some((x: any) => x.ref === sk.ref)
            return (
              <label key={sk.ref} className="row small" style={{ alignItems: 'flex-start' }}>
                <input type="checkbox" checked={on} onChange={(e) => update('spec.skills', e.target.checked
                  ? [...(s.skills || []).filter((x: any) => x.ref !== sk.ref), { ref: sk.ref, loading: 'progressive' }]
                  : (s.skills || []).filter((x: any) => x.ref !== sk.ref))} />
                <span><b>{sk.name}</b> {sk.certified !== false && <span className="badge ok">인증</span>} <span className="badge info">{sk.risk}</span>{sk.scope === 'project' && <span className="badge info">과제</span>}<br /><span className="muted">{sk.description}</span></span>
              </label>
            )
          })}
          <Link className="small" to={`/skills/new?project=${projectKey}`}>새 스킬 만들기</Link>
        </Section>

        <Section id="knowledge" title="데이터 연결" num="④" lead="문서 검색(하이브리드 · 코드 일치 · 권한 필터)과 데이터 질문 에이전트 블록을 연결합니다. 기본 템플릿은 데이터 조회 도구로 내 권한 안의 데이터를 조회합니다.">
          <span className="small muted">지식 블록 {(s.knowledge || []).length}개 연결됨</span>
        </Section>

        <Section id="tools" title="도구" num="⑤" lead="허용 목록에 있는 도구만 모델에 보입니다. 공용 런타임은 요청한 사람 권한 도구만 허용합니다.">
          <AddTools agentId={agentId} tools={s.tools || []} onAdd={(t) => update('spec.tools', [...(s.tools || []), t])} />
          {(s.tools || []).map((t: any, i: number) => t.kind !== 'mcp_service' ? (
            <div key={t.id} className="card row between">
              <div className="stack" style={{ gap: 2 }}><b>{t.id}</b>
                <span className="small muted">{t.kind === 'a2a' ? `하위 에이전트 ${t.agent}` : t.kind === 'genie_agent' ? `데이터 질문 에이전트 ${t.space_id}` : t.kind}</span></div>
              <div className="row">
                <select className="in" value={t.approval} disabled={t.risk !== 'read'} onChange={(e) => update(`spec.tools.${i}`, { ...t, approval: e.target.value })}>
                  <option value="none">승인 없이 실행</option><option value="ask">실행 전 승인</option>
                </select>
                <button className="btn small" onClick={() => update('spec.tools', s.tools.filter((_: any, j: number) => j !== i))}>빼기</button>
              </div>
            </div>
          ) : (
            <div key={t.id} className="card stack">
              <div className="row between"><b>{t.id}</b><span className="mono small muted">{t.kind} · {t.service}</span></div>
              <div className="row small">
                {(KNOWN_MCP_TOOLS[t.service] || t.include_tools).map((n: string) => (
                  <label key={n} className="row">
                    <input type="checkbox" checked={t.include_tools.includes(n)} onChange={(e) => update(`spec.tools.${i}`,
                      { ...t, include_tools: e.target.checked ? [...t.include_tools, n] : t.include_tools.filter((x: string) => x !== n) })} />
                    <code>{n}</code>
                  </label>
                ))}
              </div>
              <div className="grid cols-3">
                <Field label="실행 주체">
                  <select className="in" value={t.auth} onChange={(e) => update(`spec.tools.${i}`, { ...t, auth: e.target.value })}>
                    <option value="user">요청 사용자 권한</option>
                    <option value="app" disabled={s.runtime?.kind === 'shared-harness'} title="공용 런타임은 사용자 권한 도구만 됩니다 (R03)">앱 권한 (전용 앱 필요)</option>
                  </select>
                </Field>
                <Field label="위험도">
                  <select className="in" value={t.risk} onChange={(e) => update(`spec.tools.${i}`, normalizeTool({ ...t, risk: e.target.value }))}>
                    <option value="read">읽기</option><option value="write">쓰기</option><option value="external">외부 전송</option>
                  </select>
                </Field>
                <Field label="사람 승인" hint={t.risk !== 'read' ? '쓰기 · 외부 도구는 항상 승인 (R06)' : undefined}>
                  <select className="in" value={t.approval} disabled={t.risk !== 'read'} onChange={(e) => update(`spec.tools.${i}`, { ...t, approval: e.target.value })}>
                    <option value="none">승인 없이 실행</option><option value="ask">실행 전 승인</option>
                  </select>
                </Field>
              </div>
            </div>
          ))}
        </Section>

        <Section id="memory" title="메모리" num="⑥" lead="대화 이어 가기는 세션 저장소에 저장됩니다. 메모리 설정은 Spec 이 원본이고 프로필은 초깃값입니다.">
          <label className="row small"><input type="checkbox" checked={s.memory?.session !== false} onChange={(e) => update('spec.memory', { ...(s.memory || {}), session: e.target.checked })} />대화 이어 가기 (세션)</label>
          <span className="small muted">{memAvail.data?.notice || '장기 기억은 기억 메뉴에서 저장소 규칙을 정한 뒤 켭니다.'}</span>
          <Slider label="보존 기간" min={1} max={730} step={1} unit="일" value={s.memory?.retention_days ?? 90} onChange={(v) => update('spec.memory', { ...(s.memory || {}), retention_days: v })} />
        </Section>

        <Section id="harness" title="하네스 프로필" num="⑦" lead="루프 한도 · 재시도 · 응답 시간 · 사람 승인 규칙 묶음입니다. 프로필과 다르게 바꾼 값만 저장됩니다.">
          <Field label="프로필">
            <select className="in" value={profId} onChange={(e) => {
              const np = profiles.data!.items.find((p) => p.id === e.target.value)!
              const { kept, dropped } = pruneOverrides(np.values, s.harness?.overrides || {})
              update('spec.harness', { profile: np.id, overrides: diffOverrides(np.values, kept) })
              setNotice(dropped.length ? `새 프로필에 없는 덮어쓰기 ${dropped.join(', ')} 를 지웠습니다` : null)
            }}>
              {profiles.data.items.map((p) => <option key={p.id} value={p.id}>{p.label} ({p.id}) — {p.description}</option>)}
            </select>
          </Field>
          {notice && <div className="alert info">{notice}</div>}
          {profiles.data.fields.map((f) => {
            const val = effective[f.key]
            const changed = f.key in (s.harness?.overrides || {})
            const set = (v: any) => update('spec.harness.overrides', diffOverrides(prof.values, { ...effective, [f.key]: v }))
            if (f.phase === 2) return null
            if (f.type === 'int') return <Slider key={f.key} label={f.label} changed={changed} min={f.min!} max={f.max!} step={f.step!} unit={f.unit} value={val} onChange={set} />
            if (f.type === 'bool') return <label key={f.key} className={`row small ${changed ? 'changed' : ''}`}><input type="checkbox" checked={!!val} onChange={(e) => set(e.target.checked)} />{f.label}</label>
            return (
              <div key={f.key} className="slider"><span className={changed ? 'changed' : ''}>{f.label}</span>
                <select className="in" value={val} onChange={(e) => set(e.target.value)}>
                  {f.options!.map((o) => <option key={o} value={o}>{({ risky_tools: '위험 도구만 승인', all_tools: '모든 도구 승인', none: '승인 없음(위험 도구는 예외)', off: '끔', per_user: '사용자별' } as any)[o] || o}</option>)}
                </select><span className="small muted">{f.help ? 'ⓘ' : ''}</span>
              </div>
            )
          })}
          {Object.keys(s.harness?.overrides || {}).length > 0 && (
            <div className="row small"><span className="muted">덮어쓴 값:</span><code>{JSON.stringify(s.harness.overrides)}</code>
              <button className="btn small ghost" onClick={() => update('spec.harness.overrides', {})}>프로필 값으로 되돌리기</button></div>
          )}
        </Section>

        <Section id="policy" title="정책 · 가드레일" num="⑧" lead="정책 등급은 관리자가 만든 허용 모델 · 도구 서비스 묶음입니다.">
          <div className="grid cols-2">
            <Field label="정책 등급"><input readOnly value={s.policy?.tier || 'std'} /></Field>
            <Field label="데이터 등급"><input readOnly value={spec.metadata.data_class} /></Field>
          </div>
          <label className="row small"><input type="checkbox" checked={!!s.policy?.redact_traces} onChange={(e) => update('spec.policy', { ...(s.policy || {}), redact_traces: e.target.checked })} />트레이스에서 개인정보 가리기</label>
        </Section>

        <Section id="evaluation" title="평가 · 품질 게이트" num="⑨" lead="시험 문제 · 채점 기준 · 게시 전 게이트 · 운영 채점. 대화 피드백(좋아요 · 싫어요)은 같은 트레이스에 기록됩니다.">
          <span className="small muted">스코어러 {(s.evaluation?.scorers || []).length}개</span>
        </Section>

        <Section id="channels" title="채널 · 배포" num="⑩" lead="허브 대화 채널로 서비스합니다. 실행 위치는 머리글의 '다른 방식으로 바꾸기'에서 바꿉니다.">
          <div className="row small">
            {['hub-chat'].map((c) => (
              <label key={c} className="row"><input type="checkbox" disabled checked={(s.channels || []).includes(c)} readOnly />허브 대화</label>
            ))}
          </div>
          <dl className="kv"><dt>런타임</dt><dd>{s.runtime?.kind} · {s.runtime?.framework} · 풀 {s.runtime?.shared_pool}</dd></dl>
        </Section>
      </div>

      <aside className="vpanel stack">
        <div className="card stack">
          <div className="row between"><b>검증</b>{validation?.ok ? <span className="badge ok">통과</span> : <span className="badge err">오류 {validation?.errors.length}</span>}</div>
          {saveErr && <div className="alert err">{saveErr}</div>}
          {(validation?.errors || []).map((e, i) => (
            <a key={i} href="#" className="alert err small" onClick={(ev) => { ev.preventDefault(); go(sectionOf(e)) }}>{e.rule} · {e.message}{e.loc ? ` (${e.loc})` : ''}</a>
          ))}
          {(validation?.warnings || []).map((w, i) => <div key={i} className="alert warn small">{w.rule} · {w.message}</div>)}
          {validation?.ok && <span className="small muted mono">spec {validation.spec_hash?.slice(0, 12)}</span>}
        </div>
        <details className="card">
          <summary className="small">YAML/JSON 보기 (읽기 전용)</summary>
          <pre className="mono" style={{ whiteSpace: 'pre-wrap', fontSize: 11 }}>{JSON.stringify(spec, null, 2)}</pre>
        </details>
        <div className="small muted">{getPath(spec, 'metadata.template') ? `템플릿 ${spec.metadata.template}` : ''}</div>
      </aside>
    </div>
  )
}

function AddTools({ agentId, tools, onAdd }: { agentId: string; tools: any[]; onAdd: (t: any) => void }) {
  const cands = useQuery({ queryKey: ['subagents', 'candidates', agentId], queryFn: () => api<any>(`/api/subagents/candidates?agent_id=${agentId}`) })
  const [sub, setSub] = useState('')
  const [space, setSpace] = useState('')
  const ids = new Set(tools.map((t) => t.id))
  const slug = (x: string) => x.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 30) || 'tool'
  return (
    <div className="row small">
      <select className="in" value={sub} onChange={(e) => setSub(e.target.value)}>
        <option value="">하위 에이전트 선택…</option>
        {(cands.data?.items || []).map((c: any) => <option key={c.id} value={c.id}>{c.display_name} ({c.project_key})</option>)}
      </select>
      <button className="btn small" disabled={!sub} onClick={() => {
        const c = cands.data.items.find((x: any) => x.id === sub)
        let id = `sub_${slug(c.display_name.match(/[a-z0-9]/i) ? c.display_name : c.id.slice(0, 8))}`
        while (ids.has(id)) id += '_2'
        onAdd({ kind: 'a2a', id, agent: c.ref, auth: 'user', risk: 'read', approval: 'none', description: `${c.display_name}에게 일을 맡긴다 — ${c.description || ''}`.slice(0, 300) })
        setSub('')
      }}>하위 에이전트 추가</button>
      <input placeholder="데이터 질문 에이전트 ID" value={space} onChange={(e) => setSpace(e.target.value.trim())} />
      <button className="btn small" disabled={!/^[0-9a-f]{16,40}$/i.test(space)} onClick={() => {
        let id = `genie_${space.slice(0, 8)}`
        while (ids.has(id)) id += '_2'
        onAdd({ kind: 'genie_agent', id, space_id: space, auth: 'user', risk: 'read', approval: 'none' })
        setSpace('')
      }}>데이터 질문 에이전트 추가</button>
    </div>
  )
}

function Section({ id, title, num, lead, children }: { id: string; title: string; num: string; lead: string; children: React.ReactNode }) {
  return (
    <section id={`sec-${id}`} className="card section stack">
      <h3><span className="num">{num}</span>{title}</h3>
      <span className="small muted">{lead}</span>
      {children}
    </section>
  )
}

function Slider({ label, value, min, max, step, unit, changed, onChange }: { label: string; value: number; min: number; max: number; step: number; unit?: string; changed?: boolean; onChange: (v: number) => void }) {
  return (
    <div className="slider">
      <span className={changed ? 'changed' : ''}>{label}</span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
      <span className="mono">{value}{unit ? ` ${unit}` : ''}</span>
    </div>
  )
}
