import { useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router'

import { ApiError } from '../../lib/apiClient'
import { safeRedirectPath } from '../../lib/redirect'
import { useAuth } from './AuthContext'

interface LocationState {
  from?: { pathname: string }
}

export default function LoginPage() {
  const { user, isLoading, login } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  // Already signed in? Do not show a login form. Sending them back to where
  // the guard intercepted them makes a deep link survive a login.
  //
  // The destination goes through safeRedirectPath, not straight into
  // <Navigate>. See lib/redirect.ts — the short version is that "a redirect
  // target we control today" is a property that expires the moment someone
  // adds ?next=, and the check belongs where the value is used.
  if (!isLoading && user) {
    const from = safeRedirectPath((location.state as LocationState | null)?.from?.pathname)
    return <Navigate to={from} replace />
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)
    setSubmitting(true)

    try {
      await login(email, password)
      const from = safeRedirectPath((location.state as LocationState | null)?.from?.pathname)
      navigate(from, { replace: true })
    } catch (err) {
      // ONE MESSAGE FOR EVERY FAILURE, mirroring the backend.
      //
      // The API deliberately returns an identical 401 for "no such account"
      // and "wrong password" so login cannot be used to enumerate users. A UI
      // that helpfully rendered "no account with that email" would undo that
      // defence entirely — the server's careful work discarded by a friendly
      // error message.
      if (err instanceof ApiError && err.status === 429) {
        setError('Too many attempts. Please wait a minute and try again.')
      } else if (err instanceof ApiError && err.isUnauthenticated) {
        setError('Incorrect email or password.')
      } else {
        setError('Could not sign in. Please try again.')
      }
    } finally {
      // In `finally`, so a failure re-enables the button. Leaving it disabled
      // after an error strands the user on a form they cannot resubmit.
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm rounded-lg border border-slate-200 bg-white p-6 shadow-sm"
      >
        <h1 className="text-lg font-semibold text-slate-900">Sign in</h1>
        <p className="mt-1 text-sm text-slate-500">
          FieldOps AI: incidents, and the guides that fix them.
        </p>

        <label htmlFor="email" className="mt-6 block text-sm font-medium text-slate-700">
          Email
        </label>
        <input
          id="email"
          name="email"
          type="email"
          required
          autoComplete="username"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
        />

        <label htmlFor="password" className="mt-4 block text-sm font-medium text-slate-700">
          Password
        </label>
        {/*
          type="password" and autoComplete="current-password" are not
          cosmetic. They are what tells a password manager this is a login
          form, and they stop the value appearing in screen recordings and
          over-the-shoulder views.
        */}
        <input
          id="password"
          name="password"
          type="password"
          required
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
        />

        {error && (
          // role="alert" makes a screen reader announce this immediately.
          // Without it the error is rendered and silently invisible to
          // anyone not looking at that part of the page.
          <p role="alert" className="mt-4 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="mt-6 w-full rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          {submitting ? 'Signing in…' : 'Sign in'}
        </button>
      </form>
    </div>
  )
}
