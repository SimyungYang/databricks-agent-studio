// 관리 › 코딩 에이전트 · 미리 보기 기능 · 템플릿 (T190H).
// 코딩 에이전트 = Unity AI Gateway 화면 딥링크만(편집 없음). 미리 보기 기능 = 앱 안 Beta 허용(관리자 승인 기록) + 작업 공간 미리 보기 링크.
// 템플릿 = 표준 템플릿 API(/api/admin/templates, 트랙 E) — 갤러리(트랙 C)는 게시 · 공개된 것만 봄.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Loading, Modal, Note, Toggle, toast } from '../../shared/kit'
import { AdminPage, Ext, SearchBox, useOptions, when } from './ui'
import { AdminCodingPanel } from '../coding'

export function AdminCoding() {
  const opt = useOptions()
  const ug = opt.data?.links?.gateway as string | undefined
  const rows: [string, string, string, string][] = [
    ['Agent configuration', '쓸 수 있는 모델 · Smart Router · MCP · 스킬 — 작업 공간에 하나(그룹별 설정 없음), 개발자가 ug 로 실행할 때 그대로 적용', 'Beta · Unity Gateway Managed Configuration 미리 보기', 'Unity AI Gateway › Govern › Agent configuration'],
    ['Smart Router', '리드 모델이 계획하고 하위 작업은 관리자가 허용한 낮은 비용 모델로 — Claude Code · Codex CLI 만', 'Beta', 'Agent configuration 안에서 켬'],
    ['사용량', '코딩 에이전트별 · 사용자별 호출 · 비용', '', '사용량 대시보드 › Coding Agents 탭'],
    ['활동 기록', '코딩 에이전트 요청 · 도구 호출 기록', '통합 트레이스 Beta', 'Unity AI Gateway › Govern › Traces'],
    ['GitHub Copilot 구독', '회사 Copilot 플랜 그대로 쓰고 요청은 Unity AI Gateway 를 거침 — Smart Router 는 안 됨', '', '모델 제공자 서비스'],
  ]
  return (
    <AdminPage title="코딩 에이전트">
      <Card><b className="strong">코딩 에이전트 설정은 Unity AI Gateway 에서 정합니다</b>
        <div className="small mt8">Claude Code · Codex · GitHub Copilot 같은 코딩 에이전트도 과제 에이전트처럼 Unity AI Gateway 를 거쳐 모델을 부릅니다. 관리자가 작업 공간에 하나뿐인 Agent configuration 에서 쓸 수 있는 모델 · Smart Router · MCP · 스킬을 정하면 개발자가 ug 로 실행할 때 자동으로 적용됩니다.</div>
        <div className="row mt12" style={{ gap: 8 }}><Ext cls="btn sm primary" href={ug}>Unity AI Gateway 열기</Ext></div></Card>
      <Card pad={false} className="mt12"><table className="tbl"><thead><tr><th>항목</th><th>정하는 것</th><th>단계</th><th>Databricks 화면</th></tr></thead>
        <tbody>{rows.map(([n, d, s, at]) => <tr key={n}><td className="name">{n}</td><td className="small">{d}</td><td>{s ? <Badge tone="outline">{s}</Badge> : <span className="muted">—</span>}</td><td className="small">{at}</td></tr>)}</tbody></table></Card>
      <div className="mt12"><AdminCodingPanel /></div>
    </AdminPage>
  )
}

export function AdminPreviews() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['policy', 'beta'], queryFn: () => api<any>('/api/policy/beta-features') })
  const [ask, setAsk] = useState<any>(null)
  const [note, setNote] = useState('')
  const set = useMutation({ mutationFn: (v: { id: string; enabled: boolean }) => api(`/api/policy/beta-features/${v.id}`, { method: 'PUT', json: { enabled: v.enabled, note } }),
    onSuccess: (_r, v) => { toast(v.enabled ? '허용했습니다 — 감사에 남겼습니다' : '껐습니다 — 감사에 남겼습니다'); setAsk(null); setNote(''); qc.invalidateQueries({ queryKey: ['policy', 'beta'] }) } })
  const items: any[] = q.data?.items || []
  return (
    <AdminPage title="미리 보기 기능">
      <Note tone="info">기본은 꺼짐입니다. 여기서 허용하면 Agent Studio 가 그 기능을 쓰기 시작합니다 — 작업 공간에서 그 미리 보기가 먼저 켜져 있어야 합니다.</Note>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {!!items.length && <Card pad={false} className="mt12"><table className="tbl"><thead><tr><th>기능</th><th>허용</th><th>결정</th></tr></thead>
        <tbody>{items.map((b) => <tr key={b.id}><td className="name">{b.label}<div className="desc mono">{b.id}</div></td>
          <td><span className="row" style={{ gap: 6 }}><Toggle on={b.enabled} label={b.label} onChange={(v) => setAsk({ ...b, next: v })} /><span className="small">{b.enabled ? '허용됨' : '꺼짐'}</span></span></td>
          <td className="small muted">{b.decided_by ? `${b.decided_by} · ${when(b.decided_at)}` : '—'}</td></tr>)}</tbody></table></Card>}
      {ask && <Modal title={`${ask.label} ${ask.next ? '허용' : '끄기'}`} onClose={() => setAsk(null)}
        footer={<><Button variant="ghost" onClick={() => setAsk(null)}>취소</Button><Button variant="primary" disabled={set.isPending || (ask.next && note.trim().length < 2)} onClick={() => set.mutate({ id: ask.id, enabled: ask.next })}>{ask.next ? '허용' : '끄기'}</Button></>}>
        <div className="kv-row"><span className="k">결과</span><span className="v">{ask.next ? '이 기능을 쓰는 화면 · 정책이 켜집니다 (Beta — 결과가 바뀔 수 있음)' : '이 기능을 쓰는 화면 · 정책이 다음 적용 때 빠집니다'}</span></div>
        <label className="label mt12">결정 이유{ask.next ? ' (필수)' : ''}</label><input className="input" aria-label="결정 이유" value={note} onChange={(e) => setNote(e.target.value)} placeholder="예) 보안 검토 완료 — 12. 15" />
        {set.error && <ErrorState error={set.error} compact />}
      </Modal>}
      <Details rows={[['원본', '앱 설정 (Lakebase) — 관리자 승인 기록 · 감사'], ['작업 공간 미리 보기', 'Databricks 작업 공간 설정 › 미리 보기에서 켬 (계정 · 작업 공간 관리자)']]} />
    </AdminPage>
  )
}

