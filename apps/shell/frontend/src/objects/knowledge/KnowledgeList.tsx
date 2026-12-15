// 데이터 · 지식 — 탭 5개 (목업 KnowledgeList · T184A): 준비된 지식(기본) · 찾기 · 카탈로그 · 검토 · 업무 지도.
// 모든 숫자 · 상태 = 실제 Databricks API (내 권한으로). 주소 ?v=<탭> 이 탭을 기억합니다.
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Button, Modal, PageHead } from '../../shared/kit'
import { CatalogTab } from './CatalogTab'
import { FindTab } from './FindPage'
import { MapTab } from './MapTab'
import { ReadyTab } from './ReadyTab'
import { ReviewTab } from './ReviewTab'

export const VIEW_TABS: [string, string][] = [['ready', '준비된 지식'], ['find', '찾기'], ['catalog', '카탈로그'], ['review', '검토'], ['map', '업무 지도']]

/** ?v= 값 → 탭 (옛 주소 ?kind= 는 준비된 지식 탭의 종류 칩으로). */
export function viewOf(v: string | null): string {
  return VIEW_TABS.some(([k]) => k === v) ? (v as string) : 'ready'
}

export function KnowledgeList() {
  const [sp, setSp] = useSearchParams()
  const v = viewOf(sp.get('v'))
  const [nw, setNw] = useState(sp.get('new') === '1')
  const setV = (k: string) => { const n = new URLSearchParams(); if (k !== 'ready') n.set('v', k); setSp(n, { replace: true }) }
  return (
    <div className="page wide">
      <PageHead title="데이터 · 지식" sub="내 권한으로 볼 수 있는 데이터만 보입니다 — 권한 없는 것은 잠금 · 접근 요청"
        actions={<Button variant="primary" icon="plus" onClick={() => setNw(true)}>새 지식 만들기</Button>} />
      <div className="tabs mb12" role="tablist">
        {VIEW_TABS.map(([k, l]) => <button key={k} type="button" role="tab" aria-selected={v === k} className={`tab ${v === k ? 'on' : ''}`} onClick={() => setV(k)}>{l}</button>)}
      </div>
      <div role="tabpanel">
        {v === 'ready' && <ReadyTab onNew={() => setNw(true)} />}
        {v === 'find' && <FindTab />}
        {v === 'catalog' && <CatalogTab />}
        {v === 'review' && <ReviewTab />}
        {v === 'map' && <MapTab />}
      </div>
      {nw && <NewKnowledgeModal onClose={() => setNw(false)} />}
    </div>
  )
}

export const NEW_KINDS: { id: string; title: string; desc: string; engine: string }[] = [
  { id: 'docs', title: '문서 검색 만들기', desc: '볼륨의 문서를 문단으로 나눠 검색하게 합니다', engine: 'AI Search · Document Intelligence' },
  { id: 'table', title: '데이터 질문 만들기', desc: '표를 골라 말로 묻고 SQL 로 답하게 합니다', engine: 'Genie 에이전트' },
  { id: 'metric', title: '지표 만들기', desc: '측정값 · 나눠 보기 기준을 한 번 정해, 모든 질문에 같은 계산식으로 답하게 합니다', engine: 'Unity Catalog 메트릭 뷰' },
  { id: 'terms', title: '업무 용어 만들기', desc: '업무 용어 · 표 · 열 설명을 정의합니다', engine: 'UC Pages · 열 설명' },
]

export function NewKnowledgeModal({ onClose }: { onClose: () => void }) {
  const nav = useNavigate()
  return (
    <Modal title="새 지식 만들기" onClose={onClose} footer={<Button variant="ghost" onClick={onClose}>취소</Button>}>
      <div className="stack">
        {NEW_KINDS.map((k) => (
          <button key={k.id} type="button" className="card kind-card" style={{ textAlign: 'left', padding: '12px 14px' }} title={`뒤: ${k.engine}`}
            onClick={() => nav(`/knowledge/new/${k.id}`)}>
            <span className="kt">{k.title}</span><span className="kd">{k.desc}</span>
          </button>
        ))}
        <button type="button" className="btn ghost sm" style={{ alignSelf: 'flex-start' }} onClick={() => nav('/knowledge/new/external')}>외부 원천 연결하기</button>
      </div>
    </Modal>
  )
}

/** /knowledge/new — 종류 고르기 (새 지식 만들기 창과 같은 4종 + 외부 원천). */
export function KnowledgeNew() {
  const nav = useNavigate()
  return (
    <div className="page">
      <PageHead crumb={[['데이터 · 지식', '/knowledge'], ['새 지식']]} title="무엇을 연결할까요?" />
      <div className="grid g2">
        {[...NEW_KINDS, { id: 'external', title: '외부 원천 연결하기', desc: '협업 문서 · 업무 시스템 · 데이터베이스를 연결합니다', engine: '커넥터' }].map((k) => (
          <button key={k.id} type="button" className="card kind-card" onClick={() => nav(`/knowledge/new/${k.id}`)}>
            <span className="kt">{k.title}</span><span className="kd">{k.desc}</span><span className="kx">{k.engine}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
