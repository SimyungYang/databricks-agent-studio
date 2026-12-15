// 외부 원천 연결 (spec 5.12.1): 원천 고르기(분류 칩 · 검색 · 연결 방식 거르기 · 36개 갤러리) → 계정 연결 → 가져올 범위 → 확인.
// 화면에는 연결 방식(복제 적재 · 실시간 조회 · 도구로 호출)만, Databricks 기능 이름은 "자세히" 안에만.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, Details, EmptyState, ErrorState, Field, Loading, Modal, Note, PageHead, toast } from '../../shared/kit'
import { useProject } from '../../shared/store'
import { useWho } from '../../shared/role'
import { METHOD_TONE, ProjectSelect, Wizard, blockName } from './common'

const STEPS = ['원천 고르기', '계정 연결', '가져올 범위', '확인']

export interface Connector {
  id: string; name: string; category: string; category_label: string; method: string; method_label: string; agent_use: string
  gated: boolean; release: string; connected: { id: string; display_name: string; project_key: string }[]
  methods: { method: string; label: string; path: string; uc_type: string; auth: string; feature: string }[]
}

export function ExternalWizard() {
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const store = useProject()
  const [project, setProject] = useState(sp.get('project') || store.key || '')
  const [step, setStep] = useState(0)
  const [pick, setPick] = useState<Connector | null>(null)
  const [method, setMethod] = useState('')
  const [acct, setAcct] = useState<{ connection_name?: string; new_account?: any }>({})
  const [scope, setScope] = useState<any>({ tables: [] })
  const [display, setDisplay] = useState('')
  const m = pick?.methods.find((x) => x.method === method) || pick?.methods[0]
  const setup = useMutation({
    mutationFn: () => api<any>(`/api/connectors/${pick!.id}/setup`, { method: 'POST', json: {
      project, display_name: display, name: blockName(display, pick!.id), method: m!.method, ...acct, scope } }),
    onSuccess: (r) => {
      if (r.handoff) { nav(r.handoff); return }
      toast(`${pick!.name} 을(를) 연결했습니다`); nav(`/knowledge/${r.connection.id}/overview`)
    },
  })
  const acctOk = !!m && (m.path === 'files' || m.path === 'sharing' || !!acct.connection_name
    || (m.auth === 'password' && !!acct.new_account?.host && !!acct.new_account?.user && !!acct.new_account?.password)
    || (m.auth === 'token' && !!acct.new_account?.url && !!acct.new_account?.token))
  const scopeOk = !!m && ({
    federation: (scope.tables || []).length > 0, lfc_saas: (scope.tables || []).length > 0, lfc_query: (scope.tables || []).length > 0 && !!scope.cursor,
    sharing: !!scope.catalog || (!!scope.provider && !!scope.share), files: !!scope.path, mcp: true, http: true, sftp: true,
  } as Record<string, boolean>)[m.path]
  return (
    <div className="page wide">
      <PageHead crumb={[['데이터 · 지식', '/knowledge'], ['새 연결', '/knowledge/new'], ['외부 원천 연결']]} title="외부 원천 연결" actions={<ProjectSelect value={project} onChange={setProject} />} />
      <Wizard steps={STEPS} at={step} onPick={setStep} onPrev={step > 0 ? () => setStep(step - 1) : undefined}
        canNext={[!!pick && !!project, acctOk, !!scopeOk, display.trim().length >= 2][step] ?? false}
        onNext={step < 3 ? () => setStep(step + 1) : () => setup.mutate()} nextLabel={step === 3 ? '연결하기' : '다음'} busy={setup.isPending}>
        {step === 0 && <Gallery project={project} picked={pick} onPick={(c) => { setPick(c); setMethod(c.methods[0].method); setAcct({}); setScope({ tables: [] }); setDisplay(c.name) }} />}
        {step === 1 && pick && m && <AccountStep c={pick} m={m} method={method} setMethod={setMethod} acct={acct} setAcct={setAcct} />}
        {step === 2 && pick && m && <ScopeStep c={pick} m={m} scope={scope} setScope={setScope} connection={acct.connection_name} />}
        {step === 3 && pick && m && (
          <div className="stack">
            <Field label="연결 이름"><input className="input" value={display} onChange={(e) => setDisplay(e.target.value)} /></Field>
            <Card flat>
              <div className="small"><b>{pick.name}</b> · <Badge tone={METHOD_TONE[m.method]}>{m.label}</Badge></div>
              <div className="small mt8">에이전트에서: {pick.agent_use}</div>
              <div className="xsmall muted mt8">{m.method === 'replicate' ? '첫 복사는 몇 분 걸립니다. 이후 주기적으로 바뀐 것만 가져옵니다.'
                : m.method === 'live' ? '데이터를 복사하지 않고, 질문할 때마다 원래 자리에서 조회합니다.' : '에이전트 구성 › 도구에서 이 기능을 붙입니다.'}</div>
            </Card>
            <Details rows={[['연결 방식', m.feature], ['원천 상태', pick.release], ['계정', acct.connection_name || (acct.new_account ? '새 계정' : '없음')]]} />
            {setup.error && <ErrorState error={setup.error} />}
          </div>
        )}
      </Wizard>
    </div>
  )
}

