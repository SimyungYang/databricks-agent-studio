// 디자이너 곁 창 — 시작점(ReAct 기본형 · 빈 그래프 · 부르는 방식) · 상태 모양 · 반복 한도 · LangGraph 코드 내보내기 · 가져오기.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Field, Icon, Loading, Modal, Note, toast } from '../../shared/kit'
import type { AgentCtx } from '../agents/AgentDetail'
import { useMe } from '../../shared/me'
import { flowApi, type ImportView } from './api'
import { normalize, type Flow, type StateField } from './logic'

const STARTS: [string, string, string][] = [
  ['react', 'ReAct 기본형', '모델 호출 하나가 도구를 골라 부르며 답합니다 — 여기서 갈래 · 사람 확인 · 구성원을 더해 갑니다'],
  ['custom', '빈 그래프', '시작과 끝만 놓고 노드를 하나씩 더해 직접 그립니다'],
]

export function DesignerStart({ c, onStarted }: { c: AgentCtx; onStarted: () => void }) {
  const qc = useQueryClient()
  const [busy, setBusy] = useState('')
  const start = async (p: string) => {
    setBusy(p)
    try {
      const v = await flowApi.pattern(p)
      await flowApi.save(c.id, normalize(v.workflow))
      await qc.invalidateQueries({ queryKey: ['workflows', c.id] })
      qc.invalidateQueries({ queryKey: ['builder', 'agent', c.id] })
      onStarted()
    } catch (e: any) { toast(e?.message || '만들지 못했습니다', 'err') } finally { setBusy('') }
  }
  return (
    <div className="mf-grid">
      {STARTS.map(([id, l, d]) => (
        <Card key={id} className="mf-card" onClick={() => !busy && start(id)}>
          <div className="row between"><b>{l}</b>{busy === id ? <Icon name="loading" size={14} /> : <Icon name="plus" size={14} />}</div>
          <span className="small muted">{d}</span>
        </Card>
      ))}
      <Card className="mf-card add"><b>부르는 방식에서 시작</b><span className="small muted">위 부르는 방식 카드를 고르면 그 모양의 그래프가 놓이고, 여기서 이어서 고칩니다</span></Card>
    </div>
  )
}

const TYPES: [StateField['type'], string][] = [['text', '글'], ['number', '숫자'], ['list', '목록'], ['json', 'JSON']]

export function StateModal({ flow, onClose, onSave }: { flow: Flow; onClose: () => void; onSave: (f: Flow) => void }) {
  const [rows, setRows] = useState<StateField[]>(flow.state || [])
  const [steps, setSteps] = useState(flow.max_steps ?? 25)
  const bad = rows.some((r) => !/^[a-z][a-z0-9_]{0,39}$/.test(r.name)) || new Set(rows.map((r) => r.name)).size !== rows.length
  const used = (n: string) => flow.nodes.some((x) => x.save_as === n || JSON.stringify(x).includes(`{{state.${n}}}`))
  return (
    <Modal title="상태 모양 · 반복 한도" wide onClose={onClose}
      footer={<><Button onClick={onClose}>취소</Button><Button variant="primary" disabled={bad} onClick={() => onSave({ ...flow, state: rows, max_steps: steps })}>적용</Button></>}>
      <div className="small muted mb8">상태 = 노드 사이에 들고 다니는 칸입니다. 노드 결과를 칸에 쓰고, 뒤 노드가 {'{{state.칸}}'} 으로 읽습니다. 덧붙임 칸은 쓸 때마다 목록에 더합니다.</div>
      <div className="mf-state-row small muted"><span>칸 이름 (영문 소문자)</span><span>종류</span><span>쓰는 방식</span><span>설명</span><span /></div>
      {rows.map((r, i) => (
        <div key={i} className="mf-state-row">
          <input className="input mono" value={r.name} aria-label="칸 이름" onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') } : x)))} />
          <select className="select" value={r.type} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, type: e.target.value as StateField['type'] } : x)))}>
            {TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <select className="select" value={r.reducer} onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, reducer: e.target.value as StateField['reducer'] } : x)))}>
            <option value="replace">바꿔 쓰기</option><option value="append">덧붙임</option></select>
          <input className="input" value={r.description || ''} placeholder="무엇을 담나" onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} />
          <button type="button" className="pg-x" aria-label="칸 지우기" title={used(r.name) ? '쓰는 노드가 있습니다' : '지우기'} onClick={() => setRows(rows.filter((_, j) => j !== i))}><Icon name="close" size={14} /></button>
        </div>
      ))}
      <Button size="xs" icon="plus" onClick={() => setRows([...rows, { name: `field_${rows.length + 1}`, type: 'text', reducer: 'replace', description: '' }])}>칸 더하기</Button>
      {bad && <Note tone="err">칸 이름은 영문 소문자로 시작하고 겹치지 않아야 합니다</Note>}
      <Field label="반복 한도 (걸음)" hint="되돌아가는 연결이 있는 흐름이 한 번 실행에 노드를 도는 최대 횟수 — 넘으면 멈추고 알려 줍니다 (LangGraph recursion_limit)">
        <input className="input" type="number" min={1} max={100} value={steps} onChange={(e) => setSteps(Math.max(1, Math.min(100, +e.target.value || 25)))} />
      </Field>
    </Modal>
  )
}

