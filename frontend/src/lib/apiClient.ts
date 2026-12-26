/**
 * The API client — one place that knows how to talk to the backend.
 *
 * Its whole job beyond `fetch` is handling the 15-minute access token
 * expiring mid-session, and the interesting part is a concurrency problem
 * that only appears under load.
 *
 * THE REFRESH STAMPEDE
 *
 * A dashboard mounts and fires five requests at once. The access token has
 * just expired, so all five come back 401. The naive implementation refreshes
 * on each 401 — five simultaneous calls to /auth/refresh.
 *
 * That is not merely wasteful. Our backend ROTATES refresh tokens: each one
 * is single-use, and using it returns a new one. So five concurrent refreshes
 * means the first succeeds, invalidates the token, and the other four fail
 * with 401 — logging the user out in the middle of a working session, for no
 * reason, intermittently, and only when several requests happen to overlap.
 *
 * THE FIX is single-flight: the first 401 starts a refresh and stores the
 * PROMISE. Every other 401 awaits that same promise instead of starting its
 * own. One network call, one rotation, five retried requests.
 */

import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
  setAccessToken,
  setRefreshToken,
} from './tokens'

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'
const API_PREFIX = '/api/v1'

/** The backend's error envelope, identical on every endpoint. */
export interface ApiErrorBody {
  error: {
    code: string
    message: string
    details?: unknown
  }
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details?: unknown,
  ) {
    super(message)
    this.name = 'ApiError'
  }

  /** 401 — not signed in, or the session ended. */
  get isUnauthenticated(): boolean {
    return this.status === 401
  }

  /** 403 — signed in, but not allowed. Logging in again will not help. */
  get isForbidden(): boolean {
    return this.status === 403
  }

  /**
   * 503 — a dependency is down or unconfigured. Distinct from 500 because
   * RETRYING MAY WORK, which is exactly what a UI should tell the user.
   */
  get isUnavailable(): boolean {
    return this.status === 503
  }
}

/**
 * The in-flight refresh, or null. THIS SINGLE VARIABLE IS THE FIX.
 *
 * Module scope, so every concurrent caller sees the same promise. A ref
 * inside a component would give each consumer its own copy and reintroduce
 * the stampede.
 */
let refreshInFlight: Promise<string> | null = null

/** Called when a session ends unrecoverably, so React can react. */
let onSessionExpired: (() => void) | null = null

export function setSessionExpiredHandler(handler: (() => void) | null): void {
  onSessionExpired = handler
}

async function parseError(response: Response): Promise<ApiError> {
  let code = 'unknown'
  let message = response.statusText || 'Request failed'
  let details: unknown

  try {
    const body = (await response.json()) as Partial<ApiErrorBody>
    if (body.error) {
      code = body.error.code ?? code
      message = body.error.message ?? message
      details = body.error.details
    }
  } catch {
    // A non-JSON error body — a proxy 502, a network appliance, an HTML error
    // page. The status code is still meaningful, so we keep it rather than
    // letting a JSON parse failure mask a real HTTP error.
  }

  return new ApiError(response.status, code, message, details)
}

/**
 * Exchange the refresh token for a new pair. Single-flight.
 *
 * Note it uses raw `fetch`, NOT `request()` below. Calling back into the
 * authenticated wrapper would mean a failing refresh triggers another
 * refresh, which fails, which triggers another — infinite recursion on a
 * dead session. The refresh path must never be able to refresh itself.
 */
async function refreshAccessToken(): Promise<string> {
  if (refreshInFlight) {
    return refreshInFlight
  }

  const refreshToken = getRefreshToken()
  if (!refreshToken) {
    throw new ApiError(401, 'unauthenticated', 'No session.')
  }

  refreshInFlight = (async () => {
    const response = await fetch(`${BASE_URL}${API_PREFIX}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    })

    if (!response.ok) {
      // The refresh token is dead: expired, revoked by /logout-all, or the
      // user was deactivated. Clear everything — leaving a stale token would
      // make every future request attempt a refresh that cannot succeed.
      clearTokens()
      onSessionExpired?.()
      throw await parseError(response)
    }

    const tokens = (await response.json()) as {
      access_token: string
      refresh_token: string
    }

    setAccessToken(tokens.access_token)
    // STORE THE ROTATED TOKEN. The backend issued a new refresh token and
    // invalidated the old one; keeping the old one would break the next
    // refresh and log the user out ~15 minutes later, far from the cause.
    setRefreshToken(tokens.refresh_token)

    return tokens.access_token
  })()

  try {
    return await refreshInFlight
  } finally {
    // Cleared in `finally` so a FAILED refresh does not leave a rejected
    // promise cached forever — every subsequent request would then reuse the
    // failure and the user could never recover without a page reload.
    refreshInFlight = null
  }
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown
  /** What a successful answer contains. JSON unless something else is said. */
  expect?: 'json' | 'file'
  /** Internal: prevents infinite retry loops. */
  _isRetry?: boolean
}

/**
 * Make an authenticated request, refreshing once on 401 and retrying.
 */
export async function request<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const { body, expect = 'json', _isRetry, headers, ...rest } = options

  const accessToken = getAccessToken()
  const requestHeaders = new Headers(headers)

  if (accessToken) {
    // "Bearer " with exactly one space, per RFC 6750. Casing and spacing
    // both matter, and getting them wrong produces a 401 that looks like a
    // token problem and is not.
    requestHeaders.set('Authorization', `Bearer ${accessToken}`)
  }

  // FormData sets its own multipart Content-Type WITH a boundary parameter.
  // Setting it manually omits the boundary and the server cannot parse the
  // body — a genuinely confusing 422 on file upload.
  const isFormData = body instanceof FormData
  if (body !== undefined && !isFormData) {
    requestHeaders.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${BASE_URL}${API_PREFIX}${path}`, {
    ...rest,
    headers: requestHeaders,
    body: body === undefined ? undefined : isFormData ? body : JSON.stringify(body),
  })

  if (response.status === 401 && !_isRetry && getRefreshToken()) {
    // Refresh once, then retry ONCE. `_isRetry` is what bounds it: without
    // that flag a server returning 401 to everything would loop forever.
    try {
      await refreshAccessToken()
    } catch {
      throw new ApiError(401, 'unauthenticated', 'Your session has expired.')
    }
    return request<T>(path, { ...options, _isRetry: true })
  }

  if (!response.ok) {
    const error = await parseError(response)
    if (error.isUnauthenticated) {
      clearTokens()
      onSessionExpired?.()
    }
    throw error
  }

  // 204 NO CONTENT has no body. Calling .json() on it throws, so DELETE and
  // logout would fail despite having succeeded.
  if (response.status === 204) {
    return undefined as T
  }

  return (await (expect === 'file' ? response.blob() : response.json())) as T
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  getFile: (path: string) => request<Blob>(path, { expect: 'file' }),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PATCH', body }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
}

/** Exposed for tests, which need to reset module-level state between cases. */
export function __resetRefreshState(): void {
  refreshInFlight = null
}
