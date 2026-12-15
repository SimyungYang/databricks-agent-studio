// 과제 › 모델 · 한도 — 서비스별 한도 규칙 표 · 대체 모델 (목업 RuleTable kind 'lim', T190B2).
// 원본 = Unity AI Gateway 모델 서비스 config.rate_limits · config.routing.fallback.destinations. 고치면 과제 준비 Job 이
// 바뀐 칸만 적용한다(1~2분). 가드레일은 과제 저장 공간에서 상속 — 여기서는 보이기만.
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, ErrorState, Loading, Note, toast } from '../../shared/kit'
import { type Rule, type RuleScope, SCOPE_LABEL, needsPrincipal, pjKeys, ruleError, ruleText } from './api'

const SCOPES: RuleScope[] = ['service', 'user_default', 'user', 'group', 'service_principal']
const PH: Record<RuleScope, string> = { service: '', user_default: '', user: '메일 주소', group: '그룹 이름', service_principal: '애플리케이션 ID' }
const short = (m: string) => m.replace('system.ai.', '')

export function useProjectModels(key: string) {
  return useQuery({ queryKey: pjKeys.models(key), retry: false, queryFn: () => api<any>(`/api/projects/${key}/models`),
    refetchInterval: (q) => ((q.state.data as any)?.applying ? 6000 : false) })
}

export function ModelRules({ projectKey, canOwn }: { projectKey: string; canOwn: boolean }) {
  const q = useProjectModels(projectKey)
  const cat = useQuery({ queryKey: ['model', 'catalog'], retry: false, queryFn: () => api<any>('/api/model/catalog') })
  if (q.isLoading) return <Loading rows={3} />
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} compact />
  const d = q.data
  const items: any[] = d.items || []
  const allowed: string[] = (cat.data?.items || []).map((m: any) => m.name)
  const gs = d.guard_set || {}
  return (
    <div className="stack pj-rules">
      {d.applying && <Note tone="info"><span className="pj-rules-applying">바꾼 값을 Unity AI Gateway 에 적용하는 중입니다 — 끝나면 표가 새로 읽힙니다</span></Note>}
      {d.job?.state === 'failed' && <Note tone="err">마지막 적용이 실패했습니다 — {String(d.job.error || '').slice(0, 200)}</Note>}
      <Card className="pj-gset">
        <div className="between"><b className="strong">가드레일 세트</b>
          <Badge tone={!gs.id ? 'plain' : gs.state === 'on' ? 'ok' : gs.state === 'partial' ? 'warn' : 'plain'}>{gs.id ? gs.label : '고른 세트 없음'}</Badge></div>
        <div className="small mt8">
          {gs.id ? <><b className="pj-gset-name">{gs.set_label || gs.id}</b> — 과제 저장 공간에 한 번 걸고 아래 모든 모델 서비스가 상속합니다</> : '고른 세트가 없습니다'}
          {gs.state !== 'off' && gs.id && !(gs.schema_policies || []).length && <span className="xsmall muted"> · 아직 걸리지 않음 — 준비 다시 적용 뒤 걸립니다</span>}</div>
        <div className="xsmall muted mt4">{gs.id ? gs.detail : '이 과제는 세트를 고르기 전에 승인되었습니다 — 플랫폼 관리자가 준비를 다시 적용하면 민감도 기본 세트가 걸립니다'}</div>
        {d.profile && <div className="xsmall muted mt4">기본 하네스 프로필 {d.profile}</div>}
      </Card>
      {!items.length && <Card><div className="small muted">모델 서비스가 아직 없습니다 — 과제 준비가 끝나면 기본 서비스가 생깁니다</div></Card>}
      {items.map((s) => <ServiceRules key={s.name} s={s} projectKey={projectKey} canEdit={canOwn && d.can_change && !d.applying}
        allowed={allowed} limitsDoc={d.limits_doc} />)}
      <div className="xsmall muted">원본 {d.source} — 규칙 20개 · 그룹 규칙 5개 · 대체 모델 5개까지. 더 구체적인 규칙(사람 · 서비스 주체 &gt; 그룹 &gt; 사람마다 기본)이 먼저 적용되고, 서비스 전체 한도는 늘 함께 걸립니다.
        {' '}<a className="link" href={d.links?.gateway} target="_blank" rel="noreferrer">Unity AI Gateway 에서 보기 ↗</a></div>
    </div>
  )
}

