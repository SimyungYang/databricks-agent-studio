// 미리보기 옆 작업 공간 서랍 · 구성 탭 "작업 공간" 켜기. 읽기 · 내려받기 · 끝내기는 플레이그라운드 작업 공간 API 를 그대로 쓴다
// (/api/playground/workspace — 같은 과제 · 같은 사용자 · 같은 대화 id 면 하네스가 쓴 폴더와 같다).
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../../../api/client'
import { errorText } from '../../../api/errors'
import { Badge, Button, Details, Drawer, EmptyState, ErrorState, Loading, Toggle, toast } from '../../../shared/kit'
import { pgApi } from '../../playground/api'
import { WS_STATE, expiryText, fmtSize } from '../../playground/logic'
import type { BuilderAgent } from '../api'
import { hasWorkspace, withWorkspace } from './logic'

export function WorkspaceDrawer({ project, session, onClose }: { project: string; session: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ['agent-ws', project, session], queryFn: () => pgApi.workspace(project, session), refetchInterval: 15_000 })
  const [ending, setEnding] = useState(false)
  async function end() {
    setEnding(true)
    try { await pgApi.workspaceEnd(project, session); toast('실행 환경을 끝냈습니다 — 파일은 남아 있습니다'); q.refetch() }
    catch (e) { toast(errorText(e), 'err') } finally { setEnding(false) }
  }
  const d = q.data
  const files = (d?.files || []).filter((f) => !f.dir)
  return (
    <Drawer title="작업 공간" onClose={onClose}>
      {q.isLoading ? <Loading rows={4} /> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : d && (
        <div className="stack">
          <div className="row">
            <Badge tone={d.state === 'running' ? 'ok' : d.state === 'expired' || d.state === 'ended' ? 'plain' : 'neutral'}>{WS_STATE[d.state]}</Badge>
            {expiryText(d.expires_at) && <span className="xsmall muted">{expiryText(d.expires_at)}</span>}
            <span className="xsmall faint">실행 {d.runs}회</span>
          </div>
          {!files.length ? <EmptyState icon="folder" title="아직 파일이 없습니다">미리보기 대화에서 에이전트가 만든 파일이 여기에 보입니다</EmptyState> : (
            <table className="tbl"><thead><tr><th>파일</th><th style={{ textAlign: 'right' }}>크기</th><th /></tr></thead>
              <tbody>{files.map((f) => (
                <tr key={f.path}><td className="mono">{f.path}</td><td style={{ textAlign: 'right' }} className="xsmall">{fmtSize(f.size)}</td>
                  <td style={{ textAlign: 'right' }}><a className="link small" href={pgApi.workspaceFileUrl(project, session, f.path)} download>내려받기</a></td></tr>
              ))}</tbody></table>
          )}
          <div className="row">
            <Button onClick={() => q.refetch()}>새로 고침</Button>
            {(d.state === 'running' || d.state === 'ready') && <Button variant="ghost" disabled={ending} onClick={end}>실행 환경 끝내기</Button>}
          </div>
          <Details rows={[['실행', 'Databricks Sandbox · system.ai.sandbox'], ['대화', session]]}>
            {d.volume_url && <a className="link small" href={d.volume_url} target="_blank" rel="noreferrer">Databricks 에서 폴더 열기 ↗</a>}
          </Details>
        </div>
      )}
    </Drawer>
  )
}

/** 구성 탭 도구 카드 안의 "작업 공간" 켜기 · 끄기 — 초안(draft)에 Spec 도구 kind "sandbox" 한 줄을 넣고 뺀다. */
export function WorkspaceToggle({ d }: { d: BuilderAgent }) {
  const qc = useQueryClient()
  const id = d.agent.id
  const on = hasWorkspace(d.agent.draft_spec?.spec)
  const save = useMutation({
    mutationFn: (v: boolean) => api<any>(`/api/builder/agents/${id}/draft`, { method: 'PUT', json: { spec: withWorkspace(d.agent.draft_spec, v) } }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['builder', 'agent', id] }); qc.invalidateQueries({ queryKey: ['builder', 'preview', id] }) },
  })
  return (
    <div className="mt12">
      <div className="between">
        <div><div className="small strong">작업 공간</div>
          <div className="xsmall muted">대화마다 격리된 실행 환경에서 Python · 셸을 돌리고 만든 파일을 남깁니다 (Databricks Sandbox)</div></div>
        <Toggle on={on} onChange={(v) => save.mutate(v)} label="작업 공간" disabled={save.isPending} />
      </div>
      {on && <div className="xsmall muted mt8">코드 실행 · 파일 쓰기는 실행 전에 확인을 받습니다. 파일은 미리보기 머리의 "작업 공간"에서 봅니다.</div>}
      <ErrorState error={save.error} compact />
    </div>
  )
}
