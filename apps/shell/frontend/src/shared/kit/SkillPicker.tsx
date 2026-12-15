// 스킬 고르기 창 (ui-plan-v2 5.10.1) — 새 에이전트 "스킬로 만들기"와 구성 탭 "스킬 더하기"가 같은 창을 쓴다.
// 고른 스킬(순서) → AI 추천 → 스킬 묶음 → 찾아서 고르기(검색 · 거르기 · 정렬 · 쪽) → 오른쪽 미리보기.
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Button, Chip, Note } from './primitives'
import { Modal } from './overlays'
import { Pagination, paginate } from './Pagination'
import { Loading } from './states'
import { useDebounced } from './UserPicker'

export interface SkillItem {
  id?: string | null; ref: string; name: string; description: string; scope?: string; risk?: string; status?: string
  certified?: boolean; project_key?: string | null; version?: string | null; in_uc?: boolean; used_by?: number
  requires_tools?: string[]; test_summary?: any
}
export interface SkillPick { ref: string; name: string }
interface Rec { ref: string; name: string; description: string; reason: string; risk?: string; signals: { certified: boolean; used_by: number; score: number | null } }
interface Bundle { id: string; name: string; description?: string; skills: (string | { ref: string; name?: string })[] }
const bref = (x: string | { ref: string }) => (typeof x === 'string' ? x : x.ref)

export const RISK_LABEL: Record<string, string> = { read: '조회', write: '변경', external: '사외 전송' }
export const SCOPE_LABEL: Record<string, string> = { standard: '표준', project: '과제' }

export type SkillSort = 'recommended' | 'popular' | 'recent'
export interface SkillFilter { q: string; scope: string; status: string; risk: string; sort: SkillSort }

/** Search · filter · sort shared by the picker and the skills list (4단계 담당도 사용). */
export function filterSkills(items: SkillItem[], f: SkillFilter): SkillItem[] {
  const q = f.q.trim().toLowerCase()
  let out = items.filter((i) => (!q || `${i.name} ${i.description} ${i.ref}`.toLowerCase().includes(q))
    && (!f.scope || i.scope === f.scope)
    && (!f.risk || (i.risk || 'read') === f.risk)
    && (!f.status || (f.status === 'certified' ? !!i.certified || i.status === 'certified' || i.status === 'published' : i.status === f.status)))
  if (f.sort === 'popular') out = [...out].sort((a, b) => (b.used_by || 0) - (a.used_by || 0))
  else if (f.sort === 'recent') out = [...out].sort((a, b) => String((b as any).updated_at || '').localeCompare(String((a as any).updated_at || '')))
  else out = [...out].sort((a, b) => Number(!!b.certified) - Number(!!a.certified) || (b.used_by || 0) - (a.used_by || 0))
  return out
}

export function attachable(i: SkillItem): boolean {
  return i.in_uc !== false && ['certified', 'published'].includes(i.status || 'certified')
}

function SkillCard({ s, reason, signals, added, onAdd, onOpen }:
  { s: { ref: string; name: string; description: string; risk?: string }; reason?: string; signals?: Rec['signals']; added: boolean; onAdd: () => void; onOpen: () => void }) {
  return (
    <div className={`sk-card ${added ? 'added' : ''}`} onClick={onOpen} role="button" tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && onOpen()}>
      <div className="between">
        <b className="ellipsis">{s.name}</b>
        {added ? <Badge tone="ok">추가됨</Badge> : <Button size="xs" onClick={(e) => { e.stopPropagation(); onAdd() }}>추가</Button>}
      </div>
      <div className="small muted sk-desc">{reason ? `${reason} — ${s.description}` : s.description}</div>
      <div className="row">
        {signals?.certified && <Badge tone="ok">인증 · 게시</Badge>}
        {signals && <Badge tone="outline">에이전트 {signals.used_by}개</Badge>}
        {signals?.score != null && <Badge tone="outline">품질 {signals.score}점</Badge>}
        {s.risk && s.risk !== 'read' && <Badge tone="warn">{RISK_LABEL[s.risk] || s.risk}</Badge>}
      </div>
    </div>
  )
}

