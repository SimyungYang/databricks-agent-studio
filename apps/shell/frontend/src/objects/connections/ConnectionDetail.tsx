// 연결 상세 — 개요 · 기능 · 권한 · 사용처 · 시험 · 이력. 원본은 Unity Catalog 연결이고, 비밀 값은 응답에 없습니다.
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, DetailHead, Details, EmptyState, ErrorState, Kpi, LinkTabs, Loading, Note, fmtAgo, fmtTime } from '../../shared/kit'

const TABS: [string, string][] = [['overview', '개요'], ['functions', '기능'], ['access', '권한'], ['usage', '사용처'], ['test', '시험'], ['history', '이력']]
const PRIV: Record<string, string> = { USE_CONNECTION: '연결 쓰기', MANAGE: '관리', ALL_PRIVILEGES: '모든 권한', CREATE_FOREIGN_CATALOG: '외부 카탈로그 만들기' }
const ACTION: Record<string, string> = { 'credential.create': '자격 증명 등록', 'connector.setup': '외부 원천 연결', 'tool.mcp.register': '외부 도구 등록' }

export function ConnectionDetail() {
  const { name = '', tab = 'overview' } = useParams()
  const nav = useNavigate()
  const d = useQuery({ queryKey: ['connectors', 'credential', name], queryFn: () => api<any>(`/api/connectors/credentials/${encodeURIComponent(name)}/detail`) })
  const lu = useQuery({ queryKey: ['connectors', 'last-use', name], retry: false, queryFn: () => api<any>(`/api/connectors/credentials/${encodeURIComponent(name)}/last-use`) })
  const test = useMutation({ mutationFn: () => api<any>(`/api/connectors/credentials/${encodeURIComponent(name)}/test`, { method: 'POST' }) })
  if (d.isLoading) return <div className="page"><Loading rows={6} /></div>
  if (d.error || !d.data) return <div className="page"><ErrorState error={d.error} onRetry={() => d.refetch()} /></div>
  const c = d.data.connection
  const base = `/connections/c/${encodeURIComponent(name)}`
  const last = lu.data
  return (
    <div className="page">
      <DetailHead crumb={[['연결', '/connections/credentials'], [c.display_name]]} title={c.display_name}
        badges={<><Badge tone="outline">{c.mcp ? 'MCP 서버' : c.type_label}</Badge><Badge tone="outline">{c.scope_label}</Badge></>}
        meta={<span>원천 {c.source || '—'} · 소유자 {c.mine ? '나' : c.owner}{c.expires ? ` · 만료 ${c.expires}` : ''}</span>}
        actions={<Button onClick={() => nav(`${base}/test`)}>연결 시험</Button>} />
      <LinkTabs items={TABS.map(([id, label]) => ({ id, label, to: `${base}/${id}`, count: id === 'functions' ? d.data.tools.length || null : id === 'usage' ? d.data.used_by.length : null }))} />
      {tab === 'overview' && (
        <div className="stack">
          <div className="grid g4">
            <Kpi k="마지막 사용" v={lu.isLoading ? '확인 중' : last?.at ? fmtAgo(String(last.at)) : '—'} d={last?.error || (last ? `최근 ${last.days}일 ${last.calls}회 · ${last.users}명` : '감사 기록 읽는 중')} />
            <Kpi k="쓰는 에이전트" v={`${d.data.used_by.length}개`} />
            <Kpi k="분당 호출 한도" v={c.limits?.per_minute ? `${c.limits.per_minute}회` : '없음'} d={c.limits?.cache_minutes ? `결과 캐시 ${c.limits.cache_minutes}분` : ''} />
            <Kpi k="기능" v={c.mcp ? `${d.data.tools.length}개` : '—'} d={c.mcp ? 'MCP 서버가 주는 기능' : ''} />
          </div>
          {c.comment && <Card flat><div className="small">{c.comment}</div></Card>}
          {c.expires && new Date(c.expires) < new Date() && <Note tone="warn">만료일이 지났습니다 — 새 키로 다시 등록하세요.</Note>}
          <Details rows={[['UC 연결', name], ...Object.entries(c.options || {}).map(([k, v]) => [k, String(v)] as [string, string])]}>
            <a className="link" href={d.data.links.connection} target="_blank" rel="noreferrer">Databricks 에서 열기</a></Details>
        </div>
      )}
      {tab === 'functions' && (
        !d.data.services.length ? <EmptyState title={c.mcp ? '이 연결로 등록한 MCP 서비스가 없습니다' : '이 연결은 기능 목록이 없는 종류입니다'}>
          {c.mcp ? '과제 › 도구 또는 외부 원천에서 MCP 서버로 등록하면 기능이 보입니다.' : '데이터베이스 · API 연결은 데이터 · 지식 연결이나 함수 도구로 씁니다.'}</EmptyState> : (
          <Card pad={false}><table className="tbl"><thead><tr><th>기능</th><th>설명</th></tr></thead>
            <tbody>{d.data.tools.map((t: any, i: number) => <tr key={i}><td className="name">{t.name}</td><td className="small">{String(t.description || '').slice(0, 200)}</td></tr>)}
              {!d.data.tools.length && <tr><td colSpan={2} className="small muted">{d.data.tools_error ? '서버가 기능 목록을 주지 않습니다 — 내 계정 연결이 필요할 수 있습니다' : '기능이 없습니다'}</td></tr>}</tbody></table></Card>)
      )}
      {tab === 'access' && (
        d.data.grants == null ? <Note tone="info">권한 목록은 연결 소유자 · 관리자만 봅니다.</Note> : (
          <Card pad={false}><table className="tbl"><thead><tr><th>누가</th><th>할 수 있는 일</th></tr></thead>
            <tbody>{d.data.grants.map((g: any) => <tr key={g.principal}><td className="name">{g.principal}</td><td className="small">{g.privileges.map((p: string) => PRIV[p] || p).join(' · ')}</td></tr>)}
              {!d.data.grants.length && <tr><td colSpan={2} className="small muted">소유자만 씁니다</td></tr>}</tbody></table></Card>)
      )}
      {tab === 'usage' && (
        !d.data.used_by.length ? <EmptyState title="이 연결을 쓰는 에이전트가 없습니다" /> : (
          <Card pad={false}><table className="tbl"><thead><tr><th>에이전트</th><th>과제</th></tr></thead>
            <tbody>{d.data.used_by.map((a: any) => <tr key={a.id} className="click" onClick={() => nav(`/agents/${a.id}/build`)}><td className="name">{a.display_name}</td><td className="small">{a.project_key || '—'}</td></tr>)}</tbody></table></Card>)
      )}
      {tab === 'test' && (
        <Card>
          <p className="small muted">내 권한으로 원천에 한 번 닿아 봅니다 — 웹 · API 는 주소에 요청, 데이터베이스는 SELECT 1.</p>
          <Button variant="primary" disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? '시험 중…' : '지금 시험'}</Button>
          {test.data && <Note tone={test.data.ok ? 'ok' : 'err'}>{test.data.ok ? `연결됨 — ${test.data.result}` : test.data.result} · {test.data.ms}ms</Note>}
          {test.data?.detail && <Details rows={[['내용', test.data.detail]]} />}
          {test.error && <ErrorState error={test.error} />}
        </Card>
      )}
      {tab === 'history' && (
        !d.data.history.length ? <EmptyState title="이 화면에서 바꾼 기록이 없습니다">Databricks 감사 기록의 사용 내역은 개요의 "마지막 사용"에 있습니다.</EmptyState> : (
          <Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>누가</th><th>무엇을</th></tr></thead>
            <tbody>{d.data.history.map((h: any, i: number) => <tr key={i}><td className="small">{fmtTime(h.at)}</td><td className="small">{h.actor}</td><td className="small">{ACTION[h.action] || h.action}</td></tr>)}</tbody></table></Card>)
      )}
    </div>
  )
}
