/** The incident screens, with everything real except the server. */

import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import {
  ALERT,
  ALERTED,
  alerts,
  CHECKOUT,
  OUTAGE,
  page,
  refusal,
  renderApp,
  TAKEN,
} from './renderApp'

/** What coming back to the tab does. */
function comeBackToTheTab() {
  act(() => {
    window.dispatchEvent(new Event('visibilitychange'))
  })
}

const listed = { ...CHECKOUT, unresolved_incidents: 1 }

describe('the home page', () => {
  it('knows incidents that nobody opened and nobody resolved', async () => {
    const alerted = { ...OUTAGE, opened_by: null }
    const stopped = { ...TAKEN, id: 8, opened_by: null, alert_stopped_at: '2026-01-05T04:14:00Z' }
    const over = {
      ...stopped,
      id: 9,
      status: 'resolved',
      acknowledged_by: null,
      resolved_at: '2026-01-05T04:14:00Z',
      resolution: 'The alert stopped by itself, before anybody picked it up.',
    }
    renderApp('/?state=all', {
      'GET /incidents': () => [200, page([alerted, stopped, over])],
      'GET /services': () => [200, page([listed])],
    })

    expect(await screen.findByText('Asha Rao is on it')).toBeInTheDocument()
    expect(screen.getByText('The alert has stopped')).toBeInTheDocument()
    expect(screen.getByText('Closed by itself')).toBeInTheDocument()
  })

  it('answers "what is broken?" in its heading', async () => {
    renderApp('/', {
      'GET /incidents': () => [200, page([OUTAGE])],
      'GET /services': () => [200, page([listed])],
    })

    expect(
      await screen.findByRole('heading', { name: 'Checkout API is down' }),
    ).toBeInTheDocument()
    expect(screen.getByText('1 unresolved incident')).toBeInTheDocument()
  })

  it('does not claim that nothing is broken before it knows', async () => {
    renderApp('/', {
      'GET /incidents': () => [200, page([])],
      'GET /services': () => refusal(500, 'internal_error', 'Oops.'),
    })

    // The incidents have arrived and there are none, but whether anything is
    // down is still unknown. Half an answer must not be shown as good news.
    expect(await screen.findByText('No unresolved incidents')).toBeInTheDocument()
    expect(screen.queryByText('Nothing is broken right now')).toBeNull()
  })

  it('explains a service that is down without an incident', async () => {
    renderApp('/', {
      'GET /incidents': () => [200, page([])],
      'GET /services': () => [200, page([listed])],
    })

    expect(await screen.findByText(/marked the service as down by hand/)).toBeInTheDocument()
  })

  it('shows that you have it after you acknowledge it', async () => {
    let incident = OUTAGE
    const { calls } = renderApp('/', {
      'GET /incidents': () => [200, page([incident])],
      'GET /services': () => [200, page([listed])],
      'POST /incidents/7/acknowledge': () => {
        incident = { ...TAKEN, acknowledged_by: { id: 1, full_name: 'Ravi Kumar' } }
        return [200, incident]
      },
    })

    await userEvent.click(await screen.findByRole('button', { name: /^Acknowledge/ }))

    expect(await screen.findByText('Ravi Kumar is on it')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Acknowledge/ })).toBeNull()
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(1)
  })

  it('looks again when somebody else was faster', async () => {
    // THE CASE THE BUTTON EXISTS FOR. This screen was out of date, so the
    // refusal has to say who has it AND make the list tell the truth again.
    let incident = OUTAGE
    renderApp('/', {
      'GET /incidents': () => [200, page([incident])],
      'GET /services': () => [200, page([listed])],
      'POST /incidents/7/acknowledge': () => {
        incident = TAKEN
        return refusal(409, 'conflict', 'Asha Rao is already on it.')
      },
    })

    await userEvent.click(await screen.findByRole('button', { name: /^Acknowledge/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Asha Rao is already on it.')
    expect(await screen.findByText('Asha Rao is on it')).toBeInTheDocument()
  })

  it('keeps the list when a refresh fails', async () => {
    let online = true
    renderApp('/', {
      'GET /incidents': () =>
        online ? [200, page([OUTAGE])] : refusal(500, 'internal_error', 'Oops.'),
      'GET /services': () => [200, page([listed])],
    })
    await screen.findByText(OUTAGE.title)

    online = false
    comeBackToTheTab()

    // One lost request is no reason to take away what somebody is reading, and
    // no reason to pretend that it is still up to date either.
    expect(await screen.findByText(/may be out of date/)).toBeInTheDocument()
    expect(screen.getByText(OUTAGE.title)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('goes back a page when the last one has become empty', async () => {
    const { calls } = renderApp('/?page=2', {
      'GET /incidents': ({ path }) =>
        path.includes('offset=20') ? [200, page([], 20)] : [200, page([OUTAGE], 20)],
      'GET /services': () => [200, page([listed])],
    })

    // "No unresolved incidents" would be a lie: there are twenty.
    expect(await screen.findByText(OUTAGE.title)).toBeInTheDocument()
    expect(screen.queryByText('No unresolved incidents')).toBeNull()
    expect(calls.some((call) => call.path.includes('offset=0'))).toBe(true)
  })
})

describe('an incident', () => {
  it('takes its problem to the Ask page without asking anything yet', async () => {
    const { calls } = renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, OUTAGE],
      'GET /services': () => [200, page([listed])],
    })

    await userEvent.click(await screen.findByRole('link', { name: /Ask the guides/ }))

    expect(await screen.findByLabelText('Question')).toHaveValue(OUTAGE.title)
    await waitFor(() => expect(screen.getByLabelText('Which service?')).toHaveValue('1'))
    // A question costs money and counts towards a daily limit. Following a
    // link must do neither.
    expect(calls.filter((call) => call.method === 'POST')).toEqual([])
  })

  it('says so when an alert opened it, and not a person', async () => {
    renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, ALERTED],
      'GET /incidents/7/alerts': () => [200, alerts(ALERT)],
    })

    expect(await screen.findByText('An alert opened it')).toBeInTheDocument()
  })

  it('tells whoever is on it that the alert has stopped', async () => {
    const stopped = { ...TAKEN, opened_by: null, alert_stopped_at: '2026-01-05T04:14:00Z' }
    renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, stopped],
      'GET /incidents/7/alerts': () => [200, alerts(ALERT)],
    })

    expect(await screen.findByText('The alert stopped')).toHaveTextContent('after 14 min')
    // It is still theirs, and still needs the one sentence that only they know.
    expect(screen.getByLabelText('What fixed it?')).toHaveAccessibleDescription(
      /^The alert has stopped\. Write it for/,
    )
  })

  it('says that it closed by itself, and does not invent somebody', async () => {
    const over = {
      ...OUTAGE,
      status: 'resolved',
      opened_by: null,
      alert_stopped_at: '2026-01-05T04:14:00Z',
      resolved_at: '2026-01-05T04:14:00Z',
      resolution: 'The alert stopped by itself, before anybody picked it up.',
    }
    renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, over],
      'GET /incidents/7/alerts': () => [200, alerts(ALERT)],
    })

    expect(await screen.findByText('It closed by itself')).toHaveTextContent('after 14 min')
    // One ending, not two.
    expect(screen.queryByText('The alert stopped')).toBeNull()
    expect(screen.queryByText(/undefined/)).toBeNull()
  })

  it('can be asked about even if it has the shortest title there is', async () => {
    renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, { ...OUTAGE, title: 'OOM' }],
      'GET /services': () => [200, page([listed])],
    })

    await userEvent.click(await screen.findByRole('link', { name: /Ask the guides/ }))

    expect(await screen.findByLabelText('Question')).toHaveValue('OOM')
    expect(screen.getByRole('button', { name: 'Ask' })).toBeEnabled()
  })

  it('cannot be resolved without saying what fixed it', async () => {
    let incident = TAKEN
    const { calls } = renderApp('/incidents/7', {
      'GET /incidents/7': () => [200, incident],
      'POST /incidents/7/resolve': () => {
        incident = {
          ...TAKEN,
          status: 'resolved',
          service: { ...TAKEN.service, status: 'healthy' },
          resolved_at: '2026-01-05T04:26:00Z',
          resolved_by: { id: 1, full_name: 'Ravi Kumar' },
          resolution: 'Rolled back.',
        }
        return [200, incident]
      },
    })
    const button = await screen.findByRole('button', { name: 'Resolve' })
    const box = screen.getByLabelText('What fixed it?')

    await userEvent.type(box, '   ')
    expect(button).toBeDisabled()
    await userEvent.type(box, 'Rolled back.  ')
    await userEvent.click(button)

    expect(await screen.findByText('Ravi Kumar resolved it')).toBeInTheDocument()
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
      resolution: 'Rolled back.',
    })
    // It is over: how long it took, a healthy service, and nothing left to do.
    expect(screen.getByText('Took 26 min')).toBeInTheDocument()
    expect(screen.getByText('Healthy')).toBeInTheDocument()
    expect(screen.queryByLabelText('What fixed it?')).toBeNull()
    expect(screen.queryByRole('link', { name: /Ask the guides/ })).toBeNull()
  })

  it('is not looked up when the address makes no sense', async () => {
    const { calls } = renderApp('/incidents/abc', {})

    expect(await screen.findByText('There is nothing at this address')).toBeInTheDocument()
    expect(calls.map((call) => call.path)).toEqual(['/auth/me'])
  })
})

