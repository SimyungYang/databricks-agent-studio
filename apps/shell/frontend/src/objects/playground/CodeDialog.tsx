// 코드 받기 — 에이전트로 저장 · 코드 프로젝트로 · Curl · Python · 데이터에 적용(ai_query) · 노트북.
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { errorText } from '../../api/errors'
import { Button, Details, Field, Loading, Modal, Note, toast } from '../../shared/kit'
import { download, pgApi } from './api'

type Target = 'agent' | 'cli' | 'curl' | 'python' | 'sql' | 'notebook'
const TARGETS: [Target, string, string][] = [
  ['agent', '에이전트로 저장', '지금 설정 그대로 에이전트를 만들어 작업 공간(구성 탭)으로'],
  ['cli', '코드 프로젝트로', 'Agent Bricks CLI 프로젝트 — LangGraph · OpenAI Agents SDK'],
  ['curl', 'Curl', '모델 서비스 · 도구를 바로 부르는 명령'],
  ['python', 'Python API', 'OpenAI 호환 클라이언트 + MCP 도구'],
  ['sql', '데이터에 적용', '표의 열에 같은 지시를 ai_query 로'],
  ['notebook', '노트북', '노트북으로 열어 이어서 실험'],
]

export function CodeDialog({ body, onClose }: { body: Record<string, unknown>; onClose: () => void }) {
  const [target, setTarget] = useState<Target>('agent')
  const [snips, setSnips] = useState<Record<string, string> | null>(null)
  const [err, setErr] = useState<unknown>(null)
  useEffect(() => {
    let live = true
    pgApi.export<{ snippets: Record<string, string> }>({ ...body, target: 'snippets' })
      .then((r) => { if (live) setSnips(r.snippets) }).catch((e) => { if (live) setErr(e) })
    return () => { live = false }
  }, [body])
  return (
    <Modal title="코드 받기" onClose={onClose} footer={<Button onClick={onClose}>닫기</Button>}>
      <div className="pg-dialog code">
        <div className="stack tight">
          <div className="xsmall muted">지금 설정(모델 · 지시문 · 도구 · 스킬) 기준</div>
          {TARGETS.map(([id, t, d]) => (
            <button key={id} type="button" className={`pg-target ${target === id ? 'on' : ''}`} onClick={() => setTarget(id)}>
              <div className="strong small">{t}</div><div className="xsmall muted">{d}</div>
            </button>
          ))}
        </div>
        <div className="pg-dialog-main">
          {target === 'agent' && <SaveAgent body={body} onDone={onClose} />}
          {target === 'cli' && <CliProject body={body} />}
          {['curl', 'python', 'sql', 'notebook'].includes(target) && (
            err ? <Note tone="err">{errorText(err)}</Note> : !snips ? <Loading rows={6} /> :
              <SnippetView target={target as 'curl' | 'python' | 'sql' | 'notebook'} text={snips[target]} body={body} />
          )}
        </div>
      </div>
    </Modal>
  )
}

function copy(text: string) {
  navigator.clipboard?.writeText(text).then(() => toast('복사했습니다'), () => toast('복사하지 못했습니다', 'err'))
}