function Gallery({ project, picked, onPick }: { project: string; picked: Connector | null; onPick: (c: Connector) => void }) {
  const [q, setQ] = useState('')
  const [cat, setCat] = useState('')
  const [method, setMethod] = useState('')
  const [req, setReq] = useState(false)
  const who = useWho()
  const g = useQuery({ queryKey: ['connectors', q, cat, method], placeholderData: (p) => p,
    queryFn: () => api<any>(`/api/connectors?q=${encodeURIComponent(q)}&category=${cat}&method=${method}&size=100`) })
  const d = g.data
  return (
    <div className="stack">
      <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="원천 이름으로 찾기 (예: Salesforce, Oracle, Slack)" aria-label="원천 검색" />
      <div className="row">
        <span className="xsmall muted">연결 방식</span>
        {(d?.methods || []).map((x: any) => <Chip key={x.id} size="sm" on={method === x.id} onClick={() => setMethod(method === x.id ? '' : x.id)}>{x.label}</Chip>)}
        <span className="xsmall faint">{(d?.methods || []).map((x: any) => `${x.label} = ${x.hint}`).join(' · ')}</span>
      </div>
      <div className="chips">
        <Chip size="sm" on={!cat} onClick={() => setCat('')}>전체 <span className="faint">{d?.all ?? ''}</span></Chip>
        {(d?.categories || []).map((c: any) => <Chip key={c.id} size="sm" on={cat === c.id} onClick={() => setCat(c.id)}>{c.label} <span className="faint">{d.counts[c.id]}</span></Chip>)}
      </div>
      {g.isLoading && <Loading rows={6} />}
      {g.error && <ErrorState error={g.error} onRetry={() => g.refetch()} />}
      {d && !d.items.length && <EmptyState icon="search" title="찾는 원천이 없습니다" action={<Button onClick={() => setReq(true)}>연결 요청하기</Button>}>관리자에게 연결을 요청할 수 있습니다.</EmptyState>}
      <div className="grid g3">
        {(d?.items || []).map((c: Connector) => (
          <button key={c.id} type="button" className={`card kind-card ${picked?.id === c.id ? 'on' : ''}`} style={{ padding: 14, gap: 6 }} onClick={() => onPick(c)} aria-pressed={picked?.id === c.id}>
            <div className="between w100"><span className="kt" style={{ fontSize: 'var(--fs-md)' }}>{c.name}</span>
              {c.connected.length ? <Badge tone="ok">연결됨</Badge> : c.gated && !who.isAdmin ? <Badge tone="warn">관리자 승인</Badge> : null}</div>
            <div className="row" style={{ gap: 6, alignSelf: 'flex-start' }}><Badge tone="outline">{c.category_label}</Badge>
              {c.methods.map((x) => <Badge key={x.method} tone={METHOD_TONE[x.method]}>{x.label}</Badge>)}</div>
            <span className="kd">에이전트에서: {c.agent_use}</span>
          </button>
        ))}
        {d && !!d.items.length && (
          <Card flat><div className="stack tight" style={{ alignItems: 'center', textAlign: 'center' }}>
            <b className="strong">찾는 원천이 없나요?</b><span className="xsmall muted">관리자에게 연결을 요청합니다</span>
            <Button size="sm" onClick={() => setReq(true)}>요청하기</Button></div></Card>
        )}
      </div>
      {picked?.gated && !who.isAdmin && !picked.connected.length && (
        <Note tone="warn" actions={<Button size="sm" onClick={() => setReq(true)}>열어 달라고 요청</Button>}>{picked.name} 은(는) 관리자가 열어 준 뒤 연결할 수 있습니다.</Note>
      )}
      {req && <RequestModal project={project} connector={picked} q={q} onClose={() => setReq(false)} />}
    </div>
  )
}

