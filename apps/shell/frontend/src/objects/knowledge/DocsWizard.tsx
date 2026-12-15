// 문서 연결 마법사 (spec 5.12 — 6단계): 문서 고르기(볼륨 탐색 · 내 PC · 드라이브) + 내용 미리보기 → 읽는 방식 →
// 조각 나누기 → 볼 수 있는 사람 → 검색 방식 → 확인 · 만들기. 빈 상태로 시작 (미리 골라 두는 값 없음).
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, Details, ErrorState, Field, JobProgress, Kpi, Loading, Note, PageHead, Toggle, toast } from '../../shared/kit'
import { useProject } from '../../shared/store'
import { ProjectSelect, Wizard, blockName, fmtBytes } from './common'
import { EngineChooser, type EnginePick } from './EngineChooser'

const STEPS = ['문서 고르기', '읽는 방식', '조각 나누기', '볼 수 있는 사람', '검색 방식', '확인 · 만들기']
const SOURCES: [string, string][] = [['volume', 'Databricks 볼륨'], ['upload', '내 PC 에서 올리기'], ['drive', 'Google Drive · SharePoint · OneDrive · Confluence']]
const CHUNKING: [string, string, string][] = [
  ['semantic', '의미 단위 (권장)', '제목 · 절 · 표를 경계로 나누고 문서 제목 · 절 이름을 덧붙입니다'],
  ['fixed_512', '고정 512자', '비교 실험용'], ['fixed_1024', '고정 1024자', '긴 문단이 많은 문서'],
]

