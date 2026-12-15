// 검색 방식 단계의 엔진 고르기 — 목적 · 요구 → 추천 엔진 + 이유, 고를 수 있는 엔진 목록(잠금 이유), 엔진이 못 하는 설정 표시.
// 엔진 이름은 화면 이름만 보이고, Databricks 기능 이름은 "자세히"에. API = 엔진 · 모델 담당 GET /api/engines/knowledge.
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '../../api/client'
import { Badge, Card, Chip, Details } from '../../shared/kit'

export interface EnginePick { engine: string; locks: Record<string, string> }
const PURPOSE: [string, string][] = [['stored_docs', '쌓아 둔 문서'], ['changing_records', '자주 바뀌는 기록'], ['tables', '여러 원천 함께']]

export function engineQuery(project: string, p: { purpose: string; size?: number; update: string; priority: string; cost: boolean }): string {
  const q = new URLSearchParams({ project, purpose: p.purpose, update: p.update, priority: p.priority, always_on_cost: String(p.cost) })
  if (p.size) q.set('size', String(p.size))
  return `/api/engines/knowledge?${q}`
}

export function EngineChooser({ project, docCount, value, onChange }: { project: string; docCount?: number; value: EnginePick | null; onChange: (v: EnginePick) => void }) {
  const [p, setP] = useState({ purpose: 'stored_docs', update: 'daily', priority: 'accuracy', cost: true })
  const q = useQuery({ queryKey: ['engines', 'knowledge', project, p, docCount], enabled: !!project, retry: false,
    queryFn: () => api<any>(engineQuery(project, { ...p, size: docCount })) })
  const items: any[] = q.data?.items || []
  useEffect(() => {
    if (q.data?.recommended?.engine && !value) {
      const r = items.find((i) => i.engine === q.data.recommended.engine)
      if (r) onChange({ engine: r.engine, locks: r.locks || {} })
    }
  }, [q.data]) // eslint-disable-line react-hooks/exhaustive-deps
  if (q.error) return <Card flat><div className="small muted">엔진 고르기를 아직 쓸 수 없습니다 — 기본 엔진(대용량 문서 색인)으로 만듭니다.</div></Card>
  return (
    <Card flat>
      <div className="small strong">어떤 문서인가요?</div>
      <div className="chips mt8">{PURPOSE.map(([k, l]) => <Chip key={k} size="sm" on={p.purpose === k} onClick={() => setP({ ...p, purpose: k })}>{l}</Chip>)}</div>
      <div className="row mt8 small">
        <span className="muted">갱신</span>
        {[['daily', '하루 한 번'], ['often', '자주'], ['instant', '바로']].map(([k, l]) => <Chip key={k} size="sm" on={p.update === k} onClick={() => setP({ ...p, update: k })}>{l}</Chip>)}
        <span className="muted">우선</span>
        {[['accuracy', '정확도'], ['speed', '속도']].map(([k, l]) => <Chip key={k} size="sm" on={p.priority === k} onClick={() => setP({ ...p, priority: k })}>{l}</Chip>)}
        <Chip size="sm" on={p.cost} onClick={() => setP({ ...p, cost: !p.cost })}>상시 비용 괜찮음</Chip>
      </div>
      {q.data?.recommended && <div className="small mt12"><b>추천: {q.data.recommended.label}</b>{(q.data.recommended.reasons || []).map((r: string) => <div key={r} className="xsmall muted">· {r}</div>)}</div>}
      <div className="stack tight mt8">
        {items.map((i) => {
          const locked = i.allowed === false || i.available === false
          return (
            <label key={i.engine} className="row nowrap small" style={{ opacity: locked ? 0.6 : 1 }}>
              <input type="radio" name="engine" disabled={locked} checked={value?.engine === i.engine} onChange={() => onChange({ engine: i.engine, locks: i.locks || {} })} />
              <span className="grow">{i.label}{i.beta && <Badge tone="warn">미리 보기</Badge>}
                <span className="xsmall muted"> {i.available === false ? '— 2차' : i.allowed === false ? `— ${i.lock_reason || '관리자 승인 필요'}` : i.cost ? `— ${i.cost}` : ''}</span></span>
            </label>
          )
        })}
      </div>
      <Details rows={items.map((i) => [i.label, `${i.feature || i.engine} · ${i.status || ''}`])} />
    </Card>
  )
}
