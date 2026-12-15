// 관리 › 모델 서비스 (T190H) — 과제 × 모델마다 Unity AI Gateway 모델 서비스 agt_<과제>.<키>.
// 한도 · 대체는 서비스마다, 가드레일은 카탈로그 · 과제 스키마에서 상속(+ 서비스별 추가). 바꾸기는 과제 › 모델 · 한도.
import { Fragment, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Loading, Modal, Note, toast } from '../../shared/kit'
import { AdminPage, Ext, SearchBox, SubChips, limitText, modelName, usd, when } from './ui'

const GUARD_TONE: Record<string, 'ok' | 'info' | 'warn' | 'outline'> = { inherited: 'ok', inherited_plus: 'ok', own: 'info', none: 'outline', off: 'warn' }

function userLimit(s: any) { const l = (s.limits || []).find((x: any) => x.scope === 'user'); return l ? limitText(l) : '—' }
function svcLimit(s: any) { const l = (s.limits || []).find((x: any) => x.scope === 'service'); return l ? limitText(l) : '—' }

export function AdminModels() {
  const { '*': rest } = useParams()
  const cat = (rest || '').startsWith('catalog')
  const [nw, setNw] = useState(false)
  return (
    <AdminPage title="모델 서비스" actions={!cat && <Button variant="primary" icon="plus" onClick={() => setNw(true)}>새 모델 서비스</Button>}>
      {nw && <NewService onClose={() => setNw(false)} />}
      <SubChips cur={cat ? '/admin/models/catalog' : '/admin/models'} items={[['/admin/models', '과제별 서비스'], ['/admin/models/catalog', '모델']]} />
      {cat ? <ModelCatalog /> : <ProjectServices />}
    </AdminPage>
  )
}

