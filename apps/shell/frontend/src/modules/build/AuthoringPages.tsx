// 작성 방식 자유 선택 — BD-01 세 갈래 · BD-15 코드 에이전트 가져오기 · BD-17 다른 방식으로 바꾸기
import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { toast } from '../../shared/kit'
import { errorText } from '../../api/errors'
import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { Field, ProblemAlert } from '../../shared/ui'

export const MODE_LABEL: Record<string, string> = { nocode: '노코드', skill: '스킬 기반', code: '코드' }

const QUIZ = [
  { q: '업무 절차 · 답 형식을 여러 에이전트가 같이 써야 하나요?', yes: 'skill' },
  { q: '분기 · 상태 저장처럼 코드로만 되는 로직이 있나요?', yes: 'code' },
  { q: '표 데이터를 묻고 답하는 게 대부분인가요?', yes: 'nocode' },
]

/** BD-01 — 새 에이전트 첫 화면: 노코드 · 스킬 · 코드 세 갈래 + "잘 모르겠어요" 3문항 */
export function ModeCards({ disabled }: { disabled?: boolean }) {
  const modes = useQuery({ queryKey: ['authoring-modes'], queryFn: () => api<any>('/api/builder/authoring-modes'), staleTime: 30 * 60_000 })
  const nav = useNavigate()
  const [quiz, setQuiz] = useState<boolean[] | null>(null)
  const pick = quiz ? (QUIZ.find((x, i) => quiz[i] && x.yes === 'code') ? 'code' : QUIZ.find((x, i) => quiz[i] && x.yes === 'skill') ? 'skill' : 'nocode') : null
  const go = (m: string) => nav(m === 'code' ? '/build/code' : `/build/new?mode=${m}`)
  return (
    <div className="stack">
      <div className="grid cols-3">
        {(modes.data?.items || []).map((m: any) => (
          <div key={m.mode} className="card stack" style={pick === m.mode ? { borderColor: 'var(--lava)' } : undefined}>
            <div className="row between"><b>{m.label}</b>{pick === m.mode && <span className="badge lava">추천</span>}</div>
            <span className="small">{m.hint}</span>
            <span className="small muted">만드는 사람: {m.who} · 예: {m.example}</span>
            <span className="small muted">실행 위치: {m.locations.map((l: any) => l.label).join(' · ')}</span>
            <button className="btn primary" disabled={disabled} onClick={() => go(m.mode)}>이 방식으로 시작</button>
          </div>
        ))}
      </div>
      <details>
        <summary className="small">잘 모르겠어요 — 3문항으로 추천받기</summary>
        <div className="card stack" style={{ marginTop: 8 }}>
          {QUIZ.map((x, i) => (
            <label key={i} className="row small"><input type="checkbox" checked={!!quiz?.[i]}
              onChange={(e) => { const v = [...(quiz || [false, false, false])]; v[i] = e.target.checked; setQuiz(v) }} />{x.q}</label>
          ))}
          {pick && <span className="small">추천: <b>{MODE_LABEL[pick]}</b> — 나중에 에이전트 화면의 "다른 방식으로 바꾸기"로 언제든 옮길 수 있습니다.</span>}
        </div>
      </details>
    </div>
  )
}

