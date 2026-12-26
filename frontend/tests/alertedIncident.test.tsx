/** An incident that an alert opened: what is affected, and the guide for it. */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { Alert, IncidentAlerts } from '../src/features/alerts/types'
import { incidentKeys } from '../src/features/incidents/keys'
import { useIncidentAlerts } from '../src/features/incidents/queries'
import { ALERT, ALERTED, alerts, OUTAGE, refusal, renderApp } from './renderApp'

const GUIDES = [
  { id: 12, title: 'KubePodCrashLooping' },
  { id: 13, title: 'KubePodNotReady' },
  { id: 14, title: 'KubeContainerWaiting' },
]

function open(found: IncidentAlerts, incident = ALERTED) {
  return renderApp('/incidents/7', {
    'GET /incidents/7': () => [200, incident],
    'GET /incidents/7/alerts': () => [200, found],
  })
}

const pods = (count: number): Alert[] =>
  Array.from({ length: count }, (_, index) => ({
    ...ALERT,
    id: index + 1,
    labels: { pod: `checkout-${index + 1}` },
  }))

describe('the guide', () => {
  it('is the first thing to press if it has the name of the alert', async () => {
    open({ ...alerts(ALERT), guides: GUIDES.slice(0, 1) })

    const guide = await screen.findByRole('link', {
      name: 'Read the guide: KubePodCrashLooping',
    })
    expect(guide).toHaveAttribute('href', '/guides/12')
    // It is right for the alert, and it may still not help.
    const ask = screen.getByRole('link', { name: 'Ask the guides what to do' })
    expect(guide.compareDocumentPosition(ask)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(screen.queryByText(/Also about this/)).toBeNull()
  })

  it('is one of several if several things are wrong', async () => {
    open({ ...alerts(ALERT), guides: GUIDES })

    const others = await screen.findByText(/^Also about this/)
    expect(others).toHaveTextContent('Also about this: KubePodNotReady, KubeContainerWaiting')
    expect(within(others).getByRole('link', { name: 'KubePodNotReady' })).toHaveAttribute(
      'href',
      '/guides/13',
    )
  })

  it('is not promised if there is none', async () => {
    open(alerts(ALERT))

    expect(
      await screen.findByRole('link', { name: 'Ask the guides what to do' }),
    ).toBeInTheDocument()
    expect(screen.queryByText(/Read the guide/)).toBeNull()
  })

  it('does not push the buttons aside when it arrives', async () => {
    /** A button that moves in the last moment gets the click of another one. */
    let arrive = () => {}
    const waiting = new Promise<void>((resolve) => (arrive = resolve))
    const { calls } = renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, ALERTED],
      'GET /incidents/7/alerts': async () => {
        await waiting
        return [200, { ...alerts(ALERT), guides: GUIDES.slice(0, 1) }]
      },
    })

    // The incident itself is there by now, or nobody would ask for its alerts.
    await waitFor(() =>
      expect(calls.map((call) => call.path)).toContain('/incidents/7/alerts'),
    )
    expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull()

    arrive()
    expect(await screen.findByRole('button', { name: 'Acknowledge' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^Read the guide/ })).toBeInTheDocument()
  })
})

describe('the alerts', () => {
  it('say what is affected, since when, and where to look', async () => {
    const over = { ...ALERT, id: 22, ended_at: '2026-01-05T04:14:00Z' }
    open(alerts(ALERT, over))

    const [firing, stopped] = await screen.findAllByRole('listitem')
    expect(firing).toHaveTextContent('Pod shop/checkout-7d9f (app) is in waiting state.')
    // In the same order in every row, whatever order they arrive in.
    const texts = (role: string) =>
      within(firing!)
        .getAllByRole(role)
        .map((element) => element.textContent)
    expect(texts('term')).toEqual(['namespace', 'pod'])
    expect(texts('definition')).toEqual(['shop', 'checkout-7d9f'])
    expect(firing).toHaveTextContent(/Since .*2026/)
    expect(within(firing!).getByRole('link')).toHaveAttribute('href', ALERT.source_url)
    expect(stopped).toHaveTextContent('Stopped after 14 min')
  })

  it('do not go on after the incident has closed', async () => {
    /** Two answers that arrive one after the other. The first one said that it is
     * over, and nobody asked for the second one any more. */
    let isOver = false
    let cache: QueryClient | undefined
    const end = '2026-01-05T04:14:00Z'
    const over = {
      ...ALERTED,
      status: 'resolved',
      alert_stopped_at: end,
      resolved_at: end,
      resolution: 'It stopped.',
    }
    renderApp(
      '/incidents/7',
      {
        'GET /incidents/7': () => [200, isOver ? over : ALERTED],
        'GET /incidents/7/alerts': () => [
          200,
          alerts({ ...ALERT, ended_at: isOver ? end : null }),
        ],
      },
      { prepare: (client) => (cache = client) },
    )
    expect(await screen.findByText(/^Since/)).toBeInTheDocument()

    isOver = true
    await act(() =>
      cache!.invalidateQueries({ queryKey: incidentKeys.detail(7), exact: true }),
    )

    expect(await screen.findByText('Stopped after 14 min')).toBeInTheDocument()
    expect(screen.queryByText(/^Since/)).toBeNull()
  })

  it('stay while they are looked up again, but never on another incident', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(JSON.stringify(alerts(ALERT))))
      .mockReturnValue(new Promise(() => {}))
    const client = new QueryClient()
    const { result, rerender } = renderHook(useIncidentAlerts, {
      initialProps: ALERTED,
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    })
    await waitFor(() => expect(result.current.data?.total).toBe(1))

    rerender({ ...ALERTED, status: 'acknowledged' })
    expect(result.current.data?.total).toBe(1)

    rerender({ ...ALERTED, id: 8 })
    expect(result.current.data).toBeUndefined()
  })

  it('do not bury the rest of the page', async () => {
    open(alerts(...pods(12)))

    expect(await screen.findByText('checkout-5')).toBeInTheDocument()
    expect(screen.queryByText('checkout-6')).toBeNull()

    await userEvent.click(screen.getByRole('button', { name: 'Show 7 more' }))

    expect(screen.getByText('checkout-12')).toBeInTheDocument()
    expect(screen.queryByText(/not listed/)).toBeNull()
  })

  it('say so when there are more than anybody would read', async () => {
    open({ ...alerts(...pods(100)), total: 140 })

    await userEvent.click(await screen.findByRole('button', { name: 'Show 135 more' }))

    expect(screen.getByText('checkout-100')).toBeInTheDocument()
    expect(screen.getByText('The other 40 are not listed.')).toBeInTheDocument()
  })

  it('never turn an address into a script', async () => {
    open(alerts({ ...ALERT, source_url: 'javascript:alert(1)' }))

    expect(await screen.findByText('checkout-7d9f')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open in monitoring' })).toBeNull()
  })

  it('are not needed to work on the incident', async () => {
    renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, ALERTED],
      'GET /incidents/7/alerts': () => refusal(500, 'internal_error', 'It broke.'),
    })

    expect(await screen.findByRole('button', { name: 'Acknowledge' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('It broke.')
  })

  it('are not asked for if a person opened it', async () => {
    const { calls } = open(alerts(), OUTAGE)

    expect(await screen.findByRole('button', { name: 'Acknowledge' })).toBeInTheDocument()
    expect(calls.map((call) => call.path)).not.toContain('/incidents/7/alerts')
    expect(screen.queryByRole('heading', { name: 'Alerts' })).toBeNull()
  })
})
