// 관리 › 공지 · 승인 규칙 · 기본값 (T190H) — 앱 설정 항목(Lakebase core.admin_items): 새로 만들기(빈 값에서) → 초안 저장 →
// 필수 칸 확인 → 게시(버전) · 보관 · 되살리기 · 삭제(이름 확인). 모든 동작은 감사에 남습니다. 목업 aeBlank/aeCreate 규칙.
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '../../api/client'
import { Badge, Button, Card, Details, EmptyState, ErrorState, Field, Loading, Modal, Toggle, toast, type DirEntry, UserPicker, type Tone } from '../../shared/kit'
import { AdminPage, useOptions, when } from './ui'

export type Kind = 'notice' | 'approval_rule' | 'defaults' | 'guard_set' | 'user_rules'
/** 하나뿐인 설정 (id = 종류) — 새로 만들기 · 보관 · 삭제 없음 */
export const SINGLE: Kind[] = ['defaults', 'user_rules']
type In = 'text' | 'multi' | 'sel' | 'chips' | 'tog' | 'num' | 'dt' | 'groups' | 'model' | 'scope' | 'tier' | 'list' | 'gset'
export interface FieldDef { k: string; l: string; in: In; sec: string; opts?: string; hint?: string; unit?: string; min?: number; max?: number; show?: (v: any) => boolean; mono?: boolean }

