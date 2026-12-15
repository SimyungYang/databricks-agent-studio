// 도구 추가 창 — UC 함수 · 함수 정의 · AI 검색 · MCP 서버(6종) · 플랫폼 스킬. Lists are read with the caller's token.
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Details, EmptyState, ErrorState, Field, Loading, Modal, Note } from '../../shared/kit'
import { pgApi, type SourceItem } from './api'
import { validateFunction, type FunctionDef, type SkillPick, type ToolPick } from './logic'

type Cat = 'functions' | 'fndef' | 'search' | 'mcp' | 'skills' | 'workspace'
const CATS: [Cat, string][] = [['functions', 'UC 함수'], ['fndef', '함수 정의'], ['search', 'AI 검색'], ['mcp', 'MCP 서버'], ['skills', '플랫폼 스킬'], ['workspace', '작업 공간']]
const MCP_KINDS: [string, string][] = [
  ['managed', 'UC MCP 서비스'], ['functions', 'UC 함수 MCP'], ['search', 'AI 검색 MCP'], ['genie', 'Genie 에이전트 MCP'],
  ['app', '사용자 지정 MCP 앱'], ['connection', 'UC 연결'],
]

export function ToolsDialog({ project, tools, functions, skills, workspace, onToggleWorkspace, onAddTool, onAddFunction, onToggleSkill, onClose }: {
  project: string
  workspace: boolean
  onToggleWorkspace: () => void
  tools: ToolPick[]
  functions: FunctionDef[]
  skills: SkillPick[]
  onAddTool: (t: ToolPick) => void
  onAddFunction: (f: FunctionDef) => void
  onToggleSkill: (s: SkillPick) => void
  onClose: () => void
}) {
  const [cat, setCat] = useState<Cat>('mcp')
  const [mcpKind, setMcpKind] = useState('managed')
  return (
    <Modal title="도구 추가" onClose={onClose} footer={<Button onClick={onClose}>닫기</Button>}>
      <div className="pg-dialog">
        <nav className="subnav">
          {CATS.map(([id, label]) => <button key={id} type="button" className={cat === id ? 'on' : ''} onClick={() => setCat(id)}>{label}</button>)}
        </nav>
        <div className="pg-dialog-main">
          {cat === 'mcp' && <div className="chips mb12">
            {MCP_KINDS.map(([k, l]) => <button key={k} type="button" className={`chip sm ${mcpKind === k ? 'on' : ''}`} onClick={() => setMcpKind(k)}>{l}</button>)}
          </div>}
          {cat === 'functions' && <SourceList project={project} kinds={['functions']} picked={tools} onAdd={onAddTool}
            hint="UC 함수를 도구로 씁니다 — 실행은 내 권한으로" />}
          {cat === 'search' && <SourceList project={project} kinds={['search']} picked={tools} onAdd={onAddTool}
            hint="AI 검색 색인에서 문서 조각을 찾아 답에 씁니다" />}
          {cat === 'mcp' && <SourceList key={mcpKind} project={project}
            kinds={mcpKind === 'managed' ? ['managed', 'mcp_service'] : [mcpKind]} picked={tools} onAdd={onAddTool}
            searchable={mcpKind === 'connection'}
            hint={mcpKind === 'app' ? '이름이 mcp- 로 시작하는 Databricks 앱' : mcpKind === 'connection' ? 'MCP 로 표시된 UC 연결 (외부 서버)' : undefined} />}
          {cat === 'fndef' && <FunctionForm existing={functions} onAdd={onAddFunction} />}
          {cat === 'skills' && <SkillList project={project} picked={skills} onToggle={onToggleSkill} />}
          {cat === 'workspace' && <WorkspacePick on={workspace} onToggle={onToggleWorkspace} />}
        </div>
      </div>
    </Modal>
  )
}

