// 지식 상세 — 종류별 KPI 4칸 · 진행 문구 (목업 KnowledgeDetail kpis · 색인 준비 중 띠). 화면 없이 시험하는 순수 함수.
import type { Progress } from './ready'

export type Kpi4 = { k: string; v: string; d?: string }[]

const MODE: Record<string, string> = { hybrid: '하이브리드', ann: '벡터', full_text: '낱말' }
const n = (v: any) => Number(v).toLocaleString()

/** 검색 방식 한 줄 — 하이브리드 · 다시 순위 · 코드 일치 */
export function retrievalText(r: any): string {
  if (!r) return '—'
  return [MODE[r.mode] || r.mode || '하이브리드', r.rerank ? '다시 순위' : null, r.code_match !== false ? '코드 일치' : null].filter(Boolean).join(' · ')
}

/** 최근 검색 비교(평가 질문) 가장 좋은 조합의 상위 k 적중 → 평가 점수. */
export function searchScore(evals: any[]): { v: string; d: string } | null {
  const e = (evals || []).find((x) => x?.results?.combos)
  if (!e) return null
  const k = e.results.k || 5
  const best = e.results.combos[e.results.best ?? 0]
  if (!best) return null
  return { v: `${Math.round((best.metrics?.[`recall@${k}`] || 0) * 100)}%`, d: `상위 ${k} 적중 · ${best.label}` }
}

export function detailKpis(c: any, d: any): Kpi4 {
  const cfg = c?.config || {}
  if (c.kind === 'search') {
    const sc = searchScore(d?.evals || [])
    const pre = c.status === 'indexing' || c.status === 'building'
    const ev = cfg.evalset?.questions ?? cfg.evalset?.count
    return [
      { k: '문서', v: cfg.documents != null ? `${n(cfg.documents)}건` : '—' },
      { k: '조각', v: cfg.chunks != null ? `${n(cfg.chunks)}개` : pre ? '진행 중' : '—' },
      { k: '검색 방식', v: retrievalText(c.retrieval) },
      sc ? { k: '평가 점수', v: sc.v, d: sc.d }
        : { k: '평가 점수', v: '—', d: pre ? '색인 뒤 평가 질문으로' : `평가 질문${ev ? ` ${ev}개` : ''}로 비교하면 나옵니다` },
    ]
  }
  if (c.kind === 'genie') {
    const g = cfg.genie || {}
    const ev = d?.genie_eval
    const acc = ev && !ev.none && !ev.error
      ? ev.running ? { k: '정답률', v: '재는 중', d: `${ev.done}/${ev.questions}문항` }
        : { k: '정답률', v: ev.pct != null ? `${ev.pct}%` : '—', d: `벤치마크 ${ev.questions}문항 · 정답 ${ev.correct}${ev.needs_review ? ` · 확인 필요 ${ev.needs_review}` : ''}` }
      : { k: '정답률', v: '—', d: ev?.error ? '벤치마크 결과를 읽을 권한이 없습니다' : `아직 재지 않음 · 벤치마크 ${(g.benchmarks || []).length}문항` }
    return [
      { k: '표', v: `${(g.tables || []).length}개` },
      { k: '지표', v: `${(g.metric_views || []).length}개` },
      { k: '예시 질문', v: `${(g.sample_questions || []).length}개`, d: (cfg.tests || []).length ? `시험 질문 ${(cfg.tests || []).filter((t: any) => t.status === 'COMPLETED').length}/${(cfg.tests || []).length} 답함` : '' },
      acc,
    ]
  }
  if (c.kind === 'metric_view') {
    return [
      { k: '측정값', v: `${(cfg.measures || []).length}개` },
      { k: '나눠 보기', v: `${(cfg.dimensions || []).length}개` },
      { k: '원본 표', v: String(cfg.source || '—').split('.').pop() || '—', d: cfg.source || '' },
      { k: '쓰는 에이전트', v: `${(d?.used_by || []).length + (d?.used_by_other || 0)}개` },
    ]
  }
  if (c.kind === 'terms') {
    return [
      { k: '용어', v: `${(cfg.items || []).length}개` },
      { k: '게시한 페이지', v: `${(cfg.pages || []).filter((p: any) => p.page).length}개`, d: 'Unity Catalog 업무 용어' },
      { k: '연결한 표', v: `${(cfg.tables || []).length || new Set((cfg.items || []).map((t: any) => t.table).filter(Boolean)).size}개` },
      { k: '쓰는 에이전트', v: `${(d?.used_by || []).length + (d?.used_by_other || 0)}개` },
    ]
  }
  return []
}

/** 진행 띠 머리 문구 */
export function progressTitle(p: Progress, kind: string): string {
  if (p.phase === 'failed') return p.error?.title || '작업이 끝나지 못했습니다'
  if (p.phase === 'indexing') return '색인을 채우는 중'
  if (p.queued) return '작업 대기 중'
  if (p.kind === 'genie_build') return '데이터 질문 에이전트를 반영하는 중'
  if (p.kind === 'rag_refresh') return kind === 'search' ? '문서를 다시 읽고 색인을 갱신하는 중' : '갱신하는 중'
  return '색인 준비 중'
}

export function elapsedText(s?: number): string {
  if (s == null) return ''
  return s < 60 ? `시작 ${s}초 전` : `시작 ${Math.round(s / 60)}분 전`
}
