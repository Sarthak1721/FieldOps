import { Link, NavLink, Outlet, useLocation } from 'react-router'

import { useAuth } from '../features/auth/AuthContext'

function tab(isActive: boolean): string {
  return isActive ? 'font-medium text-slate-900' : 'text-slate-600 hover:text-slate-900'
}

/**
 * The shell around every signed-in page.
 *
 * `<Outlet />` is where the matched child route renders — the layout is a
 * ROUTE, not a wrapper component, so it does not remount on navigation. That
 * keeps scroll position and any layout state intact between pages.
 */
export function AppLayout() {
  const { user, logout } = useAuth()
  // The incidents live at "/" and at "/incidents/…", which no single pattern
  // covers: matching "/" as a prefix would light it up on every page.
  const { pathname } = useLocation()
  const onIncidents = pathname === '/' || pathname.startsWith('/incidents')

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center gap-x-6 px-4 py-3">
          {/* Not on a phone, where it says nothing the first tab does not, and
              pushed the rest onto a second line. */}
          <Link
            to="/"
            className="hidden font-semibold whitespace-nowrap text-slate-900 sm:block"
          >
            FieldOps AI
          </Link>
          <nav aria-label="Main" className="flex gap-4 text-sm">
            <Link
              to="/"
              aria-current={onIncidents ? 'page' : undefined}
              className={tab(onIncidents)}
            >
              Incidents
            </Link>
            <NavLink to="/services" className={({ isActive }) => tab(isActive)}>
              Services
            </NavLink>
            <NavLink to="/ask" className={({ isActive }) => tab(isActive)}>
              Ask
            </NavLink>
          </nav>

          <div className="ml-auto flex items-center gap-3 text-sm">
            {/* The role is shown deliberately: when an action is missing,
                "you are signed in as engineer" answers the question before
                it is asked. */}
            <span className="hidden text-slate-500 sm:inline">
              {user?.full_name} ({user?.role})
            </span>
            <button
              type="button"
              onClick={() => void logout()}
              className="rounded border border-slate-300 px-3 py-1 whitespace-nowrap text-slate-700 hover:bg-slate-100"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-8">
        <Outlet />
      </main>
    </div>
  )
}