function SourceList({ project, kinds, picked, onAdd, hint, searchable }: {
  project: string; kinds: string[]; picked: ToolPick[]; onAdd: (t: ToolPick) => void; hint?: string; searchable?: boolean
}) {
  const [q, setQ] = useState('')
  const queries = kinds.map((k) => ({ k }))
  const results = useQuery({
    queryKey: ['pg-src', project, kinds.join(',')],
    queryFn: async () => (await Promise.all(queries.map(({ k }) => pgApi.sources(project, k)))).flatMap((r) => r.groups),
    staleTime: 5 * 60_000,
  })
  const items = useMemo(() => {
    const all = (results.data || []).flatMap((g) => g.items)
    const s = q.trim().toLowerCase()
    return s ? all.filter((i) => `${i.label} ${i.description || ''} ${i.detail || ''}`.toLowerCase().includes(s)) : all
  }, [results.data, q])
  const errors = (results.data || []).filter((g) => g.error)
  if (results.isLoading) return <Loading rows={4} />
  if (results.error) return <ErrorState error={results.error} onRetry={() => results.refetch()} compact />
  return (
    <div className="stack tight">
      {hint && <div className="small muted">{hint}</div>}
      {(searchable || items.length > 8) && <input className="input" placeholder="이름 · 설명으로 찾기" value={q} onChange={(e) => setQ(e.target.value)} />}
      {errors.map((g) => <Note key={g.kind} tone="warn">{g.label} 목록을 읽지 못했습니다<Details rows={[['오류', g.error]]} /></Note>)}
      {!items.length && !errors.length && <EmptyState title="쓸 수 있는 항목이 없습니다">권한이 있는 항목만 보입니다</EmptyState>}
      <div className="pg-src-list">
        {items.slice(0, 60).map((i) => <SourceRow key={i.path} item={i} picked={picked.find((p) => p.path === i.path)} onAdd={onAdd} />)}
      </div>
      {items.length > 60 && <div className="xsmall faint">{items.length}개 중 60개 — 찾기로 좁히세요</div>}
    </div>
  )
}

function SourceRow({ item, picked, onAdd }: { item: SourceItem; picked?: ToolPick; onAdd: (t: ToolPick) => void }) {
  const [open, setOpen] = useState(false)
  const [sel, setSel] = useState<string[] | null>(null)
  const tq = useQuery({ queryKey: ['pg-tools', item.path], queryFn: () => pgApi.tools(item.path), enabled: open, staleTime: 120_000 })
  const tools = tq.data?.tools || []
  const usable = tools.filter((t) => t.selectable)
  const chosen = sel ?? usable.filter((t) => !picked?.tools.includes(t.name)).map((t) => t.name)
  const toggle = (n: string) => setSel(chosen.includes(n) ? chosen.filter((x) => x !== n) : [...chosen, n])
  return (
    <div className={`pg-src ${open ? 'open' : ''}`}>
      <div className="pg-src-h">
        <button type="button" className="grow pg-src-t" onClick={() => setOpen(!open)} aria-expanded={open}>
          <div className="strong">{item.label}</div>
          {item.description && <div className="xsmall muted ellipsis">{item.description}</div>}
        </button>
        {picked && <Badge tone="info">추가됨 {picked.tools.length}</Badge>}
        {tq.data?.needs_login && <Badge tone="warn">계정 연결 필요</Badge>}
        {tq.data && !tq.data.error && <Badge tone="ok">사용 가능</Badge>}
        <Button size="sm" onClick={() => setOpen(!open)}>{open ? '접기' : '기능 보기'}</Button>
      </div>
      {open && (
        <div className="pg-src-b">
          {tq.isLoading && <Loading rows={2} />}
          {tq.data?.error && <Note tone={tq.data.needs_login ? 'warn' : 'err'}>
            {tq.data.needs_login ? '이 서버는 내 계정 연결이 필요합니다 — Databricks 에서 연결한 뒤 다시 여세요' : '기능 목록을 읽지 못했습니다'}
            <Details rows={[['오류', tq.data.error], ['주소', item.path]]} />
          </Note>}
          {tools.map((t) => (
            <label key={t.name} className={`pg-tool ${t.selectable ? '' : 'off'}`} title={t.reason || ''}>
              <input type="checkbox" disabled={!t.selectable} checked={chosen.includes(t.name) || !!picked?.tools.includes(t.name)}
                onChange={() => toggle(t.name)} />
              <span className="grow"><span className="strong small">{t.name.split('__').pop()}</span>
                <span className="xsmall muted pg-tool-d">{t.reason || t.description}</span></span>
            </label>
          ))}
          {!!tools.length && <div className="row between mt8">
            <Details rows={[['서버', item.detail || item.path], ['주소', item.path]]} />
            <Button size="sm" disabled={!chosen.length} onClick={() => { onAdd({ path: item.path, label: item.label, tools: chosen, source: item.kind }); setSel([]) }}>
              {chosen.length ? `${chosen.length}개 추가` : '추가'}
            </Button>
          </div>}
        </div>
      )}
    </div>
  )
}

