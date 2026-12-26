/**
 * THE TEST THAT WOULD HAVE CAUGHT PHASE 7A.1'S BLANK PAGE.
 *
 * Twenty-four tests were green while the application could not start. Every
 * one of them imported `src/lib/*` and nothing imported `main.tsx` or
 * `App.tsx`, so a router import pointing at a package that did not export
 * `BrowserRouter` was never evaluated. The dev server 500ed, the build died,
 * and the suite did not notice.
 *
 * Rendering `<App />` walks the whole component graph — every page, every
 * import, the route table, the providers. It is a shallow assertion on
 * purpose: it does not check behaviour, it checks that the application
 * EXISTS. That is a different question from the ones the other tests ask, and
 * it is the one that was going unasked.
 *
 * The router lives in main.tsx rather than in App precisely so this file can
 * substitute MemoryRouter. A component that constructs its own router cannot
 * be tested at a chosen URL.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../src/App'
import { AuthProvider } from '../src/features/auth/AuthContext'

function renderApp(path: string) {
  const queryClient = new QueryClient({
    defaultOptions: {
      // No retries: a failed request in a test should fail immediately rather
      // than spend the timeout budget backing off.
      queries: { retry: false },
      mutations: { retry: false },
    },
  })

  return render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

describe('application shell', () => {
  beforeEach(() => {
    // Nothing here should reach the network. If a component starts fetching
    // on mount without a session, this makes it fail loudly rather than hang.
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(
      new Error('no network in the smoke test'),
    )
  })

  it('mounts every module in the route graph', () => {
    // The assertion is almost beside the point — if any import in the tree is
    // broken, render() throws before reaching it.
    renderApp('/login')

    expect(screen.getByRole('heading', { name: /sign in/i })).toBeInTheDocument()
  })

  it('sends a signed-out visitor from a deep link to the login page', () => {
    // Also proves the service routes are wired: an unknown path would have been
    // swallowed by the catch-all instead.
    renderApp('/services/14')

    expect(screen.getByRole('heading', { name: /sign in/i })).toBeInTheDocument()
  })

  it('does not render the app shell to a signed-out visitor', () => {
    renderApp('/')

    // The header only exists inside AppLayout, which sits behind
    // ProtectedRoute. Asserting its ABSENCE is what distinguishes "the guard
    // worked" from "the page happened to be empty".
    expect(screen.queryByRole('button', { name: /sign out/i })).toBeNull()
  })
})
