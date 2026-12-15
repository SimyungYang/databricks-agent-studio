// 관리 › 사용자 · 그룹 (T190H) — 원본 = 계정 SCIM(작업 공간에 보이는 사용자 · 계정 그룹). 셸은 보기만,
// 과제 그룹 구성원 바꾸기는 과제 › 구성원(트랙 B, 계정 그룹 직접 구성원 API)에서 같은 원본을 바꿉니다.
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Card, Details, Drawer, EmptyState, ErrorState, Loading, Pagination, toast, usePageParams, UserPicker, type DirEntry } from '../../shared/kit'
import { SingleItem } from './Config'
import { AdminPage, Ext, SearchBox, Seg, SubChips, limitText, modelName, when } from './ui'

const STATUS_SEG: [string, string][] = [['all', '전체'], ['active', '활성'], ['inactive', '퇴사 (SCIM 비활성)']]

export function AdminUsers() {
  const { '*': rest } = useParams()
  const uid = (rest || '').split('/')[0] || null
  if (uid === 'rules') return <AdminPage title="사용자"><SubChips cur="/admin/users/rules" items={[['/admin/users', '사용자'], ['/admin/users/rules', '사용자 규칙']]} />
    <SingleItem kind="user_rules" base="/admin/users/rules" tab={(rest || '').split('/')[1] || 'overview'} /></AdminPage>
  return <UserList uid={uid} />
}

