// 아이콘 이름 → 그림. 목업 디자인 층과 같은 Databricks 콘솔 아이콘(theme/consoleIcons.ts, 목업 icons.js 사본)만 쓴다 (T194S).
// 화면은 아이콘을 직접 그리지 않고 <Icon name="…" /> (src/shared/kit/Icon.tsx) 만 쓴다.
// 이름은 목업 I({ n }) 와 같다. 목업 별칭(store → hub 등)도 받는다. 계약 이름은 지우지 않는다.
import type { ReactElement } from 'react'
import { createElement } from 'react'
import { CONSOLE_ICONS } from './consoleIcons'

const NAMES = [
  // 계약 이름 — 구현 담당이 쓰는 이름 (삭제 금지)
  'home', 'hub', 'agent', 'skill', 'knowledge', 'project', 'admin', 'shield', 'search', 'inbox', 'bell', 'plus', 'check',
  'alert', 'info', 'send', 'chevron-right', 'chevron-down', 'chevron-left', 'star', 'thumbs-up', 'thumbs-down', 'link',
  'tool', 'users', 'user', 'memory', 'doc', 'table', 'term', 'plug', 'code', 'chat', 'play', 'chart', 'lock', 'clock',
  'close', 'layers', 'git', 'globe', 'flow', 'wand', 'eye', 'refresh', 'upload', 'download', 'filter', 'more', 'settings',
  'cost', 'list', 'server', 'key', 'model', 'quality', 'publish', 'activity', 'copy', 'trash', 'edit', 'external',
  'archive', 'logout', 'approval', 'template', 'folder', 'pin',
  // 추가 이름
  'instructions', 'sparkles', 'subagent', 'auto-find', 'test', 'trace', 'connector', 'success', 'error', 'pending',
  'loading', 'help', 'chevron-up', 'arrow-right', 'menu', 'calendar', 'mail', 'history', 'cloud', 'file-search', 'sun',
  'moon', 'command', 'hand', 'unlock', 'target', 'book', 'grid', 'sort', 'minus', 'calc', 'route', 'tag', 'shield-off',
  'eye-off', 'pause', 'stop', 'dataset', 'feedback', 'guard',
  // 목업 콘솔 세트에만 있던 것
  'megaphone', 'sidebar', 'genie', 'workspace', 'database', 'flame',
] as const

export type IconName = (typeof NAMES)[number]
export const ICON_NAMES = [...NAMES] as IconName[]

/** 목업 IC_ALIAS 그대로 — 목업 JSX 의 이름을 그대로 옮겨도 그려지게 */
export const ICON_ALIAS: Record<string, IconName> = {
  store: 'hub', bot: 'agent', db: 'knowledge', briefcase: 'project', right: 'chevron-right', down: 'chevron-down',
  left: 'chevron-left', up: 'thumbs-up', dn: 'thumbs-down', brain: 'memory', x: 'close', coin: 'cost', assistant: 'sparkles',
}

export interface IconDrawProps { size: number; strokeWidth: number; className?: string; style?: React.CSSProperties; title?: string }
export type IconDraw = (p: IconDrawProps) => ReactElement

export const iconKey = (n: string): string => ICON_ALIAS[n] || n

/** 목업 I() 와 같은 svg: class "as-ic as-ic-<이름>" · data-ic · 24 격자 · currentColor */
export function drawIcon(name: string, { size, strokeWidth, className, style, title }: IconDrawProps): ReactElement {
  const key = iconKey(name)
  const nodes = CONSOLE_ICONS[key] || CONSOLE_ICONS.more || []
  const sw = size <= 14 ? Math.max(strokeWidth > 2.2 ? 2.2 : strokeWidth, 2) : Math.min(strokeWidth, 2)
  return createElement(
    'svg',
    {
      className: ['as-ic', `as-ic-${key}`, className].filter(Boolean).join(' '), 'data-ic': key, width: size, height: size,
      viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: sw, strokeLinecap: 'round', strokeLinejoin: 'round',
      style: { flex: 'none', ...style }, 'aria-hidden': title ? undefined : true, focusable: 'false', role: title ? 'img' : undefined,
    },
    title ? createElement('title', { key: 't' }, title) : null,
    ...nodes.map(([t, a], i) => createElement(t, { key: i, ...a })),
  )
}

export const ICONS: Record<IconName, IconDraw> = Object.fromEntries(
  NAMES.map((k) => [k, (p: IconDrawProps) => drawIcon(k, p)]),
) as Record<IconName, IconDraw>
