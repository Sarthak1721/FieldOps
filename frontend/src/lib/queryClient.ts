/**
 * TanStack Query configuration.
 *
 * The defaults are tuned for an internal tool, and each one is a decision.
 */

import { QueryClient } from '@tanstack/react-query'

import { ApiError } from './apiClient'

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // How long data is considered fresh. Within this window a remount uses
      // the cache and issues NO request — which is what makes navigating back
      // to a list feel instant.
      staleTime: 30_000,

      // NEVER RETRY A 4xx. The default retries three times, which for a 403
      // means three identical rejections and a three-times-slower error. Only
      // a 5xx or a network failure has any chance of succeeding on retry.
      retry: (failureCount, error) => {
        if (error instanceof ApiError && error.status < 500) {
          return false
        }
        return failureCount < 2
      },

      // Off. It is a sensible default for a dashboard people leave open, and
      // an irritation in a form-heavy app where every alt-tab refetches.
      refetchOnWindowFocus: false,
    },
    mutations: {
      // Mutations are NOT idempotent — a retried POST creates two services.
      // Retrying reads is safe; retrying writes is a data bug.
      retry: false,
    },
  },
})
