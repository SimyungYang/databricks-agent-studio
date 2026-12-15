import type { ReactNode } from 'react'
import { NavLink, Navigate, matchPath, useLocation, useNavigate, useParams } from 'react-router-dom'
import { tabsFor, type ObjectKind } from '../../objects/registry'
import { useWho } from '../role'
import type { IconName } from './Icon'

export interface TabItem { id: string; label: string; count?: number | null; alert?: boolean; to: string }

/** URL-driven tabs (the address keeps the tab: /<object>/<id>/<tab>). */
export function LinkTabs({ items }: { items: TabItem[] }) {
  return (
    <div className="tabs" role="tablist">
      {items.map((t) => (
        <NavLink key={t.id} to={t.to} role="tab" className={({ isActive }) => `tab ${isActive ? 'on' : ''}`}>
          {t.label}{t.count != null && <span className={`n ${t.alert ? 'alert' : ''}`}>{t.count}</span>}
        </NavLink>
      ))}
    </div>
  )
}

/**
 * Detail tabs from the registry for one object kind. `base` = '/agents/<id>', `ctx` is passed to every tab.
 * Reads `:tab` from the route ('<base path>/:tab?') or `current` (when the route is '<base>/*' with sub routes);
 * unknown/hidden tab → first visible tab.
 */
export function DetailTabs<C>({ kind, base, ctx, current }: { kind: ObjectKind; base: string; ctx: C; current?: string }) {
  const params = useParams()
  const tab = current ?? params.tab
  const who = useWho()
  const tabs = tabsFor<C>(kind).filter((t) => !t.visible || t.visible(ctx, who))
  if (!tabs.length) return null
  const cur = tabs.find((t) => t.id === tab)
  if (!cur) {
    // 역할(who)이 오기 전에는 visible() 탭이 아직 숨어 있을 수 있음 — 그 탭 주소로 바로 들어온 것을 첫 탭으로 넘기지 않음 (J 보고)
    const known = tab && tabsFor<C>(kind).some((t) => t.id === tab)
    if (!who.ready && known) return null
    return <Navigate to={`${base}/${tabs[0].id}`} replace />
  }
  return (
    <>
      <LinkTabs items={tabs.map((t) => ({ id: t.id, label: t.label, to: `${base}/${t.id}`, count: t.count?.(ctx), alert: t.alert?.(ctx) }))} />
      <div role="tabpanel">{cur.render(ctx)}</div>
    </>
  )
}

export interface SubNavItem { id: string; label: string; icon?: IconName; to: string; count?: ReactNode }
/** Small left menu inside a page (관리 하위 메뉴) — 목업 .subnav > button(.on) · .count. 아이콘은 목업 규칙대로 그리지 않음 */
export function SubNavLayout({ items, children }: { items: SubNavItem[]; children: ReactNode }) {
  const loc = useLocation()
  const nav = useNavigate()
  const on = (to: string) => !!matchPath({ path: to.split('?')[0], end: false }, loc.pathname)
  return (
    <div className="subnav-layout">
      <nav className="subnav">
        {items.map((i) => (
          <button type="button" key={i.id} className={on(i.to) ? 'on' : ''} aria-current={on(i.to) ? 'page' : undefined} onClick={() => nav(i.to)}>
            {i.label}{i.count != null && <span className="count">{i.count}</span>}
          </button>
        ))}
      </nav>
      <div>{children}</div>
    </div>
  )
}