export const FIELDS: Record<Kind, { secs: [string, string][]; rows: FieldDef[] }> = {
  notice: {
    secs: [['msg', '내용'], ['who', '대상'], ['when', '기간 · 예약']],
    rows: [
      { sec: 'msg', k: 'title', l: '제목', in: 'text' },
      { sec: 'msg', k: 'body', l: '본문', in: 'multi' },
      { sec: 'msg', k: 'kind', l: '종류', in: 'sel', opts: 'kind' },
      { sec: 'msg', k: 'link', l: '링크', in: 'text', hint: 'https 주소나 앱 안 경로 · 비우면 없음', mono: true },
      { sec: 'who', k: 'roles', l: '대상 역할', in: 'chips', opts: 'roles' },
      { sec: 'who', k: 'groups', l: '대상 그룹', in: 'groups', hint: '비우면 대상 역할의 모든 사람' },
      { sec: 'who', k: 'where', l: '보일 곳', in: 'sel', opts: 'where' },
      { sec: 'who', k: 'dismiss', l: '닫기 허용', in: 'tog', hint: '끄면 기간 동안 위 띠를 닫을 수 없습니다 — 점검 · 긴급에' },
      { sec: 'when', k: 'starts', l: '시작', in: 'dt', mono: true },
      { sec: 'when', k: 'ends', l: '끝', in: 'dt', mono: true },
    ],
  },
  approval_rule: {
    secs: [['tgt', '대상'], ['cond', '조건'], ['who', '승인자'], ['to', '만료'], ['ch', '알림']],
    rows: [
      { sec: 'tgt', k: 'target', l: '대상', in: 'sel', opts: 'target' },
      { sec: 'tgt', k: 'scope', l: '적용 범위', in: 'scope' },
      { sec: 'cond', k: 'cond', l: '조건', in: 'sel', opts: 'cond' },
      { sec: 'cond', k: 'amount', l: '금액 기준', in: 'num', unit: '원', min: 0, show: (v) => v.cond === 'amount', hint: '하네스 금액 조건은 새 기능이 필요합니다' },
      { sec: 'who', k: 'approver', l: '승인자', in: 'sel', opts: 'approver' },
      { sec: 'who', k: 'approver_groups', l: '지정 그룹', in: 'groups', show: (v) => v.approver === 'group' },
      { sec: 'to', k: 'expire_hours', l: '만료 시간', in: 'num', unit: '시간', min: 1, max: 336 },
      { sec: 'to', k: 'on_expire', l: '지나면', in: 'sel', opts: 'on_expire' },
      { sec: 'to', k: 'remind_pct', l: '미리 알림', in: 'num', unit: '% 지났을 때', min: 10, max: 90 },
      { sec: 'ch', k: 'channels', l: '승인 채널', in: 'chips', opts: 'channels' },
    ],
  },
  defaults: {
    secs: [['gen', '일반'], ['ai', 'AI 도우미'], ['proj', '과제 기본값'], ['conn', '연결'], ['cost', '비용 표시']],
    rows: [
      { sec: 'gen', k: 'lang', l: '조직 기본 언어', in: 'sel', opts: 'lang', hint: '사용자가 내 설정에서 언어를 고르지 않으면 이 언어로 보입니다' },
      { sec: 'gen', k: 'tz', l: '시간대', in: 'sel', opts: 'tz', hint: 'Jobs 일정 시간대에도 씁니다' },
      { sec: 'gen', k: 'uc_name_tag', l: 'UC 표시 이름 태그 쓰기', in: 'tog', hint: '끄면 표 · 스키마는 실제 이름 + 설명 첫 줄로 보입니다' },
      { sec: 'ai', k: 'ai_on', l: 'AI 도우미 켜기', in: 'tog', hint: '끄면 AI 로 채우기 · 추천 줄 · 도우미 창이 모두 숨겨집니다' },
      { sec: 'ai', k: 'ai_model', l: '쓰는 모델', in: 'model', hint: '호출은 Unity AI Gateway 를 거칩니다' },
      { sec: 'ai', k: 'ai_genie_per_user_day', l: 'Genie 사용자별 하루 질문 수', in: 'num', unit: '회 / 하루', min: 1, max: 1000, hint: '홈 질문 · 도우미가 Genie 에 묻는 횟수 — 넘으면 내일 다시 쓸 수 있습니다' },
      { sec: 'proj', k: 'p_model', l: '과제 기본 모델', in: 'model' },
      { sec: 'proj', k: 'p_profile', l: '과제 기본 하네스 프로필', in: 'sel', opts: 'profile' },
      { sec: 'proj', k: 'p_budget_usd', l: '과제 기본 월 예산', in: 'num', unit: 'USD (목록가)', min: 1, hint: '새 과제의 계정 예산 처음 값' },
      { sec: 'proj', k: 'p_tier', l: '과제 기본 정책 등급', in: 'tier' },
      { sec: 'proj', k: 'p_gset', l: '과제 기본 가드레일 세트', in: 'gset', hint: '과제 승인 창의 처음 값 — 개인정보를 다루는 과제는 승인 창에서 개인정보 강화로 바뀝니다' },
      { sec: 'conn', k: 'http_allowed_domains', l: '인증 없는 HTTP 연결 허용 도메인', in: 'list', mono: true, hint: '한 줄에 하나 · *.example.com 은 하위 도메인 전체 · 비우면 관리자만 인증 없는 연결을 만들 수 있습니다' },
      { sec: 'cost', k: 'krw_per_usd', l: '원화 참고 환율', in: 'num', unit: '원 / 1 USD', min: 100, max: 5000, hint: '예산 · 비용은 USD 기준입니다. 넣으면 과제 비용 · 현황 대시보드에 원화 참고값이 함께 보이고, 비우면 원화를 숨깁니다' },
    ],
  },
  guard_set: {
    secs: [['what', '어떤 세트'], ['pii', '개인정보 가리기 · 막기'], ['guard', '한국 개인정보 · 프롬프트 공격'], ['act', '걸리면']],
    rows: [
      { sec: 'what', k: 'desc', l: '설명', in: 'text', hint: '어떤 과제에 쓰는 세트인지 한 줄로' },
      { sec: 'pii', k: 'pii_action', l: '개인정보 처리', in: 'sel', opts: 'pii_action', hint: 'Unity AI Gateway 민감 정보 탐지 정책 — 요청 · 답변 양쪽' },
      { sec: 'pii', k: 'pii_classifiers', l: '개인정보 종류', in: 'chips', opts: 'pii_classifiers', show: (v) => !!v.pii_action },
      { sec: 'guard', k: 'kr_pii', l: '한국 개인정보 막기', in: 'chips', opts: 'kr_pii', hint: '맞춤 Python 정책 — 주민등록번호 같은 한국 형식' },
      { sec: 'guard', k: 'prompt_attack', l: '프롬프트 공격 막기', in: 'tog' },
      { sec: 'act', k: 'mode', l: '걸리면', in: 'sel', opts: 'mode', hint: '기록만이면 막지 않고 판정만 남깁니다 — 감사 › 가드레일 판정에서 봅니다' },
      { sec: 'act', k: 'msg', l: '막을 때 보일 문장', in: 'text' },
    ],
  },
  user_rules: {
    secs: [['acc', '접근'], ['lim', '기본 한도'], ['idle', '장기 미접속']],
    rows: [
      { sec: 'acc', k: 'access', l: '접근 허용', in: 'sel', opts: 'access', hint: '적용 = Agent Studio 앱 사용 권한(CAN USE) — 바꾸면 관리자 승인 뒤 앱 권한에 반영합니다' },
      { sec: 'acc', k: 'access_groups', l: '허용 그룹', in: 'groups', show: (v) => v.access === 'groups' },
      { sec: 'lim', k: 'rate_qpm', l: '사람 한 명당 기본 한도', in: 'num', unit: '회 / 분', min: 10, max: 1000, hint: '새 과제 모델 서비스의 사람마다 기본 규칙 처음 값 — 과제마다 바꾸기는 과제 › 모델 · 한도, 사람마다는 사용자 › 개인 한도' },
      { sec: 'idle', k: 'idle_days', l: '미접속 표시', in: 'num', unit: '일', min: 30, max: 365, hint: '표시만 — 계정 해제는 계정 콘솔 · IdP 에서 합니다' },
    ],
  },
}

const ST: Record<string, [string, Tone]> = { draft: ['초안', 'neutral'], published: ['게시됨', 'ok'], archived: ['보관됨', 'plain'] }
const NOTICE_ST = (v: any, status: string, now: string): [string, Tone] => {
  if (status !== 'published') return ST[status] || [status, 'plain']
  if (v?.starts && v.starts > now) return ['예약', 'info']
  if (v?.ends && v.ends < now) return ['끝남', 'plain']
  return ['게시 중', 'ok']
}
export function nowKst(d = new Date()): string {
  const k = new Date(d.getTime() + 9 * 3600_000)
  return k.toISOString().slice(0, 16).replace('T', ' ')
}

