/**
 * The Ask page: an answer with its sources, a refusal, and no AI at all.
 */

import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import type { AskResponse } from '../src/features/ask/types'
import { CHECKOUT, page, refusal, renderApp, type Call } from './renderApp'

const ANSWER: AskResponse = {
  question: 'Checkout is down, what now?',
  answer: 'Go back to the last version [2].',
  grounded: true,
  citations: [
    {
      number: 2,
      guide_id: 3,
      guide_title: 'CheckoutReturns502',
      page_number: null,
      section: 'Mitigation › Right after a deploy',
      excerpt: 'Undo it:\n\n```shell\nkubectl rollout undo deploy/checkout-api\n```',
      similarity: null,
    },
  ],
  retrieved_count: 4,
  usage: { input_tokens: 812, output_tokens: 64 },
}

/** Follows a link from an incident to this page and presses Ask. */
async function ask(routes: Record<string, (call: Call) => [number, unknown]>) {
  const app = renderApp('/ask?service=1&q=Checkout is down, what now?', {
    'GET /services': () => [200, page([{ ...CHECKOUT, last_incident_at: null }])],
    ...routes,
  })
  await userEvent.click(await screen.findByRole('button', { name: 'Ask' }))
  return app
}

describe('an answer', () => {
  it('shows which section of which guide it came from', async () => {
    await ask({ 'POST /ask': () => [200, ANSWER] })

    const source = await screen.findByRole('listitem')
    expect(within(source).getByText('CheckoutReturns502')).toBeInTheDocument()
    expect(within(source).getByText('Mitigation › Right after a deploy')).toBeInTheDocument()
    // With the rest of the guide one click away, and without losing the answer.
    const guide = within(source).getByRole('link', { name: /CheckoutReturns502/ })
    const place = new URLSearchParams({ section: 'Mitigation › Right after a deploy' })
    expect(guide).toHaveAttribute('href', `/guides/3?${place}`)
    expect(guide).toHaveAttribute('target', '_blank')
    // The command by itself, ready to be compared or copied.
    expect(within(source).getByText('kubectl rollout undo deploy/checkout-api').tagName).toBe(
      'PRE',
    )
    // This passage was read because the rest of its guide matched. There is no
    // percentage to show, and "0%" or "NaN%" would be an accusation.
    expect(within(source).queryByText(/%/)).toBeNull()
  })

  it('still shows the page of a PDF', async () => {
    const [citation] = ANSWER.citations
    await ask({
      'POST /ask': () => [
        200,
        {
          ...ANSWER,
          citations: [{ ...citation, page_number: 42, section: null, similarity: 0.71 }],
        },
      ],
    })

    const source = await screen.findByRole('listitem')
    expect(within(source).getByText('page 42')).toBeInTheDocument()
    expect(within(source).getByText('71% match')).toBeInTheDocument()
    expect(within(source).getByRole('link')).toHaveAttribute('href', '/guides/3?page=42')
  })
})

describe('without an AI', () => {
  const unavailable = () =>
    refusal(503, 'service_unavailable', 'The answer service is not configured.')

  const PIECE = {
    chunk_id: 11,
    guide_id: 3,
    guide_title: 'CheckoutReturns502',
    page_number: null,
    section: 'Mitigation',
    content: 'Go back to the previous version.',
    similarity: 0.68,
  }

  it('shows the parts of the guides that fit, and says why', async () => {
    const { calls } = await ask({
      'POST /ask': unavailable,
      'POST /guides/search': () => [200, { query: '', results: [PIECE], total: 1 }],
    })

    expect(await screen.findByText('Go back to the previous version.')).toBeInTheDocument()
    expect(screen.getByText('Mitigation')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('not configured')

    // The same question, still limited to the same service.
    const search = calls.find((call) => call.path === '/guides/search')
    expect(search?.body).toMatchObject({
      query: 'Checkout is down, what now?',
      service_id: 1,
    })
  })

  it('says so when the guides have nothing either', async () => {
    await ask({
      'POST /ask': unavailable,
      'POST /guides/search': () => [200, { query: '', results: [], total: 0 }],
    })

    expect(
      await screen.findByText('Nothing in the guides is close to this question'),
    ).toBeInTheDocument()
  })

  it('does not search when the question was refused for another reason', async () => {
    // The limit protects the bill. Quietly showing something else instead
    // would leave people wondering what happened to the answers.
    const { calls } = await ask({
      'POST /ask': () => refusal(429, 'rate_limited', 'Too many questions. Try again in 40 s.'),
    })

    expect(await screen.findByRole('alert')).toHaveTextContent('Try again in 40 s.')
    expect(calls.some((call) => call.path === '/guides/search')).toBe(false)
  })
})