describe('opening an incident', () => {
  const services = [
    listed,
    { ...listed, id: 2, slug: 'orders-db', name: 'Orders database', status: 'healthy' as const },
    { ...listed, id: 3, slug: 'old-api', name: 'Old API', status: 'retired' as const },
  ]

  it('starts with the service you came from, and ends on the new incident', async () => {
    const created = { ...OUTAGE, id: 8, title: 'Disk full' }
    const { calls } = renderApp('/incidents/new?service=2', {
      'GET /services': () => [200, page(services)],
      'POST /services/2/incidents': () => [201, created],
      'GET /incidents/8': () => [200, created],
    })

    const service = await screen.findByLabelText('Which service?')
    expect(service).toHaveValue('2')
    // What has been switched off cannot break.
    expect(within(service).queryByText(/Old API/)).toBeNull()

    await userEvent.type(screen.getByLabelText('What is wrong?'), '  Disk full ')
    await userEvent.click(screen.getByRole('radio', { name: /Critical/ }))
    await userEvent.type(screen.getByLabelText(/When did it start/), '2026-01-05T09:30')
    await userEvent.click(screen.getByRole('button', { name: 'Open incident' }))

    expect(await screen.findByRole('heading', { name: 'Disk full' })).toBeInTheDocument()
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({
      title: 'Disk full',
      severity: 'critical',
      description: null,
      // Half past nine HERE, sent as the same moment in UTC.
      opened_at: new Date(2026, 0, 5, 9, 30).toISOString(),
    })
  })

  it('makes you choose how bad it is', async () => {
    renderApp('/incidents/new', { 'GET /services': () => [200, page(services)] })

    // One of the two tells everybody that the service is down. That is not
    // something to do to people by default.
    expect(await screen.findByRole('radio', { name: /Critical/ })).not.toBeChecked()
    expect(screen.getByRole('radio', { name: /Warning/ })).not.toBeChecked()
    expect(screen.getByRole('radio', { name: /Critical/ })).toBeRequired()
  })
})
