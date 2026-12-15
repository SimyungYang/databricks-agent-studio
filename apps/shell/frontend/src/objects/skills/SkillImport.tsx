// 스킬 가져오기 (목업 SkillImport · T190E2) — 가져올 곳 → 고르기 → 검사('가져온 스킬 검사' 규칙) → 과제 스킬로 올리기.
// API: POST /api/skills/import/{scan,check,commit}. 올린 뒤 수명 단계(호출 시험 → 인증 → 게시)는 기존 그대로.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Crumb, Details, ErrorState, Field, Icon, Note, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { RISK_LABEL, RISK_TONE, type Risk } from './logic'
import {
  IMPORT_SOURCES, IMPORT_STEPS, VERDICT_TONE, gitUrlOk, importStep, stripDataUrl, uploadable, type ImportCheck,
} from './e2logic'
import '../connections/e.css'

interface Found { scan_id: string; label: string; total: number; notes: string[]; items: { dir: string; name: string; description: string; files_n: number; tools: string[]; skipped: string[] }[] }

export function SkillImport() {
  const nav = useNavigate()
  const qc = useQueryClient()
  const [sp] = useSearchParams()
  const me = useMe()
  const pjs = (me.data?.projects || []).filter((p: any) => p.status === 'active' && (me.data?.is_admin || ['owner', 'builder'].includes(p.role || '')))
  const [src, setSrc] = useState('git')
  const [url, setUrl] = useState('')
  const [branch, setBranch] = useState('main')
  const [path, setPath] = useState('')
  const [md, setMd] = useState('')
  const [zip, setZip] = useState<{ name: string; b64: string } | null>(null)
  const [ws, setWs] = useState('')
  const [found, setFound] = useState<Found | null>(null)
  const [pick, setPick] = useState<string[]>([])
  const [checks, setChecks] = useState<ImportCheck[] | null>(null)
  const [over, setOver] = useState<string[]>([])
  const [pj, setPj] = useState(sp.get('project') || '')
  const [done, setDone] = useState<any[] | null>(null)
  const project = pj || pjs[0]?.key || ''
  const reset = () => { setFound(null); setChecks(null); setDone(null); setPick([]); setOver([]) }
  const scan = useMutation({
    mutationFn: () => api<Found>('/api/skills/import/scan', { method: 'POST', json: src === 'git' ? { source: 'git', url, branch, path }
      : src === 'zip' ? { source: 'zip', zip_b64: zip?.b64, filename: zip?.name } : src === 'md' ? { source: 'md', ...(md.trim().startsWith('https://') ? { url: md.trim() } : { md }) }
        : { source: 'workspace', path: ws } }),
    onSuccess: (r) => { reset(); setFound(r); setPick(r.items.map((i) => i.dir)); toast(`SKILL.md 폴더 ${r.total}개를 찾았습니다`) },
  })
  const check = useMutation({
    mutationFn: () => api<{ items: ImportCheck[]; counts: Record<string, number> }>('/api/skills/import/check', { method: 'POST', json: { scan_id: found?.scan_id, dirs: pick, project_key: project } }),
    onSuccess: (r) => { setChecks(r.items); setPick((p) => p.filter((d) => r.items.find((c) => c.dir === d)?.verdict !== 'blocked')); toast('검사를 끝냈습니다 — 형식 · 위험 도구 · 비밀 값 · 외부 주소 · 겹침') },
  })
  const ok = checks ? uploadable(checks, pick, over) : []
  const commit = useMutation({
    mutationFn: () => api<{ items: any[]; done: number }>('/api/skills/import/commit', { method: 'POST', json: { scan_id: found?.scan_id, dirs: ok.map((c) => c.dir), project_key: project, overwrite: over } }),
    onSuccess: (r) => { setDone(r.items); qc.invalidateQueries({ queryKey: ['skills'] }); toast(`스킬 ${r.done}개를 과제 스킬 초안으로 올렸습니다`) },
  })
  const step = importStep(!!found, !!checks, !!done)
  const canScan = src === 'git' ? gitUrlOk(url) : src === 'zip' ? !!zip : src === 'md' ? md.trim().length > 10 : ws.trim().startsWith('/')
  const onFile = (f: File | undefined) => {
    if (!f) return
    if (f.size > 30 * 1024 * 1024) { toast('30MB 를 넘습니다 — 필요한 폴더만 zip 으로'); return }
    const r = new FileReader()
    r.onload = () => setZip({ name: f.name, b64: stripDataUrl(String(r.result || '')) })
    r.readAsDataURL(f)
  }
  return (
    <div className="page wide">
      <Crumb items={[['스킬', '/skills'], ['스킬 가져오기']]} />
      <div className="page-head"><div><h1 className="page-title">스킬 가져오기</h1>
        <div className="sub">SKILL.md 폴더를 찾아 검사한 뒤 과제 스킬로 올립니다 — 공개 Agent Skills 형식 그대로</div></div></div>
      <div className="row mb12" style={{ gap: 6 }}>{IMPORT_STEPS.map((t, i) => <Badge key={t} tone={step === i + 1 ? 'ok' : step > i + 1 ? 'neutral' : 'outline'}>{i + 1}. {t}</Badge>)}</div>
      <Card>
        <h3 style={{ marginTop: 0 }}>1. 가져올 곳</h3>
        <div className="grid g4" style={{ gap: 8 }}>{IMPORT_SOURCES.map(([k, t, d]) => (
          <button key={k} type="button" className={`card kind-card${src === k ? ' on' : ''}`} disabled={!!done} onClick={() => { setSrc(k); reset() }}>
            <span className="kt">{t}</span><span className="kd">{d}</span></button>))}</div>
        {src === 'git' && <div className="grid mt12" style={{ gridTemplateColumns: '1fr 140px 200px', gap: 10 }}>
          <Field label="저장소 주소"><input className="input mono" aria-label="저장소 주소" value={url} onChange={(e) => setUrl(e.target.value.trim())} placeholder="https://github.com/<소유자>/<저장소>" /></Field>
          <Field label="가지"><input className="input mono" aria-label="가지" value={branch} onChange={(e) => setBranch(e.target.value)} /></Field>
          <Field label="찾을 폴더 (선택)"><input className="input mono" aria-label="찾을 폴더" value={path} onChange={(e) => setPath(e.target.value)} placeholder="skills/" /></Field></div>}
        {src === 'zip' && <label className="card pad mt12 row" style={{ border: '1.5px dashed var(--c-line-strong)', cursor: 'pointer', gap: 10 }}>
          <input type="file" accept=".zip,application/zip" aria-label="zip 파일" style={{ display: 'none' }} onChange={(e) => onFile(e.target.files?.[0])} />
          <Icon name="upload" size={18} /><span className="small">{zip ? `${zip.name} — 다른 파일을 고르려면 누르기` : 'zip 파일을 눌러서 고르기 — 안의 SKILL.md 폴더를 모두 찾습니다'}</span></label>}
        {src === 'md' && <Field label="SKILL.md 내용 또는 주소" hint="--- 머리말(name · description)로 시작하는 글 · 또는 https:// 주소 하나">
          <textarea className="textarea mono" rows={8} aria-label="SKILL.md 내용" value={md} onChange={(e) => setMd(e.target.value)} placeholder={'---\nname: my-skill\ndescription: 언제 쓰는지 …\n---\n1. …'} /></Field>}
        {src === 'workspace' && <Field label="워크스페이스 폴더" hint="내 권한으로 읽습니다 — 사내 Git 저장소는 Databricks Git 폴더로 받은 뒤 그 경로">
          <input className="input mono" aria-label="워크스페이스 폴더" value={ws} onChange={(e) => setWs(e.target.value.trim())} placeholder={`/Workspace/Users/${me.data?.email || '<나>'}/skills`} /></Field>}
        <div className="row mt12"><Button variant="primary" icon="search" disabled={!canScan || scan.isPending || !!done} onClick={() => scan.mutate()}>
          {scan.isPending ? '찾는 중…' : found ? '다시 찾기' : 'SKILL.md 찾기'}</Button>
          <span className="small muted">이름 · 설명 · 딸린 파일만 읽고 아직 아무것도 올리지 않습니다 — 스크립트는 실행하지 않음</span></div>
        {scan.error && <ErrorState error={scan.error} compact />}
      </Card>

      {found && <Card className="mt12">
        <div className="between"><h3 style={{ margin: 0 }}>2. 고르기 · 3. 검사 <span className="muted" style={{ fontWeight: 400, fontSize: 13 }}>{found.label} · 찾은 {found.total}개 · 고른 {pick.length}개</span></h3>
          {!checks && <Button variant="primary" disabled={!pick.length || check.isPending} onClick={() => check.mutate()}>{check.isPending ? '검사하는 중…' : `고른 ${pick.length}개 검사`}</Button>}</div>
        {found.notes.map((n) => <Note key={n} tone="info">{n}</Note>)}
        <table className="tbl mt8"><thead><tr><th style={{ width: 36 }} /><th>폴더 · 이름</th><th>하는 일</th>{checks ? <><th>형식</th><th>위험 도구</th><th>비밀 값</th><th>겹침</th><th>판정</th></> : <th>쓰는 도구</th>}</tr></thead>
          <tbody>{found.items.map((s) => {
            const c = checks?.find((x) => x.dir === s.dir)
            const on = pick.includes(s.dir)
            return (
              <tr key={s.dir}>
                <td><input type="checkbox" aria-label={`${s.name} 고르기`} checked={on} disabled={!!done || (!!c && c.verdict === 'blocked')}
                  onChange={() => setPick(on ? pick.filter((x) => x !== s.dir) : [...pick, s.dir])} /></td>
                <td><div className="name mono">{c?.name || s.name}</div><div className="desc mono">{s.dir} · 파일 {s.files_n}개</div></td>
                <td className="small" style={{ maxWidth: 320 }}>{c?.description || s.description || '—'}</td>
                {!c ? <td className="small mono">{s.tools.join(' ') || '없음'}</td> : <>
                  <td className="small">{c.fixes.length ? c.fixes.map((f) => <div key={f}>{f}</div>) : c.errors.length && !c.secrets.length ? c.errors[0] : '맞음'}</td>
                  <td className="small">{c.risk === 'read' ? <span className="muted">없음</span> : <><Badge tone={RISK_TONE[c.risk as Risk]}>{RISK_LABEL[c.risk as Risk]}</Badge> 승인 필요
                    <div className="xsmall muted">{c.tools.filter((t) => t.risk !== 'read').map((t) => t.name).join(' · ')}</div></>}</td>
                  <td className="small">{c.secrets.length ? <span style={{ color: 'var(--c-err)' }}>{c.secrets[0]}{c.secrets.length > 1 ? ` 외 ${c.secrets.length - 1}` : ''}</span> : '없음'}</td>
                  <td className="small">{c.dupe ? c.dupe.text : c.name_taken ? <>같은 이름이 과제에 있음
                    <label className="row xsmall mt4" style={{ gap: 4 }}><input type="checkbox" checked={over.includes(c.dir)} disabled={!!done}
                      onChange={() => setOver(over.includes(c.dir) ? over.filter((x) => x !== c.dir) : [...over, c.dir])} />초안 덮어쓰기</label></> : '없음'}</td>
                  <td><Badge tone={VERDICT_TONE[c.verdict]}>{c.verdict_label}</Badge></td></>}
              </tr>)
          })}</tbody></table>
        {checks?.some((c) => c.secrets.length || c.risk !== 'read') && <Note tone="warn">비밀 값이 든 스킬은 올리지 않습니다 — 원본에서 값을 지우고 연결 · 시크릿으로 옮긴 뒤 다시 가져오세요. 쓰기 · 외부 전송 도구는 부를 때 확인 카드, 공개 · 게시 때 과제 오너 승인</Note>}
        {checks?.some((c) => c.urls.length || c.warnings.length) && <Details title="외부 주소 · 확인할 것" rows={checks.filter((c) => c.urls.length || c.warnings.length)
          .map((c) => [c.name, [...c.warnings, ...(c.urls.length ? [`외부 주소 ${c.urls.length}개: ${c.urls.slice(0, 3).join(' · ')}`] : [])].join(' / ')] as [string, string])} />}
        {check.error && <ErrorState error={check.error} compact />}
      </Card>}

      {checks && <Card className="mt12">
        <h3 style={{ marginTop: 0 }}>4. 올리기 — 과제 스킬</h3>
        <Field label="과제" hint="과제 스키마에 초안 · 버전으로 올립니다 — 과제 구성원이 고르고 씁니다 (게시하면 Unity Catalog 스킬)">
          <select className="select" style={{ width: 280 }} aria-label="올릴 과제" value={project} disabled={!!done} onChange={(e) => { setPj(e.target.value); setChecks(null) }}>
            {!pjs.length && <option value="">만드는 사람 이상인 과제가 없습니다</option>}
            {pjs.map((p: any) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>
        {!done ? <div className="row mt12"><Button variant="primary" disabled={!ok.length || !project || commit.isPending} onClick={() => commit.mutate()}>{commit.isPending ? '올리는 중…' : `${ok.length}개 올리기`}</Button>
          <span className="small muted">같은 이름은 '초안 덮어쓰기' 를 골라야 올립니다 — 게시본은 그대로, 원본 저장소가 이력</span></div> : <>
          <Note tone="ok">{done.filter((d) => ['created', 'overwritten'].includes(d.status)).length}개를 올렸습니다 — 바로 시험 · 호출 시험 → 인증 → 게시하면 에이전트에 붙일 수 있습니다</Note>
          <table className="tbl mt8"><thead><tr><th>스킬</th><th>결과</th><th>위험도</th><th style={{ width: 280 }} /></tr></thead><tbody>{done.map((d) => (
            <tr key={d.dir}><td className="name mono">{d.name}</td>
              <td className="small">{d.status === 'created' ? `만듦 · 버전 ${d.version}` : d.status === 'overwritten' ? `초안 덮어씀 · 버전 ${d.version}` : d.reason}</td>
              <td><Badge tone={RISK_TONE[d.risk as Risk]}>{RISK_LABEL[d.risk as Risk]}</Badge></td>
              <td>{d.skill_id && <span className="row" style={{ gap: 4, justifyContent: 'flex-end' }}>
                <Button size="xs" onClick={() => nav(d.href)}>열기</Button><Button size="xs" variant="primary" onClick={() => nav(d.try_href)}>바로 시험</Button>
                <Button size="xs" onClick={() => nav(d.test_href)}>호출 시험</Button></span>}</td></tr>))}</tbody></table>
          <div className="row mt12"><Button onClick={reset}>더 가져오기</Button><Button variant="primary" onClick={() => nav('/skills')}>스킬 목록으로</Button></div></>}
        {commit.error && <ErrorState error={commit.error} compact />}
        <Details rows={[['검사 규칙', '표준 스킬 "가져온 스킬 검사" — 형식 · 위험 도구 · 비밀 값 · 외부 주소 · 겹치는 스킬'],
          ['형식', '공개 Agent Skills 형식 — 이름 = 폴더 이름(영어 소문자 · 숫자 · -), 설명 1,024바이트 이하, 딸린 파일 20개 이하'],
          ['올리는 순서', '과제 스킬 초안 → 버전 확정 → (호출 시험 · 인증) → 게시 Job 이 Unity Catalog 스킬로'],
          ['권한', '과제 만드는 사람 이상 · 가져온 내용은 글로만 읽고 실행하지 않음']]} />
      </Card>}
    </div>
  )
}