export function DocsWizard() {
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const store = useProject()
  const [project, setProject] = useState(sp.get('project') || store.key || '')
  const [step, setStep] = useState(0)
  const [srcKind, setSrcKind] = useState(sp.get('source') ? 'volume' : '')
  const [source, setSource] = useState(sp.get('source') || '')
  const [figures, setFigures] = useState(false)
  const [pages, setPages] = useState(false)
  const [chunking, setChunking] = useState('')
  const [meta, setMeta] = useState<{ name: string; description: string }[]>([])
  const [extraGroups, setExtraGroups] = useState('')
  const [folderGroups, setFolderGroups] = useState<Record<string, string>>({})
  const [rerank, setRerank] = useState(false)
  const [engine, setEngine] = useState<EnginePick | null>(null)
  const [cron, setCron] = useState('0 0 3 * * ?')
  const [evalN, setEvalN] = useState(30)
  const [display, setDisplay] = useState('')
  const [created, setCreated] = useState<{ id: string; job_run: string } | null>(null)
  const create = useMutation({
    mutationFn: async () => {
      const r = await api<any>('/api/data/documents', { method: 'POST', json: {
        project, name: blockName(display, 'docs'), display_name: display, source, parse_figures: figures, page_images: pages, chunking: chunking || 'semantic',
        meta_fields: meta.filter((m) => m.name.trim()), schedule: cron || null,
        folder_groups: Object.fromEntries(Object.entries(folderGroups).filter(([, v]) => v.trim()).map(([k, v]) => [k, v.split(',').map((s) => s.trim()).filter(Boolean)])),
        extra_groups: extraGroups.split(',').map((s) => s.trim()).filter(Boolean), evalset_n: evalN, engine: engine?.engine || null } })
      if (rerank) await api(`/api/data/documents/${r.connection.id}/retrieval`, { method: 'PUT', json: { retrieval: { mode: 'hybrid', rerank: true } } }).catch(() => null)
      return r
    },
    onSuccess: (r) => setCreated({ id: r.connection.id, job_run: r.job_run }),
  })
  const canNext = [!!project && !!source, true, !!chunking, true, true, display.trim().length >= 2][step]
  return (
    <div className="page wide">
      <PageHead crumb={[['데이터 · 지식', '/knowledge'], ['새 연결', '/knowledge/new'], ['문서']]} title="문서 연결" actions={<ProjectSelect value={project} onChange={setProject} />} />
      {!project && <Note tone="info">먼저 오른쪽 위에서 과제를 고르세요. 문서는 그 과제의 저장 공간 · 권한으로 다룹니다.</Note>}
      <Wizard steps={STEPS} at={step} onPick={setStep} onPrev={step > 0 ? () => setStep(step - 1) : undefined} canNext={canNext}
        onNext={step < 5 ? () => setStep(step + 1) : () => create.mutate()} nextLabel={step === 5 ? '수집 시작' : '다음'} busy={create.isPending}
        footer={created ? <Button variant="primary" onClick={() => nav(`/knowledge/${created.id}/overview`)}>연결 보기</Button> : undefined}>
        {step === 0 && (
          <div className="stack">
            <div className="chips">{SOURCES.map(([k, l]) => <Chip key={k} size="sm" on={srcKind === k} onClick={() => setSrcKind(k)}>{l}</Chip>)}</div>
            {!srcKind && <div className="small muted">문서가 있는 곳을 고르세요.</div>}
            {srcKind === 'volume' && <VolumeBrowser project={project} value={source} onPick={setSource} />}
            {srcKind === 'upload' && <Upload project={project} onDone={setSource} />}
            {srcKind === 'drive' && (
              <Note tone="info" actions={<Button size="sm" onClick={() => nav('/knowledge/new/external')}>외부 원천에서 연결</Button>}>
                드라이브 · 위키 문서는 외부 원천으로 먼저 연결합니다(계정 연결 → 폴더 · 공간 고르기 → 주기적으로 복사). 복사가 끝나면 그 문서를 여기서 고를 수 있습니다.
              </Note>
            )}
            {source && <FolderPreview project={project} path={source} />}
          </div>
        )}
        {step === 1 && (
          <div className="stack">
            <label className="row nowrap small"><Toggle on={figures} onChange={setFigures} label="그림 · 표 설명" />그림 · 표 설명 만들기 — 그림 속 내용도 찾게 됩니다 (처리 비용이 늘어남)</label>
            <label className="row nowrap small"><Toggle on={pages} onChange={setPages} label="페이지 이미지" />페이지 이미지 저장 — 답에 원본 페이지를 함께 보여 줄 때</label>
            <div className="xsmall muted">PDF · 워드 · 파워포인트 · 그림, 문서당 500쪽 · 100MB 까지. 한글(HWP)은 PDF 로 바꿔 올리세요.</div>
          </div>
        )}
        {step === 2 && (
          <div className="stack">
            {CHUNKING.map(([k, l, h]) => (
              <label key={k} className="row nowrap small" style={{ alignItems: 'flex-start' }}><input type="radio" name="chunk" checked={chunking === k} onChange={() => setChunking(k)} />
                <span><b>{l}</b><div className="xsmall muted">{h}</div></span></label>
            ))}
            <Field label="조각마다 뽑을 정보 (선택)" hint="검색 필터로 쓸 수 있습니다. 문서 코드 · 제목은 항상 뽑습니다">
              {meta.map((m, i) => (
                <div key={i} className="row nowrap mb8">
                  <input className="input" style={{ width: 180 }} value={m.name} onChange={(e) => setMeta(meta.map((x, j) => (j === i ? { ...x, name: e.target.value.replace(/[^a-z0-9_]/g, '') } : x)))} placeholder="영문 이름 (예: line)" />
                  <input className="input" value={m.description} onChange={(e) => setMeta(meta.map((x, j) => (j === i ? { ...x, description: e.target.value } : x)))} placeholder="설명 (예: 생산 라인 번호)" />
                  <Button size="sm" variant="ghost" onClick={() => setMeta(meta.filter((_, j) => j !== i))}>빼기</Button>
                </div>
              ))}
              <Button size="sm" onClick={() => setMeta([...meta, { name: '', description: '' }])}>정보 더하기</Button>
            </Field>
          </div>
        )}
        {step === 3 && (
          <div className="stack">
            <Note tone="info">문서마다 볼 수 있는 그룹을 저장하고, 질문한 사람의 그룹으로 걸러 찾습니다. 끌 수 없고 에이전트가 바꿀 수 없습니다.</Note>
            <div className="small">모든 문서 기본: <b>과제 사용자 그룹</b></div>
            <Field label="기본에 더할 그룹 (쉼표로)"><input className="input" value={extraGroups} onChange={(e) => setExtraGroups(e.target.value)} placeholder="예: 품질팀" /></Field>
            <SubfolderGroups path={source} value={folderGroups} onChange={setFolderGroups} />
            <Details rows={[['기본 그룹', `agt-${project}-users`]]} />
          </div>
        )}
        {step === 4 && (
          <div className="stack">
            <EngineChooser project={project} value={engine} onChange={setEngine} />
            <Card flat><div className="small"><b>하이브리드 검색</b> — 뜻이 비슷한 문장과 같은 낱말을 함께 찾습니다 (기본). HR-WK-010 같은 문서 코드는 정확히 맞는 문서를 먼저 보여 줍니다.</div></Card>
            <label className="row nowrap small" title={engine?.locks?.rerank || ''}><Toggle on={rerank && !engine?.locks?.rerank} disabled={!!engine?.locks?.rerank} onChange={setRerank} label="리랭커" />리랭커 — 찾은 결과를 질문과 다시 비교해 순서를 정함 (약 0.5초 더 걸림){engine?.locks?.rerank && <span className="xsmall muted"> · 이 엔진에서는 못 씀: {engine.locks.rerank}</span>}</label>
            <div className="xsmall muted">만든 뒤 설정 탭에서 여러 조합을 평가 질문으로 비교해 고를 수 있습니다.</div>
          </div>
        )}
        {step === 5 && (
          <div className="stack">
            <Field label="연결 이름"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="예: 설비 보전 매뉴얼" /></Field>
            <div className="grid g2">
              <Field label="갱신">
                <select className="select" value={cron} onChange={(e) => setCron(e.target.value)}>
                  <option value="0 0 3 * * ?">매일 새벽 3시 (바뀐 파일만)</option><option value="0 0 * * * ?">매시 정각</option><option value="">수동으로만</option>
                </select>
              </Field>
              <Field label="평가 질문 자동 만들기"><input className="input" type="number" min={0} max={100} value={evalN} onChange={(e) => setEvalN(+e.target.value)} /></Field>
            </div>
            <Card flat>
              <div className="small">문서 {source.split('/').pop()} · 읽기 {figures ? '그림 설명 포함' : '글 · 표'} · 조각 {CHUNKING.find((c) => c[0] === chunking)?.[1]} · 검색 하이브리드{rerank ? ' + 리랭커' : ''}</div>
              <div className="xsmall muted mt8">첫 수집 · 색인은 약 25분 걸립니다 (문서 수에 따라 다름). 끝나면 알림으로 알려 드립니다.</div>
            </Card>
            {create.error && <ErrorState error={create.error} />}
            {created && <JobProgress jobRunId={created.job_run} label="문서 수집 (읽기 · 조각 · 권한 · 색인 · 평가 질문)" hint="첫 색인은 약 25분 걸립니다. 이 화면을 떠나도 계속됩니다."
              onDone={(j) => { if (j.state === 'succeeded') { toast('문서 연결을 만들었습니다'); nav(`/knowledge/${created.id}/overview`) } }} />}
            <Details rows={[['원천 경로', source], ['연결 이름(영문)', blockName(display, 'docs')]]} />
          </div>
        )}
      </Wizard>
    </div>
  )
}

