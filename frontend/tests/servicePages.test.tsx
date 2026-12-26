/** The service screens, with everything real except the server. */

import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { serviceKeys } from '../src/features/services/queries'
import { CHECKOUT, page, refusal, renderApp } from './renderApp'

describe('editing a service', () => {
  it('does not undo what somebody else changed in the meantime', async () => {
    /**
     * REGRESSION TEST for a lost update, in code whose comment promised that it
     * could not happen.
     *
     * The form is filled from the cached record. Then a newer one arrives, in
     * which a colleague has moved the service to another team. The form still
     * says "Payments", and compared with the NEW record that looks like an
     * edit, so saving a note also moved the service back.
     */
    const { calls } = renderApp(
      '/services/1/edit',
      {
        'GET /services/1': () => [200, { ...CHECKOUT, team: 'Platform' }],
        'PATCH /services/1': () => [200, CHECKOUT],
        'GET /services/1/incidents': () => [200, page([])],
        'GET /services/1/guides': () => [200, []],
        'GET /services/1/alert-key': () => [200, null],
      },
      {
        role: 'lead',
        prepare: (client) => {
          client.setQueryData(serviceKeys.detail(1), CHECKOUT, { updatedAt: 1 })
        },
      },
    )
    expect(await screen.findByLabelText(/^Team/)).toHaveValue('Payments')
    await waitFor(() =>
      expect(calls.map((call) => call.path)).toContain('/services/1'),
    )

    await userEvent.type(screen.getByLabelText('Notes'), 'Restart takes a minute')
    await userEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(calls.find((call) => call.method === 'PATCH')?.body).toEqual({
        notes: 'Restart takes a minute',
      }),
    )
  })

  it('does not let the short name be changed', async () => {
    renderApp(
      '/services/1/edit',
      { 'GET /services/1': () => [200, CHECKOUT] },
      { role: 'lead' },
    )

    expect(await screen.findByLabelText(/^Short name/)).toHaveAttribute('readonly')
  })
})

describe('adding a service', () => {
  it('shows what the server refused next to the field it is about', async () => {
    // The message on its own is "Request payload failed validation.", which
    // tells the reader that something, somewhere, is wrong.
    renderApp(
      '/services/new',
      {
        'POST /services': () =>
          refusal(422, 'validation_error', 'Request payload failed validation.', [
            {
              field: 'slug',
              message: 'Value error, Use lowercase letters, numbers and single hyphens.',
              type: 'value_error',
            },
          ]),
      },
      { role: 'lead' },
    )

    await userEvent.type(await screen.findByLabelText(/^Name/), 'Checkout')
    await userEvent.type(screen.getByLabelText(/^Short name/), 'Checkout_API')
    await userEvent.type(screen.getByLabelText(/^Team/), 'Payments')
    await userEvent.click(screen.getByRole('button', { name: 'Add service' }))

    const field = screen.getByLabelText(/^Short name/)
    await waitFor(() => expect(field).toHaveAttribute('aria-invalid', 'true'))
    expect(field).toHaveAccessibleDescription(
      expect.stringContaining('Use lowercase letters, numbers and single hyphens.'),
    )
    expect(screen.queryByText(/Value error/)).toBeNull()
    expect(screen.queryByText(/payload/)).toBeNull()
  })
})

describe('a service page', () => {
  const routes = {
    'GET /services/1': () => [200, CHECKOUT] as [number, unknown],
    'GET /services/1/incidents': () => [200, page([])] as [number, unknown],
    'GET /services/1/guides': () => [200, []] as [number, unknown],
    'GET /services/1/alert-key': () => [200, null] as [number, unknown],
  }

  it('lets an engineer report a problem, and nothing else', async () => {
    renderApp('/services/1', routes)

    expect(await screen.findByRole('link', { name: 'Open an incident' })).toHaveAttribute(
      'href',
      '/incidents/new?service=1',
    )
    expect(screen.queryByText('Change it by hand')).toBeNull()
    expect(screen.queryByRole('link', { name: 'Edit' })).toBeNull()
  })

  it('says why a service cannot be deleted', async () => {
    // Nothing handled this refusal, so the button appeared to do nothing.
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp(
      '/services/1',
      {
        ...routes,
        'DELETE /services/1': () =>
          refusal(422, 'business_rule_violation', 'Resolve the incident first.'),
      },
      { role: 'lead' },
    )

    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Resolve the incident first.')
    expect(screen.getByRole('heading', { name: 'Checkout API' })).toBeInTheDocument()
  })

  it('asks before retiring one, because that cannot be undone', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const { calls } = renderApp('/services/1', routes, { role: 'lead' })

    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }))

    expect(confirm).toHaveBeenCalledOnce()
    expect(calls.every((call) => call.method === 'GET')).toBe(true)
  })

  it('never turns an address into a script', async () => {
    renderApp('/services/1', {
      ...routes,
      'GET /services/1': () => [200, { ...CHECKOUT, url: 'javascript:alert(1)' }],
    })

    // Shown, so that somebody can see it and fix it. Not clickable.
    expect(await screen.findByText('javascript:alert(1)')).not.toHaveAttribute('href')
  })
})
