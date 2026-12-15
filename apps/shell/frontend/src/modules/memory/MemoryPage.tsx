import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { errorText } from '../../api/errors'
import { useMe } from '../../shared/me'
import { EmptyState, ProblemAlert, Skeleton, fmtTime } from '../../shared/ui'

const LONG_TERM: Record<string, string> = { off: '끔', per_user: '사람마다', per_team: '팀 공유' }
const CLASS_LABEL: Record<string, string> = { public: '공개', internal: '사내', confidential: '대외비', restricted: '극비' }

export function MemoryHome() {
  const me = useMe()
  const [tab, setTab] = useState<'mine' | 'agents' | 'stores'>('mine')
  return (
    <>
      <div className="crumb">하네스 부품 › 기억</div>
      <h1>기억</h1>
      <p className="lead">에이전트가 대화를 이어 가거나(대화 기억), 사람마다 선호 · 결정 같은 사실을 오래 기억하게(장기 기억) 하는 곳입니다.
        누구의 기억이든 본인이 보고 지울 수 있고, 저장소는 과제 · 보안 등급마다 나눠 서로 섞이지 않게 합니다. 오래된 기억은 보존 기간이 지나면 지웁니다.</p>
      <div className="tabs">
        <button className={`tab ${tab === 'mine' ? 'active' : ''}`} onClick={() => setTab('mine')}>내 기억</button>
        <button className={`tab ${tab === 'agents' ? 'active' : ''}`} onClick={() => setTab('agents')}>에이전트별 설정</button>
        {me.data?.is_admin && <button className={`tab ${tab === 'stores' ? 'active' : ''}`} onClick={() => setTab('stores')}>저장소 · 규칙</button>}
      </div>
      {tab === 'mine' && <Mine />}
      {tab === 'agents' && <Agents />}
      {tab === 'stores' && me.data?.is_admin && <Stores />}
    </>
  )
}

function Mine() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['memory', 'mine'], queryFn: () => api<any>('/api/memory/mine'),
    refetchInterval: (s) => ((s.state.data as any)?.deletions || []).some((d: any) => ['queued', 'running'].includes(d.status)) ? 5000 : false })
  const [err, setErr] = useState<unknown>(null)
  const [sel, setSel] = useState<string[]>([])
  async function del(ids: string[]) {
    const what = ids.length ? `대화 ${ids.length}개` : '모든 대화 기록과 장기 기억'
    if (!confirm(`${what}을(를) 지울까요? 되돌릴 수 없습니다.`)) return
    setErr(null)
    try {
      await api('/api/memory/mine/delete', { method: 'POST', json: { session_ids: ids, confirm: true } })
      setSel([])
      qc.invalidateQueries({ queryKey: ['memory', 'mine'] })
    } catch (e) {
      setErr(e)
    }
  }
  const d = q.data
  return (
    <div className="stack">
      <ProblemAlert error={q.error || err} />
      {q.isLoading && <Skeleton />}
      {d && (
        <>
          <div className="row between">
            <span className="small muted">대화 {d.sessions.length}개 · 장기 기억 {d.memories.length}개 · 저장소 {d.session_stores.length + d.memory_stores.length}곳에서 찾음</span>
            <div className="row">
              <button className="btn" disabled={!sel.length} onClick={() => del(sel)}>고른 대화 지우기</button>
              <button className="btn primary" disabled={!d.sessions.length && !d.memories.length} onClick={() => del([])}>내 기억 모두 지우기</button>
            </div>
          </div>
          {!!d.errors?.length && <div className="alert warn small">읽지 못한 저장소: {d.errors.map((e: any) => e.store).join(', ')}</div>}
          <h2>대화 기록</h2>
          {!d.sessions.length ? <EmptyState title="남아 있는 대화 기록이 없습니다" /> : (
            <table className="t"><thead><tr><th /><th>대화</th><th>마지막 사용</th><th>시작</th></tr></thead>
              <tbody>{d.sessions.map((s: any) => (
                <tr key={s.name}><td><input type="checkbox" checked={sel.includes(s.session_id)} onChange={(e) => setSel(e.target.checked ? [...sel, s.session_id] : sel.filter((x) => x !== s.session_id))} /></td>
                  <td className="mono small">{s.session_id}</td><td className="small">{fmtTime(s.last_activity)}</td><td className="small">{fmtTime(s.created)}</td></tr>
              ))}</tbody></table>
          )}
          <h2>장기 기억</h2>
          {!d.memories.length ? <p className="small muted">장기 기억을 켠 에이전트가 아직 나에 대해 기억한 것이 없습니다.</p> : (
            <table className="t"><thead><tr><th>항목</th><th>내용</th><th>바뀐 때</th></tr></thead>
              <tbody>{d.memories.map((m: any) => <tr key={m.name}><td className="mono small">{m.path}</td><td className="small">{m.content}</td><td className="small">{fmtTime(m.updated)}</td></tr>)}</tbody></table>
          )}
          <h2>삭제 요청</h2>
          {(d.deletions || []).map((x: any) => (
            <div key={x.id} className="row small"><span className={`badge ${x.status === 'succeeded' ? 'ok' : x.status === 'failed' ? 'err' : 'warn'}`}>{({ queued: '대기', running: '지우는 중', succeeded: '완료', failed: '실패' } as any)[x.status]}</span>
              <span>{fmtTime(x.created_at)}</span>{x.result && x.status === 'succeeded' && <span>대화 {x.result.sessions}개 · 기억 {x.result.memories}개 지움</span>}
              {x.result?.error && <span className="muted">{x.result.error}</span>}</div>
          ))}
        </>
      )}
    </div>
  )
}