/** BD-11 · BD-15 — 코드로 만들기: 새 프로젝트 시작 안내 · 배포한 코드 에이전트 가져오기 */
export function CodeStart() {
  const me = useMe()
  const nav = useNavigate()
  const qc = useQueryClient()
  const [params] = useSearchParams()
  const selected = useProject((s) => s.key)
  const projects = (me.data?.projects || []).filter((p) => p.status === 'active' && (me.data?.is_admin || p.roles.some((r) => r === 'owners' || r === 'developers')))
  const [tab, setTab] = useState(params.get('tab') === 'import' ? 'import' : 'new')
  const [f, setF] = useState({ project_key: '', app_name: '', name: '', display_name: '', description: '', framework: 'openai-agents', experiment: '' })
  const pk = f.project_key || selected || projects[0]?.key || ''
  const imp = useMutation({
    mutationFn: () => api<any>('/api/builder/agents/import-code', { method: 'POST', json: { ...f, project_key: pk, experiment: f.experiment || null } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['builder'] }),
  })
  const [fw, setFw] = useState('openai-agents')
  return (
    <>
      <div className="crumb"><Link to="/build">빌더</Link> › 코드로 만들기</div>
      <h1>코드로 만들기</h1>
      <p className="lead">개발자가 프레임워크 코드로 에이전트를 짜고 전용 실행 서버로 배포합니다. 허브에 등록하면 목록 · 대화 · 의견 · 권한이 다른 방식과 똑같이 동작합니다.</p>
      <div className="row" style={{ marginBottom: 12 }}>
        <button className={`btn small ${tab === 'new' ? 'primary' : ''}`} onClick={() => setTab('new')}>새 프로젝트 시작</button>
        <button className={`btn small ${tab === 'import' ? 'primary' : ''}`} onClick={() => setTab('import')}>배포한 코드 에이전트 가져오기</button>
      </div>
      {tab === 'new' && (
        <div className="card stack">
          <Field label="프레임워크">
            <select className="in" value={fw} onChange={(e) => setFw(e.target.value)}>
              <option value="openai-agents">OpenAI Agents SDK</option><option value="langgraph">LangGraph</option>
            </select>
          </Field>
          <pre className="msg bot small" style={{ margin: 0 }}>{`agentbricks init --framework ${fw === 'langgraph' ? 'langgraph' : 'openai'} --name <이름>
agentbricks tools add genie-agent <데이터 질문 에이전트 ID> --name <도구 이름> --auth user
agentbricks dev            # 로컬 시험
agentbricks deploy --allow-user-scope-update`}</pre>
          <span className="small muted">플랫폼 스킬은 스킬 서버를 요청 사용자 신원으로 붙이고 읽기 도구 2개(load_skill · get_skill_files)만 허용합니다.
            노코드 · 스킬 에이전트에서 시작하려면 그 에이전트 화면의 "다른 방식으로 바꾸기 → 코드로 내보내기"를 쓰세요.</span>
          <div className="row"><button className="btn" onClick={() => setTab('import')}>배포했으면 가져오기로</button></div>
        </div>
      )}
      {tab === 'import' && (
        <div className="card stack">
          <div className="grid cols-2">
            <Field label="과제">
              <select className="in" value={pk} onChange={(e) => setF({ ...f, project_key: e.target.value })}>
                {projects.map((p) => <option key={p.key} value={p.key}>{p.name} ({p.key})</option>)}
              </select>
            </Field>
            <Field label="배포한 앱 이름" hint="예: agent-bricks-leave-code"><input value={f.app_name} onChange={(e) => setF({ ...f, app_name: e.target.value.trim() })} /></Field>
            <Field label="이름 (영문 slug)"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value.toLowerCase() })} /></Field>
            <Field label="표시 이름"><input value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} /></Field>
            <Field label="프레임워크">
              <select className="in" value={f.framework} onChange={(e) => setF({ ...f, framework: e.target.value })}>
                <option value="openai-agents">OpenAI Agents SDK</option><option value="langgraph">LangGraph</option>
              </select>
            </Field>
            <Field label="트레이스 실험 (선택)" hint="ID 또는 경로 — 비우면 앱 설정에서 찾습니다"><input value={f.experiment} onChange={(e) => setF({ ...f, experiment: e.target.value.trim() })} /></Field>
          </div>
          <Field label="설명"><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
          <ProblemAlert error={imp.error} />
          <div className="row"><button className="btn primary" disabled={!pk || !f.app_name || !f.name || !f.display_name || imp.isPending} onClick={() => imp.mutate()}>{imp.isPending ? '확인 중…' : '허브에 등록'}</button></div>
          {imp.data && (
            <div className="stack">
              <table className="t"><thead><tr><th>점검</th><th>결과</th></tr></thead>
                <tbody>{imp.data.checks.map((c: any) => <tr key={c.item}><td>{c.item}</td><td>{c.ok === true ? '정상' : c.ok === false ? '확인 필요' : '안내'} · <span className="small">{c.detail}</span></td></tr>)}</tbody></table>
              <div className="row">
                <button className="btn primary" onClick={() => nav(`/hub/agents/${imp.data.agent_id}/chat`)}>허브에서 대화하기</button>
                {imp.data.links.experiment && <a className="btn" href={imp.data.links.experiment} target="_blank" rel="noreferrer">실험 권한 열기</a>}
                <a className="btn" href={imp.data.links.app} target="_blank" rel="noreferrer">앱 권한 열기</a>
              </div>
            </div>
          )}
        </div>
      )}
    </>
  )
}

async function downloadZip(agentId: string, framework: string, _name: string) {
  // 코드 내보내기 = 코드 프로젝트 만들기 Job (POST, 202). 결과(Git 폴더 · zip · 배포)는 작업이 끝나면 알림 · 작업함에.
  const r = await api<any>(`/api/builder/agents/${agentId}/export-code`, { method: 'POST', json: { framework: framework.startsWith('openai') ? 'openai' : 'langgraph' } })
  toast(r?.job_run ? '코드 프로젝트를 만드는 중입니다 — 끝나면 알림으로 알려 드립니다' : '코드 프로젝트 만들기를 시작했습니다')
}

