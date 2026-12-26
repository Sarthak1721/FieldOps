/**
 * The Ask page: an answer and where it came from.
 */

import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import type { AskResponse } from '../src/features/ask/types'
import { CHECKOUT, page, renderApp, type Call } from './renderApp'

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
  })
})