function Agents() {
  const q = useQuery({ queryKey: ['memory', 'agents'], queryFn: () => api<any>('/api/memory/agents') })
  const [err, setErr] = useState<unknown>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const qc = useQueryClient()
  async function save(a: any, memory: any) {
    setErr(null)
    try {
      const d = await api<any>(`/api/builder/agents/${a.agent_id}`)
      const spec = JSON.parse(JSON.stringify(d.agent.draft_spec))
      spec.spec = { ...spec.spec, memory: { ...(spec.spec?.memory || {}), ...memory } }
      const r = await api<any>(`/api/builder/agents/${a.agent_id}/draft`, { method: 'PUT', json: { spec } })
      if (r.validation && !r.validation.ok) throw new Error(r.validation.errors.map((e: any) => e.message).join(' / '))
      setSaved(`${a.display_name} 초안에 저장했습니다 — 게시하면 적용됩니다`)
      qc.invalidateQueries({ queryKey: ['memory', 'agents'] })
    } catch (e) {
      setErr(e)
    }
  }
  return (
    <div className="stack">
      {saved && <div className="alert ok">{saved}</div>}
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data?.long_term_notice && <div className="alert info">{q.data.long_term_notice}. 대화 기억 · 내 기억 보기 · 지우기는 그대로 됩니다.</div>}
      <table className="t">
        <thead><tr><th>에이전트</th><th>과제 · 등급</th><th>대화 기억</th><th>장기 기억</th><th>보존 (일)</th><th>저장소</th></tr></thead>
        <tbody>{(q.data?.items || []).map((a: any) => (
          <tr key={a.agent_id}>
            <td><Link to={`/build/agents/${a.agent_id}/spec`}>{a.display_name}</Link></td>
            <td className="small">{a.project_key} · {CLASS_LABEL[a.data_class] || a.data_class}</td>
            <td><input type="checkbox" checked={a.memory.session} disabled={!a.can_edit} onChange={(e) => save(a, { session: e.target.checked })} /></td>
            <td><select className="in" value={a.memory.long_term} disabled={!a.can_edit || q.data?.long_term_available === false} onChange={(e) => save(a, { long_term: e.target.value })}>
              {Object.entries(LONG_TERM).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
              {a.warning && <div className="small" style={{ color: '#FF3621' }}>{a.warning}</div>}</td>
            <td><input type="number" min={1} max={730} style={{ width: 80 }} defaultValue={a.memory.retention_days} disabled={!a.can_edit}
              onBlur={(e) => +e.target.value !== a.memory.retention_days && save(a, { retention_days: +e.target.value })} /></td>
            <td className="small mono">{(a.session_store || '').split('/').pop()}{a.memory_store ? ` · ${a.memory_store.split('/').pop()}` : ''}
              <div className="muted">{({ project: '과제 규칙', data_class: '등급 규칙', default: '기본' } as any)[a.rule_source]}</div></td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  )
}

function Stores() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['memory', 'stores'], queryFn: () => api<any>('/api/memory/stores') })
  const dels = useQuery({ queryKey: ['memory', 'deletions'], queryFn: () => api<any>('/api/memory/deletions'), refetchInterval: 10000 })
  const [form, setForm] = useState({ scope_type: 'project', scope_key: '', retention_days: 90, actor_mode: 'per_user', create_stores: true })
  const [err, setErr] = useState<unknown>(null)
  async function run(fn: () => Promise<any>) {
    setErr(null)
    try {
      await fn()
      qc.invalidateQueries({ queryKey: ['memory'] })
    } catch (e) {
      setErr(e)
    }
  }
  const d = q.data
  return (
    <div className="stack">
      {err ? <div className="alert err">{errorText(err)}</div> : null}
      <ProblemAlert error={q.error} />
      {d && (
        <>
          <div className="card stack">
            <div className="row between"><b>저장소 사용량</b><span className="small">{d.used} / {d.limit} (워크스페이스 한도)</span></div>
            <div className="progress"><div style={{ width: `${Math.min(100, (d.used / d.limit) * 100)}%`, animation: 'none' }} /></div>
            <span className="small muted">한 저장소에 접근할 수 있으면 그 안의 모든 사람 기억을 읽을 수 있습니다. 그래서 과제 · 보안 등급마다 저장소를 나눕니다.</span>
          </div>
          <h2>저장소 규칙</h2>
          <table className="t"><thead><tr><th>범위</th><th>대화 저장소</th><th>장기 기억 저장소</th><th>보존</th><th>기억 단위</th><th /></tr></thead>
            <tbody>{d.rules.map((r: any) => (
              <tr key={r.id}><td>{r.scope_type === 'project' ? `과제 ${r.scope_key}` : `등급 ${CLASS_LABEL[r.scope_key] || r.scope_key}`}</td>
                <td className="mono small">{r.session_store}</td><td className="mono small">{r.memory_store}</td><td>{r.retention_days}일</td>
                <td>{r.actor_mode === 'per_team' ? '팀' : '사람'}</td>
                <td><button className="btn ghost small" onClick={() => run(() => api(`/api/memory/rules/${r.scope_type}/${r.scope_key}`, { method: 'DELETE' }))}>빼기</button></td></tr>
            ))}
              <tr><td colSpan={6} className="small muted">규칙이 없는 과제는 공용 실행 서버의 대화 저장소({(d.runtime_session_store || '').split('/').pop()})를 씁니다.</td></tr>
            </tbody></table>
          <div className="card row" style={{ flexWrap: 'wrap' }}>
            <select className="in" value={form.scope_type} onChange={(e) => setForm({ ...form, scope_type: e.target.value, scope_key: '' })}>
              <option value="project">과제</option><option value="data_class">보안 등급</option></select>
            {form.scope_type === 'project' ? <input placeholder="과제 키" value={form.scope_key} onChange={(e) => setForm({ ...form, scope_key: e.target.value })} />
              : <select className="in" value={form.scope_key} onChange={(e) => setForm({ ...form, scope_key: e.target.value })}>
                <option value="">등급 선택</option>{Object.entries(CLASS_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>}
            <label className="row small">보존 <input type="number" min={1} max={730} style={{ width: 70 }} value={form.retention_days} onChange={(e) => setForm({ ...form, retention_days: +e.target.value })} />일</label>
            <select className="in" value={form.actor_mode} onChange={(e) => setForm({ ...form, actor_mode: e.target.value })}><option value="per_user">사람마다</option><option value="per_team">팀 공유</option></select>
            <label className="row small"><input type="checkbox" checked={form.create_stores} onChange={(e) => setForm({ ...form, create_stores: e.target.checked })} />전용 저장소 만들기</label>
            <button className="btn primary" disabled={!form.scope_key} onClick={() => run(() => api('/api/memory/rules', { method: 'PUT', json: form }))}>규칙 저장</button>
          </div>
          <div className="row">
            <button className="btn" onClick={() => run(() => api('/api/memory/retention/run', { method: 'POST', json: { dry_run: true } }))}>보존 기간 점검 (지우지 않고 세기)</button>
            <button className="btn" onClick={() => confirm('보존 기간이 지난 기억을 지울까요?') && run(() => api('/api/memory/retention/run', { method: 'POST', json: { dry_run: false } }))}>보존 기간 지난 기억 지우기</button>
          </div>
          <h2>저장소 목록</h2>
          <div className="grid cols-2">
            <div className="card stack"><b>대화 저장소 {d.session_stores.length}</b>{d.session_stores.map((s: any) => <span key={s.name} className="mono small">{s.id}</span>)}</div>
            <div className="card stack"><b>장기 기억 저장소 {d.memory_stores.length}</b>{d.memory_stores.map((s: any) => <span key={s.name} className="mono small">{s.id}</span>)}</div>
          </div>
          <h2>삭제 · 보존 작업</h2>
          <table className="t"><thead><tr><th>때</th><th>종류</th><th>대상</th><th>상태</th><th>결과</th></tr></thead>
            <tbody>{(dels.data?.items || []).map((x: any) => (
              <tr key={x.id}><td className="small">{fmtTime(x.created_at)}</td><td>{x.mode === 'user' ? '본인 삭제' : '보존 기간'}{x.scope?.dry_run ? ' (세기만)' : ''}</td>
                <td className="small">{x.actor_email || '전체'}</td><td>{x.status}</td>
                <td className="small">{x.result ? (x.result.error || `대화 ${x.result.sessions ?? 0} · 기억 ${x.result.memories ?? 0}`) : ''}</td></tr>
            ))}</tbody></table>
        </>
      )}
    </div>
  )
}
