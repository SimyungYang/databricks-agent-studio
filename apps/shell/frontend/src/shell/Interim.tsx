// 셸 임시 화면 — 아직 담당 화면이 등록되지 않은 관리 콘솔 항목 · 현황 대시보드. 담당 화면이 같은 주소를 등록하면 그 화면이 이김.
import { useNavigate, useParams } from 'react-router-dom'
import { EmptyState } from '../shared/kit'
import { useWho } from '../shared/role'
import { ADMIN_NAV_SOON } from './adminNav'
import { NotFound } from './Shell'

export function AdminSoon() {
  const { sec = '' } = useParams()
  const who = useWho()
  const nav = useNavigate()
  const e = ADMIN_NAV_SOON.find((x) => x.id === sec)
  if (!e) return <NotFound />
  const host = who.me?.workspace_url
  return (
    <div className="page wide">
      <h1 className="page-title mb12">{e.label}</h1>
      <div className="card">
        <EmptyState icon={e.icon} title={`${e.label} 화면을 준비하고 있습니다`} action={
          <div className="row" style={{ gap: 8, justifyContent: 'center' }}>
            {e.native && host && <a className="btn primary" href={host + e.native.path} target="_blank" rel="noopener noreferrer">{e.native.label} 열기 ↗</a>}
            <button type="button" className="btn" onClick={() => nav('/admin/overview')}>관리 개요로</button>
          </div>
        }>
          {e.native ? 'Databricks 화면에서 바로 관리할 수 있습니다.' : '왼쪽 메뉴에서 다른 항목을 고르세요.'}
        </EmptyState>
      </div>
    </div>
  )
}

export function DashboardInterim() {
  const nav = useNavigate()
  return (
    <div className="page wide">
      <h1 className="page-title mb12">현황 대시보드</h1>
      <div className="card">
        <EmptyState icon="chart" title="사용량 · 비용 · 품질 현황을 준비하고 있습니다" action={
          <div className="row" style={{ gap: 8, justifyContent: 'center' }}>
            <button type="button" className="btn" onClick={() => nav('/quality-center')}>시험 센터</button>
            <button type="button" className="btn" onClick={() => nav('/projects')}>과제</button>
          </div>
        }>
          에이전트별 품질은 시험 센터, 과제 예산은 과제 화면에서 봅니다.
        </EmptyState>
      </div>
    </div>
  )
}
