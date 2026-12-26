/**
 * TanStack Query hooks for services.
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
  changeServiceStatus,
  createService,
  deleteService,
  getService,
  listServices,
  updateService,
} from './api'
import { incidentKeys } from '../incidents/keys'
import type {
  Service,
  ServiceCreate,
  ServiceListParams,
  ServiceStatus,
  ServiceUpdate,
} from './types'

/**
 * A KEY FACTORY, not string literals scattered through components.
 *
 * The failure mode it prevents is specific and nasty: invalidation matches on
 * key PREFIXES, so `['service', id]` and `['services', id]` are different caches
 * that look identical in code review. A mutation invalidating the wrong one
 * fails SILENTLY — no error, no warning, just a table that does not update
 * until you reload, which reads as "React Query is flaky".
 *
 * Deriving every key from one place makes that typo unexpressible. The nesting
 * is deliberate too: `all` is a prefix of `lists()`, which is a prefix of
 * `list(params)`, so invalidating `all` reaches every service query at once.
 */
export const serviceKeys = {
  all: ['services'] as const,
  lists: () => [...serviceKeys.all, 'list'] as const,
  list: (params: ServiceListParams) => [...serviceKeys.lists(), params] as const,
  details: () => [...serviceKeys.all, 'detail'] as const,
  detail: (id: number) => [...serviceKeys.details(), id] as const,
}

export function useServices(
  params: ServiceListParams,
  /** For a screen that shows what is happening now, not just what exists. */
  { refetchInterval }: { refetchInterval?: number } = {},
) {
  return useQuery({
    queryKey: serviceKeys.list(params),
    queryFn: () => listServices(params),
    refetchInterval,
    // WITHOUT THIS, paging blanks the table. A new page is a new cache key,
    // so `data` is undefined while it loads and the rows vanish, the layout
    // jumps, and the scroll position resets. Keeping the previous page
    // rendered while the next arrives is the difference between a table that
    // pages and a table that flickers.
    placeholderData: keepPreviousData,
  })
}

export function useService(
  id: number,
  { refetchInterval }: { refetchInterval?: number } = {},
) {
  return useQuery({
    queryKey: serviceKeys.detail(id),
    queryFn: () => getService(id),
    refetchInterval,
    // Number.isFinite rather than a truthiness check: id 0 is falsy, and
    // while our ids start at 1, "the guard was wrong for one value" is a bug
    // that takes an afternoon to find.
    enabled: Number.isFinite(id),
  })
}

export function useCreateService() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (body: ServiceCreate) => createService(body),
    onSuccess: () => {
      // INVALIDATE THE LISTS, not the whole cache. A new service changes which
      // rows and what `total` every list query returns, but it cannot change
      // any existing detail — so refetching details would be pure waste.
      void queryClient.invalidateQueries({ queryKey: serviceKeys.lists() })
    },
  })
}

export function useUpdateService(id: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (body: ServiceUpdate) => updateService(id, body),
    onSuccess: (updated: Service) => {
      // Write the server's response straight into the detail cache. The
      // response IS the new state — refetching it would be a second round
      // trip to learn what we were just told.
      queryClient.setQueryData(serviceKeys.detail(id), updated)
      // Lists still need refetching: an edit can change sort position or
      // whether the row matches the current filter, and neither is knowable
      // from here.
      void queryClient.invalidateQueries({ queryKey: serviceKeys.lists() })
      // Every incident shows its service's name and status.
      void queryClient.invalidateQueries({ queryKey: incidentKeys.all })
    },
  })
}

export function useChangeServiceStatus(id: number) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: ({ status, reason }: { status: ServiceStatus; reason?: string }) =>
      changeServiceStatus(id, status, reason),
    onSuccess: (updated: Service) => {
      queryClient.setQueryData(serviceKeys.detail(id), updated)
      void queryClient.invalidateQueries({ queryKey: serviceKeys.lists() })
      void queryClient.invalidateQueries({ queryKey: incidentKeys.all })
    },
  })
}

export function useDeleteService() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (id: number) => deleteService(id),
    onSuccess: (_data, id) => {
      // Drop the detail entry entirely rather than invalidating it. The service
      // is soft-deleted and now 404s, so a refetch would only produce an error
      // to display on a page the user is already navigating away from.
      queryClient.removeQueries({ queryKey: serviceKeys.detail(id) })
      void queryClient.invalidateQueries({ queryKey: serviceKeys.lists() })
    },
  })
}

/*
 * WHY NO OPTIMISTIC UPDATES YET.
 *
 * They would make saves feel instant, and they are the right call for a
 * high-latency, high-frequency action. They are the wrong call here, for now:
 * an optimistic update has to construct what it THINKS the server will
 * return, and our server normalises slugs, stamps `updated_at`, and enforces
 * transition rules. Guessing all three means the UI briefly shows something
 * that never existed, and every rollback path is a branch nobody tests.
 *
 * Invalidate-on-success costs one round trip and cannot lie. Revisit when
 * there is a measured latency problem, not before.
 */
