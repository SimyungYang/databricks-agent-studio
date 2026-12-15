import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { AgentChat, AgentDetail, HubHome, MyAgents, MyChats } from './HubPages'

export const routes = [
  { path: 'hub', element: h(HubHome) },
  { path: 'hub/agents', element: h(HubHome) },
  { path: 'hub/mine', element: h(MyAgents) },
  { path: 'hub/chats', element: h(MyChats) },
  { path: 'hub/agents/:agentId', element: h(AgentDetail) },
  { path: 'hub/agents/:agentId/chat', element: h(AgentChat) },
]

export const navItems: NavItem[] = [
  { group: 'hub', label: '에이전트 찾기', path: '/hub/agents', order: 1 },
  { group: 'hub', label: '내 에이전트', path: '/hub/mine', order: 2 },
  { group: 'hub', label: '대화', path: '/hub/chats', order: 3 },
]
