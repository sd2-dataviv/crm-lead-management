import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { Columns3, LayoutDashboard, Menu, Moon, Sun, Target, Users, X } from 'lucide-react'
import { useAuth } from '../lib/auth'
import { useTheme } from '../lib/theme'

const NAV = [
  { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
  { to: '/leads', label: 'Leads', icon: Users },
  { to: '/pipeline', label: 'Pipeline', icon: Columns3 },
]

export default function Layout() {
  const { user, org } = useAuth()
  const { theme, toggle } = useTheme()
  const [open, setOpen] = useState(false)
  const location = useLocation()

  useEffect(() => setOpen(false), [location.pathname])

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
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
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
        ))}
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

      <div className="border-t border-hairline px-4 py-3">
        <p className="truncate text-sm text-ink-900">{user?.full_name}</p>
        <p className="truncate text-xs text-ink-500">{user?.email}</p>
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
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