function ServiceRules({ s, projectKey, canEdit, allowed, limitsDoc }: { s: any; projectKey: string; canEdit: boolean; allowed: string[]; limitsDoc: any }) {
  const qc = useQueryClient()
  const init = () => ({ rules: (s.rules || []).map((r: Rule) => ({ ...r })) as Rule[], fallbacks: [...(s.fallbacks || [])] as string[] })
  const [edit, setEdit] = useState(false)
  const [v, setV] = useState(init)
  useEffect(() => { if (!edit) setV(init()) }, [s, edit])  // eslint-disable-line react-hooks/exhaustive-deps
  const err = ruleError(v.rules, limitsDoc?.max_group_rules ?? 5) || (v.rules.length > (limitsDoc?.max_rules ?? 20) ? '규칙은 20개까지입니다' : null)
  const own = s.models?.[0]
  const m = useMutation({
    mutationFn: () => api<any>(`/api/projects/${projectKey}/models/${s.leaf}/rules`, { method: 'PUT', json: {
      rules: v.rules.map((r) => ({ ...r, principal: needsPrincipal(r.scope) ? (r.principal || '').trim() : null })), fallbacks: v.fallbacks } }),
    onSuccess: () => { toast('한도 규칙 · 대체 모델을 적용합니다 — 1~2분 걸립니다'); setEdit(false); qc.invalidateQueries({ queryKey: pjKeys.models(projectKey) }) },
  })
  const up = (i: number, patch: Partial<Rule>) => setV({ ...v, rules: v.rules.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  const num = (t: string) => (t.trim() === '' ? null : Math.max(0, Math.floor(Number(t.replace(/[^0-9]/g, '')) || 0)))
  const fbOpts = allowed.filter((x) => x !== own && !v.fallbacks.includes(x))
  return (
    <Card pad={false} className="pj-svc" >
      <div className="between" style={{ padding: '14px 16px 6px' }}>
        <div><span className="name mono" data-name={s.name}>{s.leaf}</span>{s.leaf === 'llm' && <Badge tone="outline">과제 기본</Badge>}
          <span className="small muted" style={{ marginLeft: 8 }}>{(s.models || []).map(short).join(' · ') || '경로 없음'}</span></div>
        <div className="row nowrap" style={{ gap: 6 }}>
          <Badge tone={s.guardrails?.state === 'on' ? 'outline' : 'plain'} title={[...(s.guardrails?.inherited || []), ...(s.guardrails?.own || [])].join(', ')}>가드레일 {s.guardrails?.label}</Badge>
          {canEdit && !edit && <Button size="sm" className="pj-rules-edit" onClick={() => setEdit(true)}>고치기</Button>}
        </div>
      </div>
      <table className="tbl pj-rule-tbl"><thead><tr><th style={{ width: 150 }}>대상</th><th>누구</th><th style={{ width: 90 }}>주기</th><th style={{ width: 130 }}>요청 수</th><th style={{ width: 150 }}>토큰 수</th>{edit && <th style={{ width: 50 }} />}</tr></thead>
        <tbody>
          {v.rules.map((r, i) => edit ? (
            <tr key={i} className="pj-rule-row">
              <td><select className="select pj-rule-scope" value={r.scope} onChange={(e) => up(i, { scope: e.target.value as RuleScope, principal: needsPrincipal(e.target.value as RuleScope) ? r.principal : null })}>
                {SCOPES.map((x) => <option key={x} value={x}>{SCOPE_LABEL[x]}</option>)}</select></td>
              <td>{needsPrincipal(r.scope) ? <input className="input pj-rule-who" value={r.principal || ''} placeholder={PH[r.scope]} onChange={(e) => up(i, { principal: e.target.value })} /> : <span className="small muted">—</span>}</td>
              <td><select className="select" value={r.period} onChange={(e) => up(i, { period: e.target.value as 'minute' | 'hour' })}><option value="minute">분</option><option value="hour">시간</option></select></td>
              <td><input className="input pj-rule-req" inputMode="numeric" value={r.requests ?? ''} placeholder="없음" onChange={(e) => up(i, { requests: num(e.target.value) })} /></td>
              <td><input className="input pj-rule-tok" inputMode="numeric" value={r.tokens ?? ''} placeholder="없음" onChange={(e) => up(i, { tokens: num(e.target.value) })} /></td>
              <td><Button size="xs" variant="ghost" aria-label="규칙 빼기" onClick={() => setV({ ...v, rules: v.rules.filter((_, j) => j !== i) })}>빼기</Button></td>
            </tr>
          ) : (
            <tr key={i} className="pj-rule-row"><td className="small">{SCOPE_LABEL[r.scope] || r.scope}</td><td className="small">{r.principal || '—'}</td>
              <td className="small">{r.period === 'hour' ? '시간' : '분'}</td><td className="small">{r.requests != null ? `${r.requests.toLocaleString()}회` : '—'}</td>
              <td className="small">{r.tokens != null ? r.tokens.toLocaleString() : '—'}</td></tr>
          ))}
          {!v.rules.length && <tr><td colSpan={edit ? 6 : 5} className="small muted">한도 없음 — 누구나 서비스 한도까지 부를 수 있습니다</td></tr>}
        </tbody></table>
      {edit && <div style={{ padding: '6px 16px' }}><Button size="sm" className="pj-rule-add" disabled={v.rules.length >= (limitsDoc?.max_rules ?? 20)}
        onClick={() => setV({ ...v, rules: [...v.rules, { scope: v.rules.some((r) => r.scope === 'user_default') ? 'group' : 'user_default', principal: null, period: 'minute', requests: 60, tokens: null }] })}>규칙 더하기</Button></div>}
      <div style={{ padding: '10px 16px 14px', borderTop: '1px solid var(--c-line-soft)' }}>
        <div className="small"><b>대체 모델</b> <span className="xsmall muted">기본 모델이 실패하면(429 · 5xx) 순서대로 다시 부릅니다</span></div>
        <div className="row mt8" style={{ gap: 6, flexWrap: 'wrap' }}>
          {v.fallbacks.map((f, i) => (
            <span key={f} className="chip on sm pj-fb">{i + 1}. {short(f)}{s.fallbacks_broken?.includes(f) && ' (없어진 모델)'}
              {edit && <button type="button" className="link xsmall" style={{ marginLeft: 6 }} aria-label={`${short(f)} 빼기`} onClick={() => setV({ ...v, fallbacks: v.fallbacks.filter((x) => x !== f) })}>빼기</button>}</span>
          ))}
          {!v.fallbacks.length && <span className="small muted">없음 — 실패하면 그대로 오류를 돌려줍니다</span>}
          {edit && v.fallbacks.length < (limitsDoc?.max_fallbacks ?? 5) && !!fbOpts.length && (
            <select className="select pj-fb-add" style={{ width: 220 }} value="" onChange={(e) => e.target.value && setV({ ...v, fallbacks: [...v.fallbacks, e.target.value] })}>
              <option value="">대체 모델 더하기</option>{fbOpts.map((x) => <option key={x} value={x}>{short(x)}</option>)}
            </select>)}
        </div>
        {edit && <>
          {err && <div className="xsmall mt8" style={{ color: 'var(--c-err)' }}>{err}</div>}
          {m.error && <ErrorState error={m.error} compact />}
          <div className="row mt12"><Button onClick={() => setEdit(false)}>취소</Button>
            <Button variant="primary" className="pj-rules-save" disabled={!!err || m.isPending || JSON.stringify(v) === JSON.stringify(init())} onClick={() => m.mutate()}>{m.isPending ? '보내는 중…' : '저장하고 적용'}</Button></div>
        </>}
        {!edit && !!v.rules.length && <div className="xsmall muted mt8">{v.rules.map((r) => `${SCOPE_LABEL[r.scope]}${r.principal ? ` ${r.principal}` : ''} ${ruleText(r)}`).join(' · ')}</div>}
      </div>
      <Details rows={[['모델 서비스', s.name], ['상속 가드레일', (s.guardrails?.inherited || []).join(', ') || '없음'], ['이 서비스 가드레일', (s.guardrails?.own || []).join(', ') || '없음']]} />
    </Card>
  )
}
