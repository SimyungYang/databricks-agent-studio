// 과제 › 코딩 에이전트 탭 (T190K) — 허용 에이전트 고르기 → 과제 모델 · MCP · 스킬 권한 점검(UC) → ug 명령 복사 → 사용량.
// 원본: 허용 설정 = Lakebase, 권한 = Unity Catalog, 사용량 = system.ai_gateway.usage, 워크스페이스 기본값 = Unity Gateway Agent configuration.
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Chip, Details, ErrorState, Field, Kpi, Loading, Note, fmtAgo, toast } from '../../shared/kit'
import {
  ACCESS, AGENT_IDS, AGENT_LABEL, KIND_LABEL, PRIV_TEXT, ROLE_IDS, ROLE_LABEL, accessText, allCommands, dirty, fmtNum, toggleIn,
  type AccessState, type Command, type Settings,
} from './logic'

interface View {
  project: { key: string; name: string }; schema: string; settings: Settings; saved: boolean; updated_by?: string; updated_at?: string
  can_edit: boolean; warnings: { agent: string; text: string }[]; commands: Command[]; agent_config: any
  resources: { models: { name: string; short: string; model?: string; fits: Record<string, boolean> }[]; mcps: string[]; skills: string[] }
  groups: Record<string, string>; links: Record<string, string>
}

const copy = (t: string, m = '복사했습니다') => navigator.clipboard?.writeText(t).then(() => toast(m), () => toast('복사하지 못했습니다', 'err'))

export function ProjectCodingTab({ c }: { c: { key: string; canOwn: boolean } }) {
  const key = c.key
  const q = useQuery({ queryKey: ['coding', 'project', key], queryFn: () => api<View>(`/api/coding/projects/${key}`) })
  if (q.isLoading) return <Loading rows={6} />
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  const v = q.data
  return (
    <div className="stack coding-tab">
      <Card>
        <div className="between"><b className="strong">이 과제에서 쓰는 코딩 에이전트</b>
          {v.saved ? <Badge tone="ok">허용 설정됨</Badge> : <Badge tone="neutral">아직 정하지 않음 — 기본값 표시</Badge>}</div>
        <div className="small mt8">Claude Code · Codex · GitHub Copilot 같은 코딩 에이전트가 이 과제의 모델 서비스 · MCP · 스킬을 Unity Gateway 를 거쳐 씁니다.
          쓸 수 있는지는 Unity Catalog 권한이 정하고, 비용 · 기록은 과제 기준으로 남습니다.</div>
        <div className="small muted mt8">워크스페이스 전체 기본값은 관리자가 Unity Gateway › Govern › Agent configuration 에서 정합니다.</div>
      </Card>
      <SettingsCard v={v} />
      <AccessCard projectKey={key} canFix={v.can_edit} />
      <CommandsCard v={v} />
      <UsageCard projectKey={key} gateway={v.links.gateway} />
      <Details title="자세히 (개발자 · 관리자용)" rows={[
        ['과제 스키마', <span className="mono">{v.schema}</span>],
        ['역할 그룹', <span className="mono">{Object.values(v.groups).join(' · ')}</span>],
        ['모델 서비스', <span className="mono">{v.resources.models.map((m) => m.short).join(' · ') || '없음'}</span>],
        ['MCP 서비스', <span className="mono">{v.resources.mcps.map((n) => n.split('.').pop()).join(' · ') || '없음'}</span>],
        ['스킬', `${v.resources.skills.length}개`],
        ['ug 문서', <a className="tp-link" href={v.links.ug} target="_blank" rel="noreferrer">Unity Gateway CLI ↗</a>],
      ]}>
        <div className="small mt8"><b>Agent configuration 형식</b> — 관리자가 워크스페이스 설정에 이 과제 값을 합칠 때 참고합니다.
          워크스페이스에는 설정이 하나만 게시되므로 그대로 게시하면 과제 밖 개발자에게도 적용됩니다.</div>
        <pre className="code-block mt8" style={{ maxHeight: 260, overflow: 'auto' }}>{JSON.stringify(v.agent_config, null, 2)}</pre>
        <Button size="xs" onClick={() => copy(JSON.stringify(v.agent_config, null, 2), 'JSON 을 복사했습니다')}>JSON 복사</Button>
      </Details>
    </div>
  )
}

