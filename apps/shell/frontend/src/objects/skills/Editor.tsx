// Skill editor (v2 kit): file list · SKILL.md body · description · risk · tools, plus the live validator panel.
// Validation reuses the skills module hook (server validator, debounced).
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Field, Icon } from '../../shared/kit'
import { useValidation } from '../../modules/skills/SkillEditor'
import type { SkillFields, SkillValidation } from '../../modules/skills/util'
import { byteLength, issuesFor, lineCount, parseList } from '../../modules/skills/util'
import { RISK_HINT, RISK_LABEL, type Risk } from './logic'

export { useValidation }
export type { SkillFields, SkillValidation }
export const EMPTY: SkillFields = { name: '', description: '', body: '', risk: 'read', requires_tools: [], files: {} }

function Issues({ v, field }: { v?: SkillValidation | null; field: string }) {
  const list = issuesFor(v, field)
  if (!list.length) return null
  return <div className="stack tight mt8">{list.map((i, n) => (
    <span key={n} className="xsmall" style={{ color: v?.errors.includes(i) ? 'var(--c-err)' : 'var(--c-warn)' }}>
      {v?.errors.includes(i) ? '오류' : '권고'} · {i.message}
    </span>
  ))}</div>
}

/** Right-side check list (형식 · 설명 · 금지 도구 · 보안 …). */
export function ValidationCard({ v, loading }: { v?: SkillValidation | null; loading?: boolean }) {
  return (
    <Card>
      <div className="between mb8"><b className="strong">검증</b>{v && <Badge tone={v.ok ? 'ok' : 'err'}>{v.ok ? '통과' : `오류 ${v.errors.length}`}</Badge>}</div>
      {!v && <div className="small muted">{loading ? '확인 중…' : '이름 · 설명 · 본문을 채우면 플랫폼 검증기가 바로 확인합니다.'}</div>}
      {v && (
        <div className="stack tight">
          {v.errors.map((e, i) => <div key={`e${i}`} className="row nowrap small"><Icon name="alert" size={14} style={{ color: 'var(--c-err)' }} />{e.message}</div>)}
          {v.warnings.map((e, i) => <div key={`w${i}`} className="row nowrap small"><Icon name="info" size={14} style={{ color: 'var(--c-warn)' }} />{e.message}</div>)}
          {v.ok && !v.warnings.length && <div className="row nowrap small"><Icon name="check" size={14} style={{ color: 'var(--c-ok)' }} />이름 규칙 · 설명 길이 · 머리말 · 줄 수 · 보안 검사 통과</div>}
        </div>
      )}
    </Card>
  )
}

