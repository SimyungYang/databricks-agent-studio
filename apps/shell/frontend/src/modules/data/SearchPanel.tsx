import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { ProblemAlert, fmtTime } from '../../shared/ui'
import { CHUNKING_LABEL, DEFAULT_RETRIEVAL, MODE_LABEL, REWRITE_LABEL, type Connection, type Retrieval, filtersText,
  fmtPct, parseFilters, retrievalLabel } from './util'

type Act = (fn: () => Promise<any>) => Promise<any>

export function SearchPanel({ c, detail, canEdit, act, busy }: { c: Connection; detail: any; canEdit: boolean; act: Act; busy: boolean }) {
  const [tab, setTab] = useState<'test' | 'options' | 'compare' | 'evalset' | 'refresh'>('test')
  const ing = c.config?.ingest || {}
  return (
    <>
      <div className="row small muted" style={{ gap: 16, marginBottom: 8 }}>
        <span>문서 {c.config?.documents ?? '—'}개 · 청크 {c.config?.chunks ?? '—'}개</span>
        <span>청킹 {CHUNKING_LABEL[ing.chunking] || ing.chunking}</span>
        <span>색인 <span className="mono">{c.resource_ref}</span> {c.config?.index_status?.ready ? '준비됨' : '준비 중'}</span>
        <span>갱신 {c.config?.schedule?.cron ? `일정 ${c.config.schedule.cron}` : '수동'}</span>
        <span>현재 검색: <b>{retrievalLabel(c.retrieval || DEFAULT_RETRIEVAL)}</b></span>
      </div>
      <div className="tabs">
        {([['test', '시험 검색'], ['options', '검색 옵션'], ['compare', '검색 품질 비교'], ['evalset', '평가셋'], ['refresh', '갱신 · 권한']] as const).map(([k, l]) => (
          <button key={k} className={`tab ${tab === k ? 'active' : ''}`} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      {tab === 'test' && <SearchTest c={c} />}
      {tab === 'options' && <OptionsForm c={c} canEdit={canEdit} act={act} />}
      {tab === 'compare' && <Compare c={c} evals={detail.evals || []} canEdit={canEdit} act={act} busy={busy} />}
      {tab === 'evalset' && <EvalSet c={c} canEdit={canEdit} />}
      {tab === 'refresh' && <Refresh c={c} canEdit={canEdit} act={act} busy={busy} />}
    </>
  )
}

function SearchTest({ c }: { c: Connection }) {
  const [q, setQ] = useState('')
  const [res, setRes] = useState<any>(null)
  const [err, setErr] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  async function go() {
    setBusy(true)
    setErr(null)
    try {
      setRes(await api(`/api/data/documents/${c.id}/search`, { method: 'POST', json: { question: q } }))
    } catch (e) {
      setErr(e)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="stack">
      <div className="row">
        <input style={{ flex: 1 }} placeholder="HR-WK-010 재택근무는 주 몇 회까지?" value={q} onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && q.trim() && go()} />
        <button className="btn primary" disabled={!q.trim() || busy} onClick={go}>검색</button>
      </div>
      <span className="small muted">내 그룹으로 걸러 검색합니다 — 에이전트가 이 질문을 받으면 같은 결과를 근거로 씁니다.</span>
      <ProblemAlert error={err} />
      {res && (
        <>
          <span className="small">{res.label} · {res.ms}ms · 내 그룹 {res.groups_used.length}개{res.skipped ? ' (그룹이 없어 검색하지 않음)' : ''}</span>
          <table className="t"><thead><tr><th>#</th><th>문서</th><th>찾은 방법</th><th>점수</th><th>내용</th></tr></thead>
            <tbody>{res.hits.map((h: any, i: number) => (
              <tr key={h.chunk_id}><td>{i + 1}</td><td><b>{h.doc_title}</b> <span className="mono small">{h.doc_code}</span></td>
                <td className="small">{({ code_match: '코드 일치', search: '검색', neighbor: '앞뒤 문맥' } as any)[h.via] || h.via}</td>
                <td className="small">{h.score}</td><td className="small">{h.text}</td></tr>
            ))}</tbody></table>
        </>
      )}
    </div>
  )
}

function OptionsForm({ c, canEdit, act }: { c: Connection; canEdit: boolean; act: Act }) {
  const [r, setR] = useState<Retrieval>({ ...DEFAULT_RETRIEVAL, ...(c.retrieval || {}) })
  const [filters, setFilters] = useState(filtersText(r.static_filters))
  const set = (k: keyof Retrieval, v: any) => setR({ ...r, [k]: v })
  const metaCols = (c.config?.ingest?.meta_fields || []).map((f: any) => `meta_${f.name}`)
  return (
    <div className="grid cols-2">
      <div className="card stack">
        <label className="f">검색 방식
          <select className="in" value={r.mode} onChange={(e) => set('mode', e.target.value)}>
            {Object.entries(MODE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <span className="hint">하이브리드는 뜻이 비슷한 문장과 같은 낱말을 함께 찾습니다 (기본)</span>
        </label>
        <label className="row"><input type="checkbox" checked={r.rerank} onChange={(e) => set('rerank', e.target.checked)} /> 리랭커 — 찾은 결과를 질문과 다시 비교해 순서를 다시 정함 (약 0.5초 추가)</label>
        <label className="row"><input type="checkbox" checked={r.code_match} onChange={(e) => set('code_match', e.target.checked)} /> 코드 정확 일치 — HR-WK-010 같은 문서 코드가 있으면 그 문서를 먼저</label>
        {r.code_match && <label className="f">코드 모양 (정규식)<input className="mono" value={r.code_pattern || '\\b[A-Z]{2,}(?:-[A-Z0-9]{2,})+\\b'} onChange={(e) => set('code_pattern', e.target.value)} /></label>}
        <div className="row">
          <label className="f">결과 수<input type="number" min={1} max={50} value={r.top_k} onChange={(e) => set('top_k', +e.target.value)} /></label>
          <label className="f">리랭크 후보 수<input type="number" min={10} max={200} value={r.candidates} onChange={(e) => set('candidates', +e.target.value)} /></label>
          <label className="f">문서당 최대 조각<input type="number" min={1} max={10} value={r.max_chunks_per_doc} onChange={(e) => set('max_chunks_per_doc', +e.target.value)} /></label>
        </div>
      </div>
      <div className="card stack">
        <label className="f">질의 다듬기
          <select className="in" value={r.query_rewrite} onChange={(e) => set('query_rewrite', e.target.value)}>
            {Object.entries(REWRITE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label className="f">동의어 (한 줄에 하나: 재택=재택근무,집에서 일하기)
          <textarea rows={3} value={r.synonyms_block || ''} onChange={(e) => set('synonyms_block', e.target.value || null)} /></label>
        <label className="f">고정 필터 (한 줄에 하나: 칸=값)
          <textarea rows={3} className="mono" value={filters} onChange={(e) => setFilters(e.target.value)} />
          <span className="hint">쓸 수 있는 칸: folder · doc_code{metaCols.length ? ` · ${metaCols.join(' · ')}` : ''}. 문서 권한 필터는 항상 켜져 있고 끌 수 없습니다</span>
        </label>
        <label className="f">앞뒤 문맥 붙이기
          <select className="in" value={r.expand || 'neighbors'} onChange={(e) => set('expand', e.target.value)}>
            <option value="neighbors">앞뒤 조각 1개씩</option><option value="none">붙이지 않음</option>
          </select>
        </label>
        {canEdit && <button className="btn primary" onClick={() => act(() => api(`/api/data/documents/${c.id}/retrieval`, { method: 'PUT',
          json: { retrieval: { ...r, static_filters: parseFilters(filters) } } }))}>이 옵션으로 저장</button>}
      </div>
    </div>
  )
}

const KIND_KO: Record<string, string> = { code: '코드형', synonym: '동의어', typo: '오탈자', multi: '여러 문서', fact: '사실', paraphrase: '바꿔 말하기', manual: '직접 추가' }

const PRESET_COMBOS: { label: string; r: Partial<Retrieval> }[] = [
  { label: '벡터', r: { mode: 'ann', code_match: false, query_rewrite: 'none' } },
  { label: '하이브리드', r: { mode: 'hybrid', code_match: false, query_rewrite: 'none' } },
  { label: '하이브리드 + 코드 일치', r: { mode: 'hybrid', code_match: true, query_rewrite: 'none' } },
  { label: '하이브리드 + 리랭커 + 코드 일치', r: { mode: 'hybrid', rerank: true, code_match: true, query_rewrite: 'none' } },
  { label: '키워드 + 코드 일치', r: { mode: 'full_text', code_match: true, query_rewrite: 'none' } },
  { label: '하이브리드 + 질의 재작성', r: { mode: 'hybrid', code_match: true, query_rewrite: 'rewrite' } },
]

function Compare({ c, evals, canEdit, act, busy }: { c: Connection; evals: any[]; canEdit: boolean; act: Act; busy: boolean }) {
  const [pick, setPick] = useState<number[]>([0, 1, 2, 3, 4])
  const [k, setK] = useState(5)
  const latest = evals[0]
  const res = latest?.results
  const toggle = (i: number) => setPick(pick.includes(i) ? pick.filter((x) => x !== i) : [...pick, i])
  return (
    <div className="stack">
      <div className="card stack">
        <b>비교할 조합</b>
        <div className="row" style={{ flexWrap: 'wrap' }}>
          {PRESET_COMBOS.map((p, i) => <label key={p.label} className="row small"><input type="checkbox" checked={pick.includes(i)} onChange={() => toggle(i)} />{p.label}</label>)}
          <label className="row small">상위 <input type="number" min={1} max={20} value={k} style={{ width: 60 }} onChange={(e) => setK(+e.target.value)} />개 안에서 채점</label>
        </div>
        {canEdit && <button className="btn primary" disabled={busy || !pick.length} onClick={() => act(() => api(`/api/data/documents/${c.id}/evals`, { method: 'POST',
          json: { k, combos: pick.map((i) => ({ label: PRESET_COMBOS[i].label, retrieval: PRESET_COMBOS[i].r })) } }))}>평가셋으로 비교 실행</button>}
        <span className="small muted">같은 평가셋 질문을 조합마다 실제 색인에 검색해, 정답 문서가 몇 위 안에 나오는지 셉니다 (보통 1~3분).</span>
      </div>
      {latest && (
        <div className="card stack">
          <div className="row between"><b>최근 비교 · {fmtTime(latest.created_at)}</b><span className={`badge ${latest.status === 'succeeded' ? 'ok' : latest.status === 'failed' ? 'err' : 'warn'}`}>{latest.status}</span></div>
          {res?.error && <div className="alert err">{res.error}</div>}
          {res?.combos && (
            <table className="t">
              <thead><tr><th>옵션 조합</th><th>1위 적중</th><th>상위 {res.k} 적중</th><th>평균 역순위</th><th>지연</th><th /></tr></thead>
              <tbody>{res.combos.map((cb: any, i: number) => {
                const using = retrievalLabel(cb.retrieval) === retrievalLabel(c.retrieval || DEFAULT_RETRIEVAL) && JSON.stringify(cb.retrieval.mode) === JSON.stringify((c.retrieval || DEFAULT_RETRIEVAL).mode)
                return (
                  <tr key={i} style={i === res.best ? { background: '#FFF1ED' } : undefined}>
                    <td>{i === res.best ? <b>{cb.label}</b> : cb.label}</td>
                    <td>{fmtPct(cb.metrics['recall@1'])}</td><td>{fmtPct(cb.metrics[`recall@${res.k}`])}</td>
                    <td>{cb.metrics.mrr}</td><td>{cb.metrics.latency_ms}ms</td>
                    <td>{using ? <span className="badge ok">사용 중</span> : canEdit && <button className="btn small" onClick={() => act(() => api(`/api/data/documents/${c.id}/evals/${latest.id}/choose`, { method: 'POST', json: { combo: i } }))}>이걸로 쓰기</button>}</td>
                  </tr>
                )
              })}</tbody>
            </table>
          )}
          {res?.combos?.some((cb: any) => cb.by_kind && Object.keys(cb.by_kind).length) && (
            <table className="t">
              <thead><tr><th>질문 종류별 상위 {res.k} 적중</th>{Object.keys(res.combos[0].by_kind || {}).map((kd) => <th key={kd}>{KIND_KO[kd] || kd}</th>)}</tr></thead>
              <tbody>{res.combos.map((cb: any, i: number) => (
                <tr key={i}><td>{cb.label}</td>{Object.values(cb.by_kind || {}).map((m: any, j) => <td key={j}>{fmtPct(m[`recall@${res.k}`])}</td>)}</tr>
              ))}</tbody>
            </table>
          )}
          {!!res?.differences?.length && (
            <>
              <b className="small">질문별 차이</b>
              {res.differences.slice(0, 10).map((d: any, i: number) => (
                <div key={i} className="small">"{d.question}" — {Object.entries(d.ranks).map(([l, r]) => `${l}: ${r ?? '못 찾음'}`).join(' · ')}</div>
              ))}
            </>
          )}
        </div>
      )}
    </div>
  )
}

function EvalSet({ c, canEdit }: { c: Connection; canEdit: boolean }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['data', 'evalset', c.id], queryFn: () => api<any>(`/api/data/documents/${c.id}/evalset`) })
  const [nq, setNq] = useState('')
  const [doc, setDoc] = useState('')
  const [err, setErr] = useState<unknown>(null)
  async function edit(body: any) {
    setErr(null)
    try {
      await api(`/api/data/documents/${c.id}/evalset`, { method: 'POST', json: body })
      qc.invalidateQueries({ queryKey: ['data', 'evalset', c.id] })
    } catch (e) {
      setErr(e)
    }
  }
  const items = q.data?.items || []
  return (
    <div className="stack">
      <span className="small muted">문서에서 자동으로 만든 시험 질문입니다. 사람이 확인하고, 업무에서 실제로 나오는 질문을 더하세요. 검색 품질 비교와 평가가 이 질문을 씁니다.</span>
      <ProblemAlert error={q.error || err} />
      {canEdit && (
        <div className="row">
          <input style={{ flex: 2 }} placeholder="질문" value={nq} onChange={(e) => setNq(e.target.value)} />
          <input style={{ flex: 2 }} placeholder="정답 문서 경로 (/Volumes/…/파일.pdf)" value={doc} onChange={(e) => setDoc(e.target.value)} />
          <button className="btn" disabled={!nq.trim()} onClick={() => edit({ add: [{ question: nq, expected_doc: doc ? (doc.startsWith('dbfs:') ? doc : `dbfs:${doc}`) : '', kind: 'manual' }] }).then(() => { setNq(''); setDoc('') })}>추가</button>
          <button className="btn" disabled={!items.some((i: any) => !i.reviewed)} onClick={() => edit({ reviewed: items.filter((i: any) => !i.reviewed).map((i: any) => i.id) })}>모두 확인함</button>
        </div>
      )}
      <table className="t"><thead><tr><th>질문</th><th>정답 문서</th><th>종류</th><th>확인</th><th /></tr></thead>
        <tbody>{items.map((i: any) => (
          <tr key={i.id}><td>{i.question}</td><td className="small mono">{(i.expected_doc || '').split('/').pop()}</td><td className="small">{i.kind}</td>
            <td>{i.reviewed ? '✓' : ''}</td>
            <td>{canEdit && <button className="btn ghost small" onClick={() => edit({ remove: [i.id] })}>빼기</button>}</td></tr>
        ))}</tbody></table>
    </div>
  )
}

function Refresh({ c, canEdit, act, busy }: { c: Connection; canEdit: boolean; act: Act; busy: boolean }) {
  const ing = c.config?.ingest || {}
  const [chunking, setChunking] = useState(ing.chunking || 'semantic')
  const [cron, setCron] = useState(c.config?.schedule?.cron || '')
  const [groups, setGroups] = useState(Object.entries(ing.folder_groups || {}).map(([k, v]) => `${k}=${(v as string[]).join(',')}`).join('\n'))
  return (
    <div className="grid cols-2">
      <div className="card stack">
        <b>갱신</b>
        <span className="small">바뀐 파일 · 새 파일만 다시 처리하고, 지운 파일은 검색에서 뺍니다.</span>
        <label className="f">청킹<select className="in" value={chunking} onChange={(e) => setChunking(e.target.value)}>
          {Object.entries(CHUNKING_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
          <span className="hint">청킹을 바꾸면 모든 조각을 다시 만듭니다</span></label>
        <label className="f">갱신 일정 (Quartz cron, 서울 시간 · 비우면 수동)<input className="mono" value={cron} onChange={(e) => setCron(e.target.value)} placeholder="0 0 3 * * ?" /></label>
        {c.config?.schedule?.error && <div className="alert warn small">일정 등록 실패: {c.config.schedule.error}</div>}
        {canEdit && <button className="btn primary" disabled={busy} onClick={() => act(() => api(`/api/data/documents/${c.id}/refresh`, { method: 'POST',
          json: { chunking, schedule: cron, folder_groups: Object.fromEntries(groups.split('\n').filter((l) => l.includes('=')).map((l) => {
            const [k, v] = l.split('=')
            return [k.trim(), v.split(',').map((s) => s.trim()).filter(Boolean)]
          })) } }))}>지금 갱신</button>}
      </div>
      <div className="card stack">
        <b>문서 권한 (허용 그룹 필터)</b>
        <span className="small">문서마다 볼 수 있는 그룹을 저장하고, 질문한 사람의 그룹으로 걸러 검색합니다. 이 값은 에이전트가 바꿀 수 없습니다.</span>
        <span className="small">기본 그룹: <span className="mono">{(ing.default_groups || []).join(', ')}</span></span>
        <label className="f">폴더별 그룹 (한 줄에 하나: 폴더=그룹,그룹)<textarea rows={5} className="mono" value={groups} onChange={(e) => setGroups(e.target.value)} /></label>
        <span className="hint">바꾼 권한은 "지금 갱신" 뒤 색인 동기화가 끝나면 반영됩니다</span>
      </div>
    </div>
  )
}
