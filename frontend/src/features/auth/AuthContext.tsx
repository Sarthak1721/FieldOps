/**
 * Authentication state for the React tree.
 *
 * The tokens live in lib/tokens.ts, outside React, because the API client
 * needs them from non-component code. This context holds only what the UI
 * needs to RENDER: who is signed in, and whether we know yet.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'

import { api, setSessionExpiredHandler } from '../../lib/apiClient'
import {
  clearTokens,
  hasSession,
  setAccessToken,
  setRefreshToken,
} from '../../lib/tokens'

export type UserRole = 'technician' | 'supervisor' | 'admin'

export interface User {
  id: number
  email: string
  full_name: string
  role: UserRole
  is_active: boolean
  created_at: string
}

interface TokenPair {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
}

interface AuthState {
  user: User | null
  /**
   * THE FIELD PEOPLE FORGET, and its absence causes a specific ugly bug.
   *
   * On first load we have a refresh token but no user yet — we must ask the
   * server who it belongs to. During that moment `user` is null, which looks
   * identical to "signed out". Without this flag the router redirects to
   * /login, the request resolves, and the app bounces back — a visible flash
   * of the login page on every refresh for an already-signed-in user.
   *
   * Three states, not two: LOADING, signed in, signed out.
   */
  isLoading: boolean
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
  logoutEverywhere: () => Promise<void>
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [isLoading, setIsLoading] = useState(hasSession())

  const signOutLocally = useCallback(() => {
    clearTokens()
    setUser(null)
  }, [])

  /**
   * Restore the session on page load.
   *
   * The access token lives in memory, so a refresh always loses it. What
   * survives is the refresh token — so "am I still signed in?" is answered
   * by asking the server, not by reading storage. That round trip is the
   * cost of not putting the access token in localStorage.
   *
   * THERE IS NO "RUN ONLY ONCE" GUARD, AND ADDING ONE IS A BUG. There used to
   * be a ref here that made the second run return early. In development
   * StrictMode mounts, unmounts and mounts again: the unmount cancelled the
   * first run, the guard skipped the second, and nobody was left to clear
   * `isLoading`. Every reload under `npm run dev` spun forever, while the
   * production build, which mounts once, was fine.
   *
   * Running twice is safe. The cancelled run's answer is ignored, and both
   * runs share one token refresh, because the API client is single-flight.
   */
  useEffect(() => {
    if (!hasSession()) {
      setIsLoading(false)
      return
    }

    let cancelled = false

    void (async () => {
      try {
        // No access token in memory, so this 401s immediately — and the API
        // client's refresh path handles it, mints a new access token, and
        // retries. The bootstrap is therefore just "call /me and let the
        // client sort it out", with no special-case refresh logic here.
        const me = await api.get<User>('/auth/me')
        if (!cancelled) setUser(me)
      } catch {
        if (!cancelled) signOutLocally()
      } finally {
        if (!cancelled) setIsLoading(false)
      }
    })()

    return () => {
      cancelled = true
    }
  }, [signOutLocally])

  /**
   * The API client calls this when a session ends unrecoverably — a revoked
   * token, a deactivated account, a `/logout-all` from another device.
   *
   * WITHOUT THIS the tokens would be cleared but React would still render a
   * signed-in UI, and every action would fail with a 401 the user cannot
   * explain. The client cannot import React state, so it calls out instead.
   */
  useEffect(() => {
    setSessionExpiredHandler(() => setUser(null))
    return () => setSessionExpiredHandler(null)
  }, [])

  const login = useCallback(async (email: string, password: string) => {
    const tokens = await api.post<TokenPair>('/auth/login', { email, password })

    setAccessToken(tokens.access_token)
    setRefreshToken(tokens.refresh_token)

    // Fetch the user rather than decoding the JWT. The token DOES carry role
    // and email — it is base64, anyone can read it — but trusting client-side
    // claims to drive the UI means a tampered token changes what is rendered.
    // The server is the authority; the token is just a credential.
    setUser(await api.get<User>('/auth/me'))
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.post('/auth/logout', { refresh_token: localStorage.getItem('fieldops.refresh_token') })
    } catch {
      // Logout must never fail the user. If the network is down or the token
      // is already dead, clearing locally is still the right outcome —
      // leaving them "signed in" against a dead session is worse.
    }
    signOutLocally()
  }, [signOutLocally])

  const logoutEverywhere = useCallback(async () => {
    try {
      await api.post('/auth/logout-all')
    } catch {
      // Same reasoning.
    }
    signOutLocally()
  }, [signOutLocally])

  // useMemo so the context value is referentially stable. Without it every
  // provider render creates a new object and re-renders every consumer,
  // whether or not anything actually changed.
  const value = useMemo(
    () => ({ user, isLoading, login, logout, logoutEverywhere }),
    [user, isLoading, login, logout, logoutEverywhere],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext)
  if (!context) {
    // Throwing beats returning a default. A component rendered outside the
    // provider would otherwise silently behave as "signed out", which looks
    // like an auth bug rather than the wiring mistake it is.
    throw new Error('useAuth must be used inside an AuthProvider')
  }
  return context
}