function RequestModal({ project, connector, q, onClose }: { project: string; connector: Connector | null; q: string; onClose: () => void }) {
  const [name, setName] = useState(connector?.gated ? connector.name : q)
  const [purpose, setPurpose] = useState('')
  const send = useMutation({
    mutationFn: () => api('/api/connectors/requests', { method: 'POST', json: { source_name: name, connector_id: connector?.gated && connector.name === name ? connector.id : null,
      category: connector?.category || null, purpose, project: project || null } }),
    onSuccess: () => { toast('관리자에게 요청했습니다 — 작업함에서 진행을 볼 수 있습니다'); onClose() },
  })
  return (
    <Modal title="원천 연결 요청" onClose={onClose} footer={<><Button onClick={onClose}>취소</Button>
      <Button variant="primary" disabled={!name.trim() || !purpose.trim() || send.isPending} onClick={() => send.mutate()}>요청 보내기</Button></>}>
      <Field label="원천 이름"><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="예: 사내 MES, SAP PM" /></Field>
      <Field label="어디에 쓰나요"><textarea className="textarea" value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="예: 설비 정지 이력을 에이전트가 조회해 원인 분석 보고서를 쓰게 하려고" /></Field>
      {send.error && <ErrorState error={send.error} />}
    </Modal>
  )
}

