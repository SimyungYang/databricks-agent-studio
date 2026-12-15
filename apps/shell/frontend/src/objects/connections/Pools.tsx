// 자격 증명 풀 — 한 원천의 정식 계정 여러 개를 계정마다 한도 안에서 나눠 씁니다.
// 풀 모드는 관리자 승인(원천 약관 확인) 전에는 꺼져 있고, 원천이 429 · 차단 · 경고를 주면 그 계정은 바로 멈춥니다.
// IP · 프록시 · 지문 · 캡차 관련 기능은 없습니다.
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Loading, Modal, Note, Toggle, fmtTime, toast } from '../../shared/kit'
import { useMe } from '../../shared/me'
import { useWho } from '../../shared/role'

export function usageText(used: number, limit?: number | null): string {
  return limit ? `${used} / ${limit} (남음 ${Math.max(0, limit - used)})` : `${used}회`
}

export function PoolsSection() {
  const who = useWho()
  const qc = useQueryClient()
  const [open, setOpen] = useState(false)
  const q = useQuery({ queryKey: ['connectors', 'pools'], queryFn: () => api<any>('/api/connectors/pools') })
  const resume = useMutation({ mutationFn: ({ pid, name }: { pid: string; name: string }) => api(`/api/connectors/pools/${pid}/resume`, { method: 'POST', json: { connection_name: name } }),
    onSuccess: () => { toast('계정을 다시 켰습니다'); qc.invalidateQueries({ queryKey: ['connectors', 'pools'] }) } })
  return (
    <Card>
      <div className="between"><b className="strong">자격 증명 풀</b>{who.isBuilder && <Button size="sm" onClick={() => setOpen(true)}>풀 만들기</Button>}</div>
      <p className="xsmall muted">한 원천의 정식 계정 여러 개를 계정마다 한도 안에서 나눠 씁니다. 여러 계정으로 나눠 쓰는 것은 관리자가 원천 약관을 확인하고 승인한 뒤에만 켜집니다.</p>
      {q.isLoading && <Loading rows={2} />}
      {q.error && <ErrorState error={q.error} compact />}
      {q.data && !q.data.items.length && <EmptyState title="만든 풀이 없습니다" />}
      <div className="stack">
        {(q.data?.items || []).map((p: any) => (
          <Card key={p.id} flat>
            <div className="between"><div><span className="strong">{p.name}</span> <span className="xsmall muted">{p.source}{p.project_key ? ` · 과제 ${p.project_key}` : ''}</span></div>
              <div className="row nowrap">{p.mode === 'pool' ? <Badge tone="ok">풀 사용 중</Badge> : p.status === 'pending_approval' ? <Badge tone="warn">관리자 승인 대기</Badge> : <Badge tone="outline">한 계정만</Badge>}
                <Badge tone="outline">{p.strategy === 'most_remaining' ? '남은 한도 많은 순' : '순서대로'}</Badge></div></div>
            <table className="tbl mt8"><thead><tr><th>계정</th><th>소유자</th><th>최근 1분</th><th>오늘</th><th>상태</th></tr></thead>
              <tbody>{p.accounts.map((a: any, i: number) => (
                <tr key={a.connection_name}><td className="small">{i + 1}. {a.connection_name}</td><td className="small">{a.owner}</td>
                  <td className="small">{usageText(a.used_min, a.per_minute)}</td><td className="small">{usageText(a.used_day, a.per_day)}</td>
                  <td>{a.paused ? <div className="row nowrap"><Badge tone="err">중지</Badge><span className="xsmall muted">{a.paused_reason}</span>
                    {who.isAdmin ? <Button size="xs" variant="ghost" onClick={() => resume.mutate({ pid: p.id, name: a.connection_name })}>다시 켜기</Button> : <span className="xsmall muted">관리자 승인으로 다시 켬</span>}</div>
                    : p.mode !== 'pool' && i > 0 ? <Badge tone="plain">대기 (풀 승인 전)</Badge> : <Badge tone="ok">사용 가능</Badge>}</td></tr>
              ))}</tbody></table>
            {p.mode === 'pool' && <div className="xsmall muted mt8">승인 {p.approved_by} · {fmtTime(p.approved_at)} · 약관 <a className="link" href={p.tos_url} target="_blank" rel="noreferrer">링크</a>{p.cache_days ? ` · 같은 조회는 ${p.cache_days}일 동안 다시 묻지 않음` : ''}</div>}
            <PoolUsage pid={p.id} />
          </Card>
        ))}
      </div>
      {open && <PoolNew onClose={() => setOpen(false)} />}
    </Card>
  )
}