/** Catalog → schema → volume → folder. Default: the project's own catalog · schema. */
function VolumeBrowser({ project, value, onPick }: { project: string; value: string; onPick: (p: string) => void }) {
  const [path, setPath] = useState('')
  const vols = useQuery({ queryKey: ['data', 'vol', project], enabled: !!project && !path, queryFn: () => api<any>(`/api/catalog/volumes?project=${project}`) })
  const files = useQuery({ queryKey: ['catalog', 'files', path], enabled: !!path, queryFn: () => api<any>(`/api/catalog/files?path=${encodeURIComponent(path)}&size=200`) })
  const items = path ? files.data?.items || [] : (vols.data?.items || [])
  const up = () => { const p = path.split('/').slice(0, -1).join('/'); setPath(p.split('/').length >= 5 ? p : '') }
  return (
    <Card flat>
      <div className="row nowrap mb8">
        <Button size="xs" variant="ghost" disabled={!path} onClick={up}>위로</Button>
        <span className="small strong ellipsis grow">{path || '과제 저장 공간'}</span>
        {path && path.split('/').length >= 5 && <Button size="sm" variant={value === path ? 'secondary' : 'primary'} onClick={() => onPick(path)}>{value === path ? '고름' : '이 폴더 쓰기'}</Button>}
      </div>
      {(vols.isLoading || files.isLoading) && <Loading rows={3} />}
      {(vols.error || files.error) && <ErrorState error={vols.error || files.error} compact />}
      <div className="stack tight" style={{ maxHeight: 280, overflow: 'auto' }}>
        {items.map((f: any) => (
          <div key={f.path} className="between" style={{ padding: '6px 4px', borderBottom: '1px solid var(--c-line-soft)' }}>
            {f.is_dir || !path ? <button type="button" className="link" onClick={() => setPath(f.path.replace(/\/$/, ''))}>{f.name}</button>
              : <span className="small">{f.name}</span>}
            <span className="xsmall muted">{f.is_dir || !path ? '폴더' : fmtBytes(f.size)}</span>
          </div>
        ))}
        {path && files.data && !items.length && <span className="small muted">빈 폴더입니다.</span>}
      </div>
    </Card>
  )
}

