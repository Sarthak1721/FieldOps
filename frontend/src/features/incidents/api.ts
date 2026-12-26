/** Incident API calls, plus the pure functions worth testing on their own. */

import { api } from '../../lib/apiClient'
import {
  INCIDENT_PAGE_SIZE,
  INCIDENT_STATES,
  type Incident,
  type IncidentCreate,
  type IncidentListParams,
  type IncidentPage,
  type IncidentState,
} from './types'

/**
 * Read the state filter out of a URL. Anything unknown means "unresolved".
 *
 * A URL is typed, bookmarked and pasted, so it can hold anything. Showing what
 * is broken right now is the right answer to a link nobody can make sense of.
 */
export function parseState(value: string | null): IncidentState {
  return INCIDENT_STATES.find((state) => state === value) ?? 'unresolved'
}

/** "All" is the ABSENCE of a filter, and the API refuses the word itself. */
export function buildIncidentQuery(params: IncidentListParams): string {
  const search = new URLSearchParams()
  if (params.state !== 'all') search.set('state', params.state)
  search.set('limit', String(params.limit ?? INCIDENT_PAGE_SIZE))
  search.set('offset', String(params.offset ?? 0))
  return `?${search.toString()}`
}

/**
 * The first line of the home page: the answer to "what is broken?".
 *
 * Whoever opens this at 3 a.m. should not have to work it out from a table.
 */
export function describeSituation(servicesDown: string[], unresolved: number): string {
  const [first, second] = servicesDown

  if (servicesDown.length > 2) return `${servicesDown.length} services are down`
  if (second !== undefined) return `${first} and ${second} are down`
  if (first !== undefined) return `${first} is down`

  // Not "everything is fine". A warning means that something is not, quite.
  return unresolved > 0 ? 'Nothing is down' : 'Nothing is broken right now'
}

/**
 * The Ask page, with the problem of an incident already in the box. The person
 * can still change it: this fills it in, nothing more.
 *
 * THE TITLE AND NOTHING ELSE. This used to add ": what should I do?", and the
 * search looks for everything it is given. The closest pieces to "The email
 * worker keeps restarting: what should I do?" were the Mitigation sections of
 * guides about other problems. They do say what to do.
 */
export function askLink(incident: Pick<Incident, 'title' | 'service'>): string {
  const search = new URLSearchParams({
    service: String(incident.service.id),
    q: incident.title,
  })
  return `/ask?${search.toString()}`
}

export function listIncidents(params: IncidentListParams): Promise<IncidentPage> {
  return api.get<IncidentPage>(`/incidents${buildIncidentQuery(params)}`)
}

export function listServiceIncidents(
  serviceId: number,
  params: IncidentListParams,
): Promise<IncidentPage> {
  return api.get<IncidentPage>(
    `/services/${serviceId}/incidents${buildIncidentQuery(params)}`,
  )
}

export function getIncident(id: number): Promise<Incident> {
  return api.get<Incident>(`/incidents/${id}`)
}

export function openIncident(serviceId: number, body: IncidentCreate): Promise<Incident> {
  return api.post<Incident>(`/services/${serviceId}/incidents`, body)
}

export function acknowledgeIncident(id: number): Promise<Incident> {
  return api.post<Incident>(`/incidents/${id}/acknowledge`)
}

export function resolveIncident(id: number, resolution: string): Promise<Incident> {
  return api.post<Incident>(`/incidents/${id}/resolve`, { resolution })
}
