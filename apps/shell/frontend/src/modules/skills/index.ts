// Skills module (skill studio) — library · new skill (AI draft · editor · validator) · versions · test · certification · publish · usage.
// The builder links to `/skills/new?project=<key>` for "새 스킬 만들기".
import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { SkillDetail } from './SkillDetail'
import { SkillNew } from './SkillNew'
import { SkillReviews } from './SkillReviews'
import { SkillsLibrary } from './SkillsLibrary'

export const routes = [
  { path: 'skills', element: h(SkillsLibrary) },
  { path: 'skills/new', element: h(SkillNew) },
  { path: 'skills/reviews', element: h(SkillReviews) },
  { path: 'skills/:id', element: h(SkillDetail) },
]
export const navItems: NavItem[] = [{ group: 'parts', label: '스킬', path: '/skills', order: 30 }]