function PoolUsage({ pid }: { pid: string }) {
  const [show, setShow] = useState(false)
  const q = useQuery({ queryKey: ['connectors', 'pool-usage', pid], enabled: show, queryFn: () => api<any>(`/api/connectors/pools/${pid}/usage`) })
  if (!show) return <Button size="xs" variant="ghost" className="mt8" onClick={() => setShow(true)}>누가 어느 계정으로 조회했나</Button>
  return (
    <Details title="최근 7일 조회 기록" open>
      {(q.data?.items || []).map((r: any, i: number) => <div key={i} className="xsmall">{r.account} · {r.caller} · {({ ok: '성공', picked: '진행', blocked: '차단됨', cache_hit: '캐시' } as any)[r.status] || r.status} {r.count}회</div>)}
      {q.data && !q.data.items.length && <div className="xsmall muted">기록이 없습니다</div>}
    </Details>
  )
}

function PoolNew({ onClose }: { onClose: () => void }) {
  const qc = useQueryClient()
  const me = useMe()
  const creds = useQuery({ queryKey: ['connectors', 'credentials', 'pool-pick'], queryFn: () => api<any>('/api/connectors/credentials/list?size=200') })
  const [f, setF] = useState({ name: '', source: '', project: '', strategy: 'round_robin', cache_days: 7, request_pool_mode: false, tos_url: '' })
  const [accs, setAccs] = useState<Record<string, { per_minute: string; per_day: string; on: boolean }>>({})
  const sources = Array.from(new Set((creds.data?.items || []).map((c: any) => c.source).filter(Boolean))) as string[]
  const members = (creds.data?.items || []).filter((c: any) => c.source === f.source)
  const picked = members.filter((c: any) => accs[c.name]?.on)
  const save = useMutation({
    mutationFn: () => api('/api/connectors/pools', { method: 'POST', json: { ...f, project: f.project || null, tos_url: f.tos_url || null,
      accounts: picked.map((c: any) => ({ connection_name: c.name, per_minute: accs[c.name].per_minute ? +accs[c.name].per_minute : null, per_day: accs[c.name].per_day ? +accs[c.name].per_day : null })) } }),
    onSuccess: () => { toast(f.request_pool_mode ? '풀을 만들고 관리자 승인을 요청했습니다' : '풀을 만들었습니다 (한 계정만 씀)'); qc.invalidateQueries({ queryKey: ['connectors', 'pools'] }); onClose() },
  })
  const setAcc = (n: string, patch: any) => setAccs({ ...accs, [n]: { ...(accs[n] ?? { per_minute: '', per_day: '', on: false }), ...patch } })
  return (
    <Modal wide title="자격 증명 풀 만들기" onClose={onClose} footer={<><Button onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!f.name.trim() || !picked.length || (f.request_pool_mode && !f.tos_url) || save.isPending} onClick={() => save.mutate()}>만들기</Button></>}>
      <div className="grid g2">
        <Field label="이름"><input className="input" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="예: 기업 정보 조회 계정 묶음" /></Field>
        <Field label="원천"><select className="select" value={f.source} onChange={(e) => { setF({ ...f, source: e.target.value }); setAccs({}) }}><option value="">고르기</option>{sources.map((s) => <option key={s} value={s}>{s}</option>)}</select></Field>
      </div>
      {f.source && (
        <Field label={`계정 (${picked.length}개)`} hint="원천이 정한 계정별 한도를 적으세요 — 닿으면 다음 계정, 모두 닿으면 기다립니다">
          <table className="tbl"><tbody>{members.map((c: any) => (
            <tr key={c.name}><td><input type="checkbox" checked={!!accs[c.name]?.on} onChange={(e) => setAcc(c.name, { on: e.target.checked })} aria-label={c.display_name} /></td>
              <td className="small">{c.display_name}<div className="xsmall muted">{c.mine ? '나' : c.owner}</div></td>
              <td><input className="input" type="number" min={1} placeholder="분당" value={accs[c.name]?.per_minute || ''} onChange={(e) => setAcc(c.name, { per_minute: e.target.value })} /></td>
              <td><input className="input" type="number" min={1} placeholder="하루" value={accs[c.name]?.per_day || ''} onChange={(e) => setAcc(c.name, { per_day: e.target.value })} /></td></tr>
          ))}</tbody></table>
        </Field>
      )}
      <div className="grid g3">
        <Field label="나누는 방식"><select className="select" value={f.strategy} onChange={(e) => setF({ ...f, strategy: e.target.value })}><option value="round_robin">순서대로</option><option value="most_remaining">남은 한도 많은 순</option></select></Field>
        <Field label="결과 캐시 (일)" hint="같은 조회는 다시 묻지 않음"><input className="input" type="number" min={0} max={365} value={f.cache_days} onChange={(e) => setF({ ...f, cache_days: +e.target.value })} /></Field>
        <Field label="과제 (선택)"><select className="select" value={f.project} onChange={(e) => setF({ ...f, project: e.target.value })}><option value="">개인</option>
          {(me.data?.projects || []).filter((p) => p.status === 'active').map((p) => <option key={p.key} value={p.key}>{p.name}</option>)}</select></Field>
      </div>
      <label className="row nowrap small mb8"><Toggle on={f.request_pool_mode} onChange={(v) => setF({ ...f, request_pool_mode: v })} label="풀 모드 요청" />여러 계정으로 나눠 쓰기 — 관리자 승인 요청</label>
      {f.request_pool_mode && <Field label="원천 약관 링크" hint="관리자가 이 약관이 여러 계정 · 자동 조회를 허용하는지 확인합니다"><input className="input" value={f.tos_url} onChange={(e) => setF({ ...f, tos_url: e.target.value })} placeholder="https://…/terms" /></Field>}
      <Note tone="info">승인 전에는 첫 번째 계정만 씁니다. 원천이 너무 많은 요청 · 차단 · 경고를 주면 그 계정은 바로 멈추고 소유자 · 관리자에게 알립니다.</Note>
      {save.error && <ErrorState error={save.error} />}
    </Modal>
  )
}

