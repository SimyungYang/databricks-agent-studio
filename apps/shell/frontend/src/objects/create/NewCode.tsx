// 코드로 만들기 (T190C, 목업 #/new/code) — 바로 만들기(Agent Bricks CLI) · 다른 프레임워크(이미 만든 앱 올리기) · 기존 코드 옮기기(트랙 K).
import { useSearchParams, useNavigate } from 'react-router-dom'
import { Button, Card, Crumb, Note } from '../../shared/kit'
import { useWho } from '../../shared/role'
import { ImportForm, ScaffoldForm } from './CodeCreate'

type Tab = 'new' | 'wrap' | 'import'
const TABS: [Tab, string, string][] = [
  ['new', '바로 만들기', 'Agent Bricks CLI 가 서버 · 채팅 화면 · 저장소를 갖춘 프로젝트를 만듭니다'],
  ['wrap', '다른 프레임워크', '이미 만들어 배포한 에이전트 앱을 허브 · 실행 기록 · 품질에 올립니다'],
  ['import', '기존 코드 옮기기', 'Git · 워크스페이스 폴더의 코드를 Databricks 방식으로 바꿉니다'],
]

export function NewCode() {
  const nav = useNavigate()
  const who = useWho()
  const [sp, setSp] = useSearchParams()
  const tab = (sp.get('tab') as Tab) || 'new'
  const projects = (who.me?.projects || []).filter((p) => p.status === 'active' && who.builderOf(p.key))
  const project = sp.get('project') || (projects.length === 1 ? projects[0].key : '')
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n, { replace: true }) }
  const cur = TABS.find((t) => t[0] === tab) || TABS[0]
  return (
    <div className="page wide">
      <Crumb items={[['새 에이전트', '/new'], ['코드로 만들기']]} />
      <div className="page-head"><div><h1 className="page-title">코드로 만들기</h1><p className="page-sub">{cur[2]}</p></div></div>
      <div className="tabs mb16" role="tablist">
        {TABS.map(([id, label]) => <button type="button" role="tab" key={id} aria-selected={tab === id} className={`tab ${tab === id ? 'on' : ''}`} onClick={() => set('tab', id)}>{label}</button>)}
      </div>
      {tab === 'new' && <Card><ScaffoldForm project={project} setProject={(k) => set('project', k)} templateId={sp.get('tpl')} /></Card>}
      {tab === 'wrap' && <ImportForm project={project} setProject={(k) => set('project', k)} />}
      {tab === 'import' && (
        <Card>
          <Note tone="info">저장소를 읽어 에이전트를 찾고, 옮길 계획 · 바꿀 코드를 보여 준 뒤 옮깁니다.</Note>
          <div className="row mt12"><Button variant="primary" onClick={() => nav(`/create/code/migrate${project ? `?project=${project}` : ''}`)}>기존 코드 옮기기 시작</Button></div>
        </Card>
      )}
    </div>
  )
}