function FunctionForm({ existing, onAdd }: { existing: FunctionDef[]; onAdd: (f: FunctionDef) => void }) {
  const [name, setName] = useState('')
  const [desc, setDesc] = useState('')
  const [schema, setSchema] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const add = () => {
    const r = validateFunction(name.trim(), desc.trim(), schema)
    if (r.error) return setErr(r.error)
    if (existing.some((f) => f.name === r.fn!.name)) return setErr('같은 이름의 함수가 이미 있습니다')
    onAdd(r.fn!)
    setName(''); setDesc(''); setSchema(''); setErr(null)
  }
  return (
    <div className="stack">
      <Note tone="info">함수 정의는 모델이 어떤 인수로 부르려 하는지만 보여 줍니다. 실행되지 않으며 에이전트로 저장할 때는 옮기지 않습니다.</Note>
      <Field label="함수 이름"><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="예: get_order_status" /></Field>
      <Field label="설명"><input className="input" value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="모델이 언제 부를지 판단하는 설명" /></Field>
      <Field label="매개변수 (JSON 스키마)" hint="비워 두면 매개변수 없음" error={err}>
        <textarea className="textarea mono" rows={6} value={schema} onChange={(e) => setSchema(e.target.value)}
          placeholder={'{"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}'} />
      </Field>
      <div className="row"><Button disabled={!name.trim()} onClick={add}>함수 정의 추가</Button></div>
      {existing.length > 0 && <div className="xsmall muted">추가한 함수: {existing.map((f) => f.name).join(', ')}</div>}
    </div>
  )
}

function SkillList({ project, picked, onToggle }: { project: string; picked: SkillPick[]; onToggle: (s: SkillPick) => void }) {
  const [q, setQ] = useState('')
  const lib = useQuery({
    queryKey: ['pg-skills', project],
    queryFn: () => api<{ items: any[] }>(`/api/skills/catalog?project=${encodeURIComponent(project)}`)
      .catch(() => api<{ items: any[] }>('/api/builder/skills')),
    staleTime: 5 * 60_000,
  })
  const items = useMemo(() => {
    const all = (lib.data?.items || []).filter((s) => s.ref && (s.in_uc !== false))
    const k = q.trim().toLowerCase()
    return k ? all.filter((s) => `${s.display_name || ''} ${s.name} ${s.description || ''}`.toLowerCase().includes(k)) : all
  }, [lib.data, q])
  if (lib.isLoading) return <Loading rows={4} />
  if (lib.error) return <ErrorState error={lib.error} compact />
  return (
    <div className="stack tight">
      <div className="small muted">고른 스킬은 필요할 때 불러옵니다 (불러오기 · 파일 읽기만)</div>
      <input className="input" placeholder="스킬 찾기" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="pg-src-list">
        {items.slice(0, 80).map((s) => {
          const on = picked.some((p) => p.ref === s.ref)
          return (
            <label key={s.ref} className="pg-tool">
              <input type="checkbox" checked={on} onChange={() => onToggle({ ref: s.ref, name: s.display_name || s.name, description: s.description })} />
              <span className="grow"><span className="strong small">{s.display_name || s.name}</span>
                <span className="xsmall muted pg-tool-d">{s.description}</span></span>
              <Badge tone="outline">{s.scope === 'standard' ? '표준' : '과제'}</Badge>
            </label>
          )
        })}
      </div>
      {!items.length && <EmptyState title="쓸 수 있는 스킬이 없습니다">게시된 스킬만 고를 수 있습니다</EmptyState>}
    </div>
  )
}

function WorkspacePick({ on, onToggle }: { on: boolean; onToggle: () => void }) {
  return (
    <div className="stack">
      <div className="strong">대화마다 파일 · 셸 · 코드를 쓰는 작업 공간</div>
      <div className="small muted">에이전트가 격리된 실행 환경에서 Python · 셸 코드를 돌리고, 만든 파일을 작업 공간 폴더에 남깁니다.
        파일은 대화 옆 "작업 공간"에서 보고 내려받습니다.</div>
      <ul className="small muted pg-ul">
        <li>실행 환경은 대화마다 하나, 쓰지 않으면 스스로 멈추고 하루 뒤 만료됩니다</li>
        <li>파일은 과제 문서 폴더 안 대화별 폴더에 저장되며, 내 권한으로만 읽고 씁니다</li>
        <li>에이전트로 저장하면 같은 작업 공간 도구가 붙습니다</li>
      </ul>
      <div className="row"><Button variant={on ? 'secondary' : 'primary'} onClick={onToggle}>{on ? '작업 공간 빼기' : '작업 공간 쓰기'}</Button>
        {on && <Badge tone="ok">붙임</Badge>}</div>
      <Details rows={[['실행', 'Databricks Sandbox (Unity Gateway MCP system.ai.sandbox)'], ['파일', '과제 볼륨 knowledge/_sessions/<사용자>/<대화>']]} />
    </div>
  )
}
