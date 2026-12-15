// 머리 로고 — 목업 디자인 층과 같은 모양 (T194S): Databricks 겹층 마크 + "Agent Studio" + 배지(Beta · 관리 콘솔).
// 목업 design.js consoleShell() 이 원본 .brand 에 붙이는 것(img · .as-app-name · .as-beta)을 React 로 그대로 그림.
// 마크 그림 = brand/databricks-mark.svg (scripts/sync_mockup_style.py 가 목업에서 복사)
import type { CSSProperties, ReactNode } from 'react'

const MARK_D = 'M59.7279 12.5153L47.2039 19.6185L33.8814 12.0502L33.251 12.3884V17.885L47.2039 25.8339L59.7279 18.7306V21.648L47.2039 28.7513L33.8814 21.1829L33.251 21.5212V22.4514L47.2039 30.4002L61.1989 22.4514V16.9548L60.5685 16.6165L47.2039 24.1849L34.7219 17.0816V14.2065L47.2039 21.2675L61.1989 13.3186V7.9066L60.4844 7.52607L47.2039 15.0521L35.3943 8.32941L47.2039 1.64897L56.9541 7.14554L57.8367 6.68044V6.00394L47.2039 0L33.251 7.9066V8.75223L47.2039 16.7011L59.7279 9.59785V12.5153Z'

/** Databricks 겹층 마크만 (높이 px) */
export function DatabricksMark({ size = 20 }: { size?: number }) {
  return (
    <svg className="as-brand-mark" viewBox="33 0 29 31" height={size} width={(size * 29) / 31} role="img" aria-label="Databricks">
      <path d={MARK_D} fill="#FF3621" />
    </svg>
  )
}

export interface BrandMarkProps {
  /** true 면 마크만 */
  compact?: boolean
  /** 마크 높이(px) — 목업 20 */
  size?: number
  /** 이름 옆 배지. 기본 Beta · null 이면 없음 (관리 콘솔은 머리에서 따로 배지를 붙임) */
  badge?: ReactNode | null
  className?: string
  style?: CSSProperties
  /** 예전 호환 (무시) */
  tone?: 'auto' | 'light' | 'dark'
}

/** 목업 머리 .brand — <div class="brand"><img 마크/><span class="as-app-name">Agent Studio</span><span class="as-beta">Beta</span></div> */
export function BrandMark({ compact = false, size = 20, badge = 'Beta', className, style }: BrandMarkProps) {
  return (
    <div className={['brand', className].filter(Boolean).join(' ')} style={style}>
      <DatabricksMark size={size} />
      {!compact && <span className="as-app-name">Agent Studio</span>}
      {!compact && badge != null && <span className="as-beta">{badge}</span>}
    </div>
  )
}
