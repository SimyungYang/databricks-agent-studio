// 데이터 · 지식 — 탭 5개(준비된 지식 · 찾기 · 카탈로그 · 검토 · 업무 지도) · 새 지식(문서 · 데이터 질문 · 지표 · 업무 용어 · 외부 원천)
// · 지식 상세 탭 (목업 KnowledgeList · KnowledgeDetail, 구현 3차 T190G)
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { DocsWizard } from './DocsWizard'
import { ExternalWizard } from './ExternalWizard'
import { FindPage } from './FindPage'
import { KNOWLEDGE_TABS, KnowledgeDetail } from './KnowledgeDetail'
import { KnowledgeList, KnowledgeNew } from './KnowledgeList'
import { MetricWizard } from './MetricWizard'
import { SemanticsWizard } from './SemanticsWizard'
import { TableWizard } from './TableWizard'

export default defineObject({
  id: 'knowledge',
  routes: [
    { path: 'knowledge', element: h(KnowledgeList) },
    { path: 'knowledge/find', element: h(FindPage) },
    { path: 'knowledge/new', element: h(KnowledgeNew) },
    { path: 'knowledge/new/table', element: h(TableWizard) },
    { path: 'knowledge/new/docs', element: h(DocsWizard) },
    { path: 'knowledge/new/metric', element: h(MetricWizard) },
    { path: 'knowledge/new/terms', element: h(SemanticsWizard) },
    { path: 'knowledge/new/external', element: h(ExternalWizard) },
    { path: 'knowledge/:id/:tab?', element: h(KnowledgeDetail) },
  ],
  tabs: KNOWLEDGE_TABS,
})
