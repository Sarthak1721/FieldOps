/**
 * Reloading a page while signed in.
 *
 * REGRESSION TEST. Under `npm run dev` every reload of a signed-in page showed
 * a spinner that never ended, while the production build was fine — so CI
 * stayed green and only people developing the app ever saw it.
 *
 * The difference is StrictMode. In development React mounts every component,
 * unmounts it, and mounts it again. The other tests here render without
 * StrictMode, exactly like production, which is why none of them noticed.
 */

import { render, screen } from '@testing-library/react'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AuthProvider, useAuth } from '../src/features/auth/AuthContext'
import { clearTokens, setAccessToken, setRefreshToken } from '../src/lib/tokens'

const ME = {
  id: 1,
  email: 'admin@fieldops.dev',
  full_name: 'Admin User',
  role: 'admin',
  is_active: true,
  created_at: '2026-08-01T00:00:00Z',
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function WhoAmI() {
  const { user, isLoading } = useAuth()
  if (isLoading) return <p>loading</p>
  return <p>{user ? user.full_name : 'signed out'}</p>
}

function renderInStrictMode() {
  return render(
    <StrictMode>
      <AuthProvider>
        <WhoAmI />
      </AuthProvider>
    </StrictMode>,
  )
}

describe('restoring a session on reload', () => {
  let refreshes: number

  beforeEach(() => {
    // What a reload leaves behind: the refresh token survives in
    // localStorage, the access token was only ever in memory.
    clearTokens()
    setAccessToken(null)
    setRefreshToken('refresh-1')
    refreshes = 0

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const url = String(input)
      if (url.endsWith('/auth/refresh')) {
        refreshes += 1
        return json(200, {
          access_token: 'access-1',
          refresh_token: 'refresh-2',
          token_type: 'bearer',
          expires_in: 900,
        })
      }
      const auth = new Headers(init?.headers).get('Authorization')
      return auth === 'Bearer access-1'
        ? json(200, ME)
        : json(401, { error: { code: 'unauthorized', message: 'No token.' } })
    })
  })

  it('finishes, and shows who is signed in', async () => {
    renderInStrictMode()

    expect(await screen.findByText('Admin User')).toBeInTheDocument()
    expect(screen.queryByText('loading')).toBeNull()
  })

  it('refreshes once, although React runs the effect twice', async () => {
    // Refresh tokens are single-use. If the second run sent its own refresh,
    // it would present a token the first had already spent and sign the user
    // out — trading an endless spinner for a random logout.
    renderInStrictMode()
    await screen.findByText('Admin User')

    expect(refreshes).toBe(1)
  })
})
