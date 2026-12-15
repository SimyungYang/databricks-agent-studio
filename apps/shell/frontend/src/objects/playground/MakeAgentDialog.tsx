// 플레이그라운드 → 에이전트로 만들기 (목업 PgMakeModal T57) — (비교 중이면 칸 고르기) → 이름 · 옮겨 갈 것 → 새 에이전트 초안
// → 구성 화면에서 이어서. 초안은 새 에이전트 만들기(빌더)와 같은 길(POST /api/playground/export target=agent → builder create + draft).
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { errorText } from '../../api/errors'
import { Button, Details, Field, Modal, Note } from '../../shared/kit'
import { pgApi } from './api'
import { exportBody, makeBody, type Carry, type ModelItem, type Pane, type Settings } from './logic'

export function MakeAgentDialog({ s, panes, models, projectName, question, onClose }: {
  s: Settings; panes: Pane[]; models: ModelItem[]; projectName: string; question?: string; onClose: () => void
}) {
  const nav = useNavigate()
  const [col, setCol] = useState(0)
  const [name, setName] = useState('')
  const [carry, setCarry] = useState<Carry>({ system: true, model: true, tools: true, skills: true })
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  const [done, setDone] = useState<{ open: string; notes: string[]; name: string } | null>(null)
  const m = models.find((x) => x.name === panes[col]?.model) || models.find((x) => x.name === s.model)
  const fallback = models.find((x) => x.default)?.name || models[0]?.name || ''
  const body = useMemo(() => makeBody(exportBody({ ...s, model: m?.name || s.model }, m, question), carry, fallback), [s, m, question, carry, fallback])
  const toolCount = s.tools.filter((t) => t.source !== 'skills').reduce((n, t) => n + Math.max(1, t.tools.length), 0) + (s.workspace ? 1 : 0)
  const rows: [keyof Carry, string, string][] = [
    ['system', '지침', s.system.trim() ? s.system.trim().slice(0, 80) + (s.system.length > 80 ? '…' : '') : '비어 있음'],
    ['model', '모델', m?.label || '—'],
    ['tools', '도구', toolCount ? `${toolCount}개` : '없음'],
    ['skills', '스킬', s.skills.length ? s.skills.map((k) => k.name).join(' · ') : '없음'],
  ]
  async function make() {
    setBusy(true); setErr(null)
    try {
      const r = await pgApi.export<{ agent_id: string; open: string; notes: string[]; name: string }>({ ...body, target: 'agent', display_name: name.trim() })
      setDone({ open: r.open, notes: r.notes, name: name.trim() })
    } catch (e) { setErr(e) } finally { setBusy(false) }
  }
  return (
    <Modal title="에이전트로 만들기" onClose={onClose}
      footer={done
        ? <><Button onClick={onClose}>닫기</Button><Button variant="primary" onClick={() => { onClose(); nav(done.open) }}>구성 화면에서 이어서</Button></>
        : <><Button onClick={onClose}>취소</Button><Button variant="primary" disabled={!name.trim() || busy || !body.model} onClick={make}>{busy ? '만드는 중' : '초안 만들기'}</Button></>}>
      {done ? (
        <div className="stack">
          <Note tone="ok">"{done.name}" 초안을 {projectName} 과제에 만들었습니다. 구성 화면에서 시험 · 게시까지 이어서 합니다.</Note>
          {done.notes.map((n) => <div key={n} className="small muted">{n}</div>)}
        </div>
      ) : (
        <div className="stack">
          {panes.length > 1 && (
            <Field label="어느 칸 설정으로 만들까요">
              <div className="chips">{panes.map((p, i) => (
                <button type="button" key={i} className={`chip ${col === i ? 'on' : ''}`} onClick={() => setCol(i)}>
                  {String.fromCharCode(65 + i)} · {models.find((x) => x.name === p.model)?.label || p.model}</button>
              ))}</div>
            </Field>
          )}
          <Field label="에이전트 이름"><input className="input" value={name} autoFocus onChange={(e) => setName(e.target.value)} placeholder="예: 출장 규정 문답" /></Field>
          <Field label="소속 과제"><div className="small">{projectName}</div></Field>
          <div>
            <div className="label">옮겨 갈 것</div>
            {rows.map(([k, l, v]) => (
              <label key={k} className="pg-carry">
                <input type="checkbox" checked={carry[k]} onChange={(e) => setCarry((c) => ({ ...c, [k]: e.target.checked }))} />
                <span className="strong small">{l}</span><span className="small muted ellipsis">{v}</span>
              </label>
            ))}
            {!carry.model && <div className="xsmall muted mt4">모델을 빼면 과제 기본 모델로 만듭니다</div>}
          </div>
          <ul className="small muted pg-ul">
            <li>AI 검색 색인은 지식 블록으로, UC 연결은 연결 메뉴에서 등록한 뒤 붙입니다</li>
            <li>함수 정의 · 첨부 파일은 시험용이라 옮기지 않습니다</li>
          </ul>
          {err != null && <Note tone="err">{errorText(err)}<Details rows={[['오류', err instanceof ApiError ? `${err.code} ${err.detail || ''}` : String(err)]]} /></Note>}
        </div>
      )}
    </Modal>
  )
}