function SnippetView({ target, text, body }: { target: 'curl' | 'python' | 'sql' | 'notebook'; text: string; body: Record<string, unknown> }) {
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  async function openSql() {
    setBusy(true); setNote(null)
    try {
      const r = await pgApi.export<{ url: string }>({ ...body, target: 'sql_editor' })
      window.open(r.url, '_blank', 'noopener')
    } catch (e) { setNote(errorText(e)) } finally { setBusy(false) }
  }
  async function makeNotebook() {
    setBusy(true); setNote(null)
    try {
      const r = await pgApi.export<{ url: string; path: string }>({ ...body, target: 'notebook' })
      toast('노트북을 만들었습니다')
      window.open(r.url, '_blank', 'noopener')
    } catch (e) {
      setNote(e instanceof ApiError && e.code === 'NOTEBOOK_FAILED'
        ? '워크스페이스에 바로 만들지 못했습니다 — 파일로 내려받아 Databricks 에서 가져오세요' : errorText(e))
    } finally { setBusy(false) }
  }
  return (
    <div className="stack">
      {target === 'sql' && <div className="small muted">표 · 열 이름만 바꿔 실행합니다. 도구 · 스킬은 적용되지 않고 모델 · 지시문만 적용됩니다.</div>}
      {target === 'curl' && <div className="small muted">토큰은 본인 토큰으로 바꿉니다. 도구는 MCP 서버를 따로 부릅니다.</div>}
      <pre className="pg-code">{text}</pre>
      <div className="row">
        <Button onClick={() => copy(text)}>복사</Button>
        {target === 'sql' && <Button disabled={busy} onClick={openSql}>SQL 편집기에서 열기</Button>}
        {target === 'notebook' && <>
          <Button disabled={busy} onClick={makeNotebook}>워크스페이스에 만들기</Button>
          <Button variant="ghost" onClick={() => download(new Blob([text], { type: 'text/x-python' }), 'playground.py')}>파일로 내려받기</Button>
        </>}
        {target === 'python' && <Button variant="ghost" onClick={() => download(new Blob([text], { type: 'text/x-python' }), 'playground_agent.py')}>파일로 내려받기</Button>}
      </div>
      {note && <Note tone="warn">{note}</Note>}
    </div>
  )
}

function SaveAgent({ body, onDone }: { body: Record<string, unknown>; onDone: () => void }) {
  const nav = useNavigate()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  async function save() {
    setBusy(true); setErr(null)
    try {
      const r = await pgApi.export<{ agent_id: string; open: string; notes: string[] }>({ ...body, target: 'agent', display_name: name.trim() })
      toast(r.notes.length ? `저장했습니다 — ${r.notes[0]}` : '에이전트로 저장했습니다')
      onDone()
      nav(r.open)
    } catch (e) { setErr(e) } finally { setBusy(false) }
  }
  return (
    <div className="stack">
      <div className="small muted">모델 · 지시문 · 도구 · 스킬이 새 에이전트 초안으로 들어갑니다. 저장 뒤 작업 공간에서 이어서 고칩니다.</div>
      <Field label="에이전트 이름"><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="예: 계산 도우미" /></Field>
      <ul className="small muted pg-ul">
        <li>AI 검색 색인은 지식 블록으로, UC 연결은 연결 메뉴에서 등록한 뒤 붙입니다</li>
        <li>함수 정의는 시험용이라 옮기지 않습니다</li>
      </ul>
      {err != null && <Note tone="err">{errorText(err)}<Details rows={[['오류', err instanceof ApiError ? `${err.code} ${err.detail || ''}` : String(err)]]} /></Note>}
      <div className="row"><Button variant="primary" disabled={!name.trim() || busy} onClick={save}>{busy ? '저장 중' : '에이전트로 저장'}</Button></div>
    </div>
  )
}

function CliProject({ body }: { body: Record<string, unknown> }) {
  const [fw, setFw] = useState<'openai-agents' | 'langgraph'>('openai-agents')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  async function get() {
    setBusy(true); setErr(null)
    try {
      download(await pgApi.exportZip({ ...body, target: 'cli', framework: fw }), `playground-${fw}.zip`)
    } catch (e) { setErr(errorText(e)) } finally { setBusy(false) }
  }
  return (
    <div className="stack">
      <div className="small muted">`agentbricks init` 으로 만든 프로젝트에 합칠 파일입니다 (설정 · 도구 · 안내).</div>
      <div className="chips">
        <button type="button" className={`chip sm ${fw === 'openai-agents' ? 'on' : ''}`} onClick={() => setFw('openai-agents')}>OpenAI Agents SDK</button>
        <button type="button" className={`chip sm ${fw === 'langgraph' ? 'on' : ''}`} onClick={() => setFw('langgraph')}>LangGraph</button>
      </div>
      <pre className="pg-code">{`agentbricks init --framework ${fw === 'langgraph' ? 'langgraph' : 'openai'} --name playground-agent\n# 받은 zip 을 프로젝트 폴더에 풀고 README 를 따릅니다`}</pre>
      {err && <Note tone="err">{err}</Note>}
      <div className="row"><Button disabled={busy} onClick={get}>{busy ? '만드는 중' : 'zip 내려받기'}</Button></div>
    </div>
  )
}
