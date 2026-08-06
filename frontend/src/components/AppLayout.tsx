import { Link, Outlet } from 'react-router-dom'

import { useAuth } from '../features/auth/AuthContext'

/**
 * The shell around every signed-in page.
 *
 * `<Outlet />` is where the matched child route renders — the layout is a
 * ROUTE, not a wrapper component, so it does not remount on navigation. That
 * keeps scroll position and any layout state intact between pages.
 */
export function AppLayout() {
  const { user, logout } = useAuth()

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center gap-6 px-4 py-3">
          <Link to="/" className="font-semibold text-slate-900">
            FieldOps AI
          </Link>
          <nav className="flex gap-4 text-sm text-slate-600">
            <Link to="/" className="hover:text-slate-900">Assets</Link>
            <Link to="/ask" className="hover:text-slate-900">Ask</Link>
          </nav>

          <div className="ml-auto flex items-center gap-3 text-sm">
            {/* The role is shown deliberately: when an action is missing,
                "you are signed in as technician" answers the question before
                it is asked. */}
            <span className="text-slate-500">
              {user?.full_name} &middot; {user?.role}
            </span>
            <button
              type="button"
              onClick={() => void logout()}
              className="rounded border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-100"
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
