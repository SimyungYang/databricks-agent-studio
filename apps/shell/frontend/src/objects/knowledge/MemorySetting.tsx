// 에이전트별 장기 기억 켜기 · 끄기 — 에이전트 구성 › 기억 절에서 쓰는 작은 부품 (트랙 C 가 가져다 씀).
// 저장 = PUT /api/memory/agents/{agentId} (초안 Spec 의 memory 절만 바꿈). 배포 환경에서는 실행 서버의 기억 저장소
// 쓰기 권한이 승인되기 전까지 켜기를 막습니다 (GET /api/memory/availability · 서버도 409 LONG_TERM_OFF).
import { useMutation, useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Note, Toggle, toast } from '../../shared/kit'

export type LongTerm = 'off' | 'per_user' | 'per_team'
export interface MemoryValue { session: boolean; long_term: LongTerm; retention_days: number }

export function useMemoryAvailability() {
  return useQuery({ queryKey: ['memory', 'availability'], staleTime: 5 * 60_000,
    queryFn: () => api<{ long_term: boolean; notice: string | null }>('/api/memory/availability') })
}

export function MemorySetting({ agentId, value, onSaved, disabled }:
  { agentId: string; value: MemoryValue; onSaved?: (v: MemoryValue) => void; disabled?: boolean }) {
  const av = useMemoryAvailability()
  const save = useMutation({
    mutationFn: (v: Partial<MemoryValue> & { long_term: LongTerm }) => api<{ memory: MemoryValue }>(`/api/memory/agents/${agentId}`, { method: 'PUT', json: v }),
    onSuccess: (r) => { onSaved?.(r.memory); toast(`기억 설정을 바꿨습니다 — 장기 기억 ${r.memory.long_term === 'off' ? '끔' : '켬'}`) },
    onError: (e: any) => toast(e.message || '바꾸지 못했습니다', 'err'),
  })
  const on = value.long_term !== 'off'
  const blocked = !av.data?.long_term && !on
  return (
    <div className="stack">
      <div className="between">
        <div><b className="small">대화 이어 가기</b><div className="xsmall muted">같은 대화 안에서 앞의 말을 기억합니다</div></div>
        <Toggle label="대화 이어 가기" on={value.session} disabled={disabled || save.isPending} onChange={(s) => save.mutate({ long_term: value.long_term, session: s })} />
      </div>
      <div className="between">
        <div><b className="small">장기 기억</b><div className="xsmall muted">사람마다 선호 · 사실을 다음 대화에서도 기억합니다</div></div>
        <Toggle label="장기 기억" on={on} disabled={disabled || save.isPending || blocked} onChange={(v) => save.mutate({ long_term: v ? 'per_user' : 'off' })} />
      </div>
      {on && (
        <div className="row small" style={{ gap: 6 }}>
          <span className="muted">범위</span>
          <select className="select" style={{ width: 160 }} value={value.long_term} disabled={disabled || save.isPending}
            onChange={(e) => save.mutate({ long_term: e.target.value as LongTerm })} aria-label="장기 기억 범위">
            <option value="per_user">사람마다</option><option value="per_team">과제 팀 공용</option>
          </select>
          <span className="muted">보존</span>
          <select className="select" style={{ width: 100 }} value={value.retention_days} disabled={disabled || save.isPending}
            onChange={(e) => save.mutate({ long_term: value.long_term, retention_days: Number(e.target.value) })} aria-label="보존 기간">
            {[30, 90, 180, 365].map((d) => <option key={d} value={d}>{d}일</option>)}
          </select>
        </div>
      )}
      {!av.data?.long_term && av.data?.notice && <Note tone="info">{av.data.notice}</Note>}
    </div>
  )
}
