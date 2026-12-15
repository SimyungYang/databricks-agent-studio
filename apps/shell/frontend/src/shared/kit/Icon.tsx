import type { CSSProperties } from 'react'
import { drawIcon, type IconName } from '../theme/icons'

export type { IconName }

/** The only way screens draw an icon — the mockup's I({ n, s }) svg (Databricks console set, theme/icons.tsx).
 *  Renders the svg itself (no wrapper) so mockup rules like `.icon-btn > svg` · `.nav-item svg` apply as-is. */
export function Icon({ name, size = 18, strokeWidth = 1.75, className, style, title }:
  { name: IconName; size?: number; strokeWidth?: number; className?: string; style?: CSSProperties; title?: string }) {
  return drawIcon(name, { size, strokeWidth, className, style, title })
}

export type EntityKind = 'agent' | 'skill' | 'knowledge' | 'project' | 'template' | 'external' | 'user' | 'tool'
const KIND_ICON: Record<EntityKind, IconName> = {
  agent: 'agent', skill: 'skill', knowledge: 'knowledge', project: 'project', template: 'template',
  external: 'globe', user: 'user', tool: 'tool',
}

/** Stable small hash → palette slot 1..8 (tokens --avatar-N). */
export function seedSlot(seed: string): number {
  let h = 0
  for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0
  return (h % 8) + 1
}

/** Agent · skill · project avatar. `icon` overrides the kind icon (e.g. knowledge kinds: table · doc · term). */
export function EntityAvatar({ kind, seed, icon, size = 'md', color, label }:
  { kind: EntityKind; seed: string; icon?: IconName; size?: 'xs' | 'sm' | 'md' | 'lg'; color?: string; label?: string }) {
  const px = { xs: 13, sm: 16, md: 19, lg: 26 }[size]
  if (label) {  // design rule: initial + --avatar-bg (hub card · detail head · chat only)
    return <span className={`ent initial ${size === 'md' ? '' : size}`} aria-hidden="true">{[...label.trim()][0] || '?'}</span>
  }
  return (
    <span className={`ent ${size === 'md' ? '' : size}`} style={{ background: color || `var(--avatar-${seedSlot(seed || kind)})`, color: `var(--avatar-${seedSlot(seed || kind)}-fg, var(--avatar-ink))` }}>
      <Icon name={icon || KIND_ICON[kind]} size={px} />
    </span>
  )
}
