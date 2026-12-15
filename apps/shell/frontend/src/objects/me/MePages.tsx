import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Button, Card, EmptyState, ErrorState, Note, PageHead, QueryState, fmtTime, toast } from '../../shared/kit'

interface Mine { sessions?: any[]; memories?: any[]; long_term_enabled?: boolean; notice?: string }

export function MyMemory() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['memory', 'mine'], queryFn: () => api<Mine>('/api/memory/mine') })
  const del = useMutation({
    mutationFn: (body: any) => api('/api/memory/mine/delete', { method: 'POST', json: body }),
    onSuccess: () => { toast('지웠습니다'); qc.invalidateQueries({ queryKey: ['memory', 'mine'] }) },
  })
  return (
    <div className="page">
      <PageHead title="내 기억" sub="에이전트가 기억한 내 대화와 메모입니다. 지우면 다시 되살릴 수 없습니다." />
      <ErrorState error={del.error} />
      <QueryState q={q}>{(d) => (
        <div className="stack">
          {d.notice && <Note>{d.notice}</Note>}
          <Card pad={false}>
            <div className="between" style={{ padding: '14px 18px' }}>
              <b>대화 기록 {d.sessions?.length ?? 0}건</b>
              <Button size="sm" variant="danger" icon="trash" disabled={!d.sessions?.length || del.isPending}
                onClick={() => confirm('모든 대화 기록과 기억을 지울까요?') && del.mutate({ all: true })}>모두 지우기</Button>
            </div>
            {!d.sessions?.length && <EmptyState icon="chat" title="저장된 대화가 없습니다" />}
            {(d.sessions || []).slice(0, 50).map((s: any) => (
              <div className="todo" key={s.session_id || s.id}>
                <div className="t-main"><div className="t-title">{s.agent_display_name || s.agent || '에이전트'}</div><div className="t-sub">{s.preview || s.question_preview || ''} · {fmtTime(s.updated_at || s.created_at)}</div></div>
                <Button size="xs" variant="ghost" icon="trash" onClick={() => del.mutate({ session_ids: [s.session_id || s.id] })}>지우기</Button>
              </div>
            ))}
          </Card>
        </div>
      )}</QueryState>
    </div>
  )
}

export function MyAccounts() {
  return (
    <div className="page">
      <PageHead title="외부 서비스 계정 연결" sub="에이전트가 내 계정으로 외부 서비스(메일 · 위키 등)를 읽으려면 처음 한 번 연결해야 합니다." />
      <Card><EmptyState icon="link" title="연결이 필요한 서비스가 아직 없습니다">에이전트 대화 중 연결이 필요하면 그 자리에서 연결 버튼이 나타납니다.</EmptyState></Card>
    </div>
  )
}
