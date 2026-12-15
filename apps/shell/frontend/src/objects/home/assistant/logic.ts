// Agent Studio 도우미 — pure rules (vitest). 백엔드 /api/assistant (backend/modules/assistant.py).

export type Route = 'asset' | 'genie' | 'hub' | 'disc'
export interface HCard { kind: string; name: string; sub?: string; to?: string | null; href?: string | null }
export interface HAction { label: string; to?: string | null; href?: string | null }
export interface HSource { label: string; href?: string | null }
export interface Answer {
  route: Route; intent?: string; path_label: string; scope_label?: string; text: string
  cards: HCard[]; actions: HAction[]; sources: HSource[]; ms?: number
  pending?: { conversation_id: string; response_id: string } | null
  progress?: string[]; conversation_id?: string
  quota?: Quota | null; limited?: boolean
}
/** Genie One 하루 한도 (관리 › 기본값 · 오늘 쓴 횟수 = 감사 기록) — 백엔드 assistant.quota_view. */
export interface Quota { used: number; limit: number; left: number; over: boolean; label: string; resets: string }
export type Msg =
  | { id: string; me: true; text: string; where: string; at: number }
  | { id: string; me?: false; answer: Answer; at: number }
  | { id: string; me?: false; error: string; at: number; question: string }

export const BUSY_LABEL: Record<string, string> = {
  ask: '찾는 중', genie: 'Genie One 에 묻는 중',
}

/** 보고 있는 화면 이름 — 머리글 도우미 "보고 있는 것" 줄 · 질문과 함께 보냄. */
export function whereOf(pathname: string): string {
  const p = pathname.replace(/^\/+/, '').split('/')
  const top: Record<string, string> = {
    '': '홈', home: '홈', playground: '플레이그라운드', hub: '허브', agents: '에이전트', skills: '스킬', knowledge: '데이터 · 지식',
    connections: '연결', projects: '과제', admin: '관리 콘솔', inbox: '작업함', dashboard: '현황 대시보드', create: '새 에이전트', me: '내 메뉴',
  }
  return top[p[0]] || '홈'
}

/** 이어서 하기 — 최근 대화를 에이전트마다 가장 최근 것 하나로, 최신순 n개. 시스템 재개 줄은 뺌. */
export interface Turn { id: string; agent_id: string; agent_display_name?: string; session_id: string; question_preview?: string | null; created_at?: string | null }
export interface Cont { agent_id: string; agent: string; question: string; at?: string | null; to: string }
export function continueList(turns: Turn[], n = 4): Cont[] {
  const seen = new Set<string>()
  const out: Cont[] = []
  const sorted = [...turns].sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')))
  for (const t of sorted) {
    const q = String(t.question_preview || '').trim()
    if (!q || q.startsWith('[resume]') || seen.has(t.agent_id)) continue
    seen.add(t.agent_id)
    out.push({ agent_id: t.agent_id, agent: t.agent_display_name || '에이전트', question: q, at: t.created_at,
      to: `/hub/${t.agent_id}/chat?session=${encodeURIComponent(t.session_id)}` })
    if (out.length >= n) break
  }
  return out
}

/** 이어서 하기 원본 v2 — 트랙 D /api/hub/me/sessions (대화 하나 = 한 줄, 최신 먼저). 에이전트마다 가장 최근 대화 하나. */
export interface Session { session_id: string; agent_id: string; agent_display_name?: string | null; title?: string | null; last_at?: string | null; last_status?: string | null; turns?: number }
export function continueFromSessions(rows: Session[], n = 4): Cont[] {
  const seen = new Set<string>()
  const out: Cont[] = []
  const sorted = [...rows].sort((a, b) => String(b.last_at || '').localeCompare(String(a.last_at || '')))
  for (const s of sorted) {
    const q = String(s.title || '').trim()
    if (!q || seen.has(s.agent_id)) continue
    seen.add(s.agent_id)
    out.push({ agent_id: s.agent_id, agent: s.agent_display_name || '에이전트', question: q, at: s.last_at,
      to: `/hub/${s.agent_id}/chat?session=${encodeURIComponent(s.session_id)}` })
    if (out.length >= n) break
  }
  return out
}

