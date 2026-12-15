// 지표 만들기 3단계 (목업 T187CP): 표 고르기 → 측정값 · 나눠 보기 → 확인 · 만들기.
// 결과 = Unity Catalog 메트릭 뷰 (CREATE VIEW … WITH METRICS, 내 권한) — POST /api/data/metric-views.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Button, Chip, Details, ErrorState, Field, Note, PageHead, toast } from '../../shared/kit'
import { useProject } from '../../shared/store'
import { CatalogPicker, type TableRef } from './CatalogPicker'
import { ProjectSelect, Wizard, toSlug } from './common'

const STEPS = ['표 고르기', '측정값 · 나눠 보기', '확인 · 만들기']
export interface Row { name: string; expr: string; comment?: string }

/** 화면 입력 → 서버가 받는 이름 (영문 소문자 · 숫자 · _). */
export function rowsOk(rows: Row[]): boolean {
  return rows.length > 0 && rows.every((r) => /^[a-z][a-z0-9_]{0,62}$/.test(r.name) && r.expr.trim() && !/;|\$\$/.test(r.expr))
}

export function MetricWizard() {
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const store = useProject()
  const [project, setProject] = useState(sp.get('project') || store.key || '')
  const [step, setStep] = useState(0)
  const [picked, setPicked] = useState<TableRef[]>(() => (sp.get('tables') || '').split(',').filter(Boolean).map((name) => ({ name, kind: 'table' })))
  const [display, setDisplay] = useState('')
  const [comment, setComment] = useState('')
  const [measures, setMeasures] = useState<Row[]>([{ name: '', expr: '' }])
  const [dims, setDims] = useState<string[]>([])
  const src = picked[0]?.name || ''
  const cols = useQuery({ queryKey: ['catalog', 'table', src], enabled: !!src, queryFn: () => api<any>(`/api/catalog/tables/${encodeURIComponent(src)}`) })
  const [fallback] = useState(() => `mv_${(Date.now() % 1_000_000).toString(36)}`)
  const name = toSlug(display) || fallback
  const body = (preview_only: boolean) => ({ project, name: name.length >= 3 ? name : `mv_${name}`, display_name: display, source: src, comment,
    dimensions: dims.map((d) => ({ name: d, expr: d })), measures: measures.map((m) => ({ name: m.name, expr: m.expr, comment: m.comment || '' })), preview_only })
  const preview = useMutation({ mutationFn: () => api<any>('/api/data/metric-views', { method: 'POST', json: body(true) }) })
  const create = useMutation({
    mutationFn: () => api<any>('/api/data/metric-views', { method: 'POST', json: body(false) }),
    onSuccess: (r) => { toast(`지표 "${display}" 를 만들었습니다`); nav(`/knowledge/${r.connection.id}/overview`) },
    onError: (e: any) => toast(e.message || '만들지 못했습니다', 'err'),
  })
  const setM = (i: number, k: keyof Row, v: string) => setMeasures(measures.map((m, j) => (j === i ? { ...m, [k]: v } : m)))
  const can = step === 0 ? !!project && !!src : step === 1 ? rowsOk(measures) && dims.length > 0 && display.trim().length >= 2 : false
  return (
    <div className="page wide">
      <PageHead crumb={[['데이터 · 지식', '/knowledge'], ['새 지식', '/knowledge/new'], ['지표']]} title="지표 만들기"
        sub="측정값 · 나눠 보기 기준을 한 번 정해, 대시보드 · Genie · 에이전트가 같은 계산식으로 답하게 합니다" actions={<ProjectSelect value={project} onChange={setProject} />} />
      {!project && <Note tone="info">먼저 오른쪽 위에서 과제를 고르세요. 지표는 그 과제 스키마에 만들어집니다.</Note>}
      <Wizard steps={STEPS} at={step} onPick={setStep} onPrev={step > 0 ? () => setStep(step - 1) : undefined} canNext={can}
        onNext={step < 2 ? () => { setStep(step + 1); if (step === 1) preview.mutate() } : undefined}
        footer={step === 2 ? <Button variant="primary" disabled={create.isPending || !preview.data} onClick={() => create.mutate()}>{create.isPending ? '만드는 중…' : '만들기'}</Button> : undefined}>
        {step === 0 && <>
          <div className="small muted mb8">원천 표 하나를 고르세요 (여러 개를 고르면 첫 번째를 씁니다)</div>
          <CatalogPicker picked={picked} onChange={(t) => setPicked(t.slice(-1))} project={project} />
        </>}
        {step === 1 && (
          <div className="stack">
            <Field label="이름 (업무에서 부르는 말)"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예) Booking KPI" aria-label="지표 이름" /></Field>
            <Field label="설명"><input className="input" value={comment} onChange={(e) => setComment(e.target.value)} placeholder="예) 숙박 예약 지표 — 영업기획팀 기준" aria-label="지표 설명" /></Field>
            <Field label="측정값" hint={`열: ${(cols.data?.columns || []).map((c: any) => c.name).join(' · ') || '불러오는 중'}`}>
              <div className="stack">
                {measures.map((m, i) => (
                  <div key={i} className="row" style={{ gap: 6 }}>
                    <input className="input mono" style={{ maxWidth: 180 }} value={m.name} onChange={(e) => setM(i, 'name', e.target.value)} placeholder="revenue" aria-label={`측정값 ${i + 1} 이름`} />
                    <input className="input mono" value={m.expr} onChange={(e) => setM(i, 'expr', e.target.value)} placeholder="SUM(total_amount)" aria-label={`측정값 ${i + 1} 계산식`} />
                    <Button size="sm" variant="ghost" disabled={measures.length < 2} onClick={() => setMeasures(measures.filter((_, j) => j !== i))}>빼기</Button>
                  </div>
                ))}
                <Button size="sm" style={{ alignSelf: 'flex-start' }} onClick={() => setMeasures([...measures, { name: '', expr: '' }])}>측정값 더하기</Button>
              </div>
            </Field>
            <Field label="나눠 볼 열">
              {cols.error ? <ErrorState error={cols.error} /> : <div className="chips">{(cols.data?.columns || []).map((c: any) => (
                <Chip key={c.name} size="sm" on={dims.includes(c.name)} onClick={() => setDims(dims.includes(c.name) ? dims.filter((x) => x !== c.name) : [...dims, c.name])}>{c.name}</Chip>))}</div>}
            </Field>
          </div>
        )}
        {step === 2 && (
          <div className="stack">
            {preview.isPending && <div className="small muted">YAML 을 만드는 중…</div>}
            {preview.error && <ErrorState error={preview.error} onRetry={() => preview.mutate()} />}
            {preview.data && <>
              <div className="small">만들 메트릭 뷰 <span className="mono">{preview.data.name}</span></div>
              <pre className="code-box xsmall" style={{ whiteSpace: 'pre-wrap' }}>{preview.data.yaml}</pre>
              <Note tone="info">스키마에 만들기 권한이 필요합니다 — 내 권한으로 만들고, 소유자는 나입니다</Note>
            </>}
            <Details rows={[['만드는 방법', 'CREATE VIEW … WITH METRICS LANGUAGE YAML (내 권한)'], ['미리 보기', preview.data?.preview_sql || '—']]} />
          </div>
        )}
      </Wizard>
    </div>
  )
}
