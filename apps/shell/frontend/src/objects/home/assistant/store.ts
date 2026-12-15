// Agent Studio 도우미 — 대화 하나 · 기록 하나 (홈 질문 창 · 머리글 도우미 창이 같은 store).
// 기록은 사용자별 브라우저 저장(localStorage) + 턴마다 MLflow 트레이스(백엔드, 사용자별 도우미 실험).
import { useSyncExternalStore } from 'react'
import { api } from '../../../api/client'
import { errorText } from '../../../api/errors'
import { lastGenieConversation, trim, type Answer, type Msg } from './logic'

interface State { msgs: Msg[]; busy: null | 'ask' | 'genie'; open: boolean; progress: string[]; user: string }

let S: State = { msgs: [], busy: null, open: false, progress: [], user: '' }
const subs = new Set<() => void>()
const docks: number[] = []
let dockSeq = 0
const session = globalThis.crypto?.randomUUID?.() || `as-${Date.now()}`
const keyOf = (u: string) => `agent-studio:assistant:${u}`

function set(p: Partial<State>) {
  S = { ...S, ...p }
  if (p.msgs && S.user) {
    try { localStorage.setItem(keyOf(S.user), JSON.stringify(trim(S.msgs))) } catch { /* private mode */ }
  }
  subs.forEach((f) => f())
}

export const assistant = {
  subscribe(f: () => void) { subs.add(f); return () => { subs.delete(f) } },
  get: () => S,
  /** 사용자 바뀌면 그 사람 기록을 읽음. */
  init(user: string) {
    if (!user || S.user === user) return
    let msgs: Msg[] = []
    try { msgs = JSON.parse(localStorage.getItem(keyOf(user)) || '[]') } catch { msgs = [] }
    S = { ...S, user, msgs: Array.isArray(msgs) ? msgs : [] }
    subs.forEach((f) => f())
  },
  open() { set({ open: true }) },
  close() { set({ open: false }) },
  toggle() { set({ open: !S.open }) },
  clear() { set({ msgs: [] }) },
  /** 창 하나만 그림 — 셸 머리글 · 홈이 둘 다 올려도 먼저 올린 것만 보임. */
  registerDock(): [number, () => void] {
    const id = ++dockSeq
    docks.push(id)
    set({})
    return [id, () => { docks.splice(docks.indexOf(id), 1); set({}) }]
  },
  activeDock: () => docks[0],
  async ask(text: string, where: string, open = true) {
    const q = text.trim()
    if (!q || S.busy) return
    const now = Date.now()
    set({ msgs: [...S.msgs, { id: `q${now}`, me: true, text: q, where, at: now }], busy: 'ask', progress: [], open: open || S.open })
    try {
      let a = await api<Answer>('/api/assistant/ask', { method: 'POST', json: {
        question: q, where, session_id: session, genie_conversation_id: lastGenieConversation(S.msgs) } })
      const quota = a.quota // Genie One 하루 한도 — 묻는 순간 값 (이어 받기 응답에는 없음)
      while (a.pending) {
        set({ busy: 'genie', progress: a.progress || [] })
        await new Promise((r) => setTimeout(r, 2500))
        const p = new URLSearchParams({ ...a.pending, question: q, session_id: session })
        a = await api<Answer>(`/api/assistant/genie?${p}`)
      }
      if (quota && !a.quota) a = { ...a, quota }
      set({ msgs: [...S.msgs, { id: `a${Date.now()}`, answer: a, at: Date.now() }], busy: null, progress: [] })
    } catch (e) {
      set({ msgs: [...S.msgs, { id: `e${Date.now()}`, error: errorText(e), question: q, at: Date.now() }], busy: null, progress: [] })
    }
  },
}

export function useAssistant() {
  return useSyncExternalStore(assistant.subscribe, assistant.get)
}