function Upload({ project, onDone }: { project: string; onDone: (p: string) => void }) {
  const [folder, setFolder] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)
  async function go(fl: FileList | null) {
    if (!fl?.length || !folder.trim()) return
    setBusy(true); setErr(null)
    try {
      const fd = new FormData()
      fd.set('project', project); fd.set('folder', folder.trim())
      Array.from(fl).forEach((f) => fd.append('files', f))
      const r = await fetch('/api/data/sources/upload', { method: 'POST', body: fd, credentials: 'same-origin' })
      const body = await r.json()
      if (!r.ok) throw new Error(body.detail || body.title)
      onDone(body.folder); toast(`${fl.length}개 파일을 올렸습니다`)
    } catch (e) { setErr(e) } finally { setBusy(false) }
  }
  return (
    <Card flat>
      <Field label="올릴 폴더 이름" hint="과제 저장 공간의 문서 폴더 아래에 만듭니다"><input className="input" value={folder} onChange={(e) => setFolder(e.target.value.replace(/[^A-Za-z0-9_-]/g, ''))} placeholder="예: maintenance_manuals" /></Field>
      <input type="file" multiple accept=".pdf,.doc,.docx,.ppt,.pptx,.png,.jpg,.jpeg" disabled={!project || !folder.trim() || busy} onChange={(e) => go(e.target.files)} aria-label="파일 올리기" />
      {busy && <div className="small muted mt8">올리는 중…</div>}
      {!!err && <ErrorState error={err} compact />}
    </Card>
  )
}

/** 내용 미리보기: counts from the listing + 3 samples read by ai_parse_document → topics · language · personal data hints. */
function FolderPreview({ project, path }: { project: string; path: string }) {
  const pv = useMutation({ mutationFn: () => api<any>('/api/catalog/docs/preview', { method: 'POST', json: { path, project, samples: 3 } }) })
  const d = pv.data
  return (
    <Card>
      <div className="between"><b className="strong">{path.split('/').pop()} — 무엇이 들어 있나</b>
        <Button size="sm" disabled={pv.isPending || !project} onClick={() => pv.mutate()}>{pv.isPending ? '읽는 중… (30초~2분)' : d ? '다시 보기' : '내용 미리보기'}</Button></div>
      {!d && !pv.isPending && <div className="small muted mt8">문서 수 · 종류 · 크기를 세고, 표본 3개를 읽어 주제와 개인정보 의심을 알려 드립니다.</div>}
      {pv.isPending && <Loading rows={3} />}
      {pv.error && <ErrorState error={pv.error} />}
      {d && (
        <div className="stack mt12">
          <div className="grid g4">
            <Kpi k="문서" v={`${d.stats.files}건`} d={fmtBytes(d.stats.bytes)} />
            <Kpi k="종류" v={Object.keys(d.stats.kinds).length} d={Object.entries(d.stats.kinds).map(([k, v]) => `${k} ${v}`).join(' · ')} />
            <Kpi k="중복 의심" v={`${d.stats.duplicates}건`} d="이름 · 크기가 같음" />
            <Kpi k="오래된 문서" v={`${d.stats.old}건`} d="2년 넘게 안 바뀜" />
          </div>
          {d.summary?.summary && <div className="small"><b>주제</b> — {(d.summary.topics || []).join(' · ')}<div className="muted mt8">{d.summary.summary}</div></div>}
          <div className="row">
            {d.summary?.language && <Badge tone="outline">주 언어 {d.summary.language}</Badge>}
            {d.scan_ratio != null && <Badge tone={d.scan_ratio > 0.3 ? 'warn' : 'outline'}>스캔본 {Math.round(d.scan_ratio * 100)}%</Badge>}
            {d.stats.unreadable > 0 && <Badge tone="warn">바로 못 읽는 형식 {d.stats.unreadable}건</Badge>}
          </div>
          {!!d.summary?.pii?.length && <Note tone="warn">개인정보로 보이는 내용: {d.summary.pii.join(', ')} — 볼 수 있는 사람을 좁히거나 가리기 스킬을 붙이세요.</Note>}
          <Details title="표본 문서" open={false}>
            {d.samples.map((s: any) => <div key={s.path} className="mb8"><b>{s.name}</b>{s.pages ? ` · ${s.pages}쪽` : ''}{s.error ? ` — 읽지 못함` : ''}<div className="muted">{s.excerpt}</div></div>)}
          </Details>
        </div>
      )}
    </Card>
  )
}

function SubfolderGroups({ path, value, onChange }: { path: string; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const files = useQuery({ queryKey: ['catalog', 'files', path], enabled: !!path, queryFn: () => api<any>(`/api/catalog/files?path=${encodeURIComponent(path)}&size=200`) })
  const dirs = (files.data?.items || []).filter((f: any) => f.is_dir)
  if (!dirs.length) return null
  return (
    <Field label="폴더별로 다르게 (선택)" hint="적은 폴더는 기본 대신 이 그룹만 봅니다 — 쉼표로 여러 그룹">
      {dirs.map((d: any) => (
        <div key={d.name} className="row nowrap mb8"><span className="small" style={{ width: 160 }}>{d.name}</span>
          <input className="input" value={value[d.name] || ''} onChange={(e) => onChange({ ...value, [d.name]: e.target.value })} placeholder="비우면 기본 그룹" /></div>
      ))}
    </Field>
  )
}
