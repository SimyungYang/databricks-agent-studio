// AI 로 채우기 · 예시로 채우기 · 답 언어 · 실행 방식 — 새 에이전트 구성 화면과 에이전트 구성 탭이 같이 쓰는 작은 부품 (T190C2).
// AI 호출 = POST /api/builder/fill (과제 모델 서비스, 요청자 권한 — 과제 비용 · 한도 · 가드레일 그대로). 저장은 부르는 화면이 함.
import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Button, Chip, ErrorState, Toggle } from '../../shared/kit'
import { LANGS } from './draft'

export type FillField = 'instructions' | 'intro' | 'questions' | 'examples'
export interface FillCtx { project_key?: string; name?: string; instructions?: string; template?: string; data?: string[]; tools?: string[]; skills?: string[] }
export interface Example { name: string; area: string; instructions: string; questions: string[] }

export function fillBody(field: FillField, c: FillCtx) {
  return {
    project_key: c.project_key, field, name: (c.name || '').slice(0, 120), instructions: (c.instructions || '').slice(0, 8000),
    template: (c.template || '').slice(0, 400), data: (c.data || []).slice(0, 20), tools: (c.tools || []).slice(0, 20), skills: (c.skills || []).slice(0, 20),
  }
}

/** 'AI 로 채우기' 단추 — 받은 값을 onFill 로 넘김(화면이 넣고, 마음에 안 들면 다시 누르거나 고침). */
export function AiFill({ field, ctx, onFill, label = 'AI 로 채우기', disabled }:
  { field: Exclude<FillField, 'examples'>; ctx: FillCtx; onFill: (v: { text?: string; questions?: string[] }) => void; label?: string; disabled?: boolean }) {
  const m = useMutation({ mutationFn: () => api<{ text?: string; questions?: string[] }>('/api/builder/fill', { method: 'POST', json: fillBody(field, ctx) }), onSuccess: onFill })
  return (
    <span className="row" style={{ gap: 6 }}>
      <button type="button" className="ai-fill btn ghost xs" disabled={disabled || !ctx.project_key || m.isPending}
        title={ctx.project_key ? '과제 모델 서비스가 이름 · 지침 · 붙인 데이터를 읽고 초안을 씁니다' : '과제를 먼저 고르세요'}
        onClick={() => m.mutate()}>{m.isPending ? '쓰는 중…' : label}</button>
      {m.error && <ErrorState error={m.error} compact />}
    </span>
  )
}

/** 예시로 채우기 — 템플릿 × 고른 과제의 업무 사례 3개(과제 모델 서비스가 만듦, 누를 때 한 번). 고르면 이름 · 지침 · 시험 질문이 채워짐. */
export function ExampleBar({ ctx, tplId, onPick, picked }: { ctx: FillCtx; tplId: string; onPick: (e: Example | null) => void; picked?: string | null }) {
  const [go, setGo] = useState(false)
  const q = useQuery({
    queryKey: ['create', 'examples', tplId, ctx.project_key], enabled: go && !!ctx.project_key, staleTime: Infinity, retry: 0,
    queryFn: () => api<{ examples: Example[] }>('/api/builder/fill', { method: 'POST', json: fillBody('examples', ctx) }),
  })
  return (
    <div className="card pad mb12 ft-exbar">
      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <b>예시로 채우기</b>
        {!go && <><Button size="xs" disabled={!ctx.project_key} onClick={() => setGo(true)}>이 과제에 맞는 예시 만들기</Button>
          <span className="small muted">{ctx.project_key ? '과제 업무에 맞춘 사례 3개 — 고르면 이름 · 지침 · 시험 질문이 채워집니다' : '과제를 고르면 그 과제 업무에 맞춘 예시를 만듭니다'}</span></>}
        {go && q.isLoading && <span className="small muted">예시 만드는 중… (보통 10초)</span>}
        {q.data?.examples.map((e) => (
          <Chip key={e.name} size="sm" on={picked === e.name} onClick={() => onPick(e)}>{e.name}{e.area && <span className="muted" style={{ marginLeft: 4 }}>· {e.area}</span>}</Chip>
        ))}
        {q.data && <Chip size="sm" on={!picked} onClick={() => onPick(null)}>예시 없이</Chip>}
      </div>
      {q.error && <div className="mt8"><ErrorState error={q.error} onRetry={() => q.refetch()} compact /></div>}
    </div>
  )
}

/** 답 언어 — Agent Spec metadata.language. 기본(템플릿) = 한국어. */
export function LangChips({ value, onChange, disabled }: { value?: string; onChange: (v: 'ko' | 'en' | 'multi') => void; disabled?: boolean }) {
  return (
    <div className="mt12">
      <div className="small strong">답 언어</div>
      <div className="chips mt8">{LANGS.map(([k, l]) => <Chip key={k} size="sm" on={(value || 'ko') === k} onClick={() => !disabled && onChange(k)}>{l}</Chip>)}</div>
      <div className="xsmall muted mt8">질문 언어 따름 = 영어로 물으면 영어로 답합니다. 고정하면 질문 언어와 상관없이 그 언어로 답합니다.</div>
    </div>
  )
}

/** 실행 방식 — 대화형(질문 하나에 답하면 끝) · 백그라운드(장시간 작업). 백그라운드는 실행 서버 연결 뒤에 켤 수 있음. */
export function RunModeLine() {
  return (
    <div>
      <div className="between mt8">
        <div><div className="small strong">백그라운드로 실행 (장시간 작업)</div>
          <div className="xsmall muted">브라우저를 닫아도 서버에서 이어 가고, 끝나면 알립니다</div></div>
        <Toggle on={false} onChange={() => undefined} disabled label="백그라운드로 실행" />
      </div>
      <div className="xsmall muted mt8">지금은 대화형으로 실행합니다 — 질문 하나에 답하면 끝납니다. 백그라운드 실행은 공용 실행 서버에 장시간 실행이 연결된 뒤 켤 수 있습니다.
        정해진 때에 정해진 순서로 돌리려면 구성원 · 흐름 탭의 예약 실행을 쓰세요.</div>
    </div>
  )
}