function UserList({ uid }: { uid: string | null }) {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [status, setStatus] = useState('all')
  const pg = usePageParams(20, 'u')
  const list = useQuery({ queryKey: ['admin', 'users', q, status, pg.page, pg.size],
    queryFn: () => api<any>(`/api/admin/users?q=${encodeURIComponent(q)}&status=${status}&page=${pg.page}&size=${pg.size}`) })
  const items: any[] = list.data?.items || []
  return (
    <AdminPage title="사용자" actions={<Ext cls="btn" href={list.data?.links?.account_users}>계정 콘솔에서 열기</Ext>}>
      <SubChips cur="/admin/users" items={[['/admin/users', '사용자'], ['/admin/users/rules', '사용자 규칙']]} />
      <div className="row mb12" style={{ gap: 8, flexWrap: 'wrap' }}>
        <SearchBox value={q} onChange={(v) => { setQ(v); pg.setPage(1) }} placeholder="이름 · 메일로 찾기" />
        <Seg value={status} onChange={(v) => { setStatus(v); pg.setPage(1) }} items={STATUS_SEG} />
      </div>
      {list.isLoading && <Loading rows={4} />}
      {list.error && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
      {list.data && !items.length && <EmptyState icon="user" title="조건에 맞는 사용자가 없습니다">이름 · 상태를 넓혀 보세요.</EmptyState>}
      {!!items.length && (
        <Card pad={false}>
          <table className="tbl"><thead><tr><th>이름</th><th>플랫폼 역할</th><th>과제</th><th>가진 것</th><th>마지막 앱 기록</th><th>상태</th></tr></thead>
            <tbody>{items.map((u) => (
              <tr key={u.id} className="click" onClick={() => nav(`/admin/users/${u.id}`)}>
                <td><div className="name">{u.name}</div><div className="desc">{u.email}</div></td>
                <td><Badge tone={u.is_admin ? 'info' : 'outline'}>{u.is_admin ? '관리자' : '사용자'}</Badge></td>
                <td className="small">{u.projects.length ? u.projects.map((p: any) => `${p.key} ${p.role_label}`).join(' · ') : '—'}</td>
                <td className="small">{u.owns_projects.length ? `과제 ${u.owns_projects.length}개` : '—'}</td>
                <td className="small muted">{when(u.last_app_activity)}</td>
                <td><Badge tone={!u.active ? 'warn' : u.idle ? 'neutral' : 'ok'}>{!u.active ? '퇴사 (SCIM 비활성)' : u.idle ? `미접속 ${list.data?.idle_days || 30}일` : '활성'}</Badge></td>
              </tr>))}
            </tbody></table>
        </Card>
      )}
      {!!items.length && <Pagination page={pg.page} size={pg.size} total={list.data?.total || 0} onPage={pg.setPage} onSize={pg.setSize} />}
      <Details rows={[['원본', list.data?.source || '작업 공간 SCIM'], ['관리자', '계정 그룹 admins 구성원'], ['과제 역할', '계정 그룹 agt-<과제>-owners · developers · users'],
        ['마지막 앱 기록', '앱 감사 표의 마지막 기록 — Databricks 로그인 기록이 아님'], ['미접속', `사용자 규칙의 ${list.data?.idle_days || 30}일 기준 — 표시만`]]} />
      {uid && <UserDrawer uid={uid} onClose={() => nav('/admin/users')} />}
    </AdminPage>
  )
}

function UserDrawer({ uid, onClose }: { uid: string; onClose: () => void }) {
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['admin', 'user', uid], queryFn: () => api<any>(`/api/admin/users/${uid}`) })
  const u = q.data
  return (
    <Drawer title={u?.name || '사용자'} onClose={onClose} wide>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} />}
      {u && <>
        <div className="row mb12" style={{ gap: 6 }}>
          <Badge tone={u.is_admin ? 'info' : 'outline'}>{u.is_admin ? '관리자' : '사용자'}</Badge>
          <Badge tone={u.active ? 'ok' : 'warn'}>{u.active ? '활성' : '퇴사 (SCIM 비활성)'}</Badge>
        </div>
        <div className="kv-row"><span className="k">메일</span><span className="v">{u.email}</span></div>
        <div className="kv-row"><span className="k">과제와 역할</span><span className="v">{u.projects.length ? u.projects.map((p: any) => `${p.key} ${p.role_label}`).join(' · ') : '없음 — 과제 › 구성원에서 넣습니다'}</span></div>
        <b className="strong mt16" style={{ display: 'block' }}>가진 것</b>
        {!u.owns.projects.length && !u.owns.agents.length && <div className="small muted mt8">가진 과제 · 에이전트가 없습니다</div>}
        {!!(u.owns.projects.length || u.owns.agents.length) && (
          <table className="tbl mt8"><thead><tr><th>종류</th><th>이름</th><th>과제</th></tr></thead><tbody>
            {u.owns.projects.map((p: any) => <tr key={p.key} className="click" onClick={() => nav(`/projects/${p.key}`)}><td className="small">과제</td><td className="name">{p.name}</td><td className="small">{p.key}</td></tr>)}
            {u.owns.agents.map((a: any) => <tr key={a.id} className="click" onClick={() => nav(`/agents/${a.id}`)}><td className="small">에이전트</td><td className="name">{a.name}</td><td className="small">{a.project_key}</td></tr>)}
          </tbody></table>)}
        {!u.active && !!(u.owns.projects.length || u.owns.agents.length) && <div className="note warn mt8 small">퇴사 처리된 사람이 가진 것이 있습니다 — 과제 › 구성원에서 오너를 바꾸세요.</div>}
        <b className="strong mt16" style={{ display: 'block' }}>최근 기록</b>
        {!u.recent.length ? <div className="small muted mt8">앱 감사 기록이 없습니다</div> : (
          <table className="tbl mt8"><thead><tr><th>언제</th><th>무엇을</th><th>대상</th></tr></thead><tbody>
            {u.recent.map((e: any, i: number) => <tr key={i}><td className="small muted">{when(e.at)}</td><td className="small">{e.kind}</td><td className="small">{e.target}</td></tr>)}
          </tbody></table>)}
        <PersonLimits uid={uid} />
        <Details rows={[['그룹', (u.groups || []).join(', ')], ['권한', (u.entitlements || []).join(', ') || '—'], ['SCIM ID', u.id]]} />
      </>}
    </Drawer>
  )
}