export function SkillPicker({ projectKey, instruction, value, onApply, onClose, title = '스킬 고르기' }:
  { projectKey?: string | null; instruction?: string; value: SkillPick[]; onApply: (v: SkillPick[]) => void; onClose: () => void; title?: string }) {
  const [picked, setPicked] = useState<SkillPick[]>(value)
  const [open, setOpen] = useState<SkillItem | Rec | null>(null)
  const [f, setF] = useState<SkillFilter>({ q: '', scope: '', status: 'certified', risk: '', sort: 'recommended' })
  const [page, setPage] = useState(1)
  const dq = useDebounced(f.q)
  const lib = useQuery({ queryKey: ['skills', 'library', projectKey || ''], queryFn: () => api<{ items: SkillItem[] }>(`/api/skills${projectKey ? `?project=${projectKey}` : ''}`) })
  const instr = (instruction || '').trim()
  const rec = useQuery({
    queryKey: ['skills', 'recommend', projectKey, instr.slice(0, 400)],
    enabled: instr.length >= 2,
    staleTime: 5 * 60_000,
    retry: 0,
    queryFn: () => api<{ items: Rec[]; ranker: string }>('/api/skills/recommend', { method: 'POST', json: { instruction: instr, project_key: projectKey, picked: value.map((v) => v.ref), k: 5 } }),
  })
  const bundles = useQuery({ queryKey: ['skills', 'bundles'], queryFn: () => api<{ items: Bundle[] }>('/api/skills/bundles'), retry: 0, staleTime: 5 * 60_000 })
  const items = useMemo(() => (lib.data?.items || []).filter(attachable), [lib.data])
  const byRef = useMemo(() => new Map(items.map((i) => [i.ref, i])), [items])
  const list = useMemo(() => filterSkills(items, { ...f, q: dq }), [items, f, dq])
  const pg = paginate(list, page, 8)
  const has = (ref: string) => picked.some((p) => p.ref === ref)
  const add = (s: SkillPick) => { if (!has(s.ref)) setPicked([...picked, { ref: s.ref, name: s.name }]) }
  const move = (i: number) => { if (i > 0) { const n = [...picked]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; setPicked(n) } }
  const set = (patch: Partial<SkillFilter>) => { setF({ ...f, ...patch }); setPage(1) }
  const detail = open && (byRef.get(open.ref) || open)
  return (
    <Modal title={title} onClose={onClose} wide footer={<>
      <Button variant="ghost" onClick={onClose}>취소</Button>
      <Button variant="primary" onClick={() => onApply(picked)}>{picked.length}개 적용</Button>
    </>}>
      <div className="sk-picker">
        <div className="sk-main">
          <div className="sk-chosen">
            <div className="between"><span className="small"><b>고른 스킬 {picked.length}개</b> — 위에 있을수록 먼저 씁니다</span>
              {picked.length > 0 && <button type="button" className="link small" onClick={() => setPicked([])}>모두 빼기</button>}</div>
            <div className="chips mt8">
              {picked.length === 0 && <span className="small muted">아래에서 고르면 여기에 쌓입니다</span>}
              {picked.map((p, i) => (
                <span key={p.ref} className="pick-chip dark">{i + 1} {p.name}
                  {i > 0 && <button type="button" aria-label="앞으로" onClick={() => move(i)}>↑</button>}
                  <button type="button" aria-label="빼기" onClick={() => setPicked(picked.filter((x) => x.ref !== p.ref))}>×</button>
                </span>
              ))}
            </div>
          </div>

          <div className="sk-sec">AI 추천 <span className="muted small">지시문 · 할 일을 읽고 고른 스킬</span></div>
          {instr.length < 2 && <div className="small muted">지시문을 먼저 쓰면 맞는 스킬을 추천합니다.</div>}
          {rec.isLoading && <Loading rows={1} height={70} />}
          {rec.error && <div className="small muted">추천을 불러오지 못했습니다 — 아래에서 찾아 고르세요.</div>}
          {rec.data && rec.data.items.length === 0 && <div className="small muted">맞는 추천이 없습니다.</div>}
          <div className="grid g2">
            {(rec.data?.items || []).map((r) => (
              <SkillCard key={r.ref} s={r} reason={r.reason} signals={r.signals} added={has(r.ref)} onAdd={() => add(r)} onOpen={() => setOpen(r)} />
            ))}
          </div>

          {bundles.data && bundles.data.items.length > 0 && (
            <>
              <div className="sk-sec">스킬 묶음 <span className="muted small">유형별로 함께 쓰는 세트를 한 번에</span></div>
              <div className="grid g2">
                {bundles.data.items.map((b) => (
                  <div key={b.id} className="sk-card flat">
                    <div className="between"><b>{b.name}</b>
                      <Button size="xs" onClick={() => { const add2 = b.skills.map(bref).filter((r) => !has(r)).map((r) => byRef.get(r)).filter(Boolean) as SkillItem[]; setPicked([...picked, ...add2.map((x) => ({ ref: x.ref, name: x.name }))]) }}>묶음 추가</Button></div>
                    <div className="small muted">{b.skills.map((x) => byRef.get(bref(x))?.name || (typeof x === 'string' ? x.split('.').pop() : x.name || x.ref.split('.').pop())).join(' + ')}</div>
                  </div>
                ))}
              </div>
            </>
          )}

          <div className="sk-sec">찾아서 고르기 <span className="muted small">쓸 수 있는 스킬 {items.length}개</span></div>
          <div className="sk-filters">
            <input className="input" placeholder="이름 · 설명으로 찾기" value={f.q} onChange={(e) => set({ q: e.target.value })} />
            <select className="select" value={f.scope} onChange={(e) => set({ scope: e.target.value })}><option value="">표준 · 과제</option><option value="standard">표준</option><option value="project">과제</option></select>
            <select className="select" value={f.status} onChange={(e) => set({ status: e.target.value })}><option value="certified">인증된 것</option><option value="">인증 전부</option></select>
            <select className="select" value={f.risk} onChange={(e) => set({ risk: e.target.value })}><option value="">위험도 전부</option><option value="read">조회</option><option value="write">변경</option><option value="external">사외 전송</option></select>
            <select className="select" value={f.sort} onChange={(e) => set({ sort: e.target.value as SkillSort })}><option value="recommended">추천순</option><option value="popular">많이 쓰는</option><option value="recent">최신</option></select>
          </div>
          {lib.isLoading && <Loading rows={2} height={60} />}
          {lib.error && <Note tone="err">스킬 목록을 읽지 못했습니다</Note>}
          <div className="grid g2 mt8">
            {pg.rows.map((s) => <SkillCard key={s.ref} s={s} added={has(s.ref)} onAdd={() => add(s)} onOpen={() => setOpen(s)}
              signals={{ certified: !!s.certified, used_by: s.used_by || 0, score: null }} />)}
          </div>
          {lib.data && list.length === 0 && <div className="small muted mt8">찾는 스킬이 없으면 <a className="link" href={`/skills/new${projectKey ? `?project=${projectKey}` : ''}`}>새로 만들기</a></div>}
          {list.length > 8 && <Pagination page={pg.page} size={8} total={pg.total} onPage={setPage} sizes={[8]} />}
        </div>

        <aside className="sk-preview">
          {!detail && <div className="small muted">스킬을 누르면 설명 · 위험도 · 쓰는 에이전트가 여기에 보입니다.</div>}
          {detail && (
            <div className="stack">
              <div><div className="strong" style={{ fontSize: 15 }}>{detail.name}</div>
                <div className="xsmall muted">{SCOPE_LABEL[(detail as SkillItem).scope || ''] || '스킬'}{(detail as SkillItem).version ? ` · ${(detail as SkillItem).version}` : ''}</div></div>
              <div className="small">{detail.description || '설명 없음'}</div>
              {(detail as SkillItem).requires_tools?.length ? <div className="small"><b>필요한 도구</b><div className="muted">{(detail as SkillItem).requires_tools!.join(', ')}</div></div> : null}
              <div className="between small"><span>쓰는 에이전트</span><b>{(detail as SkillItem).used_by ?? (detail as Rec).signals?.used_by ?? 0}개</b></div>
              <div className="between small"><span>위험도</span><Badge tone={(detail.risk || 'read') === 'read' ? 'neutral' : 'warn'}>{RISK_LABEL[detail.risk || 'read']}</Badge></div>
              <Button variant={has(detail.ref) ? 'secondary' : 'dark'} block disabled={has(detail.ref)} onClick={() => add(detail)}>{has(detail.ref) ? '추가됨' : '이 스킬 추가'}</Button>
              {(detail as SkillItem).id && <a className="link small" href={`/skills/${(detail as SkillItem).id}/content`} target="_blank" rel="noreferrer">스킬 상세 열기</a>}
            </div>
          )}
        </aside>
      </div>
    </Modal>
  )
}

/** Picker chips used outside the dialog (e.g. 새 에이전트 › 스킬로 만들기). */
export function SkillChips({ value, onRemove }: { value: SkillPick[]; onRemove?: (ref: string) => void }) {
  return (
    <div className="chips">
      {value.map((p, i) => <Chip key={p.ref} on size="sm" onClick={() => onRemove?.(p.ref)}>{i + 1} {p.name}{onRemove ? ' ×' : ''}</Chip>)}
    </div>
  )
}
