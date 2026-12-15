// 에이전트 — 만드는 사람이 보는 에이전트 (spec 4.4 · 5.4~5.9). Shell-owned object.
import { createElement as h } from 'react'
import { defineObject, type TabDef } from '../define'
import { AgentDetail, type AgentCtx } from './AgentDetail'
import { AgentNew } from './AgentNew'
import { AgentsList } from './AgentsList'
import { BuildTab } from './BuildTab'
import { AccessTab, ActivityTab, PublishTab, SettingsTab } from './MoreTabs'
import { QualityTab } from './quality/QualityTab'

const tab = (id: string, label: string, order: number, render: (c: AgentCtx) => any, extra: Partial<TabDef<AgentCtx>> = {}): TabDef<AgentCtx> =>
  ({ kind: 'agent', id, label, order, render, ...extra })

export default defineObject({
  id: 'agents',
  routes: [
    { path: 'agents', element: h(AgentsList) },
    { path: 'agents/new', element: h(AgentNew) },
    { path: 'agents/:agentId/*', element: h(AgentDetail) },
  ],
  tabs: [
    tab('build', '구성', 10, (c) => h(BuildTab, { c })),
    tab('quality', '품질', 20, (c) => h(QualityTab, { c })),
    tab('publish', '게시', 30, (c) => h(PublishTab, { c })),
    tab('activity', '사용량', 40, (c) => h(ActivityTab, { c })),
    tab('access', '신원 · 접근', 50, (c) => h(AccessTab, { c }), { visible: (c, who) => who.ownerOf(c.data.agent.project_key) || who.builderOf(c.data.agent.project_key) }),
    tab('settings', '설정', 60, (c) => h(SettingsTab, { c })),
  ],
  redirects: [{ from: 'quality/:id/evals/:eid', to: '/agents/:id/quality/evals/:eid' }],
})
