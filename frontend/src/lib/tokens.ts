/**
 * Token storage — the most security-sensitive file in the frontend.
 *
 * THE DECISION, AND WHY IT IS A COMPROMISE
 *
 * There are exactly three places a browser can keep a token, and none is free:
 *
 *   IN MEMORY        A JavaScript variable. XSS cannot read it from storage
 *                    because it is not in storage. Lost on every page refresh,
 *                    so the user appears logged out whenever they hit F5.
 *
 *   localStorage     Survives refresh. Readable by ANY script on the origin —
 *                    so one XSS, one compromised npm package, one bad browser
 *                    extension, and the token is exfiltrated.
 *
 *   httpOnly cookie  JavaScript literally cannot read it, so XSS cannot steal
 *                    it. But cookies are sent automatically, which is what
 *                    CSRF exploits, so it needs SameSite plus CSRF tokens —
 *                    and it needs the SERVER to set it, which our Bearer-token
 *                    API does not.
 *
 * WHAT WE DO:
 *   access token  -> memory. Short-lived (15 min) and used on every request,
 *                    so it is the one most exposed to interception. Keeping it
 *                    out of storage means a successful XSS gets nothing
 *                    persistent.
 *   refresh token -> localStorage. This IS the weak point, stated plainly
 *                    rather than glossed over: a script that runs on this
 *                    origin can read it and mint access tokens for a week.
 *
 * WHY THAT IS ACCEPTABLE HERE — and the answer is NOT "everyone does it":
 * the backend was built with exactly this in mind. `token_version` and
 * `/auth/logout-all` mean a stolen refresh token can be invalidated
 * immediately, on every device, with one integer increment. The mitigation
 * exists because the exposure was anticipated.
 *
 * httpOnly cookies remain the genuinely correct answer, and moving to them is
 * a backend change (Set-Cookie on login, CSRF protection, cookie-reading
 * auth), not a frontend one.
 */

const REFRESH_TOKEN_KEY = 'fieldops.refresh_token'

/**
 * The access token lives HERE — a module-level variable, not localStorage,
 * not sessionStorage, not a cookie.
 *
 * Module scope rather than React state on purpose: the API client needs it
 * outside any component render, and putting it in React state would mean
 * threading it through context into non-component code.
 */
let accessToken: string | null = null

export function getAccessToken(): string | null {
  return accessToken
}

export function setAccessToken(token: string | null): void {
  accessToken = token
}

export function getRefreshToken(): string | null {
  try {
    return localStorage.getItem(REFRESH_TOKEN_KEY)
  } catch {
    // localStorage throws in private-browsing modes and when storage is
    // disabled. Returning null degrades to "not logged in" rather than
    // crashing the whole app on a browser setting we do not control.
    return null
  }
}

export function setRefreshToken(token: string | null): void {
  try {
    if (token === null) {
      localStorage.removeItem(REFRESH_TOKEN_KEY)
    } else {
      localStorage.setItem(REFRESH_TOKEN_KEY, token)
    }
  } catch {
    // Same reasoning. The session becomes memory-only: the user stays logged
    // in until they refresh the page, which is a degradation rather than a
    // failure.
  }
}

/**
 * Forget everything. Called on logout and on an unrecoverable 401.
 *
 * ORDER MATTERS: clear the refresh token FIRST. If clearing the access token
 * triggered a re-render that kicked off a refresh attempt, a still-present
 * refresh token would mint a new session the user just asked to end.
 */
export function clearTokens(): void {
  setRefreshToken(null)
  setAccessToken(null)
}

export function hasSession(): boolean {
  return getRefreshToken() !== null
}
