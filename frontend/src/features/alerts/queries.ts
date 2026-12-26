/** TanStack Query hooks for alert keys. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { REFRESH_MS } from '../incidents/queries'
import { createAlertKey, deleteAlertKey, getAlertKey } from './api'
import type { AlertKey } from './types'

const keyOf = (serviceId: number) => ['alert-key', serviceId] as const

export function useAlertKey(serviceId: number) {
  return useQuery({
    queryKey: keyOf(serviceId),
    queryFn: () => getAlertKey(serviceId),
    // Whoever has just connected something is waiting for its first message.
    refetchInterval: REFRESH_MS,
  })
}

export function useCreateAlertKey(serviceId: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: () => createAlertKey(serviceId),
    onSuccess: ({ created_at, created_by, last_used_at }) => {
      // Everything except the key. That one is for the person in front of this
      // screen, now, and not for a cache.
      queryClient.setQueryData<AlertKey>(keyOf(serviceId), {
        created_at,
        created_by,
        last_used_at,
      })
    },
    gcTime: 0,
  })
}

export function useDeleteAlertKey(serviceId: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: () => deleteAlertKey(serviceId),
    onSuccess: () => {
      queryClient.setQueryData<AlertKey | null>(keyOf(serviceId), null)
    },
  })
}
