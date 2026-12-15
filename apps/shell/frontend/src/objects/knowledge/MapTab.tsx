// 업무 지도 탭 (맨 뒤 · T184A) — 그래프 화면 없음: Databricks 딥링크 · 시험 질문(과제 데이터 질문 · Genie One 나란히) · 지표 충돌만.
// 원본 = GET /api/knowledge/map (메트릭 뷰 정의 YAML · 인증 태그 · 데이터 질문 목록 — 내 권한으로).
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Loading, Modal, Note, Toggle, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'

interface Side { mv: string; measure: string; expr: string; cert: string | null }
interface Conflict { name: string; sides: Side[]; resolved: string | null }
interface MapResp {
  links: Record<string, string>
  ask_targets: { id: string; connection_id: string | null; space_id: string; name: string; project_key: string }[]
  metric_views: { fq: string; measures: Record<string, string>; cert: string | null }[]
  conflicts: Conflict[]
}

/** 과제 스키마 agt_<키> 의 과제 오너인가 (공식 지정은 과제 오너만 · 서버가 다시 검사). */
export function ownsSchemaOf(fq: string, ownerOf: string[]): boolean {
  const sch = fq.split('.')[1] || ''
  return ownerOf.some((k) => `agt_${k.replace(/-/g, '_')}` === sch)
}

export function MapTab() {
  const r = useQuery({ queryKey: ['knowledge', 'map'], queryFn: () => api<MapResp>('/api/knowledge/map') })
  if (r.isLoading) return <Card><Loading rows={5} /></Card>
  if (r.error) return <Card><ErrorState error={r.error} onRetry={() => r.refetch()} /></Card>
  const d = r.data!
  return (
    <div className="stack">
      <Card>
        <b className="strong">Databricks 에서 업무 지도 열기</b>
        <div className="small muted mt4">도메인 · 업무 개념(Pages) · Genie 가 학습한 지식은 Databricks 화면에서 봅니다</div>
        <div className="row mt12" style={{ gap: 16, flexWrap: 'wrap' }}>
          <a href={d.links.pages} target="_blank" rel="noopener noreferrer">업무 개념(Pages) 열기 ↗</a>
          <a href={d.links.ontology} target="_blank" rel="noopener noreferrer">Databricks 에서 학습된 지식 보기 ↗</a>
          <a href={d.links.genie} target="_blank" rel="noopener noreferrer">Genie 열기 ↗</a>
        </div>
        <div className="xsmall muted mt8">도메인 목록은 앱이 읽지 못합니다 — Databricks 화면에서 보세요</div>
      </Card>
      <AskCard targets={d.ask_targets} />
      <ConflictCard conflicts={d.conflicts} views={d.metric_views.length} onDone={() => r.refetch()} />
      <Details rows={[['앱이 읽는 것', '메트릭 뷰 정의 (YAML) · 인증 태그 (system.certification_status) · 데이터 질문(Genie 에이전트) · Genie One — 내 권한으로'],
        ['Databricks 화면에서 보는 것', '도메인 · 업무 개념(Pages) · 관련 자산 · Genie 가 학습한 지식']]} />
    </div>
  )
}

/** Genie One 답 이어 받기 — 시작(POST) 뒤 3초마다 GET, 다 오면 멈춤 (트랙 I 와 같은 호출 · 묻는 사람 권한). */
export async function askGenieOne(question: string, onTick?: (progress: string[]) => void, wait = (ms: number) => new Promise((r) => setTimeout(r, ms)),
  call: typeof api = api, limitS = 150): Promise<any> {
  const t0 = Date.now()
  const s = await call<any>('/api/knowledge/ask-one', { method: 'POST', json: { question } })
  for (;;) {
    const a = await call<any>(`/api/knowledge/ask-one?conversation_id=${encodeURIComponent(s.conversation_id)}&response_id=${encodeURIComponent(s.response_id)}`)
    if (!a.pending) return { ...a, seconds: Math.round((Date.now() - t0) / 100) / 10 }
    onTick?.(a.progress || [])
    if ((Date.now() - t0) / 1000 > limitS) return { text: '', timeout: true, actions: a.actions, seconds: limitS }
    await wait(3000)
  }
}

