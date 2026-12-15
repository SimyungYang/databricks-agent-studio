// 노드 상세 (캔버스 아래) — 이름 · 대상(찾기 · 추천) · 넘길 입력 · 받을 출력 · 실패 시 동작 · 시간 제한 · 승인 필요 · 권한.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Badge, Button, Chip, EntityAvatar, Field, Icon, Note, Toggle, useDebounced } from '../../shared/kit'
import { flowApi, type Candidate } from './api'
import { EFFORT_LABEL, KIND, OP_LABEL, SOURCE_LABEL, batchBlocked, variablesFor, type Cond, type Flow, type FlowNode, type Issue } from './logic'

function Vars({ flow, id, onPick }: { flow: Flow; id: string; onPick: (v: string) => void }) {
  const vars = variablesFor(flow, id)
  return <div className="wf-vars">{vars.map((v) => <Chip key={v.value} size="sm" onClick={() => onPick(v.value)}>{v.label}</Chip>)}</div>
}

function TemplateBox({ flow, id, value, onChange, rows = 3, placeholder }:
  { flow: Flow; id: string; value: string; onChange: (v: string) => void; rows?: number; placeholder?: string }) {
  return (
    <>
      <textarea className="textarea" rows={rows} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      <Vars flow={flow} id={id} onPick={(v) => onChange(`${value}${value && !value.endsWith(' ') ? ' ' : ''}${v}`)} />
    </>
  )
}

export function TargetPicker({ agentId, hint, value, onPick }: { agentId: string; hint: string; value?: FlowNode['target']; onPick: (c: Candidate) => void }) {
  const [q, setQ] = useState('')
  const [source, setSource] = useState('')
  const dq = useDebounced(q || hint, 300)
  const c = useQuery({ queryKey: ['workflows', 'cand', agentId, dq, source], queryFn: () => flowApi.candidates(agentId, dq, source), staleTime: 60_000 })
  const items = c.data?.items || []
  return (
    <div className="wf-picker">
      <div className="row gap8">
        <input className="input" placeholder="에이전트 이름 · 하는 일로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="wf-vars">
        {[['', '전체'], ['hub', '허브 · 코드'], ['genie', 'Genie'], ['a2a', '외부 A2A']].map(([k, l]) => <Chip key={k} size="sm" on={source === k} onClick={() => setSource(k)}>{l}</Chip>)}
      </div>
      <div className="wf-cands">
        {c.isLoading && <div className="small muted">불러오는 중…</div>}
        {!c.isLoading && !items.length && <div className="small muted">쓸 수 있는 에이전트가 없습니다 — 허브에서 찾아 접근을 요청하세요</div>}
        {items.slice(0, 8).map((it) => (
          <button key={it.ref} type="button" className={`wf-cand ${value?.ref === it.ref ? 'on' : ''}`} onClick={() => onPick(it)}>
            <EntityAvatar kind={it.source === 'a2a' ? 'external' : 'agent'} seed={it.ref} size="sm" label={it.name} />
            <span className="wf-cand-t"><b>{it.name}</b><span className="small muted">{SOURCE_LABEL[it.source]}{it.description ? ` · ${it.description}` : ''}</span></span>
            {(it.score ?? 0) > 2 && <Badge tone="info">추천</Badge>}
          </button>
        ))}
      </div>
      {(c.data?.warnings || []).map((w) => <div key={w} className="small muted">{w}</div>)}
    </div>
  )
}

