import { describe, expect, it } from 'vitest'

import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
  hasSession,
  setAccessToken,
  setRefreshToken,
} from '../src/lib/tokens'

describe('token storage', () => {
  it('keeps the access token OUT of localStorage', () => {
    setAccessToken('secret-access-token')

    // THE ASSERTION THAT ENFORCES THE DESIGN. If someone "simplifies" this
    // to localStorage, a successful XSS gains a persistent credential rather
    // than a value that dies on refresh.
    expect(JSON.stringify(localStorage)).not.toContain('secret-access-token')
    expect(getAccessToken()).toBe('secret-access-token')
  })

  it('persists the refresh token so a page reload keeps the session', () => {
    setRefreshToken('refresh-value')

    expect(getRefreshToken()).toBe('refresh-value')
    expect(hasSession()).toBe(true)
  })

  it('clears both on logout', () => {
    setAccessToken('a')
    setRefreshToken('r')

    clearTokens()

    expect(getAccessToken()).toBeNull()
    expect(getRefreshToken()).toBeNull()
    expect(hasSession()).toBe(false)
  })

  it('reports no session before anything is stored', () => {
    expect(hasSession()).toBe(false)
  })
})
