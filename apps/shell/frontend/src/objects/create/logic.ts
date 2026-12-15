// 만들기 — 화면 없이 시험하는 규칙: 방식 추천(질문 세 개) · 옛 '새 에이전트' 주소 넘겨주기 · 템플릿 → 권장 방식.

export type Method = 'nocode' | 'skill' | 'code' | 'team' | 'data' | 'playground'

// 에이전트 빌더 = 만드는 방법 한 기준 (사용자 확정 T09): 노코드 / 스킬 / 프레임워크 / 멀티 에이전트 / 데이터 질문
export const METHODS: { id: Method; title: string; when: string; to: string; menu: string }[] = [
  { id: 'nocode', title: '노코드', when: '정해진 부품(지침 · 스킬 · 데이터)으로 충분하다', to: '/create/nocode', menu: 'nocode' },
  { id: 'skill', title: '스킬', when: '업무 요령을 스킬로 두고 지시문만 짧게 쓰고 싶다', to: '/create/skill', menu: 'skill' },
  { id: 'code', title: '프레임워크', when: '분기 · 반복 · 상태 흐름을 코드(LangGraph · OpenAI Agents SDK)로 짜고 싶다', to: '/create/code', menu: 'code' },
  { id: 'team', title: '멀티 에이전트', when: '업무를 에이전트 여럿에게 나눠 맡기거나, 예약 · 배치로 돌리고 싶다', to: '/create/team', menu: 'team' },
  { id: 'data', title: '데이터 질문', when: '표 데이터에 말로 묻기만 하면 된다 (Genie)', to: '/create/data', menu: 'data' },
  { id: 'playground', title: '플레이그라운드', when: '아직 모르겠다, 모델 · 도구부터 시험해 보고 싶다', to: '/playground', menu: 'playground' },
]

export interface Answers { code?: boolean; dataOnly?: boolean; many?: boolean; scheduled?: boolean; skills?: boolean }

/** 질문 답 → 추천 방식 (먼저 맞는 것). 아무것도 답하지 않으면 노코드. */
export function recommend(a: Answers): Method {
  if (a.many || a.scheduled) return 'team'
  if (a.dataOnly) return 'data'
  if (a.code) return 'code'
  if (a.skills) return 'skill'
  return 'nocode'
}

/** 옛 /agents/new?start=… → 새 만들기 페이지 (나머지 거르기 값은 그대로). */
export function legacyTarget(search: string): string {
  const sp = new URLSearchParams(search)
  const start = sp.get('start') || ''
  sp.delete('start')
  let path = '/create'
  if (start === 'talk') path = '/create/nocode'
  else if (start === 'skill') path = '/create/skill'
  else if (start === 'code') { path = '/create/code'; if (!sp.has('tab')) sp.set('tab', 'import') }
  else if (start === 'template') {
    path = '/create/nocode'
    sp.set('tab', 'template')
  } else if (sp.get('text')) path = '/create/nocode'
  const q = sp.toString()
  return q ? `${path}?${q}` : path
}

/** 템플릿 카드 "이 템플릿으로 시작" → 권장 방식 페이지 (코드 템플릿 = 코드 프레임워크). */
export function templateTarget(t: { id: string; kind?: string; authoring_mode?: string }, project?: string): string {
  const sp = new URLSearchParams({ tpl: t.id })
  if (project) sp.set('project', project)
  if (t.kind === 'code') return `/create/code?${sp}`
  if (t.authoring_mode === 'skill') return `/create/skill?${sp}`
  sp.set('tab', 'template')
  return `/create/nocode?${sp}`
}

/** 템플릿 갤러리 거르기 — 분류 · 방식 · 검색어(이름 · 설명 · 분류). */
export function filterTemplates<T extends { name: string; description?: string; category?: string; kind?: string; authoring_mode?: string }>(
  items: T[], f: { q?: string; category?: string; mode?: string }): T[] {
  const q = (f.q || '').trim().toLowerCase()
  return items.filter((t) => (!f.category || t.category === f.category)
    && (!f.mode || (f.mode === 'code' ? t.kind === 'code' : t.kind !== 'code' && (t.authoring_mode || 'nocode') === f.mode))
    && (!q || `${t.name} ${t.description || ''} ${t.category || ''}`.toLowerCase().includes(q)))
}

export const MODE_OF_TEMPLATE = (t: { kind?: string; authoring_mode?: string }) =>
  t.kind === 'code' ? '코드 프레임워크' : t.authoring_mode === 'skill' ? '스킬로 만들기' : '노코드 빌더'