function AccountStep({ c, m, method, setMethod, acct, setAcct }: { c: Connector; m: Connector['methods'][0]; method: string; setMethod: (v: string) => void; acct: any; setAcct: (v: any) => void }) {
  const accounts = useQuery({ queryKey: ['connectors', c.id, 'accounts', method], queryFn: () => api<any>(`/api/connectors/${c.id}/accounts?method=${method}`) })
  const na = acct.new_account || {}
  const setNa = (patch: any) => setAcct({ new_account: { ...na, ...patch } })
  return (
    <div className="stack">
      {c.methods.length > 1 && (
        <div className="chips">{c.methods.map((x) => <Chip key={x.method} size="sm" on={method === x.method} onClick={() => { setMethod(x.method); setAcct({}) }}>{x.label}</Chip>)}</div>
      )}
      {m.path === 'files' && <Note tone="info">파일 저장소는 Databricks 볼륨으로 연결된 폴더를 고릅니다. 다음 단계에서 경로를 고르면 문서 연결 마법사로 이어집니다.</Note>}
      {m.path === 'sharing' && <Note tone="info">공유받은 데이터는 따로 계정이 필요 없습니다. 다음 단계에서 공유를 고르세요.</Note>}
      {accounts.isLoading && <Loading rows={2} />}
      {accounts.error && <ErrorState error={accounts.error} />}
      {!!accounts.data?.connections?.length && (
        <Field label="이미 있는 계정 연결" hint="내가 만든 연결이 먼저 나옵니다">
          <select className="select" value={acct.connection_name || ''} onChange={(e) => setAcct(e.target.value ? { connection_name: e.target.value } : {})}>
            <option value="">새로 연결</option>
            {accounts.data.connections.map((k: any) => <option key={k.name} value={k.name}>{k.name}{k.mine ? ' (내 연결)' : ''}</option>)}
          </select>
        </Field>
      )}
      {!acct.connection_name && m.auth === 'oauth_ui' && (
        <Note tone="brand" actions={<a className="btn sm" href={accounts.data?.links?.create_connection} target="_blank" rel="noreferrer">Databricks 에서 계정 연결</a>}>
          {c.name} 은(는) 회사 계정으로 로그인해야 연결됩니다. Databricks 화면에서 로그인해 연결을 만든 뒤 이 화면으로 돌아와 위 목록에서 고르세요.
        </Note>
      )}
      {!acct.connection_name && m.auth === 'password' && (
        <div className="grid g2">
          <Field label="서버 주소"><input className="input" value={na.host || ''} onChange={(e) => setNa({ host: e.target.value })} placeholder="예: db.example.co.kr" /></Field>
          <Field label="포트 (비우면 기본값)"><input className="input" type="number" value={na.port || ''} onChange={(e) => setNa({ port: e.target.value ? +e.target.value : null })} /></Field>
          <Field label="사용자"><input className="input" value={na.user || ''} onChange={(e) => setNa({ user: e.target.value })} autoComplete="off" /></Field>
          <Field label="비밀번호" hint="이 화면에 저장하지 않고 Databricks 연결에만 들어갑니다"><input className="input" type="password" value={na.password || ''} onChange={(e) => setNa({ password: e.target.value })} autoComplete="new-password" /></Field>
          {m.uc_type === 'SNOWFLAKE' && <Field label="웨어하우스"><input className="input" value={na.warehouse || ''} onChange={(e) => setNa({ warehouse: e.target.value })} /></Field>}
          {m.uc_type === 'SFTP' && <Field label="서버 지문 (SHA256:…)"><input className="input" value={na.key_fingerprint || ''} onChange={(e) => setNa({ key_fingerprint: e.target.value })} /></Field>}
        </div>
      )}
      {!acct.connection_name && m.auth === 'token' && (
        <div className="grid g2">
          <Field label={m.path === 'mcp' ? 'MCP 서버 주소' : 'API 주소'}><input className="input" value={na.url || ''} onChange={(e) => setNa({ url: e.target.value })} placeholder="https://…" /></Field>
          <Field label="토큰" hint="Databricks 연결에만 저장됩니다"><input className="input" type="password" value={na.token || ''} onChange={(e) => setNa({ token: e.target.value })} autoComplete="new-password" /></Field>
          {m.path === 'mcp' && <div className="xsmall muted">사용자별 로그인이 필요한 서버는 <a className="link" href={accounts.data?.links?.marketplace} target="_blank" rel="noreferrer">Databricks 마켓플레이스</a>에서 연결합니다.</div>}
        </div>
      )}
      <Details rows={[['연결 방식', m.feature], ['연결 종류', m.uc_type || '—']]} />
    </div>
  )
}

