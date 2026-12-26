/** TanStack Query hooks for guides, including the polling that stops. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { getGuide, getGuideFile, listGuides, readGuide, uploadGuide } from './api'
import { isTerminal, type Guide } from './types'

export const guideKeys = {
  all: ['guides'] as const,
  forService: (serviceId: number) => [...guideKeys.all, serviceId] as const,
  one: (guideId: number) => [...guideKeys.all, 'one', guideId] as const,
}

/** How often to re-ask while a guide is still being processed. */
const POLL_MS = 2_000

/**
 * A service's guides, polled only while something is still ingesting.
 *
 * THE STOP CONDITION IS THE WHOLE POINT.
 *
 * `refetchInterval` accepts a FUNCTION, and that is what makes this correct
 * rather than merely working. A fixed `refetchInterval: 2000` polls forever:
 * a tab left open over a weekend is ~200,000 requests, each one waking the
 * database, for an answer that stopped changing on Friday afternoon. Nobody
 * notices, because every individual request is fast and successful.
 *
 * Returning `false` once every guide is `ready` or `failed` turns the poll
 * off. Uploading another turns it back on, because the data it inspects has
 * changed.
 */
export function useGuides(serviceId: number) {
  return useQuery({
    queryKey: guideKeys.forService(serviceId),
    queryFn: () => listGuides(serviceId),
    enabled: Number.isFinite(serviceId),
    refetchInterval: (query) => {
      const guides = query.state.data
      if (!guides || guides.length === 0) return false
      return guides.every((guide) => isTerminal(guide.status)) ? false : POLL_MS
    },
    // Poll while the tab is in the background too. A lead who uploads a
    // guide and switches to email should come back to a finished result
    // rather than to a spinner that only resumes when observed.
    refetchIntervalInBackground: true,
  })
}

export function useGuide(guideId: number) {
  return useQuery({
    queryKey: guideKeys.one(guideId),
    queryFn: () => getGuide(guideId),
    enabled: Number.isFinite(guideId),
  })
}

export function useGuideText(guideId: number) {
  return useQuery({
    queryKey: [...guideKeys.one(guideId), 'text'],
    queryFn: () => readGuide(guideId),
  })
}

export function useGuideFile(guideId: number) {
  return useQuery({
    queryKey: [...guideKeys.one(guideId), 'file'],
    queryFn: () => getGuideFile(guideId),
    // A file never changes, and it can be twenty megabytes.
    staleTime: Infinity,
  })
}

/**
 * The list as it should look right after an upload is accepted.
 *
 * REPLACES a row with the same id rather than always adding one. Uploading a
 * failed guide again retries the SAME guide, so blindly prepending showed it
 * twice, once "Queued" and once "Failed", until the next poll.
 */
export function withUploaded(previous: Guide[] | undefined, guide: Guide): Guide[] {
  return [guide, ...(previous ?? []).filter((existing) => existing.id !== guide.id)]
}

export function useUploadGuide(serviceId: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ file, title }: { file: File; title?: string }) =>
      uploadGuide(serviceId, file, title),
    onSuccess: (guide: Guide) => {
      // Seed the list with the 202 response rather than waiting for a
      // refetch. The row appears instantly at `pending`, which is honest —
      // it is exactly what the server just told us — and it starts the poll,
      // because the list now contains a non-terminal status.
      queryClient.setQueryData<Guide[]>(guideKeys.forService(serviceId), (previous) =>
        withUploaded(previous, guide),
      )
    },
  })
}