/** 관리 › 커넥터 승인 — 풀 모드 승인 (약관 확인 체크 + 링크, 확인자 · 시각 기록). */
export function PoolApprovals() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['connectors', 'pools'], queryFn: () => api<any>('/api/connectors/pools') })
  const [form, setForm] = useState<Record<string, { ok: boolean; url: string }>>({})
  const decide = useMutation({ mutationFn: ({ id, decision }: { id: string; decision: string }) => api(`/api/connectors/pools/${id}/approve`, { method: 'POST',
    json: { decision, tos_confirmed: !!form[id]?.ok, tos_url: form[id]?.url || null } }),
    onSuccess: () => { toast('결정을 남겼습니다'); qc.invalidateQueries({ queryKey: ['connectors', 'pools'] }) } })
  const pending = (q.data?.items || []).filter((p: any) => p.status === 'pending_approval')
  return (
    <Card className="mt16">
      <b className="strong">자격 증명 풀 승인 {pending.length}건</b>
      <p className="xsmall muted">원천 약관이 여러 계정 · 자동 조회를 허용하는지 확인한 뒤 승인하세요. 확인한 사람 · 시각 · 약관 링크가 기록됩니다.</p>
      {!pending.length && <div className="small muted">기다리는 요청이 없습니다.</div>}
      {pending.map((p: any) => {
        const v = form[p.id] || { ok: false, url: p.tos_url || '' }
        return (
          <Card key={p.id} flat>
            <div className="small"><b>{p.name}</b> · {p.source} · 계정 {p.accounts.length}개 · 요청 {p.created_by}</div>
            <div className="grid g2 mt8">
              <Field label="원천 약관 링크"><input className="input" value={v.url} onChange={(e) => setForm({ ...form, [p.id]: { ...v, url: e.target.value } })} /></Field>
              <label className="row nowrap small"><input type="checkbox" checked={v.ok} onChange={(e) => setForm({ ...form, [p.id]: { ...v, ok: e.target.checked } })} />이 원천의 약관이 여러 계정 · 자동 조회를 허용함을 확인했습니다</label>
            </div>
            <div className="row"><Button size="sm" disabled={!v.ok || !v.url || decide.isPending} onClick={() => decide.mutate({ id: p.id, decision: 'approved' })}>승인</Button>
              <Button size="sm" variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, decision: 'rejected' })}>반려</Button></div>
          </Card>
        )
      })}
      {decide.error && <ErrorState error={decide.error} />}
    </Card>
  )
}
