// 관리 › 정책 — 정책 등급 목록 → 편집 (허용 모델 · 개인정보 처리 · 사용자당 토큰 한도) + 관리자 Beta 승인.
// 등급은 과제 스키마 태그로 붙고, 실제 적용은 Unity AI Gateway · 모델 서비스 설정입니다 (백엔드 native 전환 담당 API).
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Button, Card, Details, EmptyState, ErrorState, Field, Loading, Modal, PageHead, Toggle, toast } from '../../shared/kit'
import { useWho } from '../../shared/role'
import { useParams } from 'react-router-dom'
import { ConfigMenu } from './Config'
import { AdminPage, SubChips } from './ui'

const POLICY_TABS: [string, string][] = [['/admin/policy', '정책 등급'], ['/admin/policy/sets', '가드레일 세트']]

/** 관리 › 정책 — 등급 · 가드레일 세트(원본: 관리 설정 guard_set → /api/policy/guard-sets, 과제 승인 · 프로비저너가 읽음) */
export function AdminPolicyRoot() {
  const { '*': rest } = useParams()
  if ((rest || '').startsWith('sets')) {
    const sub = (rest || '').replace(/^sets\/?/, '')
    return <AdminPage title="정책"><SubChips cur="/admin/policy/sets" items={POLICY_TABS} />
      <ConfigMenu kind="guard_set" base="/admin/policy/sets" rest={sub} bare /></AdminPage>
  }
  return <AdminPolicyV2 />
}

export function AdminPolicyV2() {
  const who = useWho()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['policy', 'tiers'], queryFn: () => api<any>('/api/policy/tiers') })
  const beta = useQuery({ queryKey: ['policy', 'beta'], retry: false, queryFn: () => api<any>('/api/policy/beta-features') })
  const [edit, setEdit] = useState<any>(null)
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api(`/api/policy/beta-features/${id}`, { method: 'PUT', json: { enabled } }),
    onSuccess: () => { toast('바꿨습니다'); qc.invalidateQueries({ queryKey: ['policy', 'beta'] }) },
  })
  if (!who.ready) return <div className="page"><Loading rows={3} /></div>
  if (!who.isAdmin) return <div className="page"><EmptyState icon="lock" title="플랫폼 관리자만 볼 수 있습니다" /></div>
  const betaItems: any[] = beta.data?.items || []
  return (
    <div className="page">
      <PageHead title="정책" sub="과제마다 고르는 정책 등급입니다. 쓸 수 있는 모델 · 개인정보 처리 · 사용자당 사용량을 묶어 둡니다." />
      <SubChips cur="/admin/policy" items={POLICY_TABS} />
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {q.data && (
        <Card pad={false}><table className="tbl"><thead><tr><th>등급</th><th>허용 모델</th><th>개인정보</th><th>사용자당 한도</th><th /></tr></thead>
          <tbody>{q.data.items.map((t: any) => (
            <tr key={t.id}><td><div className="name">{t.label}</div><div className="desc">{t.description}</div></td>
              <td className="small">{(t.allowed_models || []).length}개</td>
              <td className="small">{t.pii ? `${t.pii.action_label || t.pii.action} · ${(t.pii.labels || t.pii.classifiers || []).length}종` : '처리 안 함'}</td>
              <td className="small">{t.user_tokens_per_min ? `분당 ${Number(t.user_tokens_per_min).toLocaleString()} 토큰` : '없음'}</td>
              <td><Button size="sm" variant="ghost" onClick={() => setEdit({ ...t, pii_action: t.pii?.action || '', pii_classifiers: t.pii?.classifiers || [] })}>고치기</Button></td></tr>
          ))}</tbody></table></Card>
      )}
      <Card className="mt16">
        <b className="strong">Beta 기능 승인</b>
        <p className="xsmall muted">정식 출시 전 기능은 관리자가 켜기 전까지 꺼져 있습니다.</p>
        {beta.error && <div className="small muted">Beta 기능 목록을 아직 불러올 수 없습니다.</div>}
        <div className="stack tight">{betaItems.map((b) => (
          <div key={b.id} className="between small"><span>{b.label || b.id}{b.note && <span className="xsmall muted"> — {b.note}</span>}</span>
            <Toggle on={!!b.enabled} label={b.label || b.id} onChange={(v) => toggle.mutate({ id: b.id, enabled: v })} /></div>
        ))}</div>
      </Card>
      <Details rows={Object.entries(q.data?.enforcement || {}).map(([k, v]: any) => [k, `${v.label || ''} · ${v.by || ''} · ${v.status || ''}`])} />
      {edit && <TierEdit tier={edit} meta={q.data} onClose={() => setEdit(null)} />}
    </div>
  )
}

