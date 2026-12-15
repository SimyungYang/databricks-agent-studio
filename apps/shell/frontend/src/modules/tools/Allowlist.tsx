import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useProject } from '../../shared/store'
import { EmptyState, Field, ProblemAlert, Skeleton } from '../../shared/ui'
import { RISK_LABEL } from './ToolsCatalog'
import { defaultSelection, toggle, toolIdFrom, type CatalogItem, type ListedTool } from './util'

/** Per-agent allowlist: pick a tool source → read its tools/list as me → check the tools the agent may call. */
export function Allowlist() {
  const project = useProject()
  const qc = useQueryClient()
  const [sp, setSp] = useSearchParams()
  const agentId = sp.get('agent') || ''
  const agents = useQuery({
    queryKey: ['builder', 'agents', project.key],
    queryFn: () => api<any>(`/api/builder/agents${project.key ? `?project=${project.key}` : ''}`),
  })
  const agent = (agents.data?.items || []).find((a: any) => a.id === agentId)
  const current = useQuery({ queryKey: ['tools', 'allow', agentId], queryFn: () => api<any>(`/api/tools/agents/${agentId}/allowlist`), enabled: !!agentId })
  const cat = useQuery({
    queryKey: ['tools', 'catalog', agent?.project_key],
    queryFn: () => api<any>(`/api/tools/catalog?project=${agent.project_key}`), enabled: !!agent, staleTime: 5 * 60_000,
  })
  const [source, setSource] = useState('')
  const item: CatalogItem | undefined = (cat.data?.items || []).find((i: CatalogItem) => i.full_name === source)
  const save = useMutation({
    mutationFn: (body: any) => api<any>(`/api/tools/agents/${agentId}/allowlist`, { method: 'PUT', json: body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['tools', 'allow', agentId] }),
  })
  const tools: any[] = current.data?.tools || []
  return (
    <>
      <div className="crumb"><Link to="/tools">도구</Link> › 에이전트별 허용 목록</div>
      <h1>에이전트별 도구 허용 목록</h1>
      <p className="lead">에이전트는 여기서 허용한 도구만 부를 수 있습니다. 목록은 에이전트 초안에 저장되고, 다음 게시부터 대화에 적용됩니다.
        도구 목록은 내 권한으로 읽으므로, 계정 연결이 필요한 도구는 먼저 연결하세요.</p>
      <div className="row" style={{ marginBottom: 14 }}>
        <Field label="에이전트">
          <select className="in" value={agentId} onChange={(e) => { setSp(e.target.value ? { agent: e.target.value } : {}); setSource('') }}>
            <option value="">선택</option>
            {(agents.data?.items || []).map((a: any) => <option key={a.id} value={a.id}>{a.display_name} · {a.project_key}</option>)}
          </select>
        </Field>
      </div>
      <ProblemAlert error={agents.error || current.error || save.error} />
      {!agentId && <EmptyState title="에이전트를 고르세요" />}
      {agentId && current.isLoading && <Skeleton />}
      {agentId && current.data && (
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)', gap: 16, alignItems: 'start' }}>
          <div className="stack">
            <h2 style={{ margin: 0 }}>허용된 도구 ({tools.length})</h2>
            {!tools.length && <div className="empty small">아직 허용한 도구가 없습니다</div>}
            {tools.map((t) => (
              <div key={t.id} className="card stack" style={{ padding: 12 }}>
                <div className="row between">
                  <b className="mono">{t.id}</b>
                  <div className="row">
                    <span className="badge info">{RISK_LABEL[t.risk] || t.risk}</span>
                    {t.approval === 'ask' && <span className="badge warn">실행 전 확인</span>}
                    {['mcp_service', 'uc_function'].includes(t.kind) && (
                      <button className="btn small ghost" disabled={save.isPending} onClick={() => save.mutate({ tool_id: t.id, remove: true })}>빼기</button>
                    )}
                  </div>
                </div>
                <span className="small muted mono">{t.service || t.function || t.space_id || t.agent || t.kind}</span>
                {t.include_tools && <span className="small">{t.include_tools.join(', ')}</span>}
              </div>
            ))}
            <Link className="small" to={`/build/agents/${agentId}/spec`}>에이전트 편집 화면에서 보기</Link>
          </div>
          <div className="card stack">
            <b>도구 추가 · 바꾸기</b>
            <select className="in" value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="">도구 고르기</option>
              {(cat.data?.items || []).map((i: CatalogItem) => (
                <option key={i.full_name} value={i.full_name}>{i.kind === 'uc_function' ? '함수 · ' : i.source === 'managed' ? '기본 · ' : '과제 · '}{i.label}</option>
              ))}
            </select>
            {item && <AddTool key={item.full_name} item={item} existing={tools} pending={save.isPending} onSave={(b) => save.mutate(b)} />}
            {save.data?.validation && !save.data.validation.ok && (
              <div className="alert warn small">에이전트 초안에 다른 검증 오류가 남아 있습니다: {save.data.validation.errors.map((e: any) => e.message).join(' · ')}</div>
            )}
          </div>
        </div>
      )}
      {agent && <SkillsToolsPanel projectKey={agent.project_key} />}
    </>
  )
}