const KIND_SEG: [string, string][] = [['agent', '과제 · 플랫폼 그룹'], ['all', '모든 그룹 찾기']]

export function AdminGroups() {
  const nav = useNavigate()
  const { '*': rest } = useParams()
  const gid = (rest || '').split('/')[0] || null
  const [q, setQ] = useState('')
  const [kind, setKind] = useState('agent')
  const list = useQuery({ queryKey: ['admin', 'groups', q, kind], enabled: kind === 'agent' || q.length > 1,
    queryFn: () => api<any>(`/api/admin/groups?q=${encodeURIComponent(q)}&kind=${kind}`) })
  const items: any[] = list.data?.items || []
  const pg = usePageParams(50, 'g')
  const rows = items.slice((pg.page - 1) * pg.size, pg.page * pg.size)
  return (
    <AdminPage title="그룹" actions={<Ext cls="btn" href={list.data?.links?.account_groups}>계정 콘솔에서 열기</Ext>}>
      <SubChips cur={rest === 'roles' ? '/admin/groups/roles' : '/admin/groups'} items={[['/admin/groups', '그룹'], ['/admin/groups/roles', '역할 매핑']]} />
      {rest === 'roles' ? <RoleMap map={list.data?.role_map} /> : <>
        <div className="row mb12" style={{ gap: 8 }}>
          <SearchBox value={q} onChange={(v) => { setQ(v); pg.setPage(1) }} placeholder="그룹 이름으로 찾기" />
          <Seg value={kind} onChange={setKind} items={KIND_SEG} />
        </div>
        {list.isLoading && <Loading rows={4} />}
        {list.error && <ErrorState error={list.error} onRetry={() => list.refetch()} />}
        {kind === 'all' && q.length < 2 && <div className="small muted">두 글자 이상 넣으면 모든 계정 그룹에서 찾습니다.</div>}
        {list.data && !items.length && <EmptyState icon="users" title="조건에 맞는 그룹이 없습니다" />}
        {!!rows.length && <Card pad={false}><table className="tbl"><thead><tr><th>그룹</th><th>역할</th><th>인원</th><th>쓰는 곳</th><th>원본</th></tr></thead>
          <tbody>{rows.map((g) => (
            <tr key={g.id} className="click" onClick={() => nav(`/admin/groups/${g.id}`)}>
              <td><div className="name mono">{g.name}</div></td>
              <td className="small">{g.role_label || '—'}</td>
              <td className="small">{g.members_n.toLocaleString()}명</td>
              <td className="small">{g.kind === 'platform' ? '관리 콘솔' : g.project_name || g.project_key || '—'}</td>
              <td><Badge tone="outline">{g.source === 'account' ? '계정 그룹' : '작업 공간 그룹'}</Badge></td>
            </tr>))}</tbody></table></Card>}
        {items.length > pg.size && <Pagination page={pg.page} size={pg.size} total={items.length} onPage={pg.setPage} onSize={pg.setSize} />}
        <Details rows={[['원본', list.data?.source || '계정 그룹'], ['구성원 바꾸기', '과제 그룹 = 과제 › 구성원 · 그 밖 = 계정 콘솔']]} />
      </>}
      {gid && gid !== 'roles' && <GroupDrawer gid={gid} onClose={() => nav('/admin/groups')} />}
    </AdminPage>
  )
}

function RoleMap({ map }: { map?: Record<string, string> }) {
  const m = map || { owners: 'agt-<과제>-owners', developers: 'agt-<과제>-developers', users: 'agt-<과제>-users', admin: 'admins' }
  return (
    <Card pad={false}>
      <table className="tbl"><thead><tr><th>역할</th><th>계정 그룹</th><th>정하는 곳</th></tr></thead><tbody>
        <tr><td className="name">과제 오너</td><td className="mono small">{m.owners}</td><td className="small">과제 준비 Job 이 과제마다 만듦</td></tr>
        <tr><td className="name">만드는 사람</td><td className="mono small">{m.developers}</td><td className="small">과제 준비 Job 이 과제마다 만듦</td></tr>
        <tr><td className="name">쓰는 사람</td><td className="mono small">{m.users}</td><td className="small">과제 준비 Job 이 과제마다 만듦</td></tr>
        <tr><td className="name">관리자</td><td className="mono small">{m.admin}</td><td className="small">앱 설정 (배포 값)</td></tr>
      </tbody></table>
    </Card>
  )
}

