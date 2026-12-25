import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type User } from './api'
import { Icon, type IconName } from './icons'
import { ThemeToggle } from './theme'

export function useMe() {
  return useQuery({
    queryKey: ['me'],
    queryFn: () => api<{ user: User | null }>('/api/auth/me'),
  })
}

export function Guard({ children, permission }: { children: ReactNode; permission?: string }) {
  const me = useMe()
  const location = useLocation()
  if (me.isLoading) return <p className="content" role="status">Loading…</p>
  const user = me.data?.user
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  if (user.must_change_password && location.pathname !== '/password/change') {
    return <Navigate to="/password/change" replace />
  }
  if (permission && !user.can[permission]) return <p className="content">Forbidden.</p>
  return children
}

const NAV_GROUPS: { title: string; items: [string, string, string, IconName][] }[] = [
  { title: 'Operations', items: [
    ['/admin', 'Dashboard', 'dashboard.view', 'grid'],
    ['/admin/parking-desk', 'Parking desk', 'sessions.view', 'parking'],
    ['/', 'Exit payment display', 'sessions.view', 'monitor'],
    ['/admin/recent-entries', 'Recent entries', 'sessions.view', 'entry'],
    ['/admin/parking-sessions', 'Parking sessions', 'sessions.view', 'list'],
    ['/admin/anpr-captures', 'ANPR captures', 'anpr.view', 'camera'],
    ['/admin/barrier-control', 'Barrier control', 'gate.view', 'door'],
  ] },
  { title: 'Management', items: [
    ['/admin/subscriptions', 'Subscriptions', 'subscriptions.view', 'ticket'],
    ['/admin/payments', 'Payments', 'payments.manage', 'card'],
    ['/admin/rates', 'Rates', 'rates.manage', 'cash'],
    ['/admin/reports', 'Reports', 'reports.view', 'chart'],
  ] },
  { title: 'Administration', items: [
    ['/admin/settings', 'Operations settings', 'settings.manage', 'settings'],
    ['/admin/operators', 'Operators', 'users.manage', 'operator'],
    ['/admin/users', 'Users', 'users.manage', 'users'],
    ['/admin/roles', 'Roles', 'roles.manage', 'shield'],
    ['/admin/audit', 'Audit', 'audit.view', 'key'],
  ] },
]

function isActive(pathname: string, href: string) {
  if (href === '/admin/subscriptions') return pathname === href || pathname === '/admin/subscription-plans'
  return pathname === href || (href !== '/admin' && href !== '/' && pathname.startsWith(href + '/'))
}