function AddTool({ item, existing, pending, onSave }: { item: CatalogItem; existing: any[]; pending: boolean; onSave: (b: any) => void }) {
  const fn = item.kind === 'uc_function'
  const prev = existing.find((t) => t.service === item.full_name || t.function === item.full_name)
  const [toolId, setToolId] = useState(prev?.id || toolIdFrom(item.full_name))
  const [risk, setRisk] = useState(prev?.risk || item.risk || 'read')
  const [ask, setAsk] = useState(prev?.approval === 'ask')
  const list = useQuery({
    queryKey: ['tools', 'list', item.full_name],
    queryFn: () => api<any>(`/api/tools/mcp/${item.full_name}/tools`), enabled: !fn, staleTime: 5 * 60_000,
  })
  const listed: ListedTool[] = list.data?.tools || []
  const [picked, setPicked] = useState<string[]>(prev?.include_tools || [])
  useEffect(() => { if (!prev && listed.length && !picked.length) setPicked(defaultSelection(listed)) }, [listed.length]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="stack">
      <span className="small muted">{item.description}</span>
      {fn ? (
        <div className="alert info small">함수 <span className="mono">{item.full_name}</span> 를 통째로 허용합니다. 함수 도구는 전용 실행 서버를 쓰는 에이전트에서만 쓸 수 있습니다.</div>
      ) : list.isLoading ? <span className="small muted">도구 목록을 읽는 중…</span>
        : list.data?.needs_login ? (
          <div className="alert warn small">계정 연결이 필요합니다. <a href={list.data.login_url} target="_blank" rel="noreferrer">계정 연결 화면 열기</a> 후 다시 고르세요.</div>
        ) : (
          <div className="stack" style={{ gap: 4 }}>
            <ProblemAlert error={list.error} />
            {listed.map((t) => (
              <label key={t.name} className="row small" style={{ alignItems: 'flex-start', opacity: t.selectable ? 1 : 0.55 }} title={t.reason || ''}>
                <input type="checkbox" disabled={!t.selectable} checked={picked.includes(t.name)} onChange={() => setPicked(toggle(picked, t.name))} />
                <span><span className="mono">{t.name}</span> <span className="muted">— {t.reason || t.description?.slice(0, 120)}</span></span>
              </label>
            ))}
          </div>
        )}
      <div className="grid cols-2">
        <Field label="도구 이름 (에이전트 안)"><input className="mono" value={toolId} onChange={(e) => setToolId(e.target.value)} /></Field>
        <Field label="위험도">
          <select className="in" value={risk} onChange={(e) => setRisk(e.target.value)}>
            <option value="read">조회</option><option value="write">변경</option><option value="external">사외 전송</option>
          </select>
        </Field>
      </div>
      <label className="row small"><input type="checkbox" checked={ask || risk !== 'read'} disabled={risk !== 'read'} onChange={(e) => setAsk(e.target.checked)} /> 실행 전에 사람 확인 받기 (변경 · 사외 전송은 항상)</label>
      <div className="row">
        <button className="btn primary" disabled={pending || (!fn && !picked.length)} onClick={() => onSave({
          tool_id: toolId, kind: item.kind, service: fn ? null : item.full_name, function: fn ? item.full_name : null,
          include_tools: fn ? [] : picked, risk, approval: ask ? 'ask' : 'none', description: item.description?.slice(0, 300) || null,
        })}>{prev ? '바꾸기' : '허용'}</button>
        {list.data?.snippet && (
          <details className="adv"><summary>코드로 만든 에이전트에 같은 목록 쓰기</summary>
            <pre className="small mono" style={{ whiteSpace: 'pre-wrap', background: 'var(--oat)', padding: 10, borderRadius: 8 }}>{list.data.snippet.replace(/allowed_tool_names=\[[^\]]*\]/, `allowed_tool_names=[${picked.map((p) => JSON.stringify(p)).join(', ')}]`)}</pre>
          </details>
        )}
      </div>
    </div>
  )
}

/** Skills as tools for agents written in code — only the two read tools are allowed (per-skill names carry dots). */
function SkillsToolsPanel({ projectKey }: { projectKey: string }) {
  const cat = useQuery({ queryKey: ['tools', 'catalog', projectKey], queryFn: () => api<any>(`/api/tools/catalog?project=${projectKey}`), staleTime: 5 * 60_000 })
  const [catalogName, schema] = String(cat.data?.schema || '').split('.')
  const [open, setOpen] = useState(false)
  const q = useQuery({
    queryKey: ['tools', 'skills-mcp', catalogName, schema],
    queryFn: () => api<any>(`/api/tools/skills/${catalogName}/${schema}/tools`), enabled: open && !!catalogName,
  })
  return (
    <details className="adv" style={{ marginTop: 18 }} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>스킬을 도구로 쓰기 (코드로 만든 에이전트)</summary>
      <div className="card stack" style={{ marginTop: 8 }}>
        <span className="small muted">노코드 · 스킬 방식 에이전트는 빌더의 ③ 스킬에서 고르면 됩니다. 코드로 만든 에이전트는 과제 스킬 목록 서버를 붙이되,
          읽기 도구 두 개(load_skill · get_skill_files)만 허용해야 합니다. 스킬마다 생기는 도구는 이름에 점이 있어 모델이 거부하고, 쓰기 도구는 스킬을 바꿉니다.</span>
        {!catalogName && <span className="small muted">과제 정보를 읽는 중입니다…</span>}
        <ProblemAlert error={q.error} />
        {(q.data?.tools || []).map((t: ListedTool) => (
          <div key={t.name} className="small"><span className={`badge ${t.default ? 'ok' : t.selectable ? 'info' : 'err'}`}>{t.default ? '허용' : t.selectable ? '선택' : '불가'}</span> <span className="mono">{t.name}</span>{t.reason && <span className="muted"> — {t.reason}</span>}</div>
        ))}
        {q.data?.snippet && <pre className="small mono" style={{ whiteSpace: 'pre-wrap', background: 'var(--oat)', padding: 10, borderRadius: 8 }}>{q.data.snippet}</pre>}
      </div>
    </details>
  )
}