function useLookups() {
  const opt = useOptions()
  const models = useQuery({ queryKey: ['models', 'available', 'admin'], retry: false, staleTime: 600_000, queryFn: () => api<any>('/api/models/available') })
  const tiers = useQuery({ queryKey: ['policy', 'tiers'], staleTime: 600_000, queryFn: () => api<any>('/api/policy/tiers') })
  const projects = useQuery({ queryKey: ['console', 'projects'], staleTime: 120_000, queryFn: () => api<any>('/api/console/projects') })
  const gsets = useQuery({ queryKey: ['policy', 'guard-sets'], staleTime: 120_000, queryFn: () => api<any>('/api/policy/guard-sets') })
  return useMemo(() => {
    const o = opt.data || {}
    const pairs = (m?: Record<string, string>) => Object.entries(m || {})
    return {
      ready: !!opt.data,
      sel: (kind: Kind, key: string): [string, string][] => key === 'tz' ? [['Asia/Seoul', 'Asia/Seoul'], ['UTC', 'UTC']] : pairs((o[kind] || {})[key]),
      models: ((models.data?.items || []) as any[]).map((m) => [m.name, m.label || m.display_name || m.name.replace('system.ai.', '')] as [string, string]),
      tiers: ((tiers.data?.items || []) as any[]).map((t) => [t.id, t.label] as [string, string]),
      gsets: ((gsets.data?.items || []) as any[]).map((g) => [g.id, g.label] as [string, string]),
      projects: ((projects.data?.items || []) as any[]).filter((p) => p.status === 'active').map((p) => [p.key, p.name] as [string, string]),
    }
  }, [opt.data, models.data, tiers.data, projects.data, gsets.data])
}

/** 값 한 칸 → 사람 말 (개요 · 바뀐 점에 씀) */
function show(f: FieldDef, v: any, L: ReturnType<typeof useLookups>, kind: Kind): string {
  if (v == null || v === '' || (Array.isArray(v) && !v.length)) return '—'
  const map = (pairs: [string, string][], x: string) => pairs.find(([k]) => k === x)?.[1] ?? x
  if (f.in === 'tog') return v ? '켜짐' : '꺼짐'
  if (f.in === 'sel') return map(L.sel(kind, f.opts!), v)
  if (f.in === 'chips') return (v as string[]).map((x) => map(L.sel(kind, f.opts!), x)).join(' · ')
  if (f.in === 'model') return map(L.models, v)
  if (f.in === 'tier') return map(L.tiers, v)
  if (f.in === 'gset') return map(L.gsets, v)
  if (f.in === 'list') return (v as string[]).join(' · ')
  if (f.in === 'scope') return (v as string[]).map((x) => (x === '*' ? '모든 과제' : map(L.projects, x))).join(' · ')
  if (f.in === 'groups') return (v as string[]).join(' · ')
  if (f.in === 'num') return `${Number(v).toLocaleString()}${f.unit ? ' ' + f.unit : ''}`
  return String(v)
}