function SettingsCard({ v }: { v: View }) {
  const qc = useQueryClient()
  const [s, setS] = useState<Settings>(v.settings)
  useEffect(() => setS(v.settings), [v.settings])
  const save = useMutation({
    mutationFn: () => api(`/api/coding/projects/${v.project.key}`, { method: 'PUT', json: s }),
    onSuccess: () => { toast('허용 설정을 저장했습니다'); qc.invalidateQueries({ queryKey: ['coding'] }) },
    onError: (e: any) => toast(e?.message || '저장하지 못했습니다', 'err'),
  })
  const ro = !v.can_edit
  const changed = dirty(s, v.settings) || !v.saved
  const fitsAny = (a: string) => v.resources.models.some((m) => m.fits[a])
  return (
    <Card>
      <div className="between"><b className="strong">허용 설정</b>
        {v.updated_by && <span className="xsmall muted">{v.updated_by} · {fmtAgo(v.updated_at)}</span>}</div>
      <div className="grid g2 mt12" style={{ gap: 16, alignItems: 'start' }}>
        <Field label="쓸 수 있는 코딩 에이전트">
          <div className="chips">{AGENT_IDS.map((a) => <span key={a} title={fitsAny(a) ? '' : '이 과제에 맞는 모델 서비스가 없습니다'}>
            <Chip on={s.agents.includes(a)} onClick={ro ? undefined : () => setS({ ...s, agents: toggleIn(s.agents, a, AGENT_IDS) })}>{AGENT_LABEL[a]}</Chip></span>)}</div>
        </Field>
        <Field label="쓸 수 있는 역할" hint="고른 역할의 과제 그룹이 아래 권한 점검 대상입니다">
          <div className="chips">{ROLE_IDS.map((r) => <Chip key={r} on={s.roles.includes(r)} onClick={ro ? undefined : () => setS({ ...s, roles: toggleIn(s.roles, r, ROLE_IDS) })}>{ROLE_LABEL[r]}</Chip>)}</div>
        </Field>
        <Field label="기본 모델" hint="Claude Code 를 열 때 처음 고르는 과제 모델 서비스">
          <select className="input" disabled={ro} value={s.default_model || ''} onChange={(e) => setS({ ...s, default_model: e.target.value || null })}>
            <option value="">고르지 않음</option>
            {v.resources.models.map((m) => <option key={m.name} value={m.name}>{m.short}{m.model ? ` · ${m.model.split('.').pop()}` : ''}</option>)}
          </select>
        </Field>
        <Field label="과제 스킬 받는 방식">
          <div className="chips">
            <Chip on={s.skills_via === 'download'} onClick={ro ? undefined : () => setS({ ...s, skills_via: 'download' })}>내려받기</Chip>
            <Chip on={s.skills_via === 'mcp'} onClick={ro ? undefined : () => setS({ ...s, skills_via: 'mcp' })}>MCP 로 연결</Chip>
          </div>
        </Field>
      </div>
      {v.warnings.filter((w) => s.agents.includes(w.agent as any)).map((w) => <Note key={w.agent} tone="warn">{w.text}</Note>)}
      <div className="row mt12" style={{ justifyContent: 'flex-end', gap: 8 }}>
        {ro && <span className="small muted">과제 오너 · 관리자가 바꿉니다</span>}
        {!ro && <Button variant="primary" disabled={!changed || save.isPending} onClick={() => save.mutate()}>{save.isPending ? '저장 중…' : '저장'}</Button>}
      </div>
    </Card>
  )
}

function AccessCard({ projectKey, canFix }: { projectKey: string; canFix: boolean }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['coding', 'access', projectKey], queryFn: () => api<any>(`/api/coding/projects/${projectKey}/access`) })
  const fix = useMutation({
    mutationFn: () => api<any>(`/api/coding/projects/${projectKey}/access/fix`, { method: 'POST' }),
    onSuccess: (r) => { toast(r.failed ? `${r.granted}곳 열고 ${r.failed}곳은 관리자 명령이 필요합니다` : `${r.granted}곳 열었습니다`, r.failed ? 'err' : 'ok'); qc.invalidateQueries({ queryKey: ['coding', 'access', projectKey] }) },
    onError: (e: any) => toast(e?.message || '권한을 열지 못했습니다', 'err'),
  })
  const d = q.data
  const roles: string[] = d?.roles || []
  return (
    <Card>
      <div className="between"><b className="strong">권한 점검</b>
        <span className="row" style={{ gap: 8 }}>
          {d && <Badge tone={d.summary.ok ? 'ok' : 'warn'}>{accessText(d.summary)}</Badge>}
          <Button size="xs" variant="ghost" icon="refresh" disabled={q.isFetching} onClick={() => q.refetch()}>{q.isFetching ? '점검 중…' : '다시 점검'}</Button>
          {canFix && !!d?.summary?.fixable && <Button size="xs" variant="primary" disabled={fix.isPending} onClick={() => fix.mutate()}>빠진 권한 열기 ({d.summary.fixable})</Button>}
        </span></div>
      <div className="small muted mt8">ug 설정과 상관없이 Unity Catalog 권한이 없으면 모델 · MCP · 스킬을 쓸 수 없습니다. 권한은 내 계정으로 열고 감사에 남깁니다.</div>
      {q.isLoading && <Loading rows={3} />}
      {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      {d && <table className="tbl mt8"><thead><tr><th>대상</th><th>필요한 권한</th>{roles.map((r) => <th key={r}>{ROLE_LABEL[r as keyof typeof ROLE_LABEL]}</th>)}</tr></thead>
        <tbody>{d.rows.map((r: any) => <tr key={`${r.type}:${r.name}`}>
          <td><span className="small strong">{r.label}</span>{!['catalog', 'schema'].includes(r.kind) && <span className="xsmall muted"> {KIND_LABEL[r.kind]}</span>}</td>
          <td className="small">{PRIV_TEXT[r.priv] || r.priv} <span className="xsmall muted mono">{r.priv}</span></td>
          {roles.map((g) => { const st = (r.groups[g] || 'unknown') as AccessState; const [l, t] = ACCESS[st]; return <td key={g}><Badge tone={t}>{l}</Badge></td> })}
        </tr>)}</tbody></table>}
      {fix.data?.results?.filter((r: any) => r.command).length > 0 && <Note tone="warn">
        <div className="small">아래 권한은 관리자가 열어야 합니다.</div>
        {fix.data.results.filter((r: any) => r.command).map((r: any) => <pre key={`${r.target}:${r.group}`} className="code-block mt8">{r.command}</pre>)}
      </Note>}
    </Card>
  )
}

