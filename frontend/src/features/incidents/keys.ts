import type { IncidentListParams } from './types'

/**
 * Cache keys for incidents.
 *
 * In a file of their own because services need them too: an incident shows its
 * service, so changing a service makes cached incidents out of date, and the
 * other way round. With the keys next to the hooks, those two files would
 * import each other.
 */
export const incidentKeys = {
  all: ['incidents'] as const,
  lists: () => [...incidentKeys.all, 'list'] as const,
  list: (params: IncidentListParams) => [...incidentKeys.lists(), params] as const,
  forService: (serviceId: number, params: IncidentListParams) =>
    [...incidentKeys.lists(), { serviceId }, params] as const,
  detail: (id: number) => [...incidentKeys.all, 'detail', id] as const,
  alerts: (id: number, ...state: (string | null | undefined)[]) =>
    [...incidentKeys.detail(id), 'alerts', ...state] as const,
}
