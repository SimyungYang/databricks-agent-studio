// 옛 공지 화면 자리 — 공지는 Config.tsx(관리 설정 항목, 초안 → 게시)로 옮겼습니다. noticeState 는 시험 호환으로 남김.
interface Notice { starts?: string | null; ends?: string | null }

export function noticeState(n: Notice, today: string): string {
  if (n.starts && n.starts > today) return '예약'
  if (n.ends && n.ends < today) return '끝남'
  return '보이는 중'
}