function TierEdit({ tier, meta, onClose }: { tier: any; meta: any; onClose: () => void }) {
  const qc = useQueryClient()
  const [t, setT] = useState<any>(tier)
  const models = useQuery({ queryKey: ['model', 'catalog'], queryFn: () => api<any>('/api/model/catalog') })
  const all: string[] = Array.from(new Set([...(models.data?.items || []).map((m: any) => m.name), ...(t.allowed_models || [])]))
  const save = useMutation({
    mutationFn: () => api(`/api/policy/tiers/${t.id}`, { method: 'PUT', json: { label: t.label, description: t.description, allowed_models: t.allowed_models,
      pii_action: t.pii_action || null, pii_classifiers: t.pii_classifiers || [], user_tokens_per_min: t.user_tokens_per_min || null } }),
    onSuccess: () => { toast('정책 등급을 저장했습니다'); qc.invalidateQueries({ queryKey: ['policy'] }); onClose() },
  })
  const toggleIn = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])
  return (
    <Modal wide title={`${tier.label} 고치기`} onClose={onClose} footer={<><Button onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={save.isPending} onClick={() => save.mutate()}>저장</Button></>}>
      <div className="grid g2">
        <Field label="이름"><input className="input" value={t.label} onChange={(e) => setT({ ...t, label: e.target.value })} /></Field>
        <Field label="사용자당 분당 토큰 (비우면 없음)"><input className="input" type="number" value={t.user_tokens_per_min || ''} onChange={(e) => setT({ ...t, user_tokens_per_min: e.target.value ? +e.target.value : null })} /></Field>
      </div>
      <Field label="설명"><input className="input" value={t.description || ''} onChange={(e) => setT({ ...t, description: e.target.value })} /></Field>
      <Field label="허용 모델">
        <div className="chips">{all.map((m) => <button key={m} type="button" className={`chip sm ${(t.allowed_models || []).includes(m) ? 'on' : ''}`}
          onClick={() => setT({ ...t, allowed_models: toggleIn(t.allowed_models || [], m) })}>{m.replace('system.ai.', '')}</button>)}</div>
      </Field>
      <div className="grid g2">
        <Field label="개인정보가 보이면">
          <select className="select" value={t.pii_action || ''} onChange={(e) => setT({ ...t, pii_action: e.target.value })}>
            <option value="">처리 안 함</option>{(meta?.pii_actions || []).map((a: any) => <option key={a.id} value={a.id}>{a.label}</option>)}
          </select>
        </Field>
        <Field label="찾을 개인정보 종류">
          <div className="chips">{(meta?.pii_classifiers || []).map((c: any) => <button key={c.id} type="button" disabled={!t.pii_action}
            className={`chip sm ${(t.pii_classifiers || []).includes(c.id) ? 'on' : ''}`} onClick={() => setT({ ...t, pii_classifiers: toggleIn(t.pii_classifiers || [], c.id) })}>{c.label}</button>)}</div>
        </Field>
      </div>
      {save.error && <ErrorState error={save.error} />}
      <Details rows={[["등급 id", tier.id]]} />
    </Modal>
  )
}
