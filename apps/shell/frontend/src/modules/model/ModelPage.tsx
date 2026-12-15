import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { EmptyState, Field, JobProgress, ProblemAlert, Skeleton, fmtTime } from '../../shared/ui'

const SCOPES: Record<string, string> = {
  user_default: '사용자마다 (기본)', service: '서비스 전체', user: '특정 사용자', group: '특정 그룹', service_principal: '특정 서비스 주체',
}
const NEEDS_WHO = ['user', 'group', 'service_principal']

type Limit = { scope: string; principal?: string | null; period: string; requests?: number | null; tokens?: number | null }

function LimitsEditor({ svc, onSubmitted }: { svc: any; onSubmitted: (jobRun: string) => void }) {
  const [rows, setRows] = useState<Limit[]>(() => (svc.limits || []).map((l: Limit) => ({ ...l })))
  const save = useMutation({
    mutationFn: () => api<any>(`/api/model/services/${svc.project_key}/limits`, {
      method: 'PUT',
      json: { limits: rows.map((r) => ({ ...r, principal: NEEDS_WHO.includes(r.scope) ? r.principal : null })) },
    }),
    onSuccess: (r) => onSubmitted(r.job_run),
  })
  const set = (i: number, patch: Partial<Limit>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  const num = (v: string) => (v === '' ? null : Number(v))
  return (
    <div className="stack">
      {!rows.length && <span className="small muted">한도 없음 — 과제 예산과 모델 기본 한도만 적용됩니다.</span>}
      {rows.map((r, i) => (
        <div key={i} className="row">
          <select className="in" value={r.scope} onChange={(e) => set(i, { scope: e.target.value })}>
            {Object.entries(SCOPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          {NEEDS_WHO.includes(r.scope) && <input placeholder="이메일 · 그룹 이름" value={r.principal || ''} onChange={(e) => set(i, { principal: e.target.value })} />}
          <input type="number" style={{ width: 110 }} placeholder="요청 수" value={r.requests ?? ''} onChange={(e) => set(i, { requests: num(e.target.value) })} />
          <input type="number" style={{ width: 130 }} placeholder="토큰 수" value={r.tokens ?? ''} onChange={(e) => set(i, { tokens: num(e.target.value) })} />
          <select className="in" value={r.period} onChange={(e) => set(i, { period: e.target.value })}>
            <option value="minute">1분마다</option><option value="hour">1시간마다</option>
          </select>
          <button className="btn small" onClick={() => setRows(rows.filter((_, j) => j !== i))}>삭제</button>
        </div>
      ))}
      <div className="row">
        <button className="btn small" onClick={() => setRows([...rows, { scope: 'user_default', period: 'minute', requests: 60 }])}>한도 추가</button>
        <button className="btn small primary" disabled={save.isPending} onClick={() => save.mutate()}>한도 저장</button>
      </div>
      <ProblemAlert error={save.error} />
    </div>
  )
}

export function ModelPage() {
  const qc = useQueryClient()
  const svc = useQuery({ queryKey: ['model', 'services'], queryFn: () => api<any>('/api/model/services') })
  const cat = useQuery({ queryKey: ['model', 'catalog'], queryFn: () => api<any>('/api/model/catalog'), staleTime: 10 * 60_000 })
  const [pick, setPick] = useState<Record<string, string>>({})
  const [job, setJob] = useState<{ key: string; id: string } | null>(null)
  const route = useMutation({
    mutationFn: ({ key, model }: { key: string; model: string }) => api<any>(`/api/model/services/${key}/route`, { method: 'POST', json: { model } }),
    onSuccess: (r, v) => setJob({ key: v.key, id: r.job_run }),
  })
  const [test, setTest] = useState({ project_key: '', prompt: '이 모델이 누구인지 한 문장으로 소개해 주세요.' })
  const run = useMutation({ mutationFn: () => api<any>('/api/model/test', { method: 'POST', json: test }) })
  const items = svc.data?.items || []
  const [limitsOpen, setLimitsOpen] = useState<string | null>(null)
  return (
    <>
      <div className="crumb">하네스 부품 › 모델</div>
      <h1>모델</h1>
      <p className="lead">과제마다 모델 서비스가 하나 있고, 에이전트는 이 서비스로만 모델을 부릅니다. 모델을 바꾸면 에이전트 코드 · 배포 변경 없이 바로 적용되고, 호출 한도 · 예산 · 사용량은 서비스 단위로 관리됩니다.</p>
      <ProblemAlert error={svc.error || route.error} />
      {svc.isLoading && <Skeleton />}
      {svc.data && !items.length && <EmptyState title="모델 서비스가 있는 과제가 없습니다" />}
      {items.length > 0 && (
        <table className="t">
          <thead><tr><th>과제</th><th>모델 서비스</th><th>연결된 모델</th><th>호출 한도</th><th>갱신</th><th>모델 바꾸기</th></tr></thead>
          <tbody>{items.map((s: any) => (
            <tr key={s.service}>
              <td><b>{s.project_name}</b> <span className="mono muted">{s.project_key}</span></td>
              <td className="mono small">{s.service}</td><td className="mono small">{s.model}</td>
              <td className="small">{s.limits.length ? s.limits.map((l: any, i: number) => (
                <div key={i}>{SCOPES[l.scope] || l.scope}{l.principal ? ` ${l.principal}` : ''}: {l.requests != null ? `${l.requests}회` : ''}{l.requests != null && l.tokens != null ? ' · ' : ''}{l.tokens != null ? `${Number(l.tokens).toLocaleString()} 토큰` : ''} / {l.period === 'hour' ? '시간' : '분'}</div>
              )) : <span className="muted">{s.limits_known ? '없음' : '—'}</span>}
                {s.can_change && <div><button className="btn small" onClick={() => setLimitsOpen(limitsOpen === s.project_key ? null : s.project_key)}>{limitsOpen === s.project_key ? '닫기' : '한도 설정'}</button></div>}
              </td>
              <td>{fmtTime(s.updated_at)}</td>
              <td>{s.can_change ? (
                <div className="row">
                  <select className="in" value={pick[s.project_key] || s.model} onChange={(e) => setPick({ ...pick, [s.project_key]: e.target.value })}>
                    {(cat.data?.items || []).map((m: any) => <option key={m.name} value={m.name}>{m.name} ({m.tiers.join(', ')})</option>)}
                  </select>
                  <button className="btn small primary" disabled={route.isPending || !pick[s.project_key] || pick[s.project_key] === s.model}
                    onClick={() => route.mutate({ key: s.project_key, model: pick[s.project_key] })}>적용</button>
                </div>) : <span className="small muted">과제 오너만</span>}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      {limitsOpen && items.find((s: any) => s.project_key === limitsOpen) && (
        <div className="card stack" style={{ marginTop: 12 }}>
          <b>호출 한도 · {limitsOpen}</b>
          <span className="small muted">한도를 넘는 요청은 잠시 거절됩니다. 사용자 · 그룹 한도가 기본 한도보다 우선하고, 서비스 전체 한도는 항상 함께 적용됩니다.</span>
          <LimitsEditor key={limitsOpen} svc={items.find((s: any) => s.project_key === limitsOpen)} onSubmitted={(id) => { setJob({ key: limitsOpen, id }); setLimitsOpen(null) }} />
        </div>
      )}
      {job && <JobProgress jobRunId={job.id} label={`모델 서비스 변경 · ${job.key}`} onDone={() => qc.invalidateQueries({ queryKey: ['model'] })} />}
      {svc.data?.links && (
        <p className="small">과제 예산(월 사용 금액 알림 · 차단)은 <a href={svc.data.links.budgets} target="_blank" rel="noreferrer">계정 예산 화면</a>에서,
          게이트웨이 전체 설정은 <a href={svc.data.links.gateway} target="_blank" rel="noreferrer">게이트웨이 화면</a>에서 관리합니다.</p>
      )}
      <h2>모델 시험</h2>
      <div className="card stack">
        <span className="small muted">내 권한으로 과제 모델 서비스를 직접 불러 봅니다 — 호출은 사용량 집계에 내 이름으로 남습니다.</span>
        <div className="grid cols-2">
          <Field label="과제">
            <select className="in" value={test.project_key} onChange={(e) => setTest({ ...test, project_key: e.target.value })}>
              <option value="">선택</option>{items.map((s: any) => <option key={s.project_key} value={s.project_key}>{s.project_name}</option>)}
            </select>
          </Field>
          <div />
        </div>
        <Field label="질문"><textarea style={{ minHeight: 70 }} value={test.prompt} onChange={(e) => setTest({ ...test, prompt: e.target.value })} /></Field>
        <div className="row"><button className="btn primary" disabled={!test.project_key || run.isPending} onClick={() => run.mutate()}>{run.isPending ? '호출 중…' : '보내기'}</button></div>
        <ProblemAlert error={run.error} />
        {run.data && (
          <div className="stack">
            <div className="msg bot">{run.data.text}</div>
            <span className="small muted">{run.data.service} · {run.data.latency_ms}ms · 입력 {run.data.usage?.prompt_tokens} · 출력 {run.data.usage?.completion_tokens} 토큰</span>
          </div>
        )}
      </div>
    </>
  )
}
