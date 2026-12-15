import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, EmptyState, ErrorState, Loading, ModeBadge, PageHead, Pagination, Toggle, fmtAgo, paginate, usePageParams } from '../../shared/kit'
import { useWho } from '../../shared/role'
import type { AgentRow } from './api'
import { REL_CHIPS, SCOPE_CHIPS, STATE_CHIPS, chipCounts, groupByProject, relOf, scopeOf, stateCounts, stateMatch } from '../create/draft'

const MODES: [string, string][] = [['', '전체'], ['nocode', '노코드'], ['skill', '스킬 기반'], ['code', '코드']]
const SCOPE_L: Record<string, string> = { me: '나만', project: '과제', official: '공식' }
const REL_L: Record<string, string> = { mine: '내가 만든 것', project: '내 과제', shared: '공유 받은 것' }
const ROLE_L: Record<string, string> = { owner: '과제 오너', builder: '만드는 사람' }
const STATE_TONE: Record<string, 'ok' | 'info' | 'neutral' | 'plain'> = { published: 'ok', publishing: 'info', draft: 'neutral', retired: 'plain' }

function StateCell({ a }: { a: Record<string, any> }) {
  return (
    <div className="stack tight">
      <span><Badge tone={STATE_TONE[a.state] || 'neutral'}>{a.state_label || (a.hub_status === 'listed' ? '게시됨' : '초안')}</Badge>{a.version && <span className="xsmall muted"> v{a.version}</span>}</span>
      {a.problem && <span title={a.problem.text}><Badge tone="warn">문제 있음</Badge> <span className="xsmall muted">{a.problem.code === 'PUBLISH_FAILED' ? '게시 실패' : '구성 확인'}</span></span>}
      {a.pending_label && <span className="xsmall muted">{a.pending_label}</span>}
    </div>
  )
}

