import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { useMe } from '../../shared/me'
import { useProject } from '../../shared/store'
import { EmptyState, ProblemAlert, Skeleton } from '../../shared/ui'
import { groupCatalog, type CatalogItem, type ListedTool } from './util'

export const RISK_LABEL: Record<string, string> = { read: '조회', write: '변경', external: '사외 전송' }

/** tools/list of one MCP service as the caller (expands inline). */
export function ToolList({ item }: { item: CatalogItem }) {
  const fn = item.kind === 'uc_function'
  const path = fn ? `/api/tools/functions/${item.full_name.split('.').slice(0, 2).join('/')}/tools` : `/api/tools/mcp/${item.full_name}/tools`
  const q = useQuery({ queryKey: ['tools', 'list', path], queryFn: () => api<any>(path), staleTime: 5 * 60_000 })
  if (q.isLoading) return <span className="small muted">도구 목록을 읽는 중…</span>
  if (q.error) return <ProblemAlert error={q.error} />
  if (q.data?.needs_login) {
    return (
      <div className="alert warn small">
        이 도구는 사용자마다 계정 연결이 필요합니다. <a href={q.data.login_url} target="_blank" rel="noreferrer">계정 연결 화면 열기</a> 후 다시 보세요.
      </div>
    )
  }
  const tools: ListedTool[] = (q.data?.tools || []).filter((t: ListedTool) => !fn || t.name.endsWith(item.name))
  if (!tools.length) return <span className="small muted">내 권한으로 보이는 도구가 없습니다.</span>
  return (
    <div className="stack" style={{ gap: 4 }}>
      {tools.map((t) => (
        <div key={t.name} className="small">
          <span className="mono">{t.name}</span>{!t.selectable && <span className="badge err" style={{ marginLeft: 6 }}>쓸 수 없음</span>}
          <span className="muted"> — {t.description?.slice(0, 160) || '설명 없음'}</span>
        </div>
      ))}
    </div>
  )
}

function Usage({ name }: { name: string }) {
  const q = useQuery({ queryKey: ['tools', 'usage', name], queryFn: () => api<any>(`/api/tools/usage?name=${encodeURIComponent(name)}`) })
  if (q.isLoading) return <span className="small muted">…</span>
  const items = q.data?.items || []
  if (!items.length) return <span className="small muted">이 도구를 쓰는 에이전트가 없습니다.</span>
  return (
    <div className="small">
      {items.map((u: any) => (
        <div key={u.agent_id + u.tool_id}><Link to={`/build/agents/${u.agent_id}/spec`}>{u.display_name || u.name}</Link>
          <span className="muted"> · {u.project_key} · {u.include_tools?.length ? u.include_tools.join(', ') : '함수'}</span></div>
      ))}
    </div>
  )
}

function Section({ title, lead, items }: { title: string; lead: string; items: CatalogItem[] }) {
  const [open, setOpen] = useState<Record<string, 'tools' | 'usage' | undefined>>({})
  return (
    <>
      <h2>{title} <span className="small muted">({items.length})</span></h2>
      <p className="small muted" style={{ marginTop: -6 }}>{lead}</p>
      {!items.length ? <div className="empty small">없음</div> : (
        <table className="t">
          <thead><tr><th style={{ width: '24%' }}>도구</th><th>설명</th><th style={{ width: 90 }}>위험도</th><th style={{ width: 210 }} /></tr></thead>
          <tbody>{items.map((i) => (
            <tr key={i.full_name}>
              <td><b>{i.label}</b><div className="mono small muted">{i.full_name}</div>
                {i.user_login && <div className="small" style={{ color: 'var(--warn)' }}>사용자별 계정 연결 필요{i.login_url && <> · <a href={i.login_url} target="_blank" rel="noreferrer">연결</a></>}</div>}</td>
              <td className="small">{i.description || '—'}
                {i.params && <div className="muted">입력: {i.params.map((p) => `${p.name} ${p.type}`).join(', ') || '없음'} → {i.returns}</div>}
                {open[i.full_name] === 'tools' && <div style={{ marginTop: 8 }}><ToolList item={i} /></div>}
                {open[i.full_name] === 'usage' && <div style={{ marginTop: 8 }}><Usage name={i.full_name} /></div>}
              </td>
              <td>{RISK_LABEL[i.risk] || i.risk}</td>
              <td><div className="row">
                <button className="btn small" onClick={() => setOpen({ ...open, [i.full_name]: open[i.full_name] === 'tools' ? undefined : 'tools' })}>도구 보기</button>
                <button className="btn small" onClick={() => setOpen({ ...open, [i.full_name]: open[i.full_name] === 'usage' ? undefined : 'usage' })}>사용처</button>
              </div></td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  )
}

export function ToolsCatalog() {
  const project = useProject()
  const me = useMe()
  const q = useQuery({
    queryKey: ['tools', 'catalog', project.key],
    queryFn: () => api<any>(`/api/tools/catalog${project.key ? `?project=${project.key}` : ''}`),
    staleTime: 5 * 60_000,
  })
  const roles = me.data?.projects.find((p) => p.key === project.key)?.roles || []
  const isOwner = !!me.data?.is_admin || roles.includes('owners')
  const isBuilder = isOwner || roles.includes('developers')
  const g = groupCatalog(q.data?.items || [])
  return (
    <>
      <div className="crumb">하네스 부품 › 도구</div>
      <div className="row between">
        <h1>도구</h1>
        <div className="row">
          {project.key && isBuilder && <Link className="btn" to="/tools/allowlist">에이전트별 허용 목록</Link>}
          {project.key && isBuilder && <Link className="btn" to="/tools/functions/new">함수 도구 만들기</Link>}
          {project.key && isOwner && <Link className="btn primary" to="/tools/external">외부 도구 등록</Link>}
        </div>
      </div>
      <p className="lead">도구는 에이전트가 대화 중에 부르는 기능입니다 — 데이터 조회 · 검색 · 사내 시스템 연동 등. 모든 도구는 대화하는 사람의 권한으로 실행되고,
        에이전트마다 쓸 수 있는 도구를 허용 목록으로 정합니다. 바꾸거나 사외로 보내는 도구는 실행 전에 사람 확인을 받습니다.</p>
      {!project.key && <div className="alert info">위쪽에서 과제를 고르면 과제 도구 · 함수 도구까지 함께 보입니다.</div>}
      <ProblemAlert error={q.error} />
      {q.isLoading && <Skeleton />}
      {q.data && (
        <>
          <Section title="기본 제공 도구" lead="모든 과제가 쓸 수 있는 도구입니다. 외부 서비스는 처음 한 번 각자 계정을 연결합니다." items={g.managed} />
          {project.key && <Section title="과제 도구" lead="이 과제가 등록한 외부 도구입니다. 과제 구성원만 씁니다." items={g.project} />}
          {project.key && <Section title="함수 도구" lead="이 과제가 만든 조회 함수입니다. 정해진 입력을 받아 한 가지 값을 돌려줍니다." items={g.functions} />}
          {!g.managed.length && !g.project.length && !g.functions.length && <EmptyState title="보이는 도구가 없습니다" />}
        </>
      )}
    </>
  )
}
