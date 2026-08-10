/** TanStack Query hooks for inspections. */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api } from '../../lib/apiClient'
import { assetKeys } from '../assets/queries'
import type { Inspection, InspectionCreate, InspectionPage } from './types'

/**
 * Keys are scoped BY ASSET, because inspections are a sub-resource.
 *
 * `['inspections', assetId, ...]` means logging an inspection on asset 14
 * invalidates only asset 14's history. A flat `['inspections']` key would
 * refetch every asset's history that happens to be cached — correct, but it
 * turns one write into N requests, and the waste is invisible until someone
 * opens the network tab.
 */
export const inspectionKeys = {
  all: ['inspections'] as const,
  forAsset: (assetId: number) => [...inspectionKeys.all, assetId] as const,
  list: (assetId: number, offset: number) =>
    [...inspectionKeys.forAsset(assetId), { offset }] as const,
}

export function useInspections(assetId: number, offset = 0, limit = 10) {
  return useQuery({
    queryKey: inspectionKeys.list(assetId, offset),
    queryFn: () =>
      api.get<InspectionPage>(
        `/assets/${assetId}/inspections?limit=${limit}&offset=${offset}`,
      ),
    enabled: Number.isFinite(assetId),
  })
}

export function useCreateInspection(assetId: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (body: InspectionCreate) =>
      api.post<Inspection>(`/assets/${assetId}/inspections`, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: inspectionKeys.forAsset(assetId),
      })
      // THE NON-OBVIOUS ONE. Logging an inspection does not change the asset
      // row, but the list view renders inspection summaries alongside it, so
      // the asset queries are stale too. A write that touches one resource
      // frequently invalidates another's cache, and the only way to get this
      // right is to ask "what does the UI now display that just became
      // wrong?" rather than "what did I just write?".
      void queryClient.invalidateQueries({ queryKey: assetKeys.all })
    },
  })
}
