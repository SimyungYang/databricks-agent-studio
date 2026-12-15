// 표 · 지표 연결 마법사 (spec 5.12): 표 고르기(UC 탐색기) → 확인 → 지시문 · 예제(AI 초안) → 이름 · 권한 → 만들기.
// 결과 = 데이터 질문 에이전트(Genie Agent) 블록. 기존 데이터 질문 에이전트를 가져오는 길도 있습니다.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Button, Card, Chip, Details, ErrorState, Field, JobProgress, Note, PageHead, toast } from '../../shared/kit'
import { useProject } from '../../shared/store'
import { CatalogPicker, type TableRef } from './CatalogPicker'
import { ProjectSelect, Wizard, blockName } from './common'

const STEPS = ['표 고르기', '확인', '지시문 · 예제', '이름 · 권한', '만들기']

export function TableWizard() {
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const store = useProject()
  const [mode, setMode] = useState<'new' | 'import'>(sp.get('import') ? 'import' : 'new')
  const [project, setProject] = useState(sp.get('project') || store.key || '')
  const [step, setStep] = useState(0)
  // 카탈로그 · 찾기 탭의 "이 표로 지식 만들기" → ?tables=c.s.t,…&mvs=c.s.mv,…
  const [picked, setPicked] = useState<TableRef[]>(() => [
    ...(sp.get('tables') || '').split(',').filter(Boolean).map((name) => ({ name, kind: 'table' })),
    ...(sp.get('mvs') || '').split(',').filter(Boolean).map((name) => ({ name, kind: 'metric_view' }))])
  const [draft, setDraft] = useState<any>(null)
  const [display, setDisplay] = useState('')
  const [created, setCreated] = useState<{ id: string; job_run: string } | null>(null)
  const terms = useQuery({ queryKey: ['data', 'connections', 'terms', project], enabled: !!project, queryFn: () => api<any>(`/api/data/connections?project=${project}&kind=terms`) })
  const termsBlock = terms.data?.items?.[0]?.id
  const mkDraft = useMutation({
    mutationFn: () => api<any>('/api/data/genie/draft', { method: 'POST', json: { project, tables: picked.map((t) => t.name), terms_block: termsBlock } }),
    onSuccess: (r) => setDraft(r.draft),
  })
  const create = useMutation({
    mutationFn: () => api<any>('/api/data/genie', { method: 'POST', json: {
      project, name: blockName(display, 'table'), display_name: display, description: (draft.instructions || '').slice(0, 200),
      tables: picked.filter((t) => t.kind !== 'metric_view').map((t) => t.name), metric_views: picked.filter((t) => t.kind === 'metric_view').map((t) => t.name),
      ...draft, terms_block: termsBlock } }),
    onSuccess: (r) => setCreated({ id: r.connection.id, job_run: r.job_run }),
  })
  const setEx = (i: number, k: string, v: string) => setDraft({ ...draft, examples: draft.examples.map((e: any, j: number) => (j === i ? { ...e, [k]: v } : e)) })
  return (
    <div className="page wide">
      <PageHead crumb={[['데이터 · 지식', '/knowledge'], ['새 연결', '/knowledge/new'], ['정형 데이터']]} title="표 · 지표 연결"
        actions={<ProjectSelect value={project} onChange={setProject} />} />
      <div className="chips mb16"><Chip size="sm" on={mode === 'new'} onClick={() => setMode('new')}>표로 새로 만들기</Chip>
        <Chip size="sm" on={mode === 'import'} onClick={() => setMode('import')}>기존 데이터 질문 에이전트 가져오기</Chip></div>
      {!project && <Note tone="info">먼저 오른쪽 위에서 과제를 고르세요. 만든 연결은 그 과제의 에이전트가 씁니다.</Note>}
      {mode === 'import' ? <GenieImport project={project} /> : (
        <Wizard steps={STEPS} at={step} onPick={setStep} onPrev={step > 0 ? () => setStep(step - 1) : undefined}
          canNext={step === 0 ? !!project && picked.length > 0 : step === 1 ? true : step === 2 ? !!draft : step === 3 ? display.trim().length >= 2 : false}
          busy={mkDraft.isPending}
          onNext={step < 3 ? () => setStep(step + 1) : step === 3 ? () => { setStep(4); create.mutate() } : undefined}
          nextLabel={step === 3 ? '만들기' : '다음'}
          footer={step === 4 ? <Button variant="primary" disabled={!created} onClick={() => created && nav(`/knowledge/${created.id}/overview`)}>연결 보기</Button> : undefined}>
          {step === 0 && <CatalogPicker picked={picked} onChange={setPicked} project={project} />}
          {step === 1 && (
            <div className="stack">
              <div className="small">고른 표 {picked.length}개 — 질문한 사람에게 권한이 없는 표는 답에 쓰이지 않습니다.</div>
              <div className="chips">{picked.map((t) => <Chip key={t.name} size="sm">{t.name.split('.').slice(1).join('.')}</Chip>)}</div>
              {termsBlock ? <Note tone="ok">이 과제의 업무 의미(용어 · 뜻 · 같은 말)를 초안과 열 설명에 함께 씁니다.</Note>
                : <Note tone="info" actions={<Button size="sm" onClick={() => nav('/knowledge/new/terms')}>업무 의미 연결</Button>}>업무 의미를 먼저 연결하면 "불량률" 같은 사내 용어를 더 잘 알아듣습니다 (선택).</Note>}
            </div>
          )}
          {step === 2 && (
            <div className="stack">
              {!draft && (
                <Card flat>
                  <div className="small">과제 모델이 표 구조를 읽고 지시문 · 예제 SQL · 예시 질문 초안을 씁니다 (내 권한으로 표 구조 조회, 20~60초).</div>
                  <div className="row mt12">
                    <Button variant="primary" disabled={mkDraft.isPending} onClick={() => mkDraft.mutate()}>{mkDraft.isPending ? '초안 쓰는 중…' : 'AI 초안 만들기'}</Button>
                    <Button variant="ghost" onClick={() => setDraft({ instructions: '', examples: [], sample_questions: [], benchmarks: [], column_descriptions: {} })}>직접 쓰기</Button>
                  </div>
                  {mkDraft.error && <ErrorState error={mkDraft.error} />}
                </Card>
              )}
              {draft && (
                <>
                  <Field label="지시문" hint="이 데이터로 답할 때 지킬 규칙 — 용어 뜻 · 기본 기간 · 단위 등">
                    <textarea className="textarea" style={{ minHeight: 130 }} value={draft.instructions} onChange={(e) => setDraft({ ...draft, instructions: e.target.value })} />
                  </Field>
                  <div className="label">예제 SQL — 만들 때 실행해 보고 안 되는 것은 뺍니다</div>
                  {draft.examples.map((e: any, i: number) => (
                    <Card key={i} flat>
                      <div className="row nowrap"><input className="input" value={e.question} onChange={(ev) => setEx(i, 'question', ev.target.value)} placeholder="질문" />
                        <Button size="sm" variant="ghost" onClick={() => setDraft({ ...draft, examples: draft.examples.filter((_: any, j: number) => j !== i) })}>빼기</Button></div>
                      <textarea className="textarea mt8" style={{ minHeight: 70, fontFamily: 'var(--font-mono)', fontSize: 12.5 }} value={e.sql} onChange={(ev) => setEx(i, 'sql', ev.target.value)} />
                    </Card>
                  ))}
                  <Button size="sm" onClick={() => setDraft({ ...draft, examples: [...draft.examples, { question: '', sql: '' }] })}>예제 더하기</Button>
                  <Field label="예시 질문 (한 줄에 하나)">
                    <textarea className="textarea" value={(draft.sample_questions || []).join('\n')} onChange={(e) => setDraft({ ...draft, sample_questions: e.target.value.split('\n').filter(Boolean) })} />
                  </Field>
                </>
              )}
            </div>
          )}
          {step === 3 && (
            <div className="stack">
              <Field label="연결 이름" hint="목록 · 에이전트 구성에 보이는 이름">
                <input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예: 설비 가동 · 불량 데이터" />
              </Field>
              <Card flat>
                <div className="small strong">누가 쓰나</div>
                <div className="small mt8">과제 사용자 그룹 = 질문 가능 · 과제 개발자 그룹 = 편집 가능. 답은 질문한 사람의 표 권한으로 만듭니다.</div>
              </Card>
              <Details rows={[['표', picked.map((t) => t.name).join(', ')], ['연결 이름(영문)', blockName(display, 'table')]]} />
            </div>
          )}
          {step === 4 && (
            <div className="stack">
              {create.isPending && <div className="small muted">요청을 보내는 중…</div>}
              {create.error && <ErrorState error={create.error} onRetry={() => create.mutate()} />}
              {created && <JobProgress jobRunId={created.job_run} label="데이터 질문 에이전트 만들기 · 권한 · 시험 질문" hint="보통 1~3분 걸립니다. 끝나면 알림으로 알려 드립니다."
                onDone={(j) => { if (j.state === 'succeeded') { toast('정형 데이터 연결을 만들었습니다'); nav(`/knowledge/${created.id}/overview`) } }} />}
            </div>
          )}
        </Wizard>
      )}
    </div>
  )
}