function CommandsCard({ v }: { v: View }) {
  const cmds = v.commands
  const bad = cmds.filter((c) => c.check?.length)
  return (
    <Card>
      <div className="between"><b className="strong">개발자 PC 에서 연결</b>
        <Button size="xs" icon="copy" onClick={() => copy(allCommands(cmds), '명령을 모두 복사했습니다')}>모두 복사</Button></div>
      <div className="small muted mt8">터미널에서 순서대로 실행합니다. 처음 한 번은 브라우저로 Databricks 로그인이 열립니다.</div>
      <ol className="stack tight mt12" style={{ paddingLeft: 18, margin: 0 }}>
        {cmds.map((c) => <li key={c.id}>
          <div className="between"><span className="small strong">{c.title}</span>
            <Button size="xs" variant="ghost" icon="copy" onClick={() => copy(c.cmd)}>복사</Button></div>
          <pre className="code-block" style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-all', margin: '4px 0' }}>{c.cmd}</pre>
          {c.note && <div className="xsmall muted">{c.note}</div>}
        </li>)}
      </ol>
      {!!bad.length && <Note tone="err">명령 점검에 걸린 줄이 있습니다 — {bad.map((c) => `${c.title}: ${c.check!.join(', ')}`).join(' / ')}</Note>}
      <div className="xsmall muted mt8">Smart Router 는 관리자가 Agent configuration 에서 켜면 Claude Code · Codex 에 적용됩니다.</div>
    </Card>
  )
}

function UsageCard({ projectKey, gateway }: { projectKey: string; gateway?: string }) {
  const nav = useNavigate()
  const [days, setDays] = useState(30)
  const q = useQuery({ queryKey: ['coding', 'usage', projectKey, days], retry: false,
    queryFn: () => api<any>(`/api/coding/projects/${projectKey}/usage?days=${days}`) })
  const t = q.data?.totals
  const items: any[] = q.data?.items || []
  return (
    <Card>
      <div className="between"><b className="strong">사용량</b>
        <div className="chips">{[7, 30, 90].map((d) => <Chip key={d} size="sm" on={days === d} onClick={() => setDays(d)}>{d}일</Chip>)}</div></div>
      {q.isLoading && <Loading rows={2} />}
      {q.error && <div className="small muted mt8">사용량을 읽지 못했습니다 — 시스템 표(system.ai_gateway.usage) 읽기 권한이 필요합니다.</div>}
      {t && <div className="grid g4 mt12">
        <Kpi k="요청" v={fmtNum(t.requests)} d={`모델 ${fmtNum(t.model_requests)} · MCP ${fmtNum(t.mcp_calls)}`} />
        <Kpi k="토큰" v={fmtNum(t.tokens)} />
        <Kpi k="사람" v={`${t.people}명`} />
        <Kpi k="세션" v={fmtNum(t.sessions)} />
      </div>}
      {q.data && !items.length && <div className="small muted mt8">이 기간에 코딩 에이전트가 이 과제 서비스를 부른 기록이 없습니다.</div>}
      {!!items.length && <table className="tbl mt12"><thead><tr><th>코딩 에이전트</th><th>사람</th><th>요청</th><th>MCP 호출</th><th>토큰</th><th>마지막</th></tr></thead>
        <tbody>{items.map((r, i) => <tr key={i}><td className="small strong">{r.agent_label}</td><td className="small">{r.requester}</td>
          <td className="small">{fmtNum(r.requests)}</td><td className="small">{fmtNum(r.mcp_calls)}</td><td className="small">{fmtNum(r.tokens)}</td>
          <td className="xsmall muted">{fmtAgo(r.last)}</td></tr>)}</tbody></table>}
      <div className="row mt8" style={{ gap: 12 }}>
        <Button size="xs" variant="ghost" onClick={() => nav(`/projects/${projectKey}/cost`)}>과제 비용 보기</Button>
        {gateway && <a className="tp-link small" href={gateway} target="_blank" rel="noreferrer">Unity Gateway 사용량 대시보드 (Govern › Usage Dashboard › Coding Agents) ↗</a>}
      </div>
    </Card>
  )
}
