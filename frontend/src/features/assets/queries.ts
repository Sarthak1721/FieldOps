/**
 * TanStack Query hooks for assets.
 *
 * THE QUERY KEY IS THE CACHE. Everything else here follows from that.
 */

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'

import {
  changeAssetStatus,
  createAsset,
  deleteAsset,
  getAsset,
  listAssets,
  updateAsset,
} from './api'
import type { Asset, AssetCreate, AssetListParams, AssetStatus, AssetUpdate } from './types'

/**
 * A KEY FACTORY, not string literals scattered through components.
 *
 * The failure mode it prevents is specific and nasty: invalidation matches on
 * key PREFIXES, so `['asset', id]` and `['assets', id]` are different caches
 * that look identical in code review. A mutation invalidating the wrong one
 * fails SILENTLY — no error, no warning, just a table that does not update
 * until you reload, which reads as "React Query is flaky".
 *
 * Deriving every key from one place makes that typo unexpressible. The nesting
 * is deliberate too: `all` is a prefix of `lists()`, which is a prefix of
 * `list(params)`, so invalidating `all` reaches every asset query at once.
 */
export const assetKeys = {
  all: ['assets'] as const,
  lists: () => [...assetKeys.all, 'list'] as const,
  list: (params: AssetListParams) => [...assetKeys.lists(), params] as const,
  details: () => [...assetKeys.all, 'detail'] as const,
  detail: (id: number) => [...assetKeys.details(), id] as const,
}

export function useAssets(params: AssetListParams) {
  return useQuery({
    queryKey: assetKeys.list(params),
    queryFn: () => listAssets(params),
    // WITHOUT THIS, paging blanks the table. A new page is a new cache key,
    // so `data` is undefined while it loads and the rows vanish, the layout
    // jumps, and the scroll position resets. Keeping the previous page
    // rendered while the next arrives is the difference between a table that
    // pages and a table that flickers.
    placeholderData: keepPreviousData,
  })
}

export function useAsset(id: number) {
  return useQuery({
    queryKey: assetKeys.detail(id),
    queryFn: () => getAsset(id),
    // Number.isFinite rather than a truthiness check: id 0 is falsy, and
    // while our ids start at 1, "the guard was wrong for one value" is a bug
    // that takes an afternoon to find.
    enabled: Number.isFinite(id),
  })
}

export function useCreateAsset() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (body: AssetCreate) => createAsset(body),
    onSuccess: () => {
      // INVALIDATE THE LISTS, not the whole cache. A new asset changes which
      // rows and what `total` every list query returns, but it cannot change
      // any existing detail — so refetching details would be pure waste.
      void queryClient.invalidateQueries({ queryKey: assetKeys.lists() })
    },
  })
}

export function useUpdateAsset(id: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (body: AssetUpdate) => updateAsset(id, body),
    onSuccess: (updated: Asset) => {
      // Write the server's response straight into the detail cache. The
      // response IS the new state — refetching it would be a second round
      // trip to learn what we were just told.
      queryClient.setQueryData(assetKeys.detail(id), updated)
      // Lists still need refetching: an edit can change sort position or
      // whether the row matches the current filter, and neither is knowable
      // from here.
      void queryClient.invalidateQueries({ queryKey: assetKeys.lists() })
    },
  })
}

export function useChangeAssetStatus(id: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ status, reason }: { status: AssetStatus; reason?: string }) =>
      changeAssetStatus(id, status, reason),
    onSuccess: (updated: Asset) => {
      queryClient.setQueryData(assetKeys.detail(id), updated)
      void queryClient.invalidateQueries({ queryKey: assetKeys.lists() })
    },
  })
}

export function useDeleteAsset() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (id: number) => deleteAsset(id),
    onSuccess: (_data, id) => {
      // Drop the detail entry entirely rather than invalidating it. The asset
      // is soft-deleted and now 404s, so a refetch would only produce an error
      // to display on a page the user is already navigating away from.
      queryClient.removeQueries({ queryKey: assetKeys.detail(id) })
      void queryClient.invalidateQueries({ queryKey: assetKeys.lists() })
    },
  })
}

/*
 * WHY NO OPTIMISTIC UPDATES YET.
 *
 * They would make saves feel instant, and they are the right call for a
 * high-latency, high-frequency action. They are the wrong call here, for now:
 * an optimistic update has to construct what it THINKS the server will
 * return, and our server normalises tags, stamps `updated_at`, and enforces
 * transition rules. Guessing all three means the UI briefly shows something
 * that never existed, and every rollback path is a branch nobody tests.
 *
 * Invalidate-on-success costs one round trip and cannot lie. Revisit when
 * there is a measured latency problem, not before.
 */
