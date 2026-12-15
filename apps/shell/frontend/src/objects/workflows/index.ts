// 여러 에이전트 · 흐름 — 에이전트 상세 "구성원 · 흐름" 탭 (부르는 방식 · 구성원 · 디자이너 · 실행 방식 · 실행 이력).
// 백엔드 /api/workflows, 원본 = Agent Spec 초안 (workflow · 감독형은 tools 로 접힘). 탭 틀은 트랙 C 의 에이전트 상세.
import { createElement as h } from 'react'
import { defineObject, type TabDef } from '../define'
import type { AgentCtx } from '../agents/AgentDetail'
import { MembersFlow } from './MembersFlow'

const memberNodes = (c: AgentCtx) => {
  const spec = c.data.agent.draft_spec?.spec || {}
  const nodes = (spec.workflow?.nodes || []).filter((n: any) => n.kind === 'agent' && n.target?.ref !== 'self' && !n.disabled)
  const tools = (spec.tools || []).filter((t: any) => (t.kind === 'a2a' || t.kind === 'genie_agent') && !nodes.some((n: any) => n.id === t.id))
  return nodes.length + tools.length
}

const flowTab: TabDef<AgentCtx> = {
  kind: 'agent', id: 'flow', label: '구성원 · 흐름', order: 15,
  render: (c) => h(MembersFlow, { c }),
  visible: (c, who) => who.ownerOf(c.data.agent.project_key) || who.builderOf(c.data.agent.project_key),
  count: (c) => memberNodes(c) || null,
}

export default defineObject({
  id: 'workflows',
  tabs: [flowTab],
  redirects: [{ from: 'workflows/:agentId', to: '/agents/:agentId/flow' }],
})