function ProjectServices() {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['admin', 'model-services'], queryFn: () => api<any>('/api/admin/model-services') })
  const use = useQuery({ queryKey: ['admin', 'model-services', 'usage'], retry: 0, staleTime: 300_000, queryFn: () => api<any>('/api/admin/model-services/usage') })
  const agentsOf = (name: string): any[] => use.data?.agents?.[name] || []
  const costOf = (name: string) => use.data?.cost?.[name]
  const [find, setFind] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const all: any[] = q.data?.items || []
  const ok = all.filter((p) => !p.error)
  const broken = all.filter((p) => p.error)
  const rows = ok.filter((p) => !find || `${p.project_name} ${p.project_key} ${p.services.map((s: any) => s.name).join(' ')}`.toLowerCase().includes(find.toLowerCase()))
  const gb = q.data?.guardrail_beta
  return <>
    {q.data && <div className="row mb12 small" style={{ gap: 12, flexWrap: 'wrap' }}>
      <span>시스템 모델 {q.data.system_ai_models}개 — 모든 과제가 고를 수 있습니다</span>
      <span className="muted">·</span><span>과제 {ok.length}개 · 모델 서비스 {ok.reduce((n, p) => n + p.count, 0)}개</span>
      <Ext href={q.data.links?.gateway}>Unity AI Gateway 열기</Ext></div>}
    {gb && !gb.on && <Note tone="warn">카탈로그 · 스키마 단위 가드레일(미리 보기)이 꺼져 있습니다 — 가드레일 칸은 꺼짐으로 보입니다. 켜기는 관리 › 미리 보기 기능에서 리드 승인 뒤에 합니다.</Note>}
    <div className="row mb12"><SearchBox value={find} onChange={setFind} placeholder="과제 · 서비스 이름으로 찾기" /></div>
    {q.isLoading && <Loading rows={5} />}
    {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
    {q.data && !rows.length && <EmptyState icon="model" title="모델 서비스가 있는 과제가 없습니다">과제를 승인하면 과제 기본 모델 서비스가 만들어집니다.</EmptyState>}
    {!!rows.length && <Card pad={false}><table className="tbl"><thead><tr><th>과제 › 모델 서비스</th><th>모델</th><th>사람 한 명당 한도</th><th>서비스 전체 한도</th><th>대체</th><th>가드레일</th><th>쓰는 에이전트</th><th>30일 사용액</th><th>만든 방법</th></tr></thead>
      <tbody>{rows.map((p) => (
        <Fragment key={p.project_key}>
          <tr className="click" onClick={() => setOpen(open === p.project_key ? null : p.project_key)}>
            <td><div className="name">{p.project_name}</div><div className="desc">모델 서비스 {p.count}개 · 과제 기본 규칙</div></td>
            <td className="small">{modelName(p.base_model)}<div className="desc">기본 + {Math.max(0, p.count - 1)}</div></td>
            <td className="small">{p.services[0] ? userLimit(p.services.find((s: any) => s.key === 'llm') || p.services[0]) : '—'}</td>
            <td className="small">{p.services[0] ? svcLimit(p.services.find((s: any) => s.key === 'llm') || p.services[0]) : '—'}</td>
            <td className="small">{p.fallback_count}개</td>
            <td />
            <td className="small">{p.services.reduce((n: number, s: any) => n + agentsOf(s.name).length, 0) || '—'}</td>
            <td className="small">{use.data ? usd(p.services.reduce((n: number, s: any) => n + (costOf(s.name)?.effective_usd || 0), 0)) : '—'}</td>
            <td className="small">과제 만들 때 1 · 자동 {p.auto_count}</td>
          </tr>
          {p.services.map((s: any) => (
            <tr key={s.name} className="ms-svc-row" style={{ background: 'var(--c-surface-2)' }}>
              <td style={{ paddingLeft: 28 }}><div className="mono small">{s.name.split('.').slice(1).join('.')}</div>{open === p.project_key && <div className="desc">만든 때 {when(s.created_at)} · 소유 {s.owner || '—'}</div>}</td>
              <td className="small">{modelName(s.model)}{s.traffic_split && <div className="desc">트래픽 나누기 {s.destinations.map((d: any) => `${modelName(d.model)} ${d.traffic_pct}%`).join(' · ')}</div>}</td>
              <td className="small">{userLimit(s)}</td>
              <td className="small">{svcLimit(s)}</td>
              <td className="small">{s.fallback ? '있음' : '없음'}</td>
              <td><Badge tone={GUARD_TONE[s.guardrails?.state] || 'outline'} title={(s.guardrails?.inherited || []).map((g: any) => `${g.from} · ${g.name}`).join(', ')}>
                {s.guardrails?.state === 'off' ? '꺼짐' : s.guardrails?.label}</Badge></td>
              <td className="small" title={agentsOf(s.name).map((a) => a.name).join(', ')}>{agentsOf(s.name).length ? <>{agentsOf(s.name).length}개{open === p.project_key && <div className="desc">{agentsOf(s.name).slice(0, 3).map((a) => a.name).join(' · ')}{agentsOf(s.name).length > 3 ? ' 등' : ''}</div>}</> : '—'}</td>
              <td className="small">{costOf(s.name) ? usd(costOf(s.name).effective_usd) : use.data ? '—' : ''}</td>
              <td className="small">{s.made_by === 'project' ? '과제 만들 때' : '자동 (모델 고를 때)'}</td>
            </tr>))}
          {open === p.project_key && <tr><td colSpan={9} className="small" style={{ background: 'var(--c-surface-2)' }}>
            한도 · 대체 바꾸기는 <a className="tp-link" onClick={() => nav(`/projects/${p.project_key}/model`)}>과제 › 모델 · 한도</a>에서 합니다 — 과제 오너 · 관리자</td></tr>}
        </Fragment>))}
      </tbody></table></Card>}
    {use.data?.cost_error && <div className="small muted mt8">사용액: {use.data.cost_error}</div>}
    {!!broken.length && <div className="small muted mt8">모델 서비스를 읽지 못한 과제 {broken.length}개 — {broken.slice(0, 5).map((p) => p.project_name).join(' · ')}{broken.length > 5 ? ' 등' : ''} (과제 스키마가 없거나 권한이 없음)</div>}
    <Details rows={[['원본', 'Unity AI Gateway 모델 서비스 — 과제 스키마 agt_<과제> 아래 과제 × 모델마다 하나'], ['가드레일', '카탈로그 · 과제 스키마에 건 세트를 상속 + 서비스에만 더한 것'],
      ['쓰는 에이전트 · 사용액', use.data?.basis || '초안 · 게시본 Spec 의 모델 서비스 · 현황 대시보드 비용 뷰'],
      ['읽은 신원', q.data?.read_as === 'app' ? '셸 서비스 주체' : '나 (요청자 권한)'], ...(broken.slice(0, 10).map((p) => [p.project_key, p.error] as [string, string]))]} />
  </>
}