function CondEditor({ flow, id, cond, onChange }: { flow: Flow; id: string; cond: Cond; onChange: (c: Cond) => void }) {
  return (
    <div className="wf-cond">
      <Field label="비교할 값"><TemplateBox flow={flow} id={id} value={cond.left} rows={2} onChange={(v) => onChange({ ...cond, left: v })} /></Field>
      <div className="wf-cond-row">
        <Field label="방법">
          <select className="select" value={cond.op} onChange={(e) => onChange({ ...cond, op: e.target.value as Cond['op'] })}>
            {Object.entries(OP_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </Field>
        {cond.op !== 'judge'
          ? <Field label="기준 값"><input className="input" value={cond.right} onChange={(e) => onChange({ ...cond, right: e.target.value })} /></Field>
          : <Field label="모델에게 물을 질문" hint="과제 모델이 예/아니오로 답합니다"><input className="input" value={cond.judge_prompt || ''} onChange={(e) => onChange({ ...cond, judge_prompt: e.target.value })} /></Field>}
      </div>
      <div className="small muted">값 비교는 Jobs If/else 그대로, 포함 · 모델 판정은 판정 단계를 앞에 하나 더 둡니다</div>
    </div>
  )
}

function StateSelect({ flow, value, onChange, label = '결과를 쓸 상태 칸' }: { flow: Flow; value?: string | null; onChange: (v: string | null) => void; label?: string }) {
  const fields = flow.state || []
  return (
    <Field label={label} hint={fields.length ? '노드 결과를 상태에 남겨 뒤 노드가 {{state.칸}} 으로 읽습니다' : '상태 모양에서 칸을 먼저 만드세요'}>
      <select className="select" value={value || ''} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">쓰지 않음</option>
        {fields.map((f) => <option key={f.name} value={f.name}>{f.name}{f.reducer === 'append' ? ' (덧붙임)' : ''}</option>)}
      </select>
    </Field>
  )
}

/** 나가는 연결 — 모델 호출 뒤 갈래면 이름이 곧 조건(모델이 이름으로 고름), 조건 분기 뒤면 맞음 · 아님. */
export function EdgeLabels({ flow, node, onFlow }: { flow: Flow; node: FlowNode; onFlow: (f: Flow) => void }) {
  const outs = flow.edges.filter((e) => e.from === node.id)
  if (!outs.length) return null
  const name = (id: string) => flow.nodes.find((n) => n.id === id)?.name || id
  const router = node.kind === 'llm' && outs.length > 1
  return (
    <Field label={`나가는 연결 ${outs.length}`} hint={router ? '연결선 이름이 갈래 조건입니다 — 모델이 이름을 보고 하나를 고릅니다' : undefined}>
      <div className="mf-edges">
        {outs.map((e) => (
          <div key={e.to} className="row gap8">
            <span className="small" style={{ minWidth: 90 }}>→ {name(e.to)}</span>
            {node.kind === 'condition'
              ? <select className="select" value={e.branch || 'true'} onChange={(ev) => onFlow({ ...flow, edges: flow.edges.map((x) => (x === e ? { ...x, branch: ev.target.value } : x)) })}>
                  <option value="true">맞으면</option><option value="false">아니면</option></select>
              : <input className="input" value={e.label || ''} placeholder={router ? '예) 환불 문의면' : '이름 (선택)'} aria-label={`${name(e.to)} 연결 이름`}
                  onChange={(ev) => onFlow({ ...flow, edges: flow.edges.map((x) => (x === e ? { ...x, label: ev.target.value } : x)) })} />}
            <button type="button" className="pg-x" aria-label="연결 지우기" onClick={() => onFlow({ ...flow, edges: flow.edges.filter((x) => x !== e) })}><Icon name="close" size={14} /></button>
          </div>
        ))}
      </div>
    </Field>
  )
}

export function NodeForm({ flow, node, agentId, issues, onChange, mode, onFlow, compact }:
  { flow: Flow; node: FlowNode; agentId: string; issues: Issue[]; onChange: (patch: Partial<FlowNode>) => void; mode: string; onFlow?: (f: Flow) => void; compact?: boolean }) {
  const [pick, setPick] = useState(false)
  const k = KIND[node.kind]
  const batch = mode !== 'interactive'
  const work = node.kind === 'agent' || node.kind === 'tool' || node.kind === 'llm'
  const others = flow.nodes.filter((n) => n.id !== node.id && !['input', 'output', 'loop'].includes(n.kind))
  return (
    <div className="wf-form">
      <div className="wf-form-h">
        {!compact && <><Icon name={k.icon} size={16} /><b>{k.label}</b></>}
        <input className="input wf-name" value={node.name || ''} placeholder={k.label} onChange={(e) => onChange({ name: e.target.value })} aria-label="노드 이름" />
        {node.disabled && <Badge tone="neutral">꺼짐</Badge>}
      </div>
      {issues.length > 0 && <div className="wf-form-iss">{issues.map((i, k) => <Note key={`${k}${i.message}`} tone={i.level === 'error' ? 'err' : 'warn'}>{i.message}</Note>)}</div>}
      <div className="wf-form-grid">
        {node.kind === 'agent' && batch && batchBlocked(node.target) && (
          <div className="wf-col wide"><Note tone="err">{batchBlocked(node.target)}</Note></div>
        )}
        {node.kind === 'agent' && (
          <div className="wf-col">
            <Field label="맡길 에이전트">
              {node.target?.ref && !pick
                ? <div className="wf-target"><EntityAvatar kind={node.target.source === 'a2a' ? 'external' : 'agent'} seed={node.target.ref} size="sm" label={node.target.name || node.target.ref} />
                  <span><b>{node.target.ref === 'self' ? '이 에이전트(대표)' : node.target.name || node.target.ref}</b><span className="small muted"> · {SOURCE_LABEL[node.target.source]}</span></span>
                  {node.target.ref !== 'self' && <Button size="xs" onClick={() => setPick(true)}>바꾸기</Button>}</div>
                : <TargetPicker agentId={agentId} hint={node.name || ''} value={node.target} onPick={(c) => { onChange({ target: { source: c.source, ref: c.ref, name: c.name }, name: node.name && node.name !== '에이전트' && !/^단계|갈래|하위/.test(node.name) ? node.name : c.name }); setPick(false) }} />}
            </Field>
            <Field label="권한" hint={batch ? '예약 · 배치 실행은 흐름 정보의 실행 신원 권한으로 부릅니다' : '부르는 사람(대화하는 사용자)의 권한 그대로 — 각 에이전트의 사용 그룹이 다시 확인합니다'}>
              <div className="small">{batch ? '실행 신원' : '부르는 사람'}</div>
            </Field>
          </div>
        )}
        {node.kind === 'agent' && node.target?.ref !== 'self' && (
          <div className="wf-col">
            <Field label="언제 맡기나" hint="대표 · 분류가 이 문장을 보고 맡길 곳을 고릅니다"><input className="input" value={node.when || ''} placeholder="예) 실적 · 달성률 질문이 오면" onChange={(e) => onChange({ when: e.target.value })} /></Field>
          </div>
        )}
        {node.kind === 'llm' && (
          <div className="wf-col wide">
            <Field label="지침"><TemplateBox flow={flow} id={node.id} value={node.instructions || ''} rows={4} placeholder="예) 주문 · 배송 질문은 도구로 확인한 값만 씁니다" onChange={(v) => onChange({ instructions: v })} /></Field>
            <Field label="넘길 입력"><TemplateBox flow={flow} id={node.id} value={node.input || ''} rows={2} onChange={(v) => onChange({ input: v })} /></Field>
            <Field label="모델" hint="비우면 과제 기본 모델 (Unity AI Gateway 모델 서비스)"><input className="input mono" value={node.model || ''} placeholder="과제 기본 모델" onChange={(e) => onChange({ model: e.target.value.trim() || null })} /></Field>
            <Field label="생각 깊이" hint="깊게 할수록 답이 느리고 비용이 늘어납니다 — 생각 깊이를 받지 않는 모델은 기본으로 돕니다">
              <div className="seg" role="group" aria-label="생각 깊이">{EFFORT_LABEL.map(([v, l]) =>
                <button key={v} type="button" className={(node.effort || 'auto') === v ? 'on' : ''} onClick={() => onChange({ effort: v })}>{l}</button>)}</div>
            </Field>
            {(node.skills || []).length > 0 && (
              <Field label="따를 스킬" hint="부를 때마다 스킬 원본(SKILL.md)을 읽어 지침 앞에 둡니다">
                <div className="wf-vars">{(node.skills || []).map((r) => <Chip key={r} size="sm" on onClick={() => onChange({ skills: (node.skills || []).filter((x) => x !== r) })}>{r.split('.').pop()} ×</Chip>)}</div>
              </Field>
            )}
            <Field label="도구 묶음 — 이 노드에서 고를 수 있는 도구" hint="UC 함수 이름, 쉼표로 (모델이 골라 부름 · 부르는 사람 권한)">
              <input className="input mono" value={(node.tools || []).join(', ')} placeholder="카탈로그.스키마.함수" onChange={(e) => onChange({ tools: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} />
            </Field>
          </div>
        )}
        {node.kind === 'code' && (
          <div className="wf-col wide">
            <Field label="코드 종류">
              <div className="seg">{([['set', '상태 쓰기'], ['sql', 'SQL'], ['python', 'Python']] as const).map(([v, l]) =>
                <button key={v} type="button" className={(node.lang || 'set') === v ? 'on' : ''} onClick={() => onChange({ lang: v })}>{l}</button>)}</div>
            </Field>
            {(node.lang || 'set') === 'set'
              ? <Field label="쓸 값 (틀)"><TemplateBox flow={flow} id={node.id} value={node.template || ''} rows={2} onChange={(v) => onChange({ template: v })} /></Field>
              : <Field label={node.lang === 'sql' ? 'SQL — 부르는 사람 권한으로 돕니다' : 'Python — state["input"] · render("{{…}}") 를 읽고 result 에 결과를 둡니다'}
                  hint={node.lang === 'python' ? '미리보기에서는 건너뛰고, 예약 · 배치 실행과 내보낸 코드에서 돕니다' : '결과 행은 JSON 으로 다음 노드에 넘어갑니다'}>
                  <textarea className="textarea mono" rows={6} value={node.code || ''} onChange={(e) => onChange({ code: e.target.value })} /></Field>}
          </div>
        )}
        {['agent', 'tool', 'llm', 'code', 'transform', 'join', 'approval'].includes(node.kind) && (
          <div className="wf-col"><StateSelect flow={flow} value={node.save_as} onChange={(v) => onChange({ save_as: v })} /></div>
        )}
        {onFlow && !['output'].includes(node.kind) && <div className="wf-col wide"><EdgeLabels flow={flow} node={node} onFlow={onFlow} /></div>}
        {node.kind === 'tool' && (
          <div className="wf-col">
            <Field label="부를 도구" hint="UC 함수 이름 (카탈로그.스키마.함수)">
              <input className="input mono" value={node.tool?.ref || ''} placeholder="agent_studio.agt_x.lookup_order"
                onChange={(e) => onChange({ tool: { kind: 'uc_function', ref: e.target.value.trim() } })} />
            </Field>
            <Field label="인자 (JSON 틀)"><TemplateBox flow={flow} id={node.id} value={node.input || ''} onChange={(v) => onChange({ input: v })} placeholder='{"order_id": "{{input}}"}' /></Field>
          </div>
        )}
        {node.kind === 'agent' && (
          <div className="wf-col">
            <Field label="넘길 입력" hint="앞 노드의 결과를 골라 넣으세요"><TemplateBox flow={flow} id={node.id} value={node.input || ''} rows={4} onChange={(v) => onChange({ input: v })} /></Field>
            <Field label="받을 출력">
              <div className="row gap8">
                <select className="select" value={node.output?.format || 'text'} onChange={(e) => onChange({ output: { format: e.target.value as 'text' | 'json', path: node.output?.path ?? null } })}>
                  <option value="text">답 글 그대로</option><option value="json">JSON 에서 한 값</option>
                </select>
                {node.output?.format === 'json' && <input className="input mono" placeholder="items.0.title" value={node.output?.path || ''} onChange={(e) => onChange({ output: { format: 'json', path: e.target.value } })} />}
              </div>
            </Field>
          </div>
        )}
        {node.kind === 'approval' && (
          <div className="wf-col">
            <Field label="사람 작업 종류">
              <div className="seg">{([['approve', '승인 · 반려'], ['input', '답 입력'], ['choose', '고르기']] as const).map(([v, l]) =>
                <button key={v} type="button" className={(node.task || 'approve') === v ? 'on' : ''} onClick={() => onChange({ task: v })}>{l}</button>)}</div>
            </Field>
            {node.task === 'choose' && <Field label="고를 항목 (줄마다 하나)"><textarea className="textarea" rows={3} value={(node.choices || []).join('\n')} onChange={(e) => onChange({ choices: e.target.value.split('\n') })} /></Field>}
            <Field label="담당 그룹" hint="비우면 과제 오너 · 개발자"><input className="input" value={(node.approvers || []).join(', ')} placeholder="agt-과제-owners"
              onChange={(e) => onChange({ approvers: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} /></Field>
          </div>
        )}
        {node.kind === 'approval' && (
          <div className="wf-col"><Field label="보여 줄 내용"><TemplateBox flow={flow} id={node.id} value={node.message || ''} rows={4} onChange={(v) => onChange({ message: v })} /></Field>
            <div className="small muted">배치에서는 작업함에 올라가고, 결정은 과제 볼륨에 결정한 사람의 권한으로 기록됩니다</div></div>
        )}
        {node.kind === 'condition' && <div className="wf-col wide"><CondEditor flow={flow} id={node.id} cond={node.condition || { left: '', op: 'eq', right: '' }} onChange={(c) => onChange({ condition: c })} /></div>}
        {node.kind === 'join' && (
          <div className="wf-col">
            <Field label="언제 다음으로">
              <select className="select" value={node.join?.mode || 'all_success'} onChange={(e) => onChange({ join: { mode: e.target.value as any } })}>
                <option value="all_success">앞 갈래가 모두 성공하면</option><option value="any_success">하나라도 성공하면</option><option value="all_done">성공 · 실패와 관계없이 모두 끝나면</option>
              </select>
            </Field>
            <Field label="묶는 틀" hint="비우면 갈래 결과를 차례로 붙입니다"><TemplateBox flow={flow} id={node.id} value={node.template || ''} onChange={(v) => onChange({ template: v })} /></Field>
          </div>
        )}
        {node.kind === 'loop' && node.loop && (
          <div className="wf-col wide">
            <Field label="반복 방식">
              <div className="seg">{([['until', '통과할 때까지'], ['for_each', '목록마다']] as const).map(([v, l]) =>
                <button key={v} type="button" className={node.loop!.mode === v ? 'on' : ''} onClick={() => onChange({ loop: { ...node.loop!, mode: v } })}>{l}</button>)}</div>
            </Field>
            <Field label="반복할 노드" hint={node.loop.mode === 'for_each' ? '목록 반복은 노드 1개 (Jobs For each)' : '고른 순서대로 한 회차에 돕니다'}>
              <div className="wf-vars">{others.map((o) => {
                const on = node.loop!.body.includes(o.id)
                return <Chip key={o.id} size="sm" on={on} onClick={() => onChange({ loop: { ...node.loop!, body: on ? node.loop!.body.filter((b) => b !== o.id) : [...node.loop!.body, o.id] } })}>{o.name || o.id}</Chip>
              })}</div>
            </Field>
            {node.loop.mode === 'for_each'
              ? <div className="wf-cond-row">
                  <Field label="목록 (JSON 배열 틀)"><TemplateBox flow={flow} id={node.id} value={node.loop.items} rows={2} onChange={(v) => onChange({ loop: { ...node.loop!, items: v } })} /></Field>
                  <Field label="동시에"><input className="input" type="number" min={1} max={10} value={node.loop.concurrency} onChange={(e) => onChange({ loop: { ...node.loop!, concurrency: Math.max(1, Math.min(10, +e.target.value || 1)) } })} /></Field>
                </div>
              : <>
                  <CondEditor flow={flow} id={node.loop.body[node.loop.body.length - 1] || node.id} cond={node.loop.until || { left: '', op: 'contains', right: '통과' }} onChange={(c) => onChange({ loop: { ...node.loop!, until: c } })} />
                  <Field label="최대 횟수"><input className="input" type="number" min={1} max={10} value={node.loop.max_iterations} onChange={(e) => onChange({ loop: { ...node.loop!, max_iterations: Math.max(1, Math.min(10, +e.target.value || 1)) } })} /></Field>
                </>}
          </div>
        )}
        {(node.kind === 'transform' || node.kind === 'output') && (
          <div className="wf-col wide"><Field label={node.kind === 'output' ? '최종 답 틀' : '바꿀 틀'}><TemplateBox flow={flow} id={node.id} value={node.template || ''} rows={4} onChange={(v) => onChange({ template: v })} /></Field></div>
        )}
        {node.kind === 'input' && <div className="wf-col wide small muted">대화형은 사용자의 질문이, 배치는 실행 때 넣은 입력(매개변수 input)이 여기로 들어옵니다. 매개변수는 오른쪽 흐름 정보에서 더합니다.</div>}
        {work && (
          <div className="wf-col">
            <Field label="실패 시 동작">
              <select className="select" value={node.on_error || 'fail'} onChange={(e) => onChange({ on_error: e.target.value as any })}>
                <option value="fail">흐름 멈춤</option><option value="continue">건너뛰고 계속</option><option value="retry">다시 시도</option>
              </select>
            </Field>
            {node.on_error === 'retry' && <Field label="다시 시도 횟수"><input className="input" type="number" min={1} max={3} value={node.retries || 1} onChange={(e) => onChange({ retries: Math.max(1, Math.min(3, +e.target.value || 1)) })} /></Field>}
            <Field label="시간 제한 (초)"><input className="input" type="number" min={10} max={7200} value={node.timeout_s ?? 600} onChange={(e) => onChange({ timeout_s: Math.max(10, Math.min(7200, +e.target.value || 600)) })} /></Field>
            {node.kind !== 'llm' && <div className="row between"><span>부르기 전에 사람 승인</span><Toggle on={!!node.approval} onChange={(v) => onChange({ approval: v })} label="승인 필요" /></div>}
          </div>
        )}
      </div>
    </div>
  )
}
