// 업무 의미 연결 (spec 5.12 · 사용자 피드백 2026-12-10): 사람이 용어를 하나씩 적는 대신,
// ① 과제 표의 기존 의미 자원 채움 정도 → ② 표 · 열 정보(+ 문서)에서 자동 초안 → ③ 오너 검토 → ④ Unity Catalog 에 게시
// (용어 페이지 · 열 설명). 데이터 질문 에이전트와 Genie Ontology 가 이것을 먼저 씁니다. 수동 입력은 "직접 고치기" 보조만.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, ErrorState, Field, Kpi, Loading, Note, PageHead, Progress, toast } from '../../shared/kit'
import { useProject } from '../../shared/store'
import { CatalogPicker, type TableRef } from './CatalogPicker'
import { ProjectSelect, Wizard } from './common'
import { HandoffCard } from './handoff'

const STEPS = ['표 고르기', '지금 채움 정도', '용어 초안', '검토', '게시']
interface Term { term: string; definition: string; synonyms: string[]; tables: string[]; columns: string[]; confidence?: number; keep?: boolean }

export function SemanticsWizard() {
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const store = useProject()
  const [project, setProject] = useState(sp.get('project') || store.key || '')
  const [step, setStep] = useState(0)
  const [picked, setPicked] = useState<TableRef[]>([])
  const [doc, setDoc] = useState('')
  const [terms, setTerms] = useState<Term[]>([])
  const [toPages, setToPages] = useState(true)
  const [toComments, setToComments] = useState(true)
  const [handoffs, setHandoffs] = useState<any[]>([])
  const names = picked.map((t) => t.name).join(',')
  const cov = useQuery({ queryKey: ['semantics', 'coverage', project, names], enabled: step >= 1 && !!project && !!names,
    queryFn: () => api<any>(`/api/semantics/coverage?project=${project}&tables=${encodeURIComponent(names)}`) })
  const draft = useMutation({
    mutationFn: () => api<any>('/api/semantics/draft', { method: 'POST', json: { project, tables: picked.map((t) => t.name), document_text: doc || null } }),
    onSuccess: (r) => { setTerms(r.items.map((t: Term) => ({ ...t, keep: (t.confidence ?? 0.5) >= 0.4 }))); setStep(3) },
  })
  const publish = useMutation({
    mutationFn: () => api<any>('/api/semantics/publish', { method: 'POST', json: { project, display_name: '업무 의미', to_pages: toPages, to_comments: toComments,
      items: terms.filter((t) => t.keep).map(({ term, definition, synonyms, tables, columns }) => ({ term, definition, synonyms, tables, columns })) } }),
    onSuccess: (r) => {
      const hs = (r.results || []).filter((x: any) => x.handoff)
      if (hs.length) { setHandoffs(hs.map((x: any) => x.handoff)); toast('열 설명은 반영했고, 용어 페이지는 Databricks 에서 마저 만듭니다'); return }
      toast('업무 의미를 게시했습니다'); nav(`/knowledge/${r.connection.id}/overview`)
    },
  })
  const set = (i: number, patch: Partial<Term>) => setTerms(terms.map((t, j) => (j === i ? { ...t, ...patch } : t)))
  const kept = terms.filter((t) => t.keep).length
  return (
    <div className="page wide">
      <PageHead crumb={[['데이터 · 지식', '/knowledge'], ['새 연결', '/knowledge/new'], ['업무 의미']]} title="업무 의미 연결"
        sub="사내 용어 · 지표의 뜻을 표와 이어 둡니다. 직접 하나씩 적지 않아도, 표 · 열 정보와 문서에서 초안을 만들고 검토만 하면 됩니다."
        actions={<ProjectSelect value={project} onChange={setProject} />} />
      <Wizard steps={STEPS} at={step} onPick={setStep} onPrev={step > 0 ? () => setStep(step - 1) : undefined}
        canNext={[!!project && picked.length > 0, true, true, kept > 0, false][step] ?? false}
        onNext={step === 2 ? () => draft.mutate() : step < 4 ? () => setStep(step + 1) : undefined}
        nextLabel={step === 2 ? (draft.isPending ? '초안 만드는 중…' : '초안 만들기') : '다음'} busy={draft.isPending}
        footer={step === 4 ? <Button variant="primary" disabled={!kept || (!toPages && !toComments) || publish.isPending} onClick={() => publish.mutate()}>{publish.isPending ? '게시 중…' : `${kept}개 게시`}</Button> : undefined}>
        {step === 0 && <CatalogPicker picked={picked} onChange={setPicked} project={project} />}
        {step === 1 && (
          <div className="stack">
            {cov.isLoading && <Loading rows={4} />}
            {cov.error && <ErrorState error={cov.error} onRetry={() => cov.refetch()} />}
            {cov.data && (
              <>
                <Note tone="info" actions={cov.data.links?.ontology && <a className="btn sm" href={cov.data.links.ontology} target="_blank" rel="noreferrer">Genie 온톨로지 열기</a>}>
                  Genie 가 표 · 쿼리 · 대시보드에서 자동으로 찾아 둔 맥락도 있습니다 — 내용은 온톨로지 화면에서 봅니다. 여기서는 사람이 정하는 공식 뜻을 다룹니다.</Note>
                <div className="grid g3">
                  <Kpi k="채움 정도" v={`${cov.data.score}점`} d="표 설명 · 열 설명 · 태그 · 위키" />
                  <Kpi k="표" v={`${cov.data.tables.length}개`} d={`위키 있는 표 ${cov.data.tables.filter((t: any) => t.wiki).length}개`} />
                  <Kpi k="업무 용어 페이지" v={`${cov.data.pages}개`} d="이 작업 공간 전체" />
                </div>
                <Card pad={false}>
                  <table className="tbl"><thead><tr><th>표</th><th>표 설명</th><th>열 설명</th><th>태그</th><th>위키</th><th>채움</th></tr></thead>
                    <tbody>{cov.data.tables.map((t: any) => (
                      <tr key={t.name}><td className="name">{t.short}</td><td className="small">{t.comment ? '있음' : '없음'}</td>
                        <td className="small">{t.described} / {t.columns}</td><td className="small">{t.tags || '—'}</td>
                        <td className="small">{t.wiki ? '있음' : '없음'}</td><td style={{ width: 140 }}><Progress value={t.score} /></td></tr>
                    ))}</tbody></table>
                </Card>
              </>
            )}
          </div>
        )}
        {step === 2 && (
          <div className="stack">
            <div className="small">과제 모델이 고른 표 {picked.length}개의 표 · 열 정보를 읽고 용어 · 뜻 · 같은 말 · 관련 열 후보를 만듭니다 (20~60초).</div>
            <Field label="함께 읽을 문서 (선택)" hint="용어 설명이 들어 있는 작업 표준서 · 규정 일부를 붙여 넣으면 뜻이 더 정확해집니다">
              <textarea className="textarea" style={{ minHeight: 120 }} value={doc} onChange={(e) => setDoc(e.target.value)} placeholder="예: 설비종합효율(OEE)은 가동률 × 성능률 × 양품률로 계산한다 …" />
            </Field>
            {draft.error && <ErrorState error={draft.error} />}
          </div>
        )}
        {step === 3 && (
          <div className="stack">
            <div className="between"><span className="small">후보 {terms.length}개 · 게시할 것 {kept}개 — 뜻을 고치거나 빼세요</span>
              <Button size="sm" variant="ghost" onClick={() => setTerms([...terms, { term: '', definition: '', synonyms: [], tables: [], columns: [], keep: true }])}>직접 더하기</Button></div>
            {terms.map((t, i) => (
              <Card key={i} flat>
                <div className="row nowrap">
                  <input type="checkbox" checked={!!t.keep} onChange={(e) => set(i, { keep: e.target.checked })} aria-label="게시" />
                  <input className="input" style={{ width: 200 }} value={t.term} onChange={(e) => set(i, { term: e.target.value })} placeholder="용어" />
                  <input className="input" value={t.definition} onChange={(e) => set(i, { definition: e.target.value })} placeholder="뜻" />
                  {t.confidence != null && <Badge tone={t.confidence >= 0.7 ? 'ok' : 'warn'}>{t.confidence >= 0.7 ? '근거 충분' : '확인 필요'}</Badge>}
                </div>
                <div className="row nowrap mt8">
                  <input className="input" value={t.synonyms.join(', ')} onChange={(e) => set(i, { synonyms: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} placeholder="같은 말 (쉼표)" />
                  <input className="input" value={t.columns.join(', ')} onChange={(e) => set(i, { columns: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} placeholder="관련 열 (표.열)" />
                </div>
              </Card>
            ))}
            {!terms.length && <Note tone="info">후보가 없습니다 — 표 설명이 거의 없으면 문서를 함께 넣어 다시 만들어 보세요.</Note>}
          </div>
        )}
        {step === 4 && (
          <div className="stack">
            <label className="row nowrap small"><input type="checkbox" checked={toPages} onChange={(e) => setToPages(e.target.checked)} />업무 용어 페이지로 게시 — 용어마다 공식 정의 · 관련 표 링크</label>
            <label className="row nowrap small"><input type="checkbox" checked={toComments} onChange={(e) => setToComments(e.target.checked)} />관련 열의 설명에 반영 — 데이터 질문 에이전트가 바로 읽습니다</label>
            <Note tone="info">게시한 뜻은 Unity Catalog 에 남고, 이 화면에는 페이지 위치만 기록합니다. 고칠 때도 같은 페이지를 고칩니다.</Note>
            {toPages && <Note tone="warn">게시한 업무 용어 페이지는 이 작업 공간의 모든 사람에게 보입니다 (페이지마다 열람 권한을 둘 수 없음). 대외비 뜻은 열 설명으로만 반영하세요.</Note>}
            <Details rows={[['게시 대상', [toPages && 'Unity Catalog Pages', toComments && '열 설명(COMMENT) · 태그'].filter(Boolean).join(' · ')], ['표', picked.map((t) => t.name).join(', ')]]} />
            {publish.error && <ErrorState error={publish.error} />}
            {handoffs.map((h, i) => <HandoffCard key={i} h={h} />)}
          </div>
        )}
      </Wizard>
    </div>
  )
}