/** BD-17 — 다른 방식으로 바꾸기: 코드로 내보내기 · 코드 가져오기 · 스킬로 추출 · 실행 위치 바꾸기 (새 버전, 이전 버전 유지) */
export function ChangeModeDialog({ agent, onClose }: { agent: any; onClose: () => void }) {
  const qc = useQueryClient()
  const spec = agent.draft_spec || {}
  const mode = spec.metadata?.authoring_mode || 'nocode'
  const passTool = spec.spec?.harness?.mode === 'passthrough' ? spec.spec?.tools?.[0]?.kind : null
  const where = passTool === 'omnigent_session' ? 'omnigent' : passTool === 'genie_agent' ? 'data-question' : 'shared'
  const [fw, setFw] = useState('openai-agents')
  const [err, setErr] = useState<string | null>(null)
  const [space, setSpace] = useState('')
  const isCode = agent.template_id === 'code-import'
  const move = useMutation({
    mutationFn: (location: string) => api<any>(`/api/builder/agents/${agent.id}/switch-location`, { method: 'POST', json: { location, space_id: space || null } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['builder', 'agent', agent.id] }); onClose() },
  })
  return (
    <div className="dialog-bg" onClick={onClose}>
      <div className="dialog stack" onClick={(e) => e.stopPropagation()}>
        <h3>다른 방식으로 바꾸기 — 지금: {MODE_LABEL[mode]} · {({ shared: '공용 실행 서버', omnigent: '코딩 에이전트 세션', 'data-question': '데이터 질문 에이전트' } as any)[where]}</h3>
        <span className="small muted">바꿔도 에이전트 ID 는 그대로라 허브 목록 · 대화 기록 · 의견이 이어집니다. 바꾼 초안은 새 버전으로 확정 · 게시해야 반영됩니다.</span>
        {isCode ? (
          <div className="alert info">코드 에이전트입니다. 코드는 앱 프로젝트에서 고치고, 다시 배포하면 허브에 바로 반영됩니다.</div>
        ) : (
          <>
            <div className="card stack">
              <b>코드로 내보내기</b>
              <span className="small muted">지시문 · 모델 · 스킬(읽기 도구 2개 허용) · 하네스 한도를 CLI 프로젝트에 넣을 묶음으로 받습니다.</span>
              <div className="row">
                <select className="in" value={fw} onChange={(e) => setFw(e.target.value)}><option value="openai-agents">OpenAI Agents SDK</option><option value="langgraph">LangGraph</option></select>
                <button className="btn small primary" onClick={() => downloadZip(agent.id, fw, agent.name).then(() => setErr(null), (e) => setErr(errorText(e)))}>묶음 받기 (zip)</button>
                <Link className="small" to="/build/code?tab=import">배포 후 가져오기</Link>
              </div>
            </div>
            <div className="card stack">
              <b>스킬로 추출</b>
              <span className="small muted">지시문의 절차 · 답 형식을 스킬로 옮기고 지시문은 짧게 남깁니다.</span>
              <div className="row"><Link className="btn small" to={`/skills/new?from_agent=${agent.id}`}>스킬 만들기에서 열기</Link></div>
            </div>
            <div className="card stack">
              <b>실행 위치 바꾸기</b>
              <div className="row">
                <button className="btn small" disabled={where === 'shared' || move.isPending} onClick={() => move.mutate('shared')}>공용 실행 서버</button>
                <button className="btn small" disabled={where === 'omnigent' || move.isPending || !(spec.spec?.skills || []).length} onClick={() => move.mutate('omnigent')}
                  title="스킬이 하나 이상 있어야 합니다">코딩 에이전트 세션 (스킬 기반)</button>
              </div>
              <div className="row">
                <input placeholder="데이터 질문 에이전트 ID" value={space} onChange={(e) => setSpace(e.target.value.trim())} />
                <button className="btn small" disabled={!space || move.isPending} onClick={() => move.mutate('data-question')}>데이터 질문 에이전트 그대로 연결</button>
              </div>
              <span className="small muted">코딩 에이전트 세션 · 데이터 질문 에이전트는 모델 없이 그대로 전달하고, 트레이스 · 의견 · 비용은 같은 방식으로 남깁니다.</span>
            </div>
          </>
        )}
        {err && <div className="alert err">{err}</div>}
        <ProblemAlert error={move.error} />
        <div className="row" style={{ justifyContent: 'flex-end' }}><button className="btn" onClick={onClose}>닫기</button></div>
      </div>
    </div>
  )
}
