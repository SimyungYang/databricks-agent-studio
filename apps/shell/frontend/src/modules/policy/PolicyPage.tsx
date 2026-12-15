import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useMe } from '../../shared/me'
import { Field, ProblemAlert, Skeleton } from '../../shared/ui'

export function PolicyPage() {
  const me = useMe()
  const qc = useQueryClient()
  const tiers = useQuery({ queryKey: ['policy', 'tiers'], queryFn: () => api<any>('/api/policy/tiers') })
  const [edit, setEdit] = useState<any>(null)
  const save = useMutation({ mutationFn: (t: any) => api(`/api/policy/tiers/${t.id}`, { method: 'PUT', json: { label: t.label, description: t.description, allowed_models: t.allowed_models, redact_traces: t.redact_traces, domestic_only: t.domestic_only, max_tokens_cap: t.max_tokens_cap } }),
    onSuccess: () => { setEdit(null); qc.invalidateQueries({ queryKey: ['policy'] }); qc.invalidateQueries({ queryKey: ['model'] }) } })
  return (
    <>
      <div className="crumb">하네스 부품 › 정책</div>
      <h1>정책</h1>
      <p className="lead">정책 등급은 쓸 수 있는 모델 · 트레이스 가리기 · 출력 상한을 묶은 규칙입니다. 과제와 에이전트는 등급 하나를 고르고, 모델 메뉴와 빌더는 그 등급이 허용한 모델만 보여 줍니다.</p>
      <h2>정책 등급</h2>
      <ProblemAlert error={tiers.error || save.error} />
      {tiers.isLoading && <Skeleton rows={1} />}
      <div className="grid cols-2">
        {(tiers.data?.items || []).map((t: any) => (
          <div key={t.id} className="card stack">
            <div className="row between"><b>{t.label} <span className="mono small muted">{t.id}</span></b>
              {me.data?.is_admin && <button className="btn small" onClick={() => setEdit({ ...t })}>수정</button>}</div>
            <span className="small muted">{t.description}</span>
            <span className="small">허용 모델: <span className="mono">{t.allowed_models.join(', ')}</span></span>
            <span className="small">트레이스 가리기 {t.redact_traces ? '켬' : '끔'} · 출력 상한 {t.max_tokens_cap ?? '—'} 토큰</span>
          </div>
        ))}
      </div>
      {tiers.data?.gateway_policies_url && <p className="small"><a href={tiers.data.gateway_policies_url} target="_blank" rel="noreferrer">게이트웨이 서비스 정책 화면 열기</a> — 서비스 정책 첨부는 그 화면에서 합니다.</p>}
      {edit && (
        <div className="dialog-bg" onClick={() => setEdit(null)}>
          <div className="dialog stack" onClick={(e) => e.stopPropagation()}>
            <h3>정책 등급 수정 — {edit.id}</h3>
            <Field label="이름"><input value={edit.label} onChange={(e) => setEdit({ ...edit, label: e.target.value })} /></Field>
            <Field label="설명"><input value={edit.description} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field>
            <Field label="허용 모델" hint="한 줄에 하나 (system.ai.*)">
              <textarea value={edit.allowed_models.join('\n')} onChange={(e) => setEdit({ ...edit, allowed_models: e.target.value.split('\n').map((x) => x.trim()).filter(Boolean) })} />
            </Field>
            <label className="row small"><input type="checkbox" checked={edit.redact_traces} onChange={(e) => setEdit({ ...edit, redact_traces: e.target.checked })} />트레이스에서 개인정보 가리기</label>
            <Field label="출력 상한 (토큰)"><input type="number" value={edit.max_tokens_cap ?? ''} onChange={(e) => setEdit({ ...edit, max_tokens_cap: e.target.value ? Number(e.target.value) : null })} /></Field>
            <div className="row" style={{ justifyContent: 'flex-end' }}><button className="btn" onClick={() => setEdit(null)}>취소</button><button className="btn primary" onClick={() => save.mutate(edit)}>저장</button></div>
          </div>
        </div>
      )}
    </>
  )
}