export function ExportModal({ agentId, dirty, onClose }: { agentId: string; dirty: boolean; onClose: () => void }) {
  const q = useQuery({ queryKey: ['workflows', agentId, 'export'], queryFn: () => flowApi.exportCode(agentId), gcTime: 0, staleTime: 0 })
  const [file, setFile] = useState('agent/flow_graph.py')
  const copy = async () => { try { await navigator.clipboard.writeText(q.data?.files[file] || ''); toast('복사했습니다') } catch { toast('복사하지 못했습니다', 'err') } }
  return (
    <Modal title="LangGraph 코드 내보내기" wide onClose={onClose}
      footer={<><Button onClick={copy} disabled={!q.data}>복사</Button><a className="btn primary" href={flowApi.exportZipUrl(agentId)} download>프로젝트 파일 받기 (.zip)</a></>}>
      {dirty && <Note tone="warn">고친 그림이 아직 저장 중입니다 — 저장된 흐름으로 만듭니다</Note>}
      <div className="small muted mb8">Agent Bricks CLI LangGraph 프로젝트에 넣으면 같은 흐름이 코드로 돕니다. 실행 · 배포는 Databricks 가 합니다.</div>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <Note tone="err">{(q.error as any)?.message || '코드를 만들지 못했습니다'}</Note>}
      {q.data && <>
        <div className="row gap8 mb8">{Object.keys(q.data.files).map((f) => <button key={f} type="button" className={`chip sm ${file === f ? 'on' : ''}`} onClick={() => setFile(f)}>{f}</button>)}
          <Badge tone="outline">{q.data.lines}줄</Badge></div>
        <pre className="mf-code">{q.data.files[file]}</pre>
        <div className="small muted mt8">프로젝트 만들기 → 파일 넣기 → 시험 → 배포: {q.data.cli.map((x) => <code key={x} className="mono" style={{ marginRight: 8 }}>{x}</code>)}</div>
        <ToWorkspace agentId={agentId} />
      </>}
    </Modal>
  )
}

