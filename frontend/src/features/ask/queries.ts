import { useMutation } from '@tanstack/react-query'

import { api } from '../../lib/apiClient'
import type { AskRequest, AskResponse } from './types'

/**
 * A MUTATION, NOT A QUERY, even though asking a question reads nothing.
 *
 * The distinction in TanStack Query is not "does it write" — it is "should
 * this fire on its own". A `useQuery` refetches on mount, on window focus and
 * on reconnect. Each of those would be another LLM call: money spent, and a
 * new answer appearing under a technician who was reading the previous one.
 * At temperature 0 the text would usually be identical, which makes the bug
 * intermittent rather than absent.
 *
 * Mutations run exactly when you call them. That is the property we need.
 */
export function useAsk() {
  return useMutation({
    mutationFn: (body: AskRequest) => api.post<AskResponse>('/ask', body),
    // No retry. An LLM call is the most expensive request in the system, and
    // the failures worth retrying (503) are ones the user should decide to
    // retry, not ones we should silently pay for three times.
    retry: false,
  })
}