function ModelCatalog() {
  const q = useQuery({ queryKey: ['models', 'available', 'admin'], retry: false, queryFn: () => api<any>('/api/models/available') })
  const items: any[] = q.data?.items || []
  return <>
    {q.isLoading && <Loading rows={4} />}
    {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
    {q.data && !items.length && <EmptyState icon="model" title="고를 수 있는 모델이 없습니다" />}
    {!!items.length && <Card pad={false}><table className="tbl"><thead><tr><th>모델</th><th>제공</th><th>데이터</th></tr></thead>
      <tbody>{items.map((m) => <tr key={m.name}><td className="name">{m.label || m.display_name || modelName(m.name)}<div className="desc mono">{m.name}</div></td>
        <td className="small">{m.provider || '—'}</td><td>{m.egress ? <Badge tone="warn">사외 전송</Badge> : <Badge tone="outline">사내 처리</Badge>}</td></tr>)}</tbody></table></Card>}
    <div className="small muted mt8">모델은 막지 않습니다 — 만드는 사람이 새 모델을 고르면 그 과제에 그 모델 서비스가 자동으로 만들어집니다.</div>
  </>
}

/** 새 모델 서비스 = 과제 × 모델 agt_<과제>.<모델 키> — 만들기 규칙은 에이전트 만들기와 같은 한 곳(과제 모델 서비스 API):
 *  목적지 = 그 모델 · 한도 = 과제 기본(.llm) 복사 · 가드레일 = 과제 스키마 상속 · 과제 그룹 EXECUTE · 비용 태그 */
function NewService({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const pj = useQuery({ queryKey: ['console', 'projects'], staleTime: 120_000, queryFn: () => api<any>('/api/console/projects') })
  const md = useQuery({ queryKey: ['model', 'catalog'], staleTime: 600_000, queryFn: () => api<any>('/api/model/catalog') })
  const [v, setV] = useState({ project: '', model: '' })
  const have = useQuery({ queryKey: ['model', 'services', v.project], enabled: !!v.project, queryFn: () => api<any>(`/api/model/services/${v.project}/models`) })
  const make = useMutation({
    mutationFn: () => api<any>(`/api/model/services/${v.project}/models`, { method: 'POST', json: { model: v.model } }),
    onSuccess: (r) => { toast(r.state === 'created' ? `${r.service} 를 만들었습니다 — 감사에 남겼습니다` : r.state === 'base' ? '과제 기본 모델입니다 — 기본 서비스(.llm)를 씁니다' : `${r.service} 가 이미 있습니다`); qc.invalidateQueries({ queryKey: ['admin', 'model-services'] }); onClose() },
  })
  const active = ((pj.data?.items || []) as any[]).filter((p) => p.status === 'active')
  const key = v.model ? v.model.split('.').pop()!.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') : ''
  const exists = !!key && ((have.data?.items || []) as any[]).some((s) => s.leaf === key)
  return (
    <Modal title="새 모델 서비스" onClose={onClose}
      footer={<><Button variant="ghost" onClick={onClose}>취소</Button><Button variant="primary" disabled={!v.project || !v.model || exists || make.isPending} onClick={() => make.mutate()}>만들기</Button></>}>
      <Field label="과제"><select className="select" aria-label="과제" value={v.project} onChange={(e) => setV({ ...v, project: e.target.value })}>
        <option value="">고르세요</option>{active.map((p) => <option key={p.key} value={p.key}>{p.name} ({p.key})</option>)}</select></Field>
      <Field label="모델" hint="정책 등급이 허용한 모델"><select className="select" aria-label="모델" value={v.model} onChange={(e) => setV({ ...v, model: e.target.value })}>
        <option value="">고르세요</option>{((md.data?.items || []) as any[]).map((m) => <option key={m.name} value={m.name}>{modelName(m.name)}</option>)}</select></Field>
      {v.project && key && <div className="kv-row small"><span className="k">이름</span><span className="v mono">{have.data?.schema || `agt_${v.project.replace(/-/g, '_')}`}.{key}</span></div>}
      {exists && <Note tone="warn">이 과제에 같은 모델 서비스가 이미 있습니다.</Note>}
      <div className="kv-row small"><span className="k">한도</span><span className="v">과제 기본 서비스(.llm) 한도를 복사 — 바꾸기는 과제 › 모델 · 한도</span></div>
      <div className="kv-row small"><span className="k">가드레일</span><span className="v">과제 스키마에 걸린 세트를 상속</span></div>
      <div className="kv-row small"><span className="k">권한 · 비용</span><span className="v">과제 그룹 셋에 실행 권한 · 비용 태그 agent_studio_project</span></div>
      {make.error && <ErrorState error={make.error} compact />}
    </Modal>
  )
}