export function Shell({ children }: { children: ReactNode }) {
  const me = useMe()
  const user = me.data?.user
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const location = useLocation()
  const [navOpen, setNavOpen] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const menu = useRef<HTMLDivElement>(null)
  const menuButton = useRef<HTMLButtonElement>(null)
  const navButton = useRef<HTMLButtonElement>(null)
  const sidebar = useRef<HTMLElement>(null)
  const group = NAV_GROUPS.find((section) => section.items.some(([href]) => isActive(location.pathname, href)))
  const title = group?.items.find(([href]) => isActive(location.pathname, href))?.[1] ?? 'Account settings'
  const initials = (user?.name || 'U').trim().split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase()

  useEffect(() => {
    if (!navOpen) return
    const link = sidebar.current?.querySelector<HTMLElement>('[aria-current="page"]')
      ?? sidebar.current?.querySelector<HTMLElement>('.brand')
    link?.focus()
  }, [navOpen])

  useEffect(() => {
    if (!menuOpen && !navOpen) return
    function onPointer(event: PointerEvent) {
      if (!menu.current?.contains(event.target as Node)) setMenuOpen(false)
    }
    function onKey(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      if (menuOpen) {
        setMenuOpen(false)
        menuButton.current?.focus()
      } else if (navOpen) {
        setNavOpen(false)
        navButton.current?.focus()
      }
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [menuOpen, navOpen])

  function closeNavigation() {
    setNavOpen(false)
    setMenuOpen(false)
  }

  return (
    <div className={`app-shell${navOpen ? ' nav-open' : ''}`}>
      <button type="button" className="nav-backdrop" aria-label="Close navigation" onClick={() => { closeNavigation(); navButton.current?.focus() }} />
      <aside className="sidebar" id="staff-sidebar" ref={sidebar}>
        <Link to={user?.can['dashboard.view'] ? '/admin' : location.pathname} className="brand" onClick={closeNavigation}>
          <span className="brand-mark"><Icon name="parking" size={22} /></span>
          <span><strong>Meskel Square</strong><small>Parking operations</small></span>
        </Link>
        <nav className="sidebar-nav" aria-label="Staff navigation">
          {NAV_GROUPS.map(({ title: heading, items }) => {
            const visible = items.filter(([, , permission]) => user?.can[permission])
            if (!visible.length) return null
            return (
              <div className="nav-group" key={heading}>
                <p>{heading}</p>
                {visible.map(([href, label, , icon]) => (
                  <Link key={href} to={href} className="nav-link" aria-current={isActive(location.pathname, href) ? 'page' : undefined} onClick={closeNavigation}>
                    <Icon name={icon} size={17} />{label}
                  </Link>
                ))}
              </div>
            )
          })}
        </nav>
        <div className="sidebar-footer">
          <div className="user-menu" ref={menu} onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) setMenuOpen(false)
          }}>
            <button className="user-chip" type="button" ref={menuButton} aria-expanded={menuOpen} aria-controls="staff-account" onClick={() => setMenuOpen((open) => !open)}>
              <span className="avatar">{initials}</span>
              <span className="user-identity">
                <strong>{user?.name}</strong>
                <small>{(user?.primary_role || user?.roles[0])?.replace(/_/g, ' ')}</small>
              </span>
              <Icon name="down" size={15} />
            </button>
            <div className="user-dropdown" id="staff-account" hidden={!menuOpen}>
              <Link to="/settings/profile" onClick={closeNavigation}>Profile</Link>
              <Link to="/settings/security" onClick={closeNavigation}>Security</Link>
              <button type="button" onClick={async () => {
                await api('/api/auth/logout', { method: 'POST' })
                queryClient.clear()
                navigate('/login')
              }}>Log out</button>
            </div>
          </div>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <button className="menu-btn icon-btn" ref={navButton} type="button" onClick={() => setNavOpen((open) => !open)} aria-label="Toggle navigation" aria-controls="staff-sidebar" aria-expanded={navOpen}><Icon name="menu" /></button>
          <div className="crumbs">
            <span>{group?.title ?? 'Administration'}</span>
            <Icon name="chevron" size={13} />
            <strong>{title}</strong>
          </div>
          <ThemeToggle />
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  )
}
export function money(cents: number | null | undefined, currency = 'ETB') {
  if (cents == null) return '—'
  return `${(cents / 100).toFixed(2)} ${currency}`
}

function pageItems(current: number, last: number): Array<number | '…'> {
  if (last <= 7) return Array.from({ length: last }, (_, index) => index + 1)
  const items: Array<number | '…'> = [1]
  const start = Math.max(2, current - 1)
  const end = Math.min(last - 1, current + 1)
  if (start > 2) items.push('…')
  for (let page = start; page <= end; page += 1) items.push(page)
  if (end < last - 1) items.push('…')
  items.push(last)
  return items
}

export function Pager({
  page,
  perPage,
  total,
  onPage,
}: {
  page: number
  perPage: number
  total: number
  onPage: (page: number) => void
}) {
  const last = Math.max(1, Math.ceil(total / Math.max(perPage, 1)))
  const from = total === 0 ? 0 : (page - 1) * perPage + 1
  const to = Math.min(page * perPage, total)
  return (
    <div className="pager">
      <p className="muted">{total === 0 ? 'Showing 0 of 0' : `Showing ${from}–${to} of ${total}`}</p>
      {last > 1 && (
        <div className="row">
          <button className="page-btn" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">‹</button>
          {pageItems(page, last).map((item, index) => (
            item === '…'
              ? <span key={`e-${index}`} className="muted">…</span>
              : <button key={item} className={`page-btn${item === page ? ' active' : ''}`} onClick={() => onPage(item)} aria-current={item === page ? 'page' : undefined}>{item}</button>
          ))}
          <button className="page-btn" disabled={page >= last} onClick={() => onPage(page + 1)} aria-label="Next page">›</button>
        </div>
      )}
    </div>
  )
}
