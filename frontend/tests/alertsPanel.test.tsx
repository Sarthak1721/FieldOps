/** Connecting a monitoring system: a key that is shown once, and what it did. */

import { QueryClient } from '@tanstack/react-query'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { AlertKey } from '../src/features/alerts/types'
import type { UserRole } from '../src/features/auth/AuthContext'
import { CHECKOUT, page, refusal, renderApp } from './renderApp'

const SECRET = 'fieldops_not-a-real-key'

const KEY: AlertKey = {
  created_at: '2026-01-05T04:00:00Z',
  created_by: { id: 2, full_name: 'Asha Rao' },
  last_used_at: null,
}

/** The service page, and a server that remembers whether there is a key. */
async function open(
  initial: AlertKey | null,
  { role = 'lead', ...changes }: { role?: UserRole } & Partial<typeof CHECKOUT> = {},
) {
  let key = initial
  let cache: QueryClient | undefined
  const app = renderApp(
    '/services/1',
    {
      'GET /services/1': () => [200, { ...CHECKOUT, ...changes }],
      'GET /services/1/incidents': () => [200, page([])],
      'GET /services/1/guides': () => [200, []],
      'GET /services/1/alert-key': () => [200, key],
      'POST /services/1/alert-key': () => {
        key = KEY
        return [201, { ...KEY, key: SECRET }]
      },
      'DELETE /services/1/alert-key': () => {
        key = null
        return [204, undefined]
      },
    },
    { role, prepare: (client) => (cache = client) },
  )
  await screen.findByRole('heading', { name: 'Checkout API' })
  return { ...app, cache: cache! }
}

const alerts = async () =>
  within((await screen.findByRole('heading', { name: 'Alerts' })).closest('section')!)

describe('connecting a monitoring system', () => {
  it('shows the key once, with everything that is needed to use it', async () => {
    const { cache } = await open(null)
    const panel = await alerts()

    await userEvent.click(await panel.findByRole('button', { name: 'Create a key' }))

    const box = await panel.findByRole('group', { name: /It is not shown again/ })
    // Nobody who came by keyboard has to look for it.
    expect(box).toHaveFocus()
    expect(within(box).getByText(SECRET)).toBeInTheDocument()
    expect(within(box).getByText('http://127.0.0.1:8000/api/v1/alerts')).toBeInTheDocument()
    expect(within(box).getByText(/^receivers:/).textContent).toBe(`receivers:
  - name: fieldops-checkout-api
    webhook_configs:
      - url: http://127.0.0.1:8000/api/v1/alerts
        http_config:
          authorization:
            credentials: ${SECRET}
`)

    await userEvent.click(within(box).getByRole('button', { name: 'I have copied it' }))

    expect(screen.queryByText(new RegExp(SECRET))).toBeNull()
    expect(panel.getByText(/Nothing has arrived yet/)).toHaveTextContent('Asha Rao')
    // Not on the screen, and not kept anywhere that a later screen could read.
    expect(JSON.stringify(cache.getQueryCache().getAll().map((q) => q.state.data))).not.toContain(
      SECRET,
    )
  })

  it('copies exactly the key', async () => {
    // A clipboard to look into. jsdom has none of its own.
    const user = userEvent.setup()
    await open(null)
    const panel = await alerts()
    await user.click(await panel.findByRole('button', { name: 'Create a key' }))

    await user.click(await panel.findByRole('button', { name: 'Copy the key' }))

    expect(await panel.findByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(await navigator.clipboard.readText()).toBe(SECRET)
  })

  it('says why the server refused', async () => {
    renderApp(
      '/services/1',
      {
        'GET /services/1': () => [200, CHECKOUT],
        'GET /services/1/incidents': () => [200, page([])],
        'GET /services/1/guides': () => [200, []],
        'GET /services/1/alert-key': () => [200, null],
        'POST /services/1/alert-key': () =>
          refusal(422, 'business_rule_violation', "'checkout-api' is retired."),
      },
      { role: 'lead' },
    )
    const panel = await alerts()

    await userEvent.click(await panel.findByRole('button', { name: 'Create a key' }))

    expect(await panel.findByRole('alert')).toHaveTextContent("'checkout-api' is retired.")
  })
})

describe('a service that is connected', () => {
  it('says when something last arrived', async () => {
    const fiveMinutesAgo = new Date(Date.now() - 5 * 60_000).toISOString()
    await open({ ...KEY, last_used_at: fiveMinutesAgo })

    const panel = await alerts()

    expect(await panel.findByText(/The last message came 5 min ago/)).toBeInTheDocument()
  })

  it('asks before the old key stops working', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const { calls } = await open(KEY)
    const panel = await alerts()

    await userEvent.click(await panel.findByRole('button', { name: 'Replace the key' }))
    await userEvent.click(panel.getByRole('button', { name: 'Remove the key' }))

    expect(confirm).toHaveBeenCalledTimes(2)
    expect(calls.every((call) => call.method === 'GET')).toBe(true)

    confirm.mockReturnValue(true)
    await userEvent.click(panel.getByRole('button', { name: 'Replace the key' }))
    expect(await panel.findByText(SECRET)).toBeInTheDocument()
  })

  it('can be disconnected', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const { calls } = await open(KEY)
    const panel = await alerts()

    await userEvent.click(await panel.findByRole('button', { name: 'Remove the key' }))

    expect(await panel.findByRole('button', { name: 'Create a key' })).toBeInTheDocument()
    expect(calls.filter((call) => call.method === 'DELETE')).toHaveLength(1)
  })
})

describe('who sees what', () => {
  it('lets an engineer see whether it is connected, and change nothing', async () => {
    await open(KEY, { role: 'engineer' })
    const panel = await alerts()

    expect(await panel.findByText(/Nothing has arrived yet/)).toBeInTheDocument()
    expect(panel.queryByRole('button')).toBeNull()
  })

  it('tells an engineer who can connect it', async () => {
    await open(null, { role: 'engineer' })
    const panel = await alerts()

    expect(await panel.findByText(/A lead can change that/)).toBeInTheDocument()
    expect(panel.queryByRole('button')).toBeNull()
  })

  it('offers nothing for a retired service', async () => {
    const { calls } = await open(null, { status: 'retired' })

    await waitFor(() =>
      expect(calls.map((call) => call.path)).toContain('/services/1/guides'),
    )
    expect(screen.queryByRole('heading', { name: 'Alerts' })).toBeNull()
    expect(calls.map((call) => call.path)).not.toContain('/services/1/alert-key')
  })
})
