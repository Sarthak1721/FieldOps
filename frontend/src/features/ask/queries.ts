import { useMutation } from '@tanstack/react-query'

import { api, ApiError } from '../../lib/apiClient'
import type { SearchResponse } from '../guides/types'
import type { AskOutcome, AskRequest, AskResponse } from './types'

/** How many pieces of the guides to show when there is no answer. */
const PIECES_SHOWN = 5

/**
 * Ask for an answer, and settle for the guides if nobody can write one.
 *
 * THE AI IS THE PART MOST LIKELY TO BE MISSING. It belongs to somebody else,
 * needs a key, costs money and can be down on exactly the day everything else
 * is. Finding the right guide needs none of that. So a 503 is not the end: the
 * same question goes to the search, and an engineer in the middle of an outage
 * gets the steps that somebody wrote down, just without a summary.
 *
 * Only for 503. Any other refusal has a reason that a search would hide.
 */
async function askOrSearch(body: AskRequest): Promise<AskOutcome> {
  try {
    return { kind: 'answer', response: await api.post<AskResponse>('/ask', body) }
  } catch (error) {
    if (!(error instanceof ApiError) || !error.isUnavailable) throw error

    const found = await api.post<SearchResponse>('/guides/search', {
      query: body.question,
      service_id: body.service_id,
      limit: PIECES_SHOWN,
    })
    return { kind: 'guides', reason: error.message, results: found.results }
  }
}

/**
 * A MUTATION, NOT A QUERY, even though asking a question reads nothing.
 *
 * The distinction in TanStack Query is not "does it write" — it is "should
 * this fire on its own". A `useQuery` refetches on mount, on window focus and
 * on reconnect. Each of those would be another LLM call: money spent, and a
 * new answer appearing under an engineer who was reading the previous one.
 *
 * Mutations run exactly when you call them. That is the property we need.
 */
export function useAsk() {
  return useMutation({
    mutationFn: askOrSearch,
    // No retry. An LLM call is the most expensive request in the system, and
    // the failures worth retrying (503) are ones the user should decide to
    // retry, not ones we should silently pay for three times.
    retry: false,
  })
}
