// Placeholder shipped by scripts/build_shell.sh until the skills module is integrated (integrator-owned).
import { createElement as h } from 'react'
import type { NavItem } from '../registry'
import { SkillsLibrary } from './SkillsPage'

export const routes = [{ path: 'skills', element: h(SkillsLibrary) }, { path: 'skills/*', element: h(SkillsLibrary) }]
export const navItems: NavItem[] = [{ group: 'parts', label: '스킬', path: '/skills', order: 30 }]