/** 내 에이전트 — 내가 만든 것 먼저, 그다음 최근 고친 것. 상태 · 문제 · 게시 승인 대기는 트랙 C 목록 API 값 그대로. */
export interface AgentProblem { code: string; text: string; go?: string | null }
export interface MyAgent {
  id: string; display_name: string; project_key: string; hub_status?: string; mine?: boolean; created_at?: string; draft_updated_at?: string | null; visibility?: string
  state?: 'draft' | 'publishing' | 'published' | 'retired'; state_label?: string; problem?: AgentProblem | null
  pending?: { kind: string; status: string; semver?: string; since?: string | null } | null; pending_label?: string | null; official?: boolean
}
/** 한 줄 상태 — 문제 있음 > 승인 대기 > 게시 상태 (목업 Home 내 에이전트: 문제 있음 배지 · 그 밖은 상태 배지). */
export interface AgentLine { badge: string; tone: 'err' | 'warn' | 'ok' | 'info' | 'neutral'; sub: string; go: string }
export function agentLine(a: MyAgent, projectName: string, ago: (t?: string | null) => string): AgentLine {
  const state = a.state || (a.hub_status === 'retired' ? 'retired' : a.hub_status === 'listed' || a.hub_status === 'published' ? 'published' : 'draft')
  const base = `/agents/${a.id}/build`
  if (a.problem) return { badge: '문제 있음', tone: 'err', sub: `${projectName} · ${a.problem.text}`, go: a.problem.go || base }
  if (a.pending) return { badge: a.pending_label || '게시 승인 대기', tone: 'warn',
    sub: `${projectName} · ${a.pending.semver ? `v${a.pending.semver} · ` : ''}요청 ${ago(a.pending.since)}`, go: `/agents/${a.id}/publish` }
  if (state === 'published') return { badge: a.official ? '공식' : '게시됨', tone: a.official ? 'info' : 'ok', sub: `${projectName} · 게시됨`, go: base }
  if (state === 'publishing') return { badge: '게시 중', tone: 'info', sub: `${projectName} · 게시 작업 중`, go: `/agents/${a.id}/publish` }
  return { badge: state === 'retired' ? '보관' : '초안', tone: 'neutral', sub: `${projectName} · 고치는 중 · ${ago(a.draft_updated_at || a.created_at)}`, go: base }
}
export function myAgentsOrder(items: MyAgent[], n = 6): MyAgent[] {
  return [...items].filter((a) => a.hub_status !== 'retired' && a.state !== 'retired')
    .sort((a, b) => Number(!!b.mine) - Number(!!a.mine) || String(b.draft_updated_at || b.created_at || '').localeCompare(String(a.draft_updated_at || a.created_at || '')))
    .slice(0, n)
}

/** 화면에 남기는 대화 길이 (브라우저 저장). */
export const KEEP = 40
export function trim(msgs: Msg[], keep = KEEP): Msg[] { return msgs.length > keep ? msgs.slice(msgs.length - keep) : msgs }

/** 지난 질문 (기록 탭) — 최신순, 같은 글 한 번. */
export function pastQuestions(msgs: Msg[]): { text: string; where: string; at: number }[] {
  const seen = new Set<string>()
  const out: { text: string; where: string; at: number }[] = []
  for (const m of [...msgs].reverse()) {
    if (!('me' in m) || !m.me || seen.has(m.text)) continue
    seen.add(m.text)
    out.push({ text: m.text, where: m.where, at: m.at })
  }
  return out
}

/** 이어 묻기 — 마지막 Genie One 대화 id (같은 대화로 이어서). */
export function lastGenieConversation(msgs: Msg[]): string | undefined {
  for (const m of [...msgs].reverse()) {
    if ('answer' in m && m.answer.route === 'genie' && m.answer.conversation_id) return m.answer.conversation_id
  }
  return undefined
}
