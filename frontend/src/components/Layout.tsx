import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { Activity, AlertTriangle, BarChart3, CheckSquare, Columns3, LayoutDashboard, LogOut, Menu, Moon, ScrollText, Settings, ShieldCheck, Sparkles, Sun, Target, Users, X, Telescope } from 'lucide-react'
import { DEV_USER_KEY, devUser } from '../lib/api'
import { useAuth } from '../lib/auth'
import { useMarketingOsAutoSync } from '../lib/marketingOs'
import { useTheme } from '../lib/theme'

const NAV = [
  { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
  { to: '/leads', label: 'Leads', icon: Users },
  { to: '/pipeline', label: 'Pipeline', icon: Columns3 },
  { to: '/tasks', label: 'Tasks', icon: CheckSquare },
  { to: '/reports', label: 'Reports', icon: BarChart3 },
  { to: '/finder', label: 'Lead Finder', icon: Telescope },
]
const ADMIN_NAV = [
  { to: '/ai', label: 'AI assistant', icon: Sparkles },
  { to: '/settings', label: 'Settings', icon: Settings },
  { to: '/audit', label: 'Audit log', icon: ScrollText },
  { to: '/system', label: 'System', icon: Activity },
]

function NavItem({ to, label, icon: Icon, end }: { to: string; label: string; icon: any; end?: boolean }) {
  return (
    <NavLink
      to={to}
      end={end}
      className={({ isActive }) =>
        `group flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition-all duration-200 ${
          isActive
            ? 'bg-gradient-to-r from-brand-500 to-brand-600 font-medium text-white shadow-glow'
            : 'hover:bg-ink-100 hover:text-ink-900'
        }`
      }
    >
      <Icon className="h-4 w-4 shrink-0" />
      {label}
    </NavLink>
  )
}

/** Dev mode only: switch who the app acts as, to see it as a user. */
function ActAs({ name }: { name?: string }) {
  const [value, setValue] = useState(devUser())
  const apply = (email: string) => {
    try {
      if (email.trim()) localStorage.setItem(DEV_USER_KEY, email.trim())
      else localStorage.removeItem(DEV_USER_KEY)
    } catch { /* storage blocked: nothing to switch */ }
    window.location.reload()
  }
  return (
    <div role="status" className="mb-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-2 text-xs text-ink-600">
      <span>Development mode — no sign-in. Every action is recorded as {name}.</span>
      <span className="flex items-center gap-1.5">
        Act as
        <input className="input h-7 w-52 py-0 text-xs" placeholder="someone@example.com" aria-label="Act as (email)"
          value={value} onChange={(e) => setValue(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && apply(value)} />
        <button className="btn-ghost btn-sm h-7" onClick={() => apply(value)}>Switch</button>
        {devUser() && <button className="btn-ghost btn-sm h-7" onClick={() => apply('')}>Back to default</button>}
      </span>
    </div>
  )
}

export default function Layout() {
  const { user, org, session, isAdmin, logout } = useAuth()
  const { theme, toggle } = useTheme()
  const [open, setOpen] = useState(false)
  const location = useLocation()

  useEffect(() => setOpen(false), [location.pathname])
  useMarketingOsAutoSync()

  const sidebar = (
    <div className="flex h-full flex-col border-r border-hairline bg-sidebar text-ink-600">
      <div className="flex items-center gap-2.5 px-5 py-5">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-brand-400 to-brand-600 shadow-glow">
          <Target className="h-4 w-4 text-white" />
        </div>
        <div className="min-w-0">
          <p className="truncate font-display text-heading font-bold text-ink-900">Lead CRM</p>
          <p className="truncate text-xs text-ink-500">{org?.name ?? '—'}</p>
        </div>
      </div>

      <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-4" aria-label="Main">
        {NAV.map((item) => <NavItem key={item.to} {...item} />)}
        {isAdmin && (
          <>
            <p className="px-3 pb-1 pt-5 text-caption font-medium uppercase tracking-wide text-ink-400">Admin</p>
            {ADMIN_NAV.map((item) => <NavItem key={item.to} {...item} />)}
          </>
        )}
      </nav>

      <div className="px-3 pb-2">
        <button
          onClick={toggle}
          className="flex w-full items-center gap-2 rounded-xl bg-ink-100 px-3 py-2 text-xs text-ink-600 transition-colors hover:bg-ink-200 hover:text-ink-900"
        >
          {theme === 'dark' ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          Switch to {theme === 'dark' ? 'light' : 'dark'} mode
        </button>
      </div>

      <div className="flex items-center gap-2 border-t border-hairline px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-1.5 truncate text-sm text-ink-900">
            <span className="truncate">{user?.full_name}</span>
            {isAdmin && (
              <span className="chip shrink-0 bg-brand-500/15 text-brand-700 dark:text-brand-300" title="CRM admin">
                <ShieldCheck className="h-3 w-3" /> Admin
              </span>
            )}
          </p>
          <p className="truncate text-xs text-ink-500">{user?.email}</p>
        </div>
        {session?.auth_mode === 'platform' && (
          <button onClick={logout} className="rounded-lg p-2 text-ink-500 hover:bg-ink-100 hover:text-ink-900"
            title="Sign out of the CRM" aria-label="Sign out">
            <LogOut className="h-4 w-4" />
          </button>
        )}
      </div>
    </div>
  )

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 lg:block">{sidebar}</aside>

      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 shadow-pop">{sidebar}</aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-hairline bg-surface px-4 py-3 lg:hidden">
          <button onClick={() => setOpen((v) => !v)} className="rounded-lg p-2 text-ink-600 hover:bg-ink-100" aria-label="Menu">
            {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </button>
          <span className="font-display text-lg font-bold">Lead CRM</span>
        </header>

        <main className="min-w-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6 lg:px-8">
            {session && !session.admin_configured && (
              <div role="status" className="mb-4 flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-ink-700">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
                <span>
                  No CRM admin is set up yet, so nobody can assign, import, export or delete leads.
                  Whoever runs this app should add admin emails to <code>CRM_ADMIN_EMAILS</code>.
                </span>
              </div>
            )}
            {session?.auth_mode === 'dev' && <ActAs name={user?.full_name} />}
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
