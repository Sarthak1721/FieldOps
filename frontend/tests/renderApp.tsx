/**
 * The whole app at one address, signed in, with a pretend server behind it.
 *
 * Everything above `fetch` is real: the router, the cache, the API client and
 * every component. That is what makes it possible to test what happens BETWEEN
 * screens, such as a refusal from the server turning into a message and a fresh
 * look at the list.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { vi } from 'vitest'

import App from '../src/App'
import { AuthProvider, type UserRole } from '../src/features/auth/AuthContext'
import type { Alert, IncidentAlerts } from '../src/features/alerts/types'
import type { Incident } from '../src/features/incidents/types'
import type { Service } from '../src/features/services/types'
import { setAccessToken, setRefreshToken } from '../src/lib/tokens'

export interface Call {
  method: string
  /** Path and query, without the /api/v1 in front. */
  path: string
  body: unknown
}

type Reply = [status: number, body: unknown]
/** "GET /incidents" -> what to answer. Called on every request, so it can change. */
type Routes = Record<string, (call: Call) => Reply | Promise<Reply>>

export function refusal(status: number, code: string, message: string, details?: unknown): Reply {
  return [status, { error: { code, message, details } }]
}

export function page<T>(items: T[], total = items.length) {
  return { items, total, limit: 20, offset: 0 }
}

export function renderApp(
  address: string,
  routes: Routes,
  { role = 'engineer', prepare }: {
    role?: UserRole
    prepare?: (client: QueryClient) => void
  } = {},
) {
  setAccessToken('access-1')
  setRefreshToken('refresh-1')
  const calls: Call[] = []

  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = new URL(String(input))
    const path = url.pathname.replace('/api/v1', '')
    const call: Call = {
      method: init?.method ?? 'GET',
      path: path + url.search,
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    }
    calls.push(call)

    if (path === '/auth/me') {
      return answer([200, { id: 1, email: 'r@example.com', full_name: 'Ravi Kumar', role }])
    }
    const route = routes[`${call.method} ${path}`]
    // Named, so that a missing route explains itself instead of showing up as
    // a spinner that never ends.
    if (!route) throw new Error(`no route for ${call.method} ${path}`)
    return answer(await route(call))
  })

  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  prepare?.(client)

  render(
    <MemoryRouter initialEntries={[address]}>
      <QueryClientProvider client={client}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  )
  return { calls }
}

function answer([status, body]: Reply): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export const CHECKOUT: Service = {
  id: 1,
  slug: 'checkout-api',
  name: 'Checkout API',
  service_type: 'api',
  status: 'down',
  criticality: 'critical',
  team: 'Payments',
  url: null,
  notes: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

export const OUTAGE: Incident = {
  id: 7,
  title: 'Checkout returns 502 for every order.',
  description: null,
  severity: 'critical',
  status: 'open',
  service: { id: 1, slug: 'checkout-api', name: 'Checkout API', status: 'down' },
  opened_at: '2026-01-05T04:00:00Z',
  opened_by: { id: 2, full_name: 'Asha Rao' },
  alert_stopped_at: null,
  acknowledged_at: null,
  acknowledged_by: null,
  resolved_at: null,
  resolved_by: null,
  resolution: null,
  created_at: '2026-01-05T04:00:00Z',
}

/** The same one, if the monitoring had noticed it first. */
export const ALERTED: Incident = {
  ...OUTAGE,
  title: 'KubePodCrashLooping: Pod is crash looping.',
  opened_by: null,
}

export const ALERT: Alert = {
  id: 21,
  name: 'KubePodCrashLooping',
  description: 'Pod shop/checkout-7d9f (app) is in waiting state.',
  labels: { pod: 'checkout-7d9f', namespace: 'shop' },
  source_url: 'http://prometheus.example:9090/graph?g0.expr=up',
  started_at: '2026-01-05T04:00:00Z',
  ended_at: null,
}

export function alerts(...found: Alert[]): IncidentAlerts {
  return { alerts: found, total: found.length, guides: [] }
}

export const TAKEN: Incident = {
  ...OUTAGE,
  status: 'acknowledged',
  acknowledged_at: '2026-01-05T04:04:00Z',
  acknowledged_by: { id: 2, full_name: 'Asha Rao' },
}