export function AgentsList() {
  const nav = useNavigate()
  const who = useWho()
  const [sp, setSp] = useSearchParams()
  const pg = usePageParams(20)
  const mode = sp.get('mode') || ''
  const project = sp.get('project') || ''
  const rel = sp.get('rel') || ''
  const scope = sp.get('scope') || ''
  const text = sp.get('q') || ''
  const st = sp.get('state') || ''
  const byProject = sp.get('group') === 'project'
  const q = useQuery({ queryKey: ['builder', 'agents'], queryFn: () => api<{ items: AgentRow[] }>('/api/builder/agents') })
  const qual = useQuery({ queryKey: ['quality', 'agents'], queryFn: () => api<{ items: any[] }>('/api/quality/agents'), retry: 0 })
  const score = useMemo(() => new Map((qual.data?.items || []).map((a: any) => [String(a.id), a])), [qual.data])
  const projects = who.me?.projects.filter((p) => who.builderOf(p.key)) || []
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); n.delete('page'); setSp(n) }
  const all = (q.data?.items || []) as (AgentRow & Record<string, any>)[]
  const counts = chipCounts(all)
  const sc = stateCounts(all)
  const rows = all.filter((a) => stateMatch(a, st) && (!rel || relOf(a) === rel) && (!scope || scopeOf(a) === scope)
    && (!mode || (a.authoring_mode || 'nocode') === mode) && (!project || a.project_key === project)
    && (!text || `${a.display_name} ${a.description || ''}`.toLowerCase().includes(text.toLowerCase())))
  const page = paginate(rows, pg.page, pg.size)
  const groups = byProject ? groupByProject(page.rows) : [['', page.rows] as [string, typeof page.rows]]
  const projName = (k: string) => who.me?.projects.find((p) => p.key === k)?.name || k
  return (
    <div className="page list-area">
      <PageHead title="에이전트"
        actions={<>
          <Button onClick={() => nav('/new/code?tab=import')}>코드 옮기기</Button>
          <Button variant="primary" icon="plus" onClick={() => nav('/new')}>새 에이전트</Button>
        </>} />
      <div className="row mb8" style={{ flexWrap: 'wrap', gap: 10 }}>
        <span className="xsmall muted">상태</span>
        <div className="chips">{STATE_CHIPS.map(([v, l]) => <Chip key={v} size="sm" on={st === v} onClick={() => set('state', v)}>{l} {sc[v] || 0}</Chip>)}</div>
      </div>
      <div className="row mb8" style={{ flexWrap: 'wrap', gap: 10 }}>
        <input className="input" style={{ width: 240 }} placeholder="이름 · 하는 일로 찾기" value={text} onChange={(e) => set('q', e.target.value)} aria-label="찾기" />
        <span className="xsmall muted">나와의 관계</span>
        <div className="chips">{REL_CHIPS.map(([v, l]) => <Chip key={v} size="sm" on={rel === v} onClick={() => set('rel', v)}>{l} {counts[v] || 0}</Chip>)}</div>
        <span className="xsmall muted">공개 범위</span>
        <div className="chips">{SCOPE_CHIPS.map(([v, l]) => <Chip key={v} size="sm" on={scope === v} onClick={() => set('scope', scope === v ? '' : v)}>{l} {counts[`s:${v}`] || 0}</Chip>)}</div>
      </div>
      <div className="between">
        <div className="chips">{MODES.map(([v, l]) => <Chip key={v} size="sm" on={mode === v} onClick={() => set('mode', v)}>{l}</Chip>)}</div>
        <span className="row small" style={{ gap: 6 }}><span className="muted">과제별 묶어 보기</span>
          <Toggle label="과제별 묶어 보기" on={byProject} onChange={(v) => set('group', v ? 'project' : '')} /></span>
        {projects.length > 1 && (
          <select className="select" style={{ width: 220 }} value={project} onChange={(e) => set('project', e.target.value)}>
            <option value="">모든 과제</option>{projects.map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}
          </select>
        )}
      </div>
      {qual.error && <div className="small muted">품질 점수를 읽지 못해 일부 칸이 비어 있습니다.</div>}
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && rows.length === 0 && (
        <Card><EmptyState title={mode || project || rel || scope || text || st ? '조건에 맞는 에이전트가 없습니다' : '아직 만든 에이전트가 없습니다'}
          action={<Button variant="primary" onClick={() => nav('/new')}>새 에이전트</Button>}>
          {mode || project || rel || scope || text || st ? '필터를 바꿔 보세요' : '템플릿이나 스킬로 몇 분 안에 만들 수 있습니다'}</EmptyState></Card>
      )}
      {rows.length > 0 && (
        <Card pad={false}>
          <table className="tbl">
            <thead><tr><th>이름</th><th>과제</th><th>방식</th><th>상태</th><th>공개 범위</th><th>품질</th><th>나와의 관계</th><th>마지막 수정</th></tr></thead>
            <tbody>
              {groups.map(([gk, list]) => [
                gk ? <tr key={`g-${gk}`} className="group-row"><td colSpan={8} className="small strong">
                  {projName(gk)} <span className="muted" style={{ fontWeight: 400 }}>· {all.filter((x) => x.project_key === gk && stateMatch(x, st)).length}개</span></td></tr> : null,
                ...list.map((a) => {
                const s = score.get(String(a.id))
                const pass = s?.gate?.passed ?? s?.last_eval?.pass_rate
                return (
                  <tr key={a.id} className="click" onClick={() => nav(`/agents/${a.id}/build`)}>
                    <td><div className="name">{a.display_name}</div></td>
                    <td className="small muted">{projName(a.project_key)}</td>
                    <td><ModeBadge mode={a.authoring_mode} /></td>
                    <td><StateCell a={a} /></td>
                    <td className="small">{SCOPE_L[scopeOf(a)]}</td>
                    <td className="small">{typeof pass === 'number' ? `${Math.round(pass * 100)}점` : <span className="faint">평가 전</span>}</td>
                    <td className="small"><div>{REL_L[relOf(a)]}{a.role ? ` · ${ROLE_L[a.role] || ''}` : ''}</div>{!a.mine && a.created_by && <div className="xsmall muted">만든 사람 {a.created_by.split('@')[0]}</div>}</td>
                    <td className="small muted">{fmtAgo(a.draft_updated_at || a.created_at)}</td>
                  </tr>
                )
              })])}
            </tbody>
          </table>
        </Card>
      )}
      <Pagination page={page.page} size={pg.size} total={page.total} onPage={pg.setPage} onSize={pg.setSize} />
    </div>
  )
}
