// 허브 — 쓰는 사람이 보는 에이전트 (spec 4.4 · 5.2 · 5.3). Shell-owned object.
import { createElement as h } from 'react'
import { defineObject, type TabDef } from '../define'
import { AboutTab, ChatTab, ConnectTab, EvalTab, HubDetail, HubList, ReviewsTab, type HubCtx } from './HubPages'

const tab = (id: string, label: string, order: number, render: (x: HubCtx) => any, count?: (x: HubCtx) => number | null): TabDef<HubCtx> =>
  ({ kind: 'hub', id, label, order, render, ...(count ? { count } : {}) })

export default defineObject({
  id: 'hub',
  routes: [
    { path: 'hub', element: h(HubList) },
    { path: 'hub/:cardId/:tab?', element: h(HubDetail) },
  ],
  tabs: [
    tab('about', '소개', 10, (x) => h(AboutTab, { x })),
    tab('chat', '대화', 20, (x) => h(ChatTab, { x })),
    tab('connect', '연결 방법', 30, (x) => h(ConnectTab, { x })),
    tab('eval', '평가', 40, (x) => h(EvalTab, { x })),
    tab('reviews', '의견', 50, (x) => h(ReviewsTab, { x }), (x) => x.c.rating.votes || null),
  ],
})