function GroupDrawer({ gid, onClose }: { gid: string; onClose: () => void }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'group', gid], queryFn: () => api<any>(`/api/admin/groups/${gid}`) })
  const g = q.data
  const [add, setAdd] = useState<DirEntry[]>([])
  const done = (m: string) => () => { toast(m); setAdd([]); qc.invalidateQueries({ queryKey: ['admin', 'group', gid] }); qc.invalidateQueries({ queryKey: ['admin', 'groups'] }) }
  // 과제 그룹 구성원 = 과제 › 구성원과 같은 쓰기(계정 그룹 직접 구성원 API, 셸 SP = 과제 그룹 관리자). 역할은 그룹이 정함
  const put = useMutation({ mutationFn: (email: string) => api(`/api/projects/${g.project_key}/members`, { method: 'POST', json: { email, role: g.role } }),
    onSuccess: done('넣었습니다 — 과제 역할이 이 그룹 역할로 바뀝니다 · 감사에 남겼습니다') })
  const drop = useMutation({ mutationFn: (pid: string) => api(`/api/projects/${g.project_key}/members/${pid}`, { method: 'DELETE' }),
    onSuccess: done('뺐습니다 — 이 과제의 모든 역할에서 빠집니다 · 감사에 남겼습니다') })
  const canWrite = g?.kind === 'project' && !!g?.project_key
  return (
    <Drawer title={g?.name || '그룹'} onClose={onClose} wide>
      {q.isLoading && <Loading rows={4} />}
      {q.error && <ErrorState error={q.error} />}
      {g && <>
        <div className="kv-row"><span className="k">역할</span><span className="v">{g.role_label || '—'}</span></div>
        <div className="kv-row"><span className="k">구성원</span><span className="v">{g.members.length}명 · 그룹</span></div>
        <div className="kv-row"><span className="k">바꾸는 곳</span><span className="v">{g.change_where}
          {g.kind === 'project' && g.project_key && <> · <a className="tp-link" onClick={() => nav(`/projects/${g.project_key}/members`)}>과제 › 구성원 열기</a></>}</span></div>
        {canWrite && <div className="row mt12" style={{ gap: 8, alignItems: 'flex-start' }}>
          <div style={{ flex: 1 }}><UserPicker value={add} onChange={setAdd} single placeholder={`${g.role_label} 로 넣을 사람 찾기`} /></div>
          <Button variant="primary" disabled={!add.length || !add[0].email || put.isPending} onClick={() => put.mutate(add[0].email!)}>넣기</Button></div>}
        {!g.members.length ? <EmptyState icon="users" title="구성원이 없습니다" /> : (
          <table className="tbl mt12"><thead><tr><th>이름</th><th>종류</th>{canWrite && <th />}</tr></thead><tbody>
            {g.members.map((m: any) => <tr key={m.id}><td className="name">{m.name}</td><td className="small">{({ user: '사람', sp: '서비스 주체', group: '그룹' } as any)[m.kind]}</td>
              {canWrite && <td>{m.kind === 'user' && <Button size="xs" variant="ghost" disabled={drop.isPending} onClick={() => drop.mutate(m.id)}>빼기</Button>}</td>}</tr>)}
          </tbody></table>)}
        {(put.error || drop.error) && <ErrorState error={put.error || drop.error} compact />}
      </>}
    </Drawer>
  )
}