/** 워크스페이스 폴더에 얹기 — 코드로 만들기(LangGraph) 프로젝트 폴더면 agent/agent.py 한 곳을 고쳐 흐름 그래프를 돌림. */
function ToWorkspace({ agentId }: { agentId: string }) {
  const me = useMe()
  const [path, setPath] = useState('')
  const [overlay, setOverlay] = useState(true)
  const dflt = me.data?.email ? `/Users/${me.data.email}/agents/` : '/Users/'
  const go = useMutation({ mutationFn: () => flowApi.exportWorkspace(agentId, (path || dflt).trim(), overlay),
    onSuccess: (r) => toast(`${r.path} 에 ${r.written.length}개 파일을 썼습니다`), onError: (e: any) => toast(e?.message || '쓰지 못했습니다', 'err') })
  return (
    <Card className="mt12">
      <b>워크스페이스 폴더에 얹기</b>
      <div className="small muted mt4">코드로 만들기(LangGraph)로 만든 프로젝트 폴더를 고르면 흐름 파일을 넣고 agent/agent.py 의 create_agent_graph 가 이 흐름을 돌려주게 한 곳만 고칩니다 — 다시 얹어도 같은 결과입니다. 내 권한으로 씁니다.</div>
      <div className="row gap8 mt8">
        <input className="input mono" style={{ flex: 1 }} value={path} placeholder={dflt + '<프로젝트>'} onChange={(e) => setPath(e.target.value)} aria-label="워크스페이스 폴더" />
        <div className="seg" role="group" aria-label="얹는 방식">
          <button type="button" className={overlay ? 'on' : ''} onClick={() => setOverlay(true)}>코드 프로젝트에 얹기</button>
          <button type="button" className={!overlay ? 'on' : ''} onClick={() => setOverlay(false)}>흐름 파일만 저장</button>
        </div>
        <Button variant="primary" disabled={go.isPending || !(path || '').trim().startsWith('/')} onClick={() => go.mutate()}>{go.isPending ? '쓰는 중…' : '쓰기'}</Button>
      </div>
      {go.data && <div className="mt8"><Note tone="ok">{go.data.changes.join(' · ')} — <a href={go.data.url} target="_blank" rel="noreferrer">폴더 열기</a></Note></div>}
    </Card>
  )
}

export function ImportModal({ agentId, onClose, onApplied }: { agentId: string; onClose: () => void; onApplied: () => void }) {
  const [code, setCode] = useState('')
  const [res, setRes] = useState<ImportView | null>(null)
  const check = useMutation({ mutationFn: () => flowApi.importCode(agentId, code, false), onSuccess: setRes, onError: (e: any) => { setRes(null); toast(e?.extra?.detail || e?.message || '읽지 못했습니다', 'err') } })
  const apply = useMutation({ mutationFn: () => flowApi.importCode(agentId, code, true), onSuccess: () => { toast('가져온 흐름으로 바꿨습니다'); onApplied() }, onError: (e: any) => toast(e?.message || '바꾸지 못했습니다', 'err') })
  const onFile = async (f?: File | null) => { if (f) { setCode(await f.text()); setRes(null) } }
  return (
    <Modal title="LangGraph 코드 가져오기" wide onClose={onClose}
      footer={<><Button onClick={() => check.mutate()} disabled={!code.trim() || check.isPending}>읽어 보기</Button>
        <Button variant="primary" disabled={!res || apply.isPending} onClick={() => apply.mutate()}>지금 흐름 바꾸기</Button></>}>
      <div className="small muted mb8">StateGraph · add_node · add_edge · add_conditional_edges · State 를 읽어 그림으로 바꿉니다. 코드는 실행하지 않습니다. 함수는 그 본문을 담은 코드 노드가 됩니다.</div>
      <input type="file" accept=".py,text/x-python" onChange={(e) => onFile(e.target.files?.[0])} aria-label="파이썬 파일 고르기" />
      <textarea className="textarea mono mt8" rows={10} value={code} placeholder="LangGraph 그래프 코드를 붙여 넣으세요" onChange={(e) => { setCode(e.target.value); setRes(null) }} />
      {res && (
        <div className="mt8">
          <Note tone={res.ok ? 'ok' : 'warn'}>{res.lossless ? '내보낸 흐름 그대로입니다' : `노드 ${res.summary.nodes} · 연결 ${res.summary.edges} · 상태 칸 ${res.summary.state} · 반복 한도 ${res.summary.max_steps}`}
            {!res.ok && ` — 고칠 곳 ${res.issues.filter((i) => i.level === 'error').length}곳은 디자이너에서 채웁니다`}</Note>
          {res.notes.map((n) => <div key={n} className="small muted">· {n}</div>)}
          {res.issues.filter((i) => i.level === 'error').slice(0, 6).map((i) => <div key={i.message} className="small" style={{ color: 'var(--c-err)' }}>· {i.message}</div>)}
        </div>
      )}
    </Modal>
  )
}
