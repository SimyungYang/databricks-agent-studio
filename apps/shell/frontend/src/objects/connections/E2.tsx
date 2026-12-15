// 연결 · 도구 (T190E2) — 인증 없는 연결 허용 도메인 · 전사 공개 상태 · 공개 내리기 · 사용 지표 · UC 함수 도구 편집기.
// API: GET /api/tools/connection-rules · GET /api/tools/public · POST /api/tools/public/revoke ·
//      GET /api/tools/connections/{name}/metrics · POST /api/tools/functions/try · POST /api/tools/functions · GET /api/tools/functions/{full}
import { useEffect, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Crumb, Details, EmptyState, ErrorState, Field, Kpi, Loading, Note, fmtTime, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { RISK_WORD, type RiskWord } from './api'
import { RiskBadge } from './ToolPicker'
import { FN_TYPES, blankFn, fnErrors, type FnForm } from './e2logic'
import './e.css'

export interface NoAuthRule { allowed: boolean; reason: string | null; domains: string[]; admin_only: boolean; text: string }
export interface PublicState { request_id: string; kind: string; principal: string; approved_by: string; approved_at: string; grants: { sec: string; full: string; priv: string; added?: boolean }[] }

/** 인증 없는 연결 판정 — 주소를 바꿀 때마다 (관리 › 기본값 허용 도메인). */
export function useNoAuthRule(url: string, on: boolean) {
  const [u, setU] = useState(url)
  useEffect(() => { const t = setTimeout(() => setU(url), 400); return () => clearTimeout(t) }, [url])
  return useQuery({ queryKey: ['tools', 'connection-rules', u], enabled: on && /^https:\/\//.test(u), staleTime: 60_000,
    queryFn: () => api<{ no_auth: NoAuthRule; is_admin: boolean }>(`/api/tools/connection-rules?url=${encodeURIComponent(u)}`).then((r) => r.no_auth) })
}

export function NoAuthNote({ rule }: { rule?: NoAuthRule | null }) {
  if (!rule) return null
  return rule.allowed
    ? <Note tone="info">{rule.text}{rule.admin_only ? ' — 관리자 권한으로 만듭니다' : ' — 이 주소는 허용 도메인 안입니다'}</Note>
    : <Note tone="warn">{rule.reason}</Note>
}

const SEC_WORD: Record<string, string> = { catalog: '카탈로그 사용', schema: '과제 스키마 사용', function: '함수 실행', mcp_service: 'MCP 실행', connection: '연결 사용' }

/** 설정 탭 — 지금 전사 공개인지 · 누구에게 어떤 권한이 갔는지 · 공개 내리기. */
export function PublicCard({ kind, full, pub, canRevoke }: { kind: string; full: string; pub?: PublicState | null; canRevoke: boolean }) {
  const qc = useQueryClient()
  const [why, setWhy] = useState('')
  const rv = useMutation({ mutationFn: () => api<any>('/api/tools/public/revoke', { method: 'POST', json: { kind, full_name: full, reason: why } }),
    onSuccess: (r) => { toast(`전사 공개를 내렸습니다 — 권한 ${r.revoked.removed.length}개를 뺐습니다`); qc.invalidateQueries({ queryKey: ['tools'] }); qc.invalidateQueries({ queryKey: ['pick'] }) } })
  if (!pub) return null
  return (
    <Card className="mt12">
      <div className="between"><b className="strong">전사 공개 중</b><Badge tone="info">{pub.principal}</Badge></div>
      <div className="small muted mt4">{fmtTime(pub.approved_at)} · {pub.approved_by} 승인 — 복사하지 않고 이 도구만 쓸 권한을 줬습니다</div>
      <table className="tbl mt8"><thead><tr><th>권한</th><th>대상</th><th>이번 공개로</th></tr></thead>
        <tbody>{pub.grants.map((g) => <tr key={g.sec + g.full + g.priv}><td className="small">{SEC_WORD[g.sec] || g.sec} <span className="faint mono">{g.priv}</span></td>
          <td className="small mono">{g.full}</td><td className="small">{g.added === false ? '원래 있음' : '더함'}</td></tr>)}</tbody></table>
      {canRevoke && <div className="row mt12" style={{ gap: 8 }}>
        <input className="input" style={{ flex: 1 }} aria-label="내리는 이유" value={why} onChange={(e) => setWhy(e.target.value)} placeholder="내리는 이유 (선택)" />
        <Button variant="danger" disabled={rv.isPending} onClick={() => rv.mutate()}>{rv.isPending ? '내리는 중…' : '공개 내리기'}</Button></div>}
      <div className="xsmall muted mt4">내리면 이번 공개로 더한 권한만 뺍니다 — 다른 공개 도구가 함께 쓰는 스키마 · 연결 권한과 카탈로그 사용 권한은 남깁니다</div>
      {rv.error && <ErrorState error={rv.error} compact />}
    </Card>
  )
}

/** 개요 탭 — 쓰는 에이전트의 대화 · 만족도 + 성공률(집계 준비 중). */
export function ConnMetrics({ name }: { name: string }) {
  const m = useQuery({ queryKey: ['tools', 'connection-metrics', name], staleTime: 5 * 60_000,
    queryFn: () => api<any>(`/api/tools/connections/${encodeURIComponent(name)}/metrics?days=30`) })
  const d = m.data
  if (m.isLoading) return <Card><Loading rows={2} /></Card>
  if (!d) return null
  return (
    <Card>
      <b className="strong">사용 · 상태 (30일)</b>
      {!d.ready ? <div className="small muted mt8">집계 준비 중 — {d.detail || '현황 대시보드 원천이 준비되면 보입니다'}</div> : (
        <div className="grid g3 mt8">
          <Kpi k="쓰는 에이전트 대화" v={(d.conversations ?? 0).toLocaleString()} d={`에이전트 ${d.agents}개`} />
          <Kpi k="만족도" v={d.satisfaction == null ? '—' : `${Math.round(d.satisfaction * 100)}%`} d={d.feedback_n ? `피드백 ${d.feedback_n}건` : '피드백 없음'} />
          <Kpi k="호출 성공률" v="집계 준비 중" d="도구 호출 단위는 트레이스 적재 뒤" />
        </div>)}
    </Card>
  )
}

// ── UC 함수 도구 편집기 — /connections/functions/new?project= · /connections/functions/<catalog.schema.name> ─────
export function FunctionEditorPage() {
  const { full = '' } = useParams()
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const me = useMe()
  const editing = !!full && full !== 'new'
  const pjs = (me.data?.projects || []).filter((p: any) => p.status === 'active' && (me.data?.is_admin || ['owner', 'builder'].includes(p.role || '')))
  const cur = useQuery({ queryKey: ['tools', 'function', full], enabled: editing, queryFn: () => api<any>(`/api/tools/functions/${encodeURIComponent(full)}`) })
  const [f, setF] = useState<FnForm>(blankFn(sp.get('project') || ''))
  const [args, setArgs] = useState<Record<string, string>>({})
  useEffect(() => {
    if (cur.data) {
      const pk = (pjs.find((p: any) => full.split('.')[1] === `agt_${p.key.replace(/-/g, '_')}`) || {}).key || sp.get('project') || ''
      setF({ project_key: pk, name: cur.data.name, description: cur.data.description, params: cur.data.params, returns: cur.data.returns,
        language: cur.data.language, body: cur.data.body, risk: (cur.data.risk || 'read') as RiskWord, scope: cur.data.scope || 'project' })
    }
  }, [cur.data]) // eslint-disable-line react-hooks/exhaustive-deps
  const project = f.project_key || pjs[0]?.key || ''
  const set = (p: Partial<FnForm>) => setF({ ...f, ...p })
  const errs = fnErrors({ ...f, project_key: project })
  const body = () => ({ ...f, project_key: project, args, replace: editing })
  const tryIt = useMutation({ mutationFn: () => api<any>('/api/tools/functions/try', { method: 'POST', json: body() }) })
  const save = useMutation({ mutationFn: () => api<any>('/api/tools/functions', { method: 'POST', json: body() }),
    onSuccess: (r) => { toast(r.scope_request ? '만들었습니다 — 전사 공개는 관리자 승인 뒤' : editing ? '함수를 고쳤습니다' : '함수 도구를 만들었습니다'); qc.invalidateQueries({ queryKey: ['tools'] }); qc.invalidateQueries({ queryKey: ['pick'] })
      nav(`/connections/functions/${encodeURIComponent(r.full_name)}`, { replace: true }) } })
  const t = tryIt.data
  if (editing && cur.isLoading) return <div className="page"><Loading rows={6} /></div>
  if (editing && cur.error) return <div className="page"><ErrorState error={cur.error} onRetry={() => cur.refetch()} /></div>
  if (editing && cur.data && !cur.data.editable) return (
    <div className="page"><Crumb items={[['연결', '/connections'], [cur.data.name]]} />
      <EmptyState icon="tool" title="이 함수는 편집기로 고치지 않습니다" action={<a className="btn" href={cur.data.links.function} target="_blank" rel="noreferrer">Databricks 에서 열기</a>}>
        HTTP 연결을 부르는 함수는 그 연결의 기능 탭에서 만들고, 표 · 복잡한 형식의 함수는 Databricks 에서 고칩니다.</EmptyState></div>)
  return (
    <div className="page">
      <Crumb items={[['연결', '/connections'], [editing ? f.name : '새 함수 도구']]} />
      <div className="between mb12"><div><h1 className="page-title" style={{ margin: 0 }}>{editing ? f.name : '새 함수 도구'}</h1>
        <div className="small muted mt4">과제 스키마의 Unity Catalog 함수 — 에이전트는 부르는 사람 권한으로 부릅니다</div></div>
        <div className="row">{editing && cur.data?.links?.function && <a className="btn" href={cur.data.links.function} target="_blank" rel="noreferrer">Databricks 에서 열기</a>}</div></div>
      <div className="grid" style={{ gridTemplateColumns: '1.3fr 1fr', gap: 16, alignItems: 'start' }}>
        <Card>
          <div className="grid g2">
            <Field label="과제"><select className="select" aria-label="과제" value={project} disabled={editing} onChange={(e) => set({ project_key: e.target.value })}>
              {pjs.map((p: any) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>
            <Field label="이름 (영문)" error={errs.name} hint="소문자로 시작 · 소문자 · 숫자 · 밑줄"><input className="input mono" aria-label="함수 이름" value={f.name} disabled={editing}
              onChange={(e) => set({ name: e.target.value.trim() })} placeholder="add_tax" /></Field></div>
          <Field label="설명" error={errs.description} hint="에이전트가 언제 이 도구를 부를지 이 글로 정합니다"><textarea className="textarea" rows={2} aria-label="함수 설명" value={f.description}
            onChange={(e) => set({ description: e.target.value })} placeholder="예: 금액에 부가세 10%를 더한 값을 돌려줌" /></Field>
          <Field label="입력" error={errs.params}>
            {f.params.map((p, i) => <div key={i} className="grid mb4" style={{ gridTemplateColumns: '1.1fr 130px 1.6fr 28px', gap: 6, alignItems: 'center' }}>
              <input className="input mono" aria-label={`입력 ${i + 1} 이름`} value={p.name} onChange={(e) => set({ params: f.params.map((x, j) => j === i ? { ...x, name: e.target.value.trim() } : x) })} placeholder="amount" />
              <select className="select" aria-label={`입력 ${i + 1} 형식`} value={p.type} onChange={(e) => set({ params: f.params.map((x, j) => j === i ? { ...x, type: e.target.value } : x) })}>
                {FN_TYPES.map((ty) => <option key={ty}>{ty}</option>)}</select>
              <input className="input" aria-label={`입력 ${i + 1} 설명`} value={p.comment} onChange={(e) => set({ params: f.params.map((x, j) => j === i ? { ...x, comment: e.target.value } : x) })} placeholder="설명" />
              <Button size="xs" variant="ghost" aria-label="입력 빼기" onClick={() => set({ params: f.params.filter((_, j) => j !== i) })}>×</Button></div>)}
            {f.params.length < 10 && <Button size="xs" onClick={() => set({ params: [...f.params, { name: '', type: 'STRING', comment: '' }] })}>입력 더하기</Button>}</Field>
          <div className="grid g3">
            <Field label="돌려주는 형식"><select className="select" aria-label="돌려주는 형식" value={f.returns} onChange={(e) => set({ returns: e.target.value })}>{FN_TYPES.map((ty) => <option key={ty}>{ty}</option>)}</select></Field>
            <Field label="본문 언어"><div className="chips">{(['sql', 'python'] as const).map((l) => <button key={l} type="button" className={`chip${f.language === l ? ' on' : ''}`} onClick={() => set({ language: l })}>{l === 'sql' ? 'SQL' : 'Python'}</button>)}</div></Field>
            <Field label="위험도"><div className="chips">{(['read', 'write', 'external'] as RiskWord[]).map((r) => <button key={r} type="button" className={`chip${f.risk === r ? ' on' : ''}`} onClick={() => set({ risk: r })}>{RISK_WORD[r]}</button>)}</div></Field></div>
          <Field label={f.language === 'sql' ? '본문 — SQL 식 하나 (RETURN 뒤에 들어감)' : '본문 — Python (입력 이름을 변수로, return 으로 돌려줌)'} error={errs.body}>
            <textarea className="textarea mono" rows={f.language === 'sql' ? 4 : 9} aria-label="함수 본문" value={f.body} onChange={(e) => set({ body: e.target.value })}
              placeholder={f.language === 'sql' ? 'round(amount * 1.1, 2)' : 'import re\nreturn re.sub(r"\\s+", "-", text.strip().lower())'} /></Field>
          {!editing && <Field label="공개 범위" hint="나만 · 과제 · 팀 = 바로 · 전사 = 플랫폼 관리자 승인 (그동안 과제 · 팀)">
            <div className="chips">{([['me', '나만'], ['project', '과제 · 팀'], ['company', '전사']] as const).map(([k, l]) => <button key={k} type="button" className={`chip${f.scope === k ? ' on' : ''}`} onClick={() => set({ scope: k })}>{l}</button>)}</div></Field>}
        </Card>
        <Card>
          <b className="strong">시험 호출</b>
          <div className="small muted mb8">시험용 이름으로 잠깐 만들어 불러 본 뒤 지웁니다 — 내 권한</div>
          {f.params.filter((p) => p.name).map((p) => <Field key={p.name} label={`${p.name} (${p.type})`}>
            <input className="input mono" aria-label={`시험 값 ${p.name}`} value={args[p.name] || ''} onChange={(e) => setArgs({ ...args, [p.name]: e.target.value })} /></Field>)}
          <Button variant="primary" disabled={!!Object.keys(errs).length || tryIt.isPending} onClick={() => tryIt.mutate()}>{tryIt.isPending ? '부르는 중…' : '시험 호출'}</Button>
          {t && (t.ok ? <><Note tone="ok">성공 · {t.ms}ms</Note><div className="code-box mt8">{String(t.result ?? 'NULL')}</div><div className="xsmall muted mt4 mono">{t.call}</div></>
            : <><Note tone="warn">{t.stage === 'create' ? '만들기 단계' : '부르기 단계'} 실패 — {t.reason}</Note><div className="code-box mt8">{t.error}</div></>)}
          {tryIt.error && <ErrorState error={tryIt.error} compact />}
          <div className="between mt20" style={{ borderTop: '1px solid var(--c-line-soft)', paddingTop: 12 }}>
            <span className="small muted">{t?.ok ? '시험이 통과했습니다' : '시험 호출이 성공해야 저장합니다'}</span>
            <Button variant="primary" disabled={!t?.ok || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장하는 중…' : editing ? '고쳐서 저장' : '과제 스키마에 만들기'}</Button></div>
          {save.error && <ErrorState error={save.error} compact />}
          {editing && cur.data && <div className="mt12"><RiskBadge risk={cur.data.risk} /> <span className="small muted">공개 범위 {({ me: '나만', project: '과제 · 팀', company: '전사' } as Record<string, string>)[cur.data.public ? 'company' : cur.data.scope || 'project']}</span></div>}
        </Card>
      </div>
      {editing && cur.data && <PublicCard kind="uc_function" full={full} pub={cur.data.public} canRevoke />}
      <Details rows={[['만드는 곳', `과제 스키마 (${project ? `agt_${project.replace(/-/g, '_')}` : '—'}) — CREATE FUNCTION, 내 권한`], ['SQL 본문', '조회 식 하나 — 쓰기 · 지우기 문장 불가'],
        ['Python 본문', 'Unity Catalog Python 함수 (격리된 곳에서 실행)'], ['위험도', 'UC tag agent_studio_risk — 쓰기 · 외부 전송은 부를 때 확인 카드']]} />
    </div>
  )
}
