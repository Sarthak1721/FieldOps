/** TanStack Query hooks for manuals, including the polling that stops. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { listManuals, uploadManual } from './api'
import { isTerminal, type Manual } from './types'

export const manualKeys = {
  all: ['manuals'] as const,
  forAsset: (assetId: number) => [...manualKeys.all, assetId] as const,
}

/** How often to re-ask while a manual is still being processed. */
const POLL_MS = 2_000

/**
 * An asset's manuals, polled only while something is still ingesting.
 *
 * THE STOP CONDITION IS THE WHOLE POINT.
 *
 * `refetchInterval` accepts a FUNCTION, and that is what makes this correct
 * rather than merely working. A fixed `refetchInterval: 2000` polls forever:
 * a tab left open over a weekend is ~200,000 requests, each one waking the
 * database, for an answer that stopped changing on Friday afternoon. Nobody
 * notices, because every individual request is fast and successful.
 *
 * Returning `false` once every manual is `ready` or `failed` turns the poll
 * off. Uploading another turns it back on, because the data it inspects has
 * changed.
 */
export function useManuals(assetId: number) {
  return useQuery({
    queryKey: manualKeys.forAsset(assetId),
    queryFn: () => listManuals(assetId),
    enabled: Number.isFinite(assetId),
    refetchInterval: (query) => {
      const manuals = query.state.data
      if (!manuals || manuals.length === 0) return false
      return manuals.every((manual) => isTerminal(manual.status)) ? false : POLL_MS
    },
    // Poll while the tab is in the background too. A supervisor who uploads a
    // manual and switches to email should come back to a finished result
    // rather than to a spinner that only resumes when observed.
    refetchIntervalInBackground: true,
  })
}

/**
 * The list as it should look right after an upload is accepted.
 *
 * REPLACES a row with the same id rather than always adding one. Uploading a
 * failed manual again retries the SAME manual, so blindly prepending showed it
 * twice, once "Queued" and once "Failed", until the next poll.
 */
export function withUploaded(previous: Manual[] | undefined, manual: Manual): Manual[] {
  return [manual, ...(previous ?? []).filter((existing) => existing.id !== manual.id)]
}

export function useUploadManual(assetId: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ file, title }: { file: File; title?: string }) =>
      uploadManual(assetId, file, title),
    onSuccess: (manual: Manual) => {
      // Seed the list with the 202 response rather than waiting for a
      // refetch. The row appears instantly at `pending`, which is honest —
      // it is exactly what the server just told us — and it starts the poll,
      // because the list now contains a non-terminal status.
      queryClient.setQueryData<Manual[]>(manualKeys.forAsset(assetId), (previous) =>
        withUploaded(previous, manual),
      )
    },
  })
}
