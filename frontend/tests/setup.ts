import '@testing-library/jest-dom/vitest'

import { afterEach, beforeEach } from 'vitest'

import { __resetRefreshState } from '../src/lib/apiClient'
import { clearTokens } from '../src/lib/tokens'

/**
 * Reset MODULE-LEVEL state between tests.
 *
 * The access token and the in-flight refresh promise both live in module
 * scope, which is correct for the application and dangerous for tests: a
 * token set by one test would leak into the next and make results depend on
 * execution order.
 *
 * Exactly the same class of problem as the rate limiter and the root logger
 * in the backend. Anything global gets an explicit reset, before it costs an
 * afternoon.
 */
beforeEach(() => {
  clearTokens()
  __resetRefreshState()
  localStorage.clear()
})

afterEach(() => {
  clearTokens()
  __resetRefreshState()
})