/** 개인 한도 — 이 사람이 속한 과제의 모델 서비스마다 Unity AI Gateway 사람 규칙(있으면) 또는 사람마다 기본 */
function PersonLimits({ uid }: { uid: string }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'user-limits', uid], queryFn: () => api<any>(`/api/admin/users/${uid}/limits`) })
  const [ed, setEd] = useState<{ project_key: string; leaf: string; requests: string } | null>(null)
  const save = useMutation({
    mutationFn: (v: { project_key: string; leaf: string; requests: number | null }) => api<any>(`/api/admin/users/${uid}/limits`, { method: 'PUT', json: { ...v, period: 'minute' } }),
    onSuccess: (_r, v) => { toast(v.requests == null ? '사람 규칙을 뺐습니다 — 사람마다 기본을 따릅니다' : '개인 한도 적용을 요청했습니다 — 과제 준비 Job 이 모델 서비스에 반영합니다'); setEd(null); qc.invalidateQueries({ queryKey: ['admin', 'user-limits', uid] }) },
  })
  const items: any[] = q.data?.items || []
  return <>
    <b className="strong mt16" style={{ display: 'block' }}>개인 한도</b>
    <div className="xsmall muted">사람 한 명당 기본 {q.data?.rule_default_qpm ?? '—'}회 / 분 (사용자 규칙) — 과제 모델 서비스마다 이 사람만 다르게 정할 수 있습니다</div>
    {q.isLoading && <Loading rows={2} />}
    {q.error && <ErrorState error={q.error} compact />}
    {q.data && !items.length && <div className="small muted mt8">속한 과제가 없습니다</div>}
    {!!items.length && <table className="tbl mt8"><thead><tr><th>과제 › 모델 서비스</th><th>걸리는 한도</th><th /></tr></thead><tbody>
      {items.flatMap((p) => p.error ? [<tr key={p.project_key}><td className="small">{p.project_name}</td><td className="small muted" colSpan={2}>읽지 못함</td></tr>]
        : (p.services || []).map((s: any) => {
          const editing = ed && ed.project_key === p.project_key && ed.leaf === s.key
          return <tr key={`${p.project_key}.${s.key}`}>
            <td className="small">{p.project_name} › <span className="mono">{s.key}</span><div className="desc">{modelName(s.model)}</div></td>
            <td className="small">{editing ? <span className="row" style={{ gap: 6 }}><input type="number" className="input" style={{ width: 100 }} min={1} aria-label="개인 한도" value={ed!.requests} onChange={(e) => setEd({ ...ed!, requests: e.target.value })} />회 / 분</span>
              : s.applies === 'own' ? <><Badge tone="info">이 사람만</Badge> {s.own.map(limitText).join(' · ')}</> : s.applies === 'default' ? <span className="muted">사람마다 기본 · {s.default.map(limitText).join(' · ')}</span> : <span className="muted">한도 없음</span>}</td>
            <td><div className="row nowrap" style={{ gap: 4 }}>{editing ? <>
              <Button size="xs" variant="primary" disabled={!(Number(ed!.requests) >= 1) || save.isPending} onClick={() => save.mutate({ project_key: p.project_key, leaf: s.key, requests: Number(ed!.requests) })}>적용</Button>
              <Button size="xs" variant="ghost" onClick={() => setEd(null)}>취소</Button></> : <>
              <Button size="xs" onClick={() => setEd({ project_key: p.project_key, leaf: s.key, requests: String(s.own[0]?.requests ?? q.data?.rule_default_qpm ?? 120) })}>{s.applies === 'own' ? '바꾸기' : '정하기'}</Button>
              {s.applies === 'own' && <Button size="xs" variant="ghost" disabled={save.isPending} onClick={() => save.mutate({ project_key: p.project_key, leaf: s.key, requests: null })}>기본으로</Button>}</>}</div></td>
          </tr>
        }))}
    </tbody></table>}
    {save.error && <ErrorState error={save.error} compact />}
  </>
}