/** Files on the left, the selected file on the right. SKILL.md shows description + body fields. */
export function SkillEditor({ value, onChange, nameLocked, validation, projectKey, readOnly }: {
  value: SkillFields; onChange: (f: SkillFields) => void; nameLocked?: boolean; validation?: SkillValidation | null
  projectKey?: string | null; readOnly?: boolean
}) {
  const set = (patch: Partial<SkillFields>) => onChange({ ...value, ...patch })
  const [file, setFile] = useState<string>('SKILL.md')
  const [toolsText, setToolsText] = useState(value.requires_tools.join(', '))
  useEffect(() => setToolsText(value.requires_tools.join(', ')), [value.requires_tools.join(',')]) // eslint-disable-line react-hooks/exhaustive-deps
  const tools = useQuery({ queryKey: ['tools', 'catalog', projectKey], enabled: !readOnly,
    queryFn: () => api<any>(`/api/tools/catalog${projectKey ? `?project=${projectKey}` : ''}`), staleTime: 10 * 60_000 })
  const files = Object.keys(value.files)
  const cur = file === 'SKILL.md' || !(file in value.files) ? 'SKILL.md' : file
  const addFile = () => {
    let n = files.length + 1
    while (`references/note-${n}.md` in value.files) n++
    const p = `references/note-${n}.md`
    set({ files: { ...value.files, [p]: '' } })
    setFile(p)
  }
  return (
    <div className="grid" style={{ gridTemplateColumns: '200px minmax(0, 1fr)', alignItems: 'start' }}>
      <Card>
        <div className="xsmall muted mb8">파일</div>
        <div className="subnav">
          {['SKILL.md', ...files].map((f) => (
            <button key={f} type="button" className={cur === f ? 'on' : ''} onClick={() => setFile(f)} style={{ wordBreak: 'break-all' }}>{f}</button>
          ))}
        </div>
        {!readOnly && <Button size="sm" variant="ghost" block className="mt8" onClick={addFile}>파일 추가</Button>}
      </Card>
      <Card>
        {cur === 'SKILL.md' ? (
          <>
            <div className="grid g2">
              <Field label="이름" hint={nameLocked ? '만든 뒤에는 바꿀 수 없습니다' : '소문자 · 숫자 · 하이픈, 64자 이내 — 폴더 이름이 됩니다'}>
                <input className="input" value={value.name} readOnly={nameLocked || readOnly} onChange={(e) => set({ name: e.target.value.toLowerCase() })} placeholder="예: equipment-fault-report" />
                <Issues v={validation} field="name" />
              </Field>
              <Field label="위험도" hint={RISK_HINT[value.risk as Risk]}>
                <select className="select" value={value.risk} disabled={readOnly} onChange={(e) => set({ risk: e.target.value as Risk })}>
                  {(Object.keys(RISK_LABEL) as Risk[]).map((r) => <option key={r} value={r}>{RISK_LABEL[r]}</option>)}
                </select>
                <Issues v={validation} field="risk" />
              </Field>
            </div>
            <Field label={`언제 쓰나 (설명) — ${byteLength(value.description.trim())} / 1024바이트`}
              hint="언제 쓰는지 · 무엇을 하는지 2~3문장. 끝에 '트리거 - 낱말, 낱말'을 넣으면 에이전트가 잘 부릅니다">
              <textarea className="textarea" style={{ minHeight: 70 }} readOnly={readOnly} value={value.description} onChange={(e) => set({ description: e.target.value })}
                placeholder="예: 설비 고장 보고서를 요약해 달라는 요청에 쓴다. 증상 · 원인 · 조치 · 재발 방지로 나눠 정리한다." />
              <Issues v={validation} field="description" />
            </Field>
            <Field label={`본문 (업무 요령) — ${lineCount(value.body)} / 500줄`} hint="권장 구성: 제목 · 언제 쓰나 · 절차(번호 목록) · 하지 말 것">
              <textarea className="textarea" style={{ minHeight: 320, fontFamily: 'var(--font-mono)', fontSize: 13 }} readOnly={readOnly}
                value={value.body} onChange={(e) => set({ body: e.target.value })} placeholder={'# 제목\n\n## 언제 쓰나\n- \n\n## 절차\n1. \n\n## 하지 말 것\n- '} />
              <Issues v={validation} field="body" />
            </Field>
            <Field label="쓰는 도구" hint="쉼표로 구분. 이 스킬을 붙인 에이전트가 함께 가져야 할 도구">
              <input className="input" list="skill-tool-names" readOnly={readOnly} value={toolsText} onChange={(e) => setToolsText(e.target.value)}
                onBlur={() => set({ requires_tools: parseList(toolsText) })} placeholder="예: genie_ask, run_code" />
              <datalist id="skill-tool-names">{(tools.data?.items || []).map((t: any) => <option key={t.full_name} value={t.name} />)}</datalist>
            </Field>
          </>
        ) : (
          <>
            <div className="row nowrap mb8">
              <input className="input" style={{ fontFamily: 'var(--font-mono)' }} value={cur} readOnly={readOnly} onChange={(e) => {
                const next: Record<string, string> = {}
                for (const [p, c] of Object.entries(value.files)) next[p === cur ? e.target.value : p] = c
                set({ files: next }); setFile(e.target.value)
              }} aria-label="파일 경로" />
              {!readOnly && <Button size="sm" variant="ghost" onClick={() => { const n = { ...value.files }; delete n[cur]; set({ files: n }); setFile('SKILL.md') }}>삭제</Button>}
            </div>
            <textarea className="textarea" style={{ minHeight: 360, fontFamily: 'var(--font-mono)', fontSize: 13 }} readOnly={readOnly}
              value={value.files[cur] || ''} onChange={(e) => set({ files: { ...value.files, [cur]: e.target.value } })}
              placeholder="긴 표 · 예시 · 양식은 참고 파일로 빼면 본문이 짧아지고, 에이전트는 필요할 때만 읽습니다." />
            <Issues v={validation} field="files" />
          </>
        )}
      </Card>
    </div>
  )
}
