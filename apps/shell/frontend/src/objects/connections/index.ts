// 연결 — HTTP 도구 · MCP 서버 · 외부 에이전트(A2A) · 자격 증명 (1층 메뉴). 원본 = UC 연결 · MCP 서비스 · UC 함수 (T190E)
import { createElement as h } from 'react'
import { defineObject } from '../define'
import { ConnectionDetail } from './ConnectionDetail'
import { AddToolsPage, ConnectionNew, ConnectionsHome, ManagedMcpDetail, UcConnectionDetail } from './ConnectionsV3'
import { FunctionEditorPage } from './E2'

export default defineObject({
  id: 'connections',
  routes: [
    { path: 'connections', element: h(ConnectionsHome) },
    { path: 'connections/new', element: h(ConnectionNew) },
    { path: 'connections/add-to/:agentId', element: h(AddToolsPage) },
    { path: 'connections/functions/:full', element: h(FunctionEditorPage) },
    { path: 'connections/c/:name/:tab?', element: h(ConnectionDetail) },
    { path: 'connections/uc/:name/:tab?', element: h(UcConnectionDetail) },
    { path: 'connections/mcp/:full/:tab?', element: h(ManagedMcpDetail) },
    { path: 'connections/:tab', element: h(ConnectionsHome) },
  ],
})
