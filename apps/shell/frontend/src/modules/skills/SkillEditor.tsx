import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Field } from '../../shared/ui'
import {
  RISK_HINT, RISK_LABEL, byteLength, issuesFor, lineCount, parseList,
  type Risk, type SkillFields, type SkillValidation,
} from './util'

/** Live platform validation (server validator) — debounced 500 ms. */
export function useValidation(fields: SkillFields, projectKey: string | null | undefined, enabled = true) {
  const [debounced, setDebounced] = useState(fields)
  useEffect(() => {
    const t = setTimeout(() => setDebounced(fields), 500)
    return () => clearTimeout(t)
  }, [fields])
  const ready = enabled && !!debounced.name && !!debounced.description.trim() && !!debounced.body.trim()
  return useQuery({
    queryKey: ['skills', 'validate', projectKey, debounced],
    queryFn: () => api<SkillValidation>('/api/skills/validate', { method: 'POST', json: { ...debounced, project_key: projectKey || null } }),
    enabled: ready,
    staleTime: 60_000,
  })
}

function Issues({ v, field }: { v?: SkillValidation | null; field: string }) {
  const list = issuesFor(v, field)
  if (!list.length) return null
  return (
    <div className="stack" style={{ gap: 4 }}>
      {list.map((i, n) => (
        <span key={n} className="small" style={{ color: v?.errors.includes(i) ? 'var(--err)' : 'var(--warn)' }}>
          {v?.errors.includes(i) ? '오류' : '권고'} · {i.message}
        </span>
      ))}
    </div>
  )
}

export function ValidationPanel({ v, loading }: { v?: SkillValidation | null; loading?: boolean }) {
  if (loading && !v) return <div className="card small muted">검증 중…</div>
  if (!v) return <div className="card small muted">이름 · 설명 · 본문을 채우면 플랫폼 검증기가 바로 확인합니다.</div>
  return (
    <div className="card stack">
      <div className="row between">
        <b>검증 결과</b>
        <span className={`badge ${v.ok ? 'ok' : 'err'}`}>{v.ok ? '통과' : `오류 ${v.errors.length}`}</span>
      </div>
      {v.errors.map((e, i) => <div key={`e${i}`} className="alert err small">{e.message}</div>)}
      {v.warnings.map((e, i) => <div key={`w${i}`} className="alert warn small">{e.message}</div>)}
      {v.ok && !v.warnings.length && <span className="small muted">이름 규칙 · 설명 길이 · 머리말 키 · 줄 수 · 보안 검사를 모두 통과했습니다.</span>}
      {v.skill_md && (
        <details className="adv">
          <summary>만들어질 SKILL.md 보기</summary>
          <pre className="small" style={{ whiteSpace: 'pre-wrap', background: 'var(--oat)', padding: 10, borderRadius: 8 }}>{v.skill_md}</pre>
        </details>
      )}
    </div>
  )
}

export function SkillEditor({ value, onChange, nameLocked, validation, projectKey }: {
  value: SkillFields
  onChange: (f: SkillFields) => void
  nameLocked?: boolean
  validation?: SkillValidation | null
  projectKey?: string | null
}) {
  const set = (patch: Partial<SkillFields>) => onChange({ ...value, ...patch })
  const [toolsText, setToolsText] = useState(value.requires_tools.join(', '))
  useEffect(() => setToolsText(value.requires_tools.join(', ')), [value.requires_tools.join(',')]) // eslint-disable-line react-hooks/exhaustive-deps
  const tools = useQuery({
    queryKey: ['tools', 'catalog', projectKey],
    queryFn: () => api<any>(`/api/tools/catalog${projectKey ? `?project=${projectKey}` : ''}`),
    staleTime: 10 * 60_000,
  })
  const bytes = byteLength(value.description.trim())
  const lines = lineCount(value.body)
  const files = Object.entries(value.files)
  return (
    <div className="stack">
      <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))' }}>
        <Field label="이름" hint="소문자 · 숫자 · 하이픈 1~64자. 폴더 이름이 되고, 만든 뒤에는 바꿀 수 없습니다">
          <input value={value.name} readOnly={nameLocked} onChange={(e) => set({ name: e.target.value.toLowerCase() })} placeholder="leave-policy-guide" />
          <Issues v={validation} field="name" />
        </Field>
        <Field label="위험도" hint={RISK_HINT[value.risk]}>
          <select className="in" value={value.risk} onChange={(e) => set({ risk: e.target.value as Risk })}>
            {(Object.keys(RISK_LABEL) as Risk[]).map((r) => <option key={r} value={r}>{RISK_LABEL[r]} ({r})</option>)}
          </select>
          <Issues v={validation} field="risk" />
        </Field>
      </div>
      <Field label={`설명 — ${bytes} / 1024바이트`} hint="언제 쓰는지 · 무엇을 하는지 2~3문장. 끝에 '트리거 - 키워드, 키워드'를 넣으면 에이전트가 잘 부릅니다">
        <textarea style={{ minHeight: 70 }} value={value.description} onChange={(e) => set({ description: e.target.value })} />
        <Issues v={validation} field="description" />
      </Field>
      <Field label={`본문 (업무 요령) — ${lines} / 500줄`} hint="마크다운. 권장 구성: 제목 · 언제 쓰나 · 순서(번호 목록) · 하지 않는 것">
        <textarea className="mono" style={{ minHeight: 280, fontSize: 13 }} value={value.body} onChange={(e) => set({ body: e.target.value })} />
        <Issues v={validation} field="body" />
      </Field>
      <Field label="필요한 도구" hint="쉼표로 구분. 이 스킬을 붙인 에이전트가 함께 가져야 할 도구 이름">
        <input list="skill-tool-names" value={toolsText} onChange={(e) => setToolsText(e.target.value)} onBlur={() => set({ requires_tools: parseList(toolsText) })} placeholder="genie_ask, leave_days" />
        <datalist id="skill-tool-names">
          {(tools.data?.items || []).map((t: any) => <option key={t.full_name} value={t.name} />)}
        </datalist>
      </Field>
      <div className="stack">
        <div className="row between">
          <b className="small">보조 파일 ({files.length})</b>
          <button className="btn small" onClick={() => set({ files: { ...value.files, [`references/note-${files.length + 1}.md`]: '' } })}>파일 추가</button>
        </div>
        <span className="small muted">긴 표 · 예시 · 양식은 보조 파일로 빼면 본문이 짧아지고, 에이전트는 필요할 때만 읽습니다.</span>
        {files.map(([path, content], i) => (
          <div key={i} className="card stack" style={{ padding: 10 }}>
            <div className="row">
              <input style={{ flex: 1 }} className="mono" value={path} onChange={(e) => {
                const next: Record<string, string> = {}
                for (const [p, c] of files) next[p === path ? e.target.value : p] = c
                set({ files: next })
              }} />
              <button className="btn small ghost" onClick={() => {
                const next = { ...value.files }
                delete next[path]
                set({ files: next })
              }}>삭제</button>
            </div>
            <textarea className="mono" style={{ minHeight: 90, fontSize: 12.5 }} value={content} onChange={(e) => set({ files: { ...value.files, [path]: e.target.value } })} />
          </div>
        ))}
        <Issues v={validation} field="files" />
      </div>
    </div>
  )
}
