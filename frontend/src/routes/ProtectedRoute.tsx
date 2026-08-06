/**
 * Route guards.
 *
 * WHAT THESE ARE AND ARE NOT
 *
 * They control what is RENDERED. They are not security. Every one of them is
 * bypassable by anyone willing to open devtools and change a variable — the
 * bundle is on the user's machine and they own it.
 *
 * The actual enforcement is `require_role` on the backend, which runs on a
 * server the user cannot modify. These guards exist so an unauthorised user
 * sees a clear message instead of a screen full of 403s, which is a UX
 * concern wearing a security costume.
 *
 * Interviewers ask this. The answer is: client-side authorization is
 * presentation; server-side authorization is enforcement. A frontend that
 * hides the delete button and a backend that allows the DELETE is not
 * protected.
 */

import { Navigate, Outlet, useLocation } from 'react-router-dom'

import { useAuth, type UserRole } from '../features/auth/AuthContext'

function FullPageSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <div
        role="status"
        aria-label="Loading"
        className="h-8 w-8 animate-spin rounded-full border-4 border-slate-200 border-t-slate-600"
      />
    </div>
  )
}

/** Requires any signed-in user. */
export function ProtectedRoute() {
  const { user, isLoading } = useAuth()
  const location = useLocation()

  // THE THREE-STATE CHECK. Rendering the redirect while still loading causes
  // a flash of the login page on every refresh for a signed-in user, because
  // `user` is null until /auth/me resolves. "Not signed in" and "we do not
  // know yet" are different states and must be handled differently.
  if (isLoading) {
    return <FullPageSpinner />
  }

  if (!user) {
    // `state.from` lets the login page send them back where they were headed.
    // `replace` keeps the redirect out of history, so Back does not bounce
    // them into the guard again.
    return <Navigate to="/login" replace state={{ from: location }} />
  }

  return <Outlet />
}

/** Requires one of the listed roles. */
export function RoleRoute({ allow }: { allow: UserRole[] }) {
  const { user, isLoading } = useAuth()

  if (isLoading) {
    return <FullPageSpinner />
  }

  if (!user) {
    return <Navigate to="/login" replace />
  }

  if (!allow.includes(user.role)) {
    // NOT a redirect to /login. They are signed in — sending them to a login
    // page implies logging in again would help, and it will not. Same 401 vs
    // 403 distinction the API makes, expressed in the UI.
    return (
      <div className="mx-auto max-w-md p-8 text-center">
        <h1 className="text-lg font-semibold text-slate-900">
          You do not have access to this page
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          This area needs the {allow.join(' or ')} role. You are signed in as{' '}
          {user.role}.
        </p>
      </div>
    )
  }

  return <Outlet />
}