function AskCard({ targets }: { targets: MapResp['ask_targets'] }) {
  const [t, setT] = useState(targets[0]?.space_id || '')
  const [one, setOne] = useState(true)
  const [q, setQ] = useState('')
  const [asked, setAsked] = useState('')
  const [tick, setTick] = useState<string[]>([])
  const ask = useMutation({ mutationFn: (question: string) => api<any>('/api/knowledge/ask', { method: 'POST', json: { space_id: t, question } }) })
  const g1 = useMutation({ mutationFn: (question: string) => askGenieOne(question, setTick) })
  const target = targets.find((x) => x.space_id === t)
  const go = () => {
    const question = q.trim()
    if (question.length < 2) return
    setAsked(question); setTick([])
    if (t) ask.mutate(question); else ask.reset()
    if (one) g1.mutate(question); else g1.reset()
  }
  const a = ask.data
  const busy = ask.isPending || g1.isPending
  return (
    <Card>
      <b className="strong">시험 질문</b>
      <div className="small muted mt4">업무 용어 · 지표 이름으로 물어, 과제의 데이터 질문과 Genie One 이 같은 정의로 답하는지 나란히 봅니다 — 둘 다 내 권한으로 묻습니다</div>
      <form className="row mt12" style={{ gap: 6, flexWrap: 'wrap' }} onSubmit={(e) => { e.preventDefault(); go() }}>
        <select className="select" style={{ maxWidth: 240 }} value={t} onChange={(e) => setT(e.target.value)} aria-label="데이터 질문">
          {targets.map((x) => <option key={x.space_id} value={x.space_id}>{x.name} · {x.project_key}</option>)}
          <option value="">과제 데이터 질문에는 묻지 않음</option>
        </select>
        <label className="row small" style={{ gap: 6 }}><Toggle on={one} onChange={setOne} label="Genie One 에도 묻기" />Genie One 에도 묻기</label>
        <input className="input" style={{ flex: 1, minWidth: 220 }} value={q} onChange={(e) => setQ(e.target.value)} placeholder="예: 지난달 매출액은?" aria-label="시험 질문" />
        <Button type="submit" variant="primary" disabled={q.trim().length < 2 || busy || (!t && !one)}>{busy ? '묻는 중…' : '묻기'}</Button>
      </form>
      {!targets.length && <div className="xsmall muted mt8">이 과제들에는 데이터 질문이 아직 없습니다 — Genie One 으로만 묻습니다</div>}
      {asked && (
        <div className="grid g2 mt12" style={{ gap: 12, alignItems: 'start' }}>
          {t && (
            <div className="card pad kn-ask-pj" style={{ boxShadow: 'none' }}>
              <div className="between"><b className="small">과제 데이터 질문 · {target?.name}</b><span className="xsmall muted">{target?.project_key}</span></div>
              {ask.isPending && <div className="xsmall muted mt8">묻는 중…</div>}
              {ask.error && <Note tone="err">{(ask.error as any).message}</Note>}
              {a && (
                <div className="mt8">
                  <div className="xsmall muted">{a.status === 'COMPLETED' ? `답함 · ${a.seconds}초` : `상태 ${a.status}`}</div>
                  {a.text && <div className="small mt4" style={{ whiteSpace: 'pre-wrap' }}>{a.text}</div>}
                  {!!(a.rows || []).length && (
                    <table className="tbl mt8"><thead><tr>{(a.columns || []).map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
                      <tbody>{a.rows.slice(0, 10).map((row: any[], i: number) => <tr key={i}>{row.map((v, j) => <td key={j} className="small">{String(v ?? '')}</td>)}</tr>)}</tbody></table>
                  )}
                  {a.sql && <Details rows={[['쓴 SQL', <code key="s" className="xsmall" style={{ whiteSpace: 'pre-wrap' }}>{a.sql}</code>]]} />}
                </div>
              )}
            </div>
          )}
          {one && (
            <div className="card pad kn-ask-one" style={{ boxShadow: 'none' }}>
              <div className="between"><b className="small">Genie One</b><span className="xsmall muted">내 권한으로 볼 수 있는 데이터 · 문서 전체</span></div>
              {g1.isPending && <div className="xsmall muted mt8">묻는 중…{tick.length ? ` ${tick.join(' · ')}` : ''}</div>}
              {g1.error && <Note tone="err">{(g1.error as any).message}</Note>}
              {g1.data && (
                <div className="mt8">
                  <div className="xsmall muted">{g1.data.timeout ? '시간 안에 끝나지 않음 — Genie One 에서 이어서 보세요' : `답함 · ${g1.data.seconds}초`}</div>
                  {g1.data.text && <div className="small mt4" style={{ whiteSpace: 'pre-wrap' }}>{g1.data.text}</div>}
                  {!!(g1.data.sources || []).length && <div className="xsmall mt8">근거 · {(g1.data.sources as any[]).map((s, i) => <a key={i} href={s.href} target="_blank" rel="noopener noreferrer" style={{ marginRight: 8 }}>{s.label} ↗</a>)}</div>}
                  {(g1.data.actions || []).filter((x: any) => x.href).slice(0, 1).map((x: any) => <div key={x.href} className="xsmall mt4"><a href={x.href} target="_blank" rel="noopener noreferrer">{x.label}</a></div>)}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </Card>
  )
}

function ConflictCard({ conflicts, views, onDone }: { conflicts: Conflict[]; views: number; onDone: () => void }) {
  const [open, setOpen] = useState<Conflict | null>(null)
  return (
    <Card>
      <b className="strong">지표 충돌</b>
      <div className="small muted mt4">이름이 같은 지표(메트릭 뷰 측정값)의 정의를 나란히 비교하고 하나를 공식으로 정합니다</div>
      {!conflicts.length ? <EmptyState icon="check" title="충돌하는 지표가 없습니다">내가 볼 수 있는 메트릭 뷰 {views}개를 비교했습니다.</EmptyState> : conflicts.map((c) => (
        <div key={c.name} className={`note ${c.resolved ? 'info' : 'warn'} mt12`}>
          <div className="n-body" style={{ minWidth: 0 }}>
            <div className="small"><b>{c.name}</b> · {c.resolved ? `정의 충돌 해결됨 — ${c.resolved.split('.').pop()}` : `같은 이름 지표가 ${c.sides.length}개 — 정의가 다름`}</div>
            {c.sides.map((s) => (
              <div key={s.mv} className="small mt4"><span className="mono">{s.mv.split('.').slice(1).join('.')}</span> · <span className="mono">{s.expr}</span>
                {s.cert && <Badge tone={s.cert === 'certified' ? 'ok' : 'err'}>{s.cert === 'certified' ? '인증' : '폐기'}</Badge>}</div>
            ))}
          </div>
          <div className="n-act"><Button size="xs" onClick={() => setOpen(c)}>두 정의 비교</Button></div>
        </div>
      ))}
      {open && <ConflictModal c={open} onClose={() => setOpen(null)} onDone={() => { setOpen(null); onDone() }} />}
    </Card>
  )
}

function ConflictModal({ c, onClose, onDone }: { c: Conflict; onClose: () => void; onDone: () => void }) {
  const me = useMe()
  const qc = useQueryClient()
  const ownerOf = me.data?.owner_of || []
  const [pick, setPick] = useState(c.resolved || c.sides[0].mv)
  const can = ownsSchemaOf(pick, ownerOf) || !!me.data?.is_admin
  const go = useMutation({
    mutationFn: () => api<any>('/api/knowledge/map/conflicts/resolve', { method: 'POST', json: { name: c.name, chosen: pick, others: c.sides.map((s) => s.mv).filter((m) => m !== pick) } }),
    onSuccess: (r) => {
      if (r.ok) toast(`"${pick.split('.').pop()}" 정의를 공식으로 정했습니다 — 다른 정의는 폐기`)
      else toast(`일부 태그를 붙이지 못했습니다 — ${r.results.filter((x: any) => !x.ok).map((x: any) => x.error).join(' · ')}`, 'err')
      qc.invalidateQueries({ queryKey: ['knowledge'] }); onDone()
    },
    onError: (e: any) => toast(e.message || '정하지 못했습니다', 'err'),
  })
  return (
    <Modal wide title={`지표 충돌 · ${c.name}`} onClose={onClose}
      footer={<><Button onClick={onClose}>닫기</Button>
        <Button variant="primary" disabled={!can || go.isPending} title={can ? '' : '이 지표가 있는 과제의 과제 오너만 정할 수 있습니다'} onClick={() => go.mutate()}>고른 정의를 공식으로</Button></>}>
      <div className="grid g2" style={{ gap: 12 }}>
        {c.sides.map((s) => (
          <label key={s.mv} className="card pad" style={{ cursor: 'pointer', borderColor: pick === s.mv ? 'var(--c-brand, #FF3621)' : undefined }}>
            <div className="row" style={{ gap: 6 }}><input type="radio" name="cf" checked={pick === s.mv} onChange={() => setPick(s.mv)} />
              <b className="mono small">{s.mv.split('.').pop()}</b>{s.cert && <Badge tone={s.cert === 'certified' ? 'ok' : 'err'}>{s.cert === 'certified' ? '인증' : '폐기'}</Badge>}</div>
            <div className="xsmall muted mono mt4">{s.mv}</div>
            <div className="small mt8">계산식</div><code className="xsmall" style={{ whiteSpace: 'pre-wrap' }}>{s.expr}</code>
          </label>
        ))}
      </div>
      {!can && <Note tone="info">공식 지정은 그 지표가 있는 과제의 과제 오너가 합니다</Note>}
      <Details rows={[['공식 지정', '고른 메트릭 뷰에 system.certification_status = certified, 나머지에 deprecated (내 권한 — 태그 지정 권한 필요)']]} />
    </Modal>
  )
}