function ScopeStep({ c, m, scope, setScope, connection }: { c: Connector; m: Connector['methods'][0]; scope: any; setScope: (v: any) => void; connection?: string }) {
  const [t, setT] = useState('')
  const accounts = useQuery({ queryKey: ['connectors', c.id, 'accounts', m.method], enabled: m.path === 'sharing', queryFn: () => api<any>(`/api/connectors/${c.id}/accounts?method=${m.method}`) })
  const shares = useQuery({ queryKey: ['connectors', 'shares', scope.provider], enabled: !!scope.provider, queryFn: () => api<any>(`/api/connectors/sharing/providers/${encodeURIComponent(scope.provider)}/shares`) })
  const tables: string[] = scope.tables || []
  const addTable = () => { const v = t.trim(); if (v && !tables.includes(v)) setScope({ ...scope, tables: [...tables, v] }); setT('') }
  if (['federation', 'lfc_saas', 'lfc_query'].includes(m.path)) return (
    <div className="stack">
      {m.path !== 'lfc_saas' && <Field label="데이터베이스" hint="원천의 데이터베이스(카탈로그) 이름"><input className="input" value={scope.database || ''} onChange={(e) => setScope({ ...scope, database: e.target.value })} placeholder="예: mes" /></Field>}
      <Field label={m.path === 'lfc_saas' ? '가져올 항목 (스키마.이름)' : '표 (스키마.표)'} hint={m.path === 'lfc_saas' ? '예: objects.Account — 원천마다 스키마 이름이 정해져 있습니다' : '최대 50개'}>
        <div className="row nowrap"><input className="input" value={t} onChange={(e) => setT(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && addTable()} placeholder="예: public.equipment_downtime" />
          <Button onClick={addTable} disabled={!t.trim()}>더하기</Button></div>
        <div className="chips mt8">{tables.map((x) => <Chip key={x} size="sm" on onClick={() => setScope({ ...scope, tables: tables.filter((y) => y !== x) })}>{x} ×</Chip>)}</div>
      </Field>
      {m.path === 'lfc_query' && <Field label="바뀐 행을 알아볼 열" hint="새 행 · 바뀐 행만 가져오는 기준 (늘어나는 번호 · 수정 시각)"><input className="input" value={scope.cursor || ''} onChange={(e) => setScope({ ...scope, cursor: e.target.value })} placeholder="예: updated_at" /></Field>}
      {m.method === 'replicate' && <label className="row nowrap small"><input type="checkbox" checked={scope.run_now !== false} onChange={(e) => setScope({ ...scope, run_now: e.target.checked })} />만든 뒤 바로 첫 복사 시작</label>}
      {connection && <div className="xsmall muted">계정 연결: {connection}</div>}
    </div>
  )
  if (m.path === 'sharing') return (
    <div className="stack">
      {accounts.isLoading && <Loading rows={2} />}
      {Array.isArray(accounts.data?.shared_catalogs) && (
        <Field label="이미 받은 공유" hint="받아 둔 공유 카탈로그를 이 과제의 연결로 등록합니다">
          <select className="select" value={scope.catalog || ''} onChange={(e) => setScope({ catalog: e.target.value || null })}>
            <option value="">고르기</option>
            {accounts.data.shared_catalogs.map((s: any) => <option key={s.name} value={s.name}>{s.name}{s.provider ? ` · ${s.provider}` : ''}</option>)}
          </select>
        </Field>
      )}
      {!scope.catalog && Array.isArray(accounts.data?.providers) && (
        <div className="grid g2">
          <Field label="새로 받기 — 제공자">
            <select className="select" value={scope.provider || ''} onChange={(e) => setScope({ provider: e.target.value, share: '' })}>
              <option value="">고르기</option>{accounts.data.providers.map((p: any) => <option key={p.name} value={p.name}>{p.name}</option>)}
            </select>
          </Field>
          <Field label="공유">
            <select className="select" value={scope.share || ''} disabled={!scope.provider} onChange={(e) => setScope({ ...scope, share: e.target.value })}>
              <option value="">고르기</option>{(shares.data?.items || []).map((s: any) => <option key={s.name} value={s.name}>{s.name}</option>)}
            </select>
          </Field>
        </div>
      )}
      {accounts.data?.links?.marketplace && <div className="xsmall muted">외부 데이터 상품은 <a className="link" href={accounts.data.links.marketplace} target="_blank" rel="noreferrer">Databricks 마켓플레이스</a>에서 받은 뒤 위에서 고릅니다.</div>}
    </div>
  )
  if (m.path === 'files') return (
    <Field label="볼륨 경로" hint="예: /Volumes/카탈로그/스키마/볼륨/폴더 — 외부 위치(S3 · ADLS · GCS)에 연결된 볼륨">
      <input className="input" value={scope.path || ''} onChange={(e) => setScope({ path: e.target.value })} placeholder="/Volumes/…" />
    </Field>
  )
  if (m.path === 'mcp') return (
    <Field label="허용할 기능 (선택)" hint="비우면 서버가 주는 기능을 모두 허용합니다. 에이전트마다 다시 고를 수 있습니다">
      <input className="input" value={(scope.tools || []).join(', ')} onChange={(e) => setScope({ ...scope, tools: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} placeholder="예: search_pages, read_page" />
    </Field>
  )
  return <Note tone="info">{m.path === 'sftp' ? '계정 연결을 만든 뒤 수집 파이프라인은 Databricks 화면에서 만듭니다.' : '연결을 만든 뒤 과제 › 도구에서 이 API 를 부르는 도구를 만듭니다.'}</Note>
}
