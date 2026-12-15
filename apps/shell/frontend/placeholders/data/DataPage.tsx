import { EmptyState } from '../../shared/ui'

export function DataHome() {
  return (
    <>
      <div className="crumb">데이터 연결 › 연결 카탈로그</div>
      <h1>데이터 연결</h1>
      <p className="lead">표 · 문서 · 업무 용어 · 메모리를 클릭으로 에이전트에 잇는 곳입니다. 정형 데이터는 데이터 질문 에이전트, 문서는
        문서 검색(하이브리드 검색 · 코드 일치 필터 · 그룹 권한 필터)으로 연결합니다.</p>
      <EmptyState title="데이터 연결 화면을 준비하고 있습니다">
        <p className="small">"업무 데이터 비서" 템플릿은 데이터 조회 도구로 내 권한 안의 데이터를 조회합니다.</p>
      </EmptyState>
    </>
  )
}