function GenieImport({ project }: { project: string }) {
  const nav = useNavigate()
  const spaces = useQuery({ queryKey: ['catalog', 'genie', 'spaces'], queryFn: () => api<any>('/api/catalog/genie/spaces') })
  const imp = useMutation({
    mutationFn: (s: any) => api<any>('/api/catalog/genie/import', { method: 'POST', json: { project, space_id: s.id, display_name: s.title } }),
    onSuccess: (r) => { toast('가져왔습니다'); nav(`/knowledge/${r.connection.id}/overview`) },
  })
  return (
    <Card>
      <div className="small muted mb8">Databricks 에서 이미 만든 데이터 질문 에이전트(내가 볼 수 있는 것)를 이 과제의 연결로 가져옵니다.</div>
      {spaces.error && <ErrorState error={spaces.error} />}
      <div className="stack tight">
        {(spaces.data?.items || []).map((s: any) => (
          <div key={s.id} className="between" style={{ borderBottom: '1px solid var(--c-line-soft)', padding: '8px 0' }}>
            <div className="grow"><div className="small strong">{s.title}</div><div className="xsmall muted ellipsis">{s.description || '설명 없음'}</div></div>
            <Button size="sm" disabled={!project || imp.isPending} onClick={() => imp.mutate(s)}>가져오기</Button>
          </div>
        ))}
        {spaces.data && !spaces.data.items.length && <span className="small muted">볼 수 있는 데이터 질문 에이전트가 없습니다.</span>}
      </div>
      {imp.error && <ErrorState error={imp.error} />}
    </Card>
  )
}
