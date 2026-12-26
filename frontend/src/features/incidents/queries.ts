/** TanStack Query hooks for incidents. */

import {
  keepPreviousData,
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'

import { getIncidentAlerts } from '../alerts/api'
import { serviceKeys } from '../services/queries'
import {
  acknowledgeIncident,
  getIncident,
  listIncidents,
  listServiceIncidents,
  openIncident,
  resolveIncident,
} from './api'
import { incidentKeys } from './keys'
import type { Incident, IncidentCreate, IncidentListParams } from './types'

/**
 * How often to look again while a page is open.
 *
 * INCIDENTS ARE CHANGED BY OTHER PEOPLE, which is what makes them different
 * from everything else here. A list that says "nobody is on it" long after
 * somebody took it sends two people after the same problem.
 *
 * It stops while the tab is hidden, which is TanStack's default, and looks
 * again as soon as somebody comes back to it.
 */
export const REFRESH_MS = 15_000

const live = {
  refetchInterval: REFRESH_MS,
  // The app switches this off for everything else, because it is irritating in
  // a form. Here, coming back to the tab is exactly when the news matters.
  refetchOnWindowFocus: true,
  // And "fresh for 30 seconds" would make the line above do nothing.
  staleTime: 0,
} as const

export function useIncidents(params: IncidentListParams) {
  return useQuery({
    queryKey: incidentKeys.list(params),
    queryFn: () => listIncidents(params),
    placeholderData: keepPreviousData,
    ...live,
  })
}

export function useServiceIncidents(serviceId: number, params: IncidentListParams) {
  return useQuery({
    queryKey: incidentKeys.forService(serviceId, params),
    queryFn: () => listServiceIncidents(serviceId, params),
    enabled: Number.isFinite(serviceId),
    placeholderData: keepPreviousData,
    ...live,
  })
}

export function useIncident(id: number) {
  return useQuery({
    queryKey: incidentKeys.detail(id),
    queryFn: () => getIncident(id),
    enabled: Number.isFinite(id),
    ...live,
    // A resolved incident is finished. Asking about it for ever is pointless.
    refetchInterval: (query) =>
      query.state.data?.status === 'resolved' ? false : REFRESH_MS,
  })
}

/**
 * The alerts behind an incident, and the guides that are named after them.
 *
 * Only asked for if an alert opened it. They change for as long as it lasts:
 * another pod joins, or somebody uploads the guide that was missing.
 *
 * THE STATE OF THE INCIDENT IS PART OF THE KEY, so a change there brings these up
 * to date as well. Otherwise the page learns that it closed by itself, stops
 * asking, and shows an alert below that has been firing ever since.
 */
export function useIncidentAlerts(incident: Incident | undefined) {
  return useQuery({
    queryKey: incidentKeys.alerts(
      incident?.id ?? NaN,
      incident?.status,
      incident?.alert_stopped_at,
    ),
    queryFn:
      incident?.opened_by === null ? () => getIncidentAlerts(incident.id) : skipToken,
    ...live,
    refetchInterval: incident?.status === 'resolved' ? false : REFRESH_MS,
    // Until the new ones are there, but never those of another incident.
    placeholderData: (previous, query) =>
      query?.queryKey[2] === incident?.id ? previous : undefined,
  })
}

/**
 * What every change to an incident does to the cache.
 *
 * THE SERVICES ARE STALE TOO, and that is the easy one to miss. Opening a
 * critical incident marks its service as down and resolving the last one marks
 * it healthy, on the server, without anyone touching a service here. The
 * question to ask is not "what did I just write?" but "what is on a screen
 * somewhere that has just become wrong?".
 */
function useIncidentChange<Variables>(change: (input: Variables) => Promise<Incident>) {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: change,
    onSuccess: (incident) => {
      queryClient.setQueryData(incidentKeys.detail(incident.id), incident)
    },
    // SETTLED, NOT SUCCESS. When the server says "Ravi is already on it", this
    // screen was out of date, so a refusal is the best reason there is to look
    // again.
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: incidentKeys.all })
      void queryClient.invalidateQueries({ queryKey: serviceKeys.all })
    },
  })
}

export function useOpenIncident() {
  return useIncidentChange(
    ({ serviceId, body }: { serviceId: number; body: IncidentCreate }) =>
      openIncident(serviceId, body),
  )
}

export function useAcknowledge(id: number) {
  return useIncidentChange<void>(() => acknowledgeIncident(id))
}

export function useResolve(id: number) {
  return useIncidentChange((resolution: string) => resolveIncident(id, resolution))
}