function Input({ f, v, set, L, kind }: { f: FieldDef; v: any; set: (x: any) => void; L: ReturnType<typeof useLookups>; kind: Kind }) {
  const wide = { maxWidth: 480 }
  if (f.in === 'text' || f.in === 'dt') return <input className={`input ${f.mono ? 'mono' : ''}`} style={wide} value={v ?? ''} placeholder={f.in === 'dt' ? '2026-12-20 02:00' : ''} aria-label={f.l} onChange={(e) => set(e.target.value)} />
  if (f.in === 'multi') return <textarea className="textarea" style={wide} rows={3} value={v ?? ''} aria-label={f.l} onChange={(e) => set(e.target.value)} />
  if (f.in === 'num') return <span className="row" style={{ gap: 6 }}><input type="number" className="input" style={{ width: 140 }} value={v ?? ''} min={f.min} max={f.max} aria-label={f.l} onChange={(e) => set(e.target.value === '' ? (f.k === 'krw_per_usd' ? null : '') : Number(e.target.value))} />{f.unit && <span className="small">{f.unit}</span>}</span>
  if (f.in === 'tog') return <span className="row" style={{ gap: 6 }}><Toggle on={!!v} label={f.l} onChange={set} /><span className="small">{v ? '켜짐' : '꺼짐'}</span></span>
  const sel = (pairs: [string, string][]) => (
    <select className="select" style={{ maxWidth: 360 }} value={v ?? ''} aria-label={f.l} onChange={(e) => set(e.target.value)}>
      {(v === '' || v == null || !pairs.some(([k]) => k === v)) && <option value={v ?? ''}>{v ? v : '고르세요'}</option>}
      {pairs.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
    </select>)
  if (f.in === 'sel') return sel(L.sel(kind, f.opts!))
  if (f.in === 'model') return sel(L.models)
  if (f.in === 'tier') return sel(L.tiers)
  if (f.in === 'gset') return sel(L.gsets)
  if (f.in === 'list') return <ListInput v={v} set={set} label={f.l} />
  if (f.in === 'chips' || f.in === 'scope') {
    const pairs: [string, string][] = f.in === 'scope' ? [['*', '모든 과제'], ...L.projects] : L.sel(kind, f.opts!)
    const cur: string[] = v || []
    const flip = (k: string) => set(f.in === 'scope' && k === '*' ? (cur.includes('*') ? [] : ['*'])
      : cur.includes(k) ? cur.filter((x) => x !== k) : [...cur.filter((x) => !(f.in === 'scope' && x === '*')), k])
    return <div className="chips">{pairs.slice(0, 40).map(([k, l]) => <button key={k} type="button" className={`chip sm ${cur.includes(k) ? 'on' : ''}`} aria-pressed={cur.includes(k)} onClick={() => flip(k)}>{l}</button>)}</div>
  }
  if (f.in === 'groups') {
    const cur: DirEntry[] = (v || []).map((name: string) => ({ kind: 'group', name }))
    return <div style={wide}><UserPicker kind="group" value={cur} onChange={(x) => set(x.map((d) => d.name))} placeholder="그룹 찾기" /></div>
  }
  return null
}

/** 한 줄에 하나 — 입력 중에는 글 그대로 두고, 칸을 벗어날 때 목록으로 */
function ListInput({ v, set, label }: { v: any; set: (x: any) => void; label: string }) {
  const [t, setT] = useState(((v || []) as string[]).join('\n'))
  useEffect(() => { setT(((v || []) as string[]).join('\n')) }, [JSON.stringify(v)])  // eslint-disable-line react-hooks/exhaustive-deps
  return <textarea className="textarea mono" style={{ maxWidth: 480 }} rows={4} value={t} aria-label={label} placeholder="api.example.com"
    onChange={(e) => setT(e.target.value)} onBlur={() => set(t.split(/[\n,]/).map((x) => x.trim()).filter(Boolean))} />
}

const TITLES: Record<Kind, string> = { notice: '공지', approval_rule: '승인 규칙', defaults: '기본값', guard_set: '가드레일 세트', user_rules: '사용자 규칙' }
const NEW_LABEL: Record<Kind, string> = { notice: '새 공지', approval_rule: '규칙 추가', defaults: '', guard_set: '세트 추가', user_rules: '' }
const NEW_NOTE: Record<Kind, string> = {
  notice: '대상은 비어 있습니다 — 대상 역할을 고르고 본문을 쓴 뒤 게시하세요. 기간은 오늘부터 7일 · 종류는 안내로 시작합니다',
  approval_rule: '기본값에서 시작합니다 — 대상을 고르고 승인자 · 만료를 정해 게시하세요',
  defaults: '',
  guard_set: '가드레일은 비어 있습니다 — 개인정보 · 한국 개인정보 · 프롬프트 공격 중 하나 이상을 켜고 게시하세요. 걸리면 기록만으로 시작합니다',
  user_rules: '',
}

/** 공지 · 승인 규칙 목록 + 상세. base = 이 화면 주소(/admin/notice · /admin/announcements …) */
export function ConfigMenu({ kind, base, rest: restIn, bare }: { kind: Exclude<Kind, 'defaults' | 'user_rules'>; base: string; rest?: string; bare?: boolean }) {
  const { '*': restP } = useParams()
  const rest = restIn ?? restP
  const id = (rest || '').split('/')[0] || null
  const tab = (rest || '').split('/')[1] || 'overview'
  const body = id ? <ItemDetail kind={kind} id={id} base={base} tab={tab} /> : <ItemList kind={kind} base={base} />
  return bare ? body : <AdminPage title={TITLES[kind]}>{body}</AdminPage>
}

/** 하나뿐인 설정을 다른 화면 안에 (관리 › 사용자 › 사용자 규칙) */
export function SingleItem({ kind, base, tab }: { kind: 'defaults' | 'user_rules'; base: string; tab: string }) {
  return <ItemDetail kind={kind} id={kind} base={base} tab={tab || 'overview'} />
}

/** 세트 한 줄 요약 — 개인정보 n종 가림 · 한국 개인정보 n종 · 프롬프트 공격 */
export function gsetText(v: any, L?: { sel: (k: Kind, key: string) => [string, string][] }): string {
  const act = v.pii_action ? (L ? (L.sel('guard_set', 'pii_action').find(([k]) => k === v.pii_action)?.[1] ?? v.pii_action) : v.pii_action) : ''
  const parts = [act ? `개인정보 ${(v.pii_classifiers || []).length}종 ${act}` : '', (v.kr_pii || []).length ? `한국 개인정보 ${(v.kr_pii || []).length}종` : '', v.prompt_attack ? '프롬프트 공격' : '']
  return parts.filter(Boolean).join(' · ') || '없음'
}

function ItemList({ kind, base }: { kind: Kind; base: string }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const L = useLookups()
  const [f, setF] = useState('active')
  const [nw, setNw] = useState<string | null>(null)
  const q = useQuery({ queryKey: ['admin', 'items', kind], queryFn: () => api<any>(`/api/admin/items/${kind}`) })
  const create = useMutation({
    mutationFn: (name: string) => api<any>(`/api/admin/items/${kind}`, { method: 'POST', json: { name } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['admin', 'items', kind] }); setNw(null); toast(`"${r.name}" 초안을 만들었습니다 — 빨간 칸을 채운 뒤 게시하세요`); nav(`${base}/${r.id}/settings`) },
  })
  const seed = useMutation({ mutationFn: () => api<any>(`/api/admin/items/${kind}/seed`, { method: 'POST' }),
    onSuccess: (r) => { toast(r.count ? `기본 ${kind === 'guard_set' ? '세트' : '규칙'} ${r.count}개를 게시했습니다 — 감사에 남겼습니다` : `기본 ${kind === 'guard_set' ? '세트' : '규칙'}가 이미 모두 있습니다`); qc.invalidateQueries({ queryKey: ['admin', 'items', kind] }); qc.invalidateQueries({ queryKey: ['policy', 'guard-sets'] }) } })
  const uses = useQuery({ queryKey: ['admin', 'gset-uses'], enabled: kind === 'guard_set', staleTime: 60_000, queryFn: () => api<any>('/api/admin/guard-sets/uses') })
  const all: any[] = q.data?.items || []
  const now = nowKst()
  const rows = all.filter((i) => f === 'all' || (f === 'archived' ? i.status === 'archived' : f === 'draft' ? i.status === 'draft' : i.status !== 'archived'))
  const F = FIELDS[kind]
  const filters: [string, string][] = [['active', '사용 중 · 초안'], ['draft', '초안'], ['archived', '보관됨'], ['all', '전체']]
  return <>
    <div className="between mb12">
      <div className="chips">{filters.map(([k, l]) => <button key={k} type="button" className={`chip ${f === k ? 'on' : ''}`} onClick={() => setF(k)}>{l}{k === 'archived' && q.data?.counts?.archived ? ` ${q.data.counts.archived}` : ''}</button>)}</div>
      <div className="row" style={{ gap: 6 }}>{(kind === 'approval_rule' || kind === 'guard_set') && <Button disabled={seed.isPending} onClick={() => seed.mutate()}>{kind === 'guard_set' ? '기본 세트 불러오기' : '기본 규칙 불러오기'}</Button>}
        <Button variant="primary" icon="plus" onClick={() => setNw('')}>{NEW_LABEL[kind]}</Button></div>
    </div>
    {q.isLoading && <Loading rows={4} />}
    {q.error && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
    {q.data && !rows.length && <EmptyState icon={kind === 'notice' ? 'bell' : 'approval'} title="항목이 없습니다" action={<Button size="sm" onClick={() => setNw('')}>{NEW_LABEL[kind]}</Button>} />}
    {!!rows.length && <Card pad={false}><table className="tbl"><thead><tr>
      {kind === 'notice' ? <><th>공지</th><th>대상</th><th>기간</th></> : kind === 'guard_set' ? <><th>세트</th><th>가드레일</th><th>걸리면</th><th>고른 과제</th></> : <><th>규칙</th><th>조건</th><th>승인자</th><th>만료</th></>}<th>버전</th><th>상태</th></tr></thead>
      <tbody>{rows.map((i) => {
        const v = i.values || {}
        const [sl, st] = kind === 'notice' ? NOTICE_ST(i.published, i.status, now) : (ST[i.status] || [i.status, 'plain' as Tone])
        const fd = (k: string) => F.rows.find((r) => r.k === k)!
        return <tr key={i.id} className="click" onClick={() => nav(`${base}/${i.id}/overview`)}>
          {kind === 'notice' ? <>
            <td><div className="name">{v.title || i.name}</div><div className="desc">{show(fd('kind'), v.kind, L, kind)} · {show(fd('where'), v.where, L, kind)}</div></td>
            <td className="small">{show(fd('roles'), v.roles, L, kind)}</td>
            <td className="small">{(v.starts || '').slice(5)} ~ {(v.ends || '').slice(5)}</td></> : kind === 'guard_set' ? <>
            <td><div className="name">{i.name}{uses.data?.default === i.id && <Badge tone="info">과제 기본</Badge>}</div><div className="desc">{v.desc || '—'}</div></td>
            <td className="small">{gsetText(v, L)}</td>
            <td className="small">{show(fd('mode'), v.mode, L, kind)}</td>
            <td className="small">{(uses.data?.uses?.[i.id] || []).length ? `${uses.data.uses[i.id].length}개` : '—'}</td></> : <>
            <td><div className="name">{i.name}</div><div className="desc">{show(fd('target'), v.target, L, kind)}</div></td>
            <td className="small">{v.cond === 'amount' ? `₩${Number(v.amount || 0).toLocaleString()} 넘으면` : show(fd('cond'), v.cond, L, kind)}</td>
            <td className="small">{show(fd('approver'), v.approver, L, kind)}</td>
            <td className="small">{v.expire_hours}시간 · {show(fd('on_expire'), v.on_expire, L, kind)}</td></>}
          <td className="small">{i.version ? `v${i.version}` : '—'}{i.has_draft && i.version ? ' · 초안 있음' : ''}</td>
          <td><Badge tone={st}>{sl}</Badge>{!!Object.keys(i.errors || {}).length && i.status === 'draft' && <div className="desc">채울 칸 {Object.keys(i.errors).length}개</div>}</td>
        </tr>
      })}</tbody></table></Card>}
    {nw !== null && <Modal title={NEW_LABEL[kind]} onClose={() => setNw(null)}
      footer={<><Button variant="ghost" onClick={() => setNw(null)}>취소</Button><Button variant="primary" disabled={nw.trim().length < 2 || create.isPending} onClick={() => create.mutate(nw.trim())}>만들고 편집</Button></>}>
      <Field label={kind === 'notice' ? '제목' : '이름'} hint={NEW_NOTE[kind]}><input className="input" autoFocus aria-label="이름" value={nw} placeholder={kind === 'notice' ? '예) 12. 28(일) 01~03시 점검 안내' : '예) 외부 메일 보내기 승인'} onChange={(e) => setNw(e.target.value)} /></Field>
      {create.error && <ErrorState error={create.error} compact />}
    </Modal>}
    <Details rows={[['원본', '앱 설정 (Lakebase) — 게시마다 버전 · 감사 기록'], ['적용', kind === 'notice' ? '게시하면 대상 사람 화면에 기간 동안 보입니다'
      : kind === 'guard_set' ? '과제 승인 · 준비 다시 적용 때 과제 스키마에 Unity Gateway 서비스 정책으로 걸리고, 그 아래 모든 모델 서비스가 상속합니다' : '하네스 사람 승인 · 작업함이 게시본을 읽습니다']]} />
  </>
}

function ItemDetail({ kind, id, base, tab }: { kind: Kind; id: string; base: string; tab: string }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const L = useLookups()
  const q = useQuery({ queryKey: ['admin', 'item', kind, id], queryFn: () => api<any>(`/api/admin/items/${kind}/${id}`) })
  const [draft, setDraft] = useState<any>(null)
  const [del, setDel] = useState<string | null>(null)
  const [memo, setMemo] = useState('')
  useEffect(() => { if (q.data) setDraft(q.data.values) }, [q.data])
  const done = (m: string) => (r: any) => { toast(m); qc.setQueryData(['admin', 'item', kind, id], (o: any) => ({ ...(o || {}), ...r })); qc.invalidateQueries({ queryKey: ['admin', 'items', kind] }); qc.invalidateQueries({ queryKey: ['admin', 'item', kind, id] }); qc.invalidateQueries({ queryKey: ['announcements'] }) }
  const save = useMutation({ mutationFn: (v: any) => api<any>(`/api/admin/items/${kind}/${id}`, { method: 'PUT', json: v }), onSuccess: done('초안을 저장했습니다') })
  const publish = useMutation({
    mutationFn: async () => { if (dirty) await api(`/api/admin/items/${kind}/${id}`, { method: 'PUT', json: draft }); return api<any>(`/api/admin/items/${kind}/${id}/publish`, { method: 'POST', json: { memo } }) },
    onSuccess: (r) => { done(`v${r.version} 게시했습니다 — 감사에 남겼습니다`)(r); setMemo('') },
  })
  const state = useMutation({ mutationFn: (verb: string) => api<any>(`/api/admin/items/${kind}/${id}/${verb}`, { method: 'POST' }),
    onSuccess: (r, verb) => done(verb === 'archive' ? '보관했습니다 — "보관됨"에서 되살릴 수 있습니다' : verb === 'restore' ? '되살렸습니다' : '초안을 버렸습니다')(r) })
  const rollback = useMutation({ mutationFn: (v: number) => api<any>(`/api/admin/items/${kind}/${id}/rollback/${v}`, { method: 'POST' }), onSuccess: done('그 버전 값을 초안으로 불러왔습니다 — 확인 뒤 게시하세요') })
  const remove = useMutation({ mutationFn: (name: string) => api(`/api/admin/items/${kind}/${id}?confirm=${encodeURIComponent(name)}`, { method: 'DELETE' }),
    onSuccess: () => { toast('삭제했습니다 — 감사에 남겼습니다'); qc.invalidateQueries({ queryKey: ['admin', 'items', kind] }); nav(base) } })
  if (q.isLoading || !draft) return q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : <Loading rows={5} />
  const it = q.data
  const F = FIELDS[kind]
  const dirty = JSON.stringify(draft) !== JSON.stringify(it.values)
  const errs: Record<string, string> = localErrors(kind, draft, it.errors, dirty)
  const archived = it.status === 'archived'
  const pubErr = publish.error instanceof ApiError ? (publish.error.body?.errors as Record<string, string> | undefined) : undefined
  const tabs: [string, string][] = [['overview', '개요'], ['settings', '설정'], ['versions', `버전 ${it.versions?.length || 0}`], ['audit', '감사']]
  const head = (
    <div className="between mb12">
      <div>{!SINGLE.includes(kind) && <a className="small tp-link" onClick={() => nav(base)}>‹ {TITLES[kind]} 목록</a>}
        <h2 style={{ margin: '4px 0 0' }}>{kind === 'notice' ? draft.title || it.name : it.name}</h2>
        <div className="row small mt4" style={{ gap: 6 }}><Badge tone={(ST[it.status] || [])[1] || 'plain'}>{(ST[it.status] || [it.status])[0]}</Badge>
          <span className="muted">{it.version ? `v${it.version} 게시` : SINGLE.includes(kind) ? '앱 기본값 사용 중' : '아직 게시 전'}{it.has_draft && it.version ? ' · 게시 안 한 초안 있음' : ''}{it.updated_by && it.updated_by !== 'seed' ? ` · ${it.updated_by} · ${when(it.updated_at)}` : ''}</span></div></div>
      <div className="row" style={{ gap: 6 }}>
        {!SINGLE.includes(kind) && (archived ? <Button onClick={() => state.mutate('restore')}>되살리기</Button> : <Button onClick={() => state.mutate('archive')}>보관</Button>)}
        {!SINGLE.includes(kind) && <Button variant="ghost" onClick={() => setDel('')}>삭제</Button>}
      </div>
    </div>)
  return <>
    {head}
    <div className="tabs mb12">{tabs.map(([k, l]) => <button key={k} type="button" className={`tab ${tab === k ? 'on' : ''}`} onClick={() => nav(SINGLE.includes(kind) ? `${base}/${k}` : `${base}/${id}/${k}`)}>{l}</button>)}</div>
    {tab === 'overview' && <Card>
      {F.rows.filter((r) => !r.show || r.show(draft)).map((r) => <div key={r.k} className="kv-row"><span className="k">{r.l}</span><span className="v">{show(r, (it.published || it.values)?.[r.k], L, kind)}</span></div>)}
      {!it.version && !SINGLE.includes(kind) && <div className="small muted mt8">새로 만듦 — 게시하면 처음 적용됩니다</div>}
      <div className="row mt12"><Button onClick={() => nav(SINGLE.includes(kind) ? `${base}/settings` : `${base}/${id}/settings`)} disabled={archived} title={archived ? '보관된 항목입니다' : ''}>편집</Button></div>
    </Card>}
    {tab === 'settings' && <>
      {archived && <div className="note warn mb12 small">보관된 항목입니다 — 되살린 뒤 고칩니다</div>}
      {F.secs.map(([sec, label]) => <Card key={sec} className="mb12"><b className="strong">{label}</b>
        <div className="stack mt8">{F.rows.filter((r) => r.sec === sec && (!r.show || r.show(draft))).map((r) => (
          <Field key={r.k} label={r.l} hint={r.hint} error={(pubErr && pubErr[r.k]) || errs[r.k] || null}>
            <Input f={r} v={draft[r.k]} set={(x) => setDraft({ ...draft, [r.k]: x })} L={L} kind={kind} />
          </Field>))}</div></Card>)}
      {!!it.changes?.length && !dirty && <Card className="mb12"><b className="strong">게시본과 바뀐 점</b>{it.changes.map((c: any) => { const fd = F.rows.find((r) => r.k === c.field); return fd ? <div key={c.field} className="kv-row small"><span className="k">{fd.l}</span><span className="v">{show(fd, c.from, L, kind)} → {show(fd, c.to, L, kind)}</span></div> : null })}</Card>}
      <Card><div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <input className="input" style={{ maxWidth: 320 }} aria-label="바뀐 점 메모" placeholder="바뀐 점 메모 (선택)" value={memo} onChange={(e) => setMemo(e.target.value)} />
        <Button disabled={!dirty || archived || save.isPending} onClick={() => save.mutate(draft)}>초안 저장</Button>
        <Button variant="primary" disabled={archived || !!Object.keys(errs).length || publish.isPending || (!dirty && !it.has_draft && !!it.version)}
          title={Object.keys(errs).length ? `채울 칸 ${Object.keys(errs).length}개 — 채워야 게시할 수 있습니다` : ''} onClick={() => publish.mutate()}>게시</Button>
        {it.has_draft && !!it.version && <Button variant="ghost" onClick={() => state.mutate('discard')}>초안 버리기</Button>}
        {!!Object.keys(errs).length && <span className="small" style={{ color: 'var(--c-err)' }}>채울 칸 {Object.keys(errs).length}개</span>}
      </div>{(save.error || publish.error || state.error) && <ErrorState error={save.error || publish.error || state.error} compact />}</Card>
    </>}
    {tab === 'versions' && <Card pad={false}><table className="tbl"><thead><tr><th>버전</th><th>누가</th><th>언제</th><th>메모</th><th /></tr></thead><tbody>
      {(it.versions || []).map((v: any) => <tr key={v.version}><td className="name">v{v.version}{v.version === it.version ? ' · 지금' : ''}</td><td className="small">{v.by}</td><td className="small muted">{when(v.at)}</td><td className="small">{v.memo || '—'}</td>
        <td>{v.version !== it.version && <Button size="xs" onClick={() => rollback.mutate(v.version)}>이 값으로 초안</Button>}</td></tr>)}
      {!it.versions?.length && <tr><td colSpan={5}><EmptyState title="아직 게시한 버전이 없습니다" /></td></tr>}</tbody></table></Card>}
    {tab === 'audit' && <Card pad={false}><table className="tbl"><thead><tr><th>언제</th><th>누가</th><th>무엇을</th><th>메모</th></tr></thead><tbody>
      {(it.audit || []).map((e: any, i: number) => <tr key={i}><td className="small muted">{when(e.at)}</td><td className="small">{e.actor}</td><td className="small">{AUDIT_VERB[e.action] || e.action}{e.detail?.version ? ` v${e.detail.version}` : ''}</td><td className="small">{e.detail?.memo || (e.detail?.changes?.length ? `${e.detail.changes.length}칸 바뀜` : '—')}</td></tr>)}
      {!it.audit?.length && <tr><td colSpan={4}><EmptyState title="기록이 없습니다" /></td></tr>}</tbody></table></Card>}
    {del !== null && <Modal title={`"${it.name}" 삭제`} onClose={() => setDel(null)}
      footer={<><Button variant="ghost" onClick={() => setDel(null)}>취소</Button>{!archived && <Button onClick={() => { state.mutate('archive'); setDel(null) }}>대신 보관</Button>}
        <Button variant="danger" disabled={del.trim() !== it.name || remove.isPending} onClick={() => remove.mutate(del.trim())}>삭제</Button></>}>
      <div className="kv-row"><span className="k">삭제</span><span className="v">되살릴 수 없습니다 · 감사 기록은 남습니다</span></div>
      <div className="kv-row"><span className="k">보관</span><span className="v">목록 "보관됨"으로 옮기고 되살릴 수 있습니다</span></div>
      <Field label="이름을 그대로 넣으세요"><input className="input" aria-label="삭제 확인 이름" value={del} placeholder={it.name} onChange={(e) => setDel(e.target.value)} /></Field>
      {remove.error && <ErrorState error={remove.error} compact />}
    </Modal>}
  </>
}
const AUDIT_VERB: Record<string, string> = { create: '새로 만듦', save: '초안 저장', publish: '게시', archive: '보관', restore: '되살리기', discard: '초안 버리기', rollback: '옛 버전 불러오기', delete: '삭제' }

/** 서버 판정(it.errors)은 저장된 값 기준 — 고치는 중에는 화면에서 같은 규칙을 가볍게 다시 봄 */
export function localErrors(kind: Kind, v: any, server: Record<string, string>, dirty: boolean): Record<string, string> {
  if (!dirty) return server || {}
  const e: Record<string, string> = {}
  const empty = (x: any) => x == null || x === '' || (Array.isArray(x) && !x.length)
  const dt = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/
  if (kind === 'notice') {
    if (empty(v.title?.trim?.())) e.title = '제목을 넣으세요'
    if (empty(v.body?.trim?.())) e.body = '본문을 넣으세요'
    if (empty(v.roles)) e.roles = '대상 역할을 하나 이상 고르세요'
    if (!dt.test(v.starts || '')) e.starts = '2026-12-20 02:00 형식으로 넣으세요'
    if (!dt.test(v.ends || '')) e.ends = '2026-12-20 04:00 형식으로 넣으세요'
    else if (!e.starts && v.ends <= v.starts) e.ends = '끝이 시작보다 늦어야 합니다'
    if (v.link && !/^(https:\/\/|\/)/.test(v.link)) e.link = 'https 주소나 앱 안 경로(/…)만 넣으세요'
  } else if (kind === 'approval_rule') {
    if (empty(v.target)) e.target = '대상을 고르세요'
    if (empty(v.scope)) e.scope = '적용 범위를 하나 이상 고르세요'
    if (v.cond === 'amount' && !(Number(v.amount) > 0)) e.amount = '금액 조건이면 기준 금액을 넣으세요'
    if (v.approver === 'group' && empty(v.approver_groups)) e.approver_groups = '승인할 그룹 · 사람을 하나 이상 고르세요'
    if (v.target === 'tool_external' && v.approver === 'asker') e.approver = '외부 전송은 과제 오너 이상이 승인해야 합니다'
    if (!(Number(v.expire_hours) >= 1 && Number(v.expire_hours) <= 336)) e.expire_hours = '1~336 시간'
    if (!(Number(v.remind_pct) >= 10 && Number(v.remind_pct) <= 90)) e.remind_pct = '10~90 %'
    if (empty(v.channels)) e.channels = '승인 채널을 하나 이상 고르세요'
  } else if (kind === 'guard_set') {
    if (empty(v.desc?.trim?.())) e.desc = '어떤 과제에 쓰는 세트인지 한 줄로 적으세요'
    if (v.pii_action && empty(v.pii_classifiers)) e.pii_classifiers = '가리거나 막을 개인정보 종류를 하나 이상 고르세요'
    if (!v.pii_action && empty(v.kr_pii) && !v.prompt_attack) e.kr_pii = '가드레일을 하나 이상 켜세요 (개인정보 · 한국 개인정보 · 프롬프트 공격)'
    if (empty(v.msg?.trim?.())) e.msg = '막을 때 보일 문장을 넣으세요'
  } else if (kind === 'user_rules') {
    if (v.access === 'groups' && empty(v.access_groups)) e.access_groups = '허용할 그룹을 하나 이상 고르세요'
    if (!(Number(v.rate_qpm) >= 10 && Number(v.rate_qpm) <= 1000)) e.rate_qpm = '10~1,000 회 / 분'
    if (!(Number(v.idle_days) >= 30 && Number(v.idle_days) <= 365)) e.idle_days = '30~365 일'
  } else {
    const dom = /^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/
    const bad = ((v.http_allowed_domains || []) as string[]).filter((d) => !dom.test(String(d).trim().toLowerCase()))
    if (bad.length) e.http_allowed_domains = `도메인 형식이 아닙니다 — ${bad.slice(0, 3).join(', ')} (예: api.example.com · *.example.com)`
    if (!(Number(v.ai_genie_per_user_day) >= 1 && Number(v.ai_genie_per_user_day) <= 1000)) e.ai_genie_per_user_day = '1~1,000 회 / 하루'
    if (empty(v.ai_model)) e.ai_model = '모델을 고르세요'
    if (empty(v.p_model)) e.p_model = '모델을 고르세요'
    if (!(Number(v.p_budget_usd) >= 1)) e.p_budget_usd = '1 이상(USD)'
    if (empty(v.p_tier)) e.p_tier = '정책 등급을 고르세요'
    if (!empty(v.krw_per_usd) && !(Number(v.krw_per_usd) >= 100 && Number(v.krw_per_usd) <= 5000)) e.krw_per_usd = '1 USD 당 원화 100~5,000 (비우면 원화를 보이지 않음)'
  }
  return e
}

/** 관리 › 기본값 · 기억 — 하나뿐인 설정 */
export function DefaultsPage({ base }: { base: string }) {
  const { '*': rest } = useParams()
  const tab = (rest || '').split('/')[0] || 'overview'
  return <AdminPage title="기본값 · 기억"><ItemDetail kind="defaults" id="defaults" base={base} tab={tab} />
    <div className="small muted mt12">대화 · 트레이스 · 감사 · 기억 보존은 거버넌스 › 보존 · 내보내기에서 정합니다. 장기 기억은 배포 환경 권한 승인 전이라 꺼져 있습니다.</div></AdminPage>
}

