/**
 * Tests for the API client — the refresh logic is the whole point.
 *
 * `fetch` is stubbed rather than mocked at the module level, so the tests
 * exercise the real request construction: headers, method, body encoding.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api, setSessionExpiredHandler } from '../src/lib/apiClient'
import { getAccessToken, getRefreshToken, setAccessToken, setRefreshToken } from '../src/lib/tokens'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function errorResponse(status: number, code: string, message = 'nope'): Response {
  return new Response(JSON.stringify({ error: { code, message } }), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('request', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('sends the access token as a Bearer header', async () => {
    setAccessToken('abc123')
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({ ok: true }))

    await api.get('/services')

    const headers = (fetchSpy.mock.calls[0]?.[1]?.headers ?? new Headers()) as Headers
    // Exactly one space after "Bearer", per RFC 6750. Getting the spacing or
    // casing wrong produces a 401 that looks like a token problem and is not.
    expect(headers.get('Authorization')).toBe('Bearer abc123')
  })

  it('omits the Authorization header when there is no token', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse({}))

    await api.get('/services')

    const headers = (fetchSpy.mock.calls[0]?.[1]?.headers ?? new Headers()) as Headers
    expect(headers.get('Authorization')).toBeNull()
  })

  it('returns undefined for 204 rather than throwing', async () => {
    setAccessToken('abc')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 204 }))

    // DELETE and logout both return 204. Calling .json() on an empty body
    // throws, so without this branch a successful delete would surface as an
    // error.
    await expect(api.delete('/services/1')).resolves.toBeUndefined()
  })

  it('throws a typed ApiError carrying the backend error code', async () => {
    setAccessToken('abc')
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      errorResponse(409, 'conflict', 'Slug already exists.'),
    )

    // The code, not the message, is what UI should branch on: messages get
    // reworded and translated, codes are a contract.
    await expect(api.post('/services', {})).rejects.toMatchObject({
      status: 409,
      code: 'conflict',
    })
  })

  it('survives a non-JSON error body', async () => {
    setAccessToken('abc')
    // A proxy 502 or an HTML error page. A JSON parse failure must not mask
    // the HTTP status, which is still meaningful.
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('<html>Bad Gateway</html>', { status: 502 }),
    )

    await expect(api.get('/services')).rejects.toBeInstanceOf(ApiError)
  })
})

describe('token refresh', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('refreshes once on 401 and retries the original request', async () => {
    setAccessToken('expired')
    setRefreshToken('refresh-1')

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(errorResponse(401, 'unauthenticated'))
      .mockResolvedValueOnce(
        jsonResponse({ access_token: 'fresh', refresh_token: 'refresh-2' }),
      )
      .mockResolvedValueOnce(jsonResponse({ id: 1 }))

    await expect(api.get('/services/1')).resolves.toEqual({ id: 1 })

    expect(fetchSpy).toHaveBeenCalledTimes(3)
    expect(getAccessToken()).toBe('fresh')
    // THE ROTATED TOKEN MUST BE STORED. The backend invalidated refresh-1;
    // keeping it would break the NEXT refresh and log the user out ~15
    // minutes later, far from the cause.
    expect(getRefreshToken()).toBe('refresh-2')
  })

  it('makes only ONE refresh call for concurrent 401s', async () => {
    setAccessToken('expired')
    setRefreshToken('refresh-1')

    let refreshCalls = 0

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input)
      if (url.includes('/auth/refresh')) {
        refreshCalls += 1
        // A real network delay, so the concurrent callers genuinely overlap.
        // Without it the first refresh resolves before the others reach the
        // check and the test would pass even with the bug present.
        await new Promise((r) => setTimeout(r, 10))
        return jsonResponse({ access_token: 'fresh', refresh_token: 'refresh-2' })
      }
      return getAccessToken() === 'fresh'
        ? jsonResponse({ ok: true })
        : errorResponse(401, 'unauthenticated')
    })

    await Promise.all([api.get('/a'), api.get('/b'), api.get('/c'), api.get('/d')])

    // THE REFRESH STAMPEDE TEST.
    //
    // Refresh tokens are single-use and rotate. Four concurrent refreshes
    // means the first succeeds and the other three fail on an invalidated
    // token — signing the user out mid-session, intermittently, only when
    // requests happen to overlap. The single-flight promise is what prevents
    // it, and this is the only assertion that can detect its absence.
    expect(refreshCalls).toBe(1)
  })

  it('does not retry more than once', async () => {
    setAccessToken('expired')
    setRefreshToken('refresh-1')

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      if (String(input).includes('/auth/refresh')) {
        return jsonResponse({ access_token: 'fresh', refresh_token: 'refresh-2' })
      }
      // A server that 401s everything. Without the _isRetry guard this loops
      // forever.
      return errorResponse(401, 'unauthenticated')
    })

    await expect(api.get('/services')).rejects.toBeInstanceOf(ApiError)
    // original + refresh + one retry
    expect(fetchSpy).toHaveBeenCalledTimes(3)
  })

  it('clears tokens and notifies when the refresh token is dead', async () => {
    setAccessToken('expired')
    setRefreshToken('revoked')

    const onExpired = vi.fn()
    setSessionExpiredHandler(onExpired)

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) =>
      String(input).includes('/auth/refresh')
        ? errorResponse(401, 'unauthenticated')
        : errorResponse(401, 'unauthenticated'),
    )

    await expect(api.get('/services')).rejects.toBeInstanceOf(ApiError)

    // Leaving a dead refresh token would make every future request attempt a
    // refresh that cannot succeed.
    expect(getRefreshToken()).toBeNull()
    expect(getAccessToken()).toBeNull()
    // React must be told, or the UI renders a signed-in shell over a dead
    // session and every action fails with an unexplainable 401.
    expect(onExpired).toHaveBeenCalled()

    setSessionExpiredHandler(null)
  })

  it('does not attempt a refresh when there is no refresh token', async () => {
    setAccessToken(null)

    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(errorResponse(401, 'unauthenticated'))

    await expect(api.get('/services')).rejects.toBeInstanceOf(ApiError)
    // One call, not two. A signed-out user hitting a protected route must not
    // generate a pointless refresh request per navigation.
    expect(fetchSpy).toHaveBeenCalledTimes(1)
  })

  it('brings a file as it is, also after the token has expired', async () => {
    setAccessToken('expired')
    setRefreshToken('refresh-1')

    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      if (String(input).includes('/auth/refresh')) {
        return jsonResponse({ access_token: 'fresh', refresh_token: 'refresh-2' })
      }
      const isFresh = new Headers(init?.headers).get('Authorization') === 'Bearer fresh'
      return isFresh ? new Response('%PDF-1.4') : errorResponse(401, 'unauthenticated')
    })

    const file = await api.getFile('/guides/3/file')

    // Reading this as JSON would have thrown.
    expect(await file.text()).toBe('%PDF-1.4')
  })
})
