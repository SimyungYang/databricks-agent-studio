// Shell design-system components (UI v2). Import from 'src/shared/kit' only; styles = kit/ui.css + theme/tokens.css.
export { Icon, EntityAvatar, seedSlot, type IconName, type EntityKind } from './Icon'
export {
  Button, Card, Badge, StatusBadge, statusLabel, STATUS, ModeBadge, MODE_LABEL, Chip, Note, Toggle, Field, Kpi,
  Progress, Ring, Details, Crumb, PageHead, DetailHead, SectionTitle, fmtTime, fmtAgo, type Tone,
} from './primitives'
export { EmptyState, ErrorState, Loading, QueryState } from './states'
export { Modal, Drawer, Toaster, toast, useToast, JobProgress } from './overlays'
export { LinkTabs, DetailTabs, SubNavLayout, type TabItem, type SubNavItem } from './Tabs'
export { Pagination, pageWindow, paginate, usePageParams, PAGE_SIZES } from './Pagination'
export { UserPicker, useDebounced, type DirEntry } from './UserPicker'
export { SkillPicker, SkillChips, filterSkills, attachable, RISK_LABEL, SCOPE_LABEL, type SkillItem, type SkillPick, type SkillFilter, type SkillSort } from './SkillPicker'
export { BrandMark } from '../theme/brand/BrandMark'