const VIS: Record<string, string> = { all: '전사', project: '과제', groups: '지정 그룹' }
const TST: Record<string, [string, 'ok' | 'neutral' | 'plain']> = { published: ['게시됨', 'ok'], draft: ['초안', 'neutral'], archived: ['보관됨', 'plain'] }

export function AdminTemplatesV3() {
  const q = useQuery({ queryKey: ['admin', 'templates'], retry: false, queryFn: () => api<any>('/api/admin/templates') })
  const old = useQuery({ queryKey: ['builder', 'templates'], enabled: !!q.error, queryFn: () => api<any>('/api/builder/templates') })
  const [find, setFind] = useState('')
  const [f, setF] = useState('published')
  const items: any[] = (q.data?.items || []).filter((t: any) => (f === 'all' || t.status === f) && (!find || `${t.name} ${t.category}`.toLowerCase().includes(find.toLowerCase())))
  return (
    <AdminPage title="템플릿">
      <div className="row mb12" style={{ gap: 8, flexWrap: 'wrap' }}>
        <div className="chips">{([['published', '게시됨'], ['draft', '초안'], ['archived', '보관됨'], ['all', '전체']] as const).map(([k, l]) => <button key={k} type="button" className={`chip ${f === k ? 'on' : ''}`} onClick={() => setF(k)}>{l}</button>)}</div>
        <SearchBox value={find} onChange={setFind} placeholder="템플릿 이름 · 분류로 찾기" />
      </div>
      {q.isLoading && <Loading rows={4} />}
      {q.error && !old.data && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !items.length && <EmptyState icon="template" title="항목이 없습니다">{q.data.unseeded?.length ? `앱에 실린 기본 템플릿 ${q.data.unseeded.length}개가 아직 볼륨에 없습니다.` : ''}</EmptyState>}
      {!!items.length && <Card pad={false}><table className="tbl"><thead><tr><th>템플릿</th><th>분류</th><th>공개 범위</th><th>버전</th><th>인증</th><th>상태</th></tr></thead>
        <tbody>{items.map((t) => <tr key={t.id}>
          <td><div className="name">{t.name}</div><div className="desc ellipsis">{t.description}</div></td><td className="small">{t.category || '—'}</td>
          <td className="small">{t.scope === 'project' ? `과제 ${t.project_key}` : VIS[t.visibility] || t.visibility}</td>
          <td className="small">{t.published_version ? `v${t.published_version}` : '—'}{t.latest_version > (t.published_version || 0) ? ` · 초안 v${t.latest_version}` : ''}</td>
          <td>{t.certified ? <Badge tone="info">인증됨</Badge> : <span className="muted small">—</span>}</td>
          <td><Badge tone={(TST[t.status] || [])[1] || 'plain'}>{(TST[t.status] || [t.status])[0]}</Badge></td></tr>)}</tbody></table></Card>}
      {q.error && !!old.data?.items?.length && <><Note tone="info">표준 템플릿 저장소 연결 전 — 앱에 실린 템플릿만 보입니다.</Note>
        <Card pad={false} className="mt12"><table className="tbl"><thead><tr><th>템플릿</th><th>분류</th></tr></thead>
          <tbody>{old.data.items.map((t: any) => <tr key={t.id}><td><div className="name">{t.name}</div><div className="desc ellipsis">{t.description}</div></td><td className="small">{t.category || '—'}</td></tr>)}</tbody></table></Card></>}
      <Details rows={[['원본', 'Unity Catalog 볼륨 YAML 버전 파일 + 목록 메타 (Lakebase)'], ['갤러리', '게시 · 전사 공개된 것만 새 에이전트 › 템플릿에 보입니다']]} />
    </AdminPage>
  )
}
