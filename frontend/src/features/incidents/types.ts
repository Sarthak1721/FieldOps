/** Types mirroring the backend's incident schemas. */

import type { ServiceStatus } from '../services/types'

export const INCIDENT_SEVERITIES = ['critical', 'warning'] as const
export type IncidentSeverity = (typeof INCIDENT_SEVERITIES)[number]

export type IncidentStatus = 'open' | 'acknowledged' | 'resolved'

/**
 * What the list can be narrowed to.
 *
 * NOT THE SAME AS IncidentStatus. "Unresolved" covers open and acknowledged,
 * because somebody being on it does not mean that it works again. That is the
 * question people come with, so it is the one the API answers.
 */
export const INCIDENT_STATES = ['unresolved', 'resolved', 'all'] as const
export type IncidentState = (typeof INCIDENT_STATES)[number]

/** A name, and nothing else. The server does not send an email or a role here. */
export interface PersonSummary {
  id: number
  full_name: string
}

export interface Incident {
  id: number
  title: string
  description: string | null
  severity: IncidentSeverity
  status: IncidentStatus
  /** With its status, because resolving an incident can change it. */
  service: { id: number; slug: string; name: string; status: ServiceStatus }
  opened_at: string
  /** Null if an alert opened it, and not a person. */
  opened_by: PersonSummary | null
  /** When its alerts stopped. Null while one is firing, or if it has none. */
  alert_stopped_at: string | null
  acknowledged_at: string | null
  acknowledged_by: PersonSummary | null
  resolved_at: string | null
  /** Null if it closed by itself, because the alert stopped. */
  resolved_by: PersonSummary | null
  resolution: string | null
  created_at: string
}

export interface IncidentPage {
  items: Incident[]
  total: number
  limit: number
  offset: number
}

/**
 * Body of POST /services/{id}/incidents.
 *
 * NOTE WHAT IS ABSENT. The service is in the URL and the person is in the
 * access token, so there is nowhere to put either, and no way to open an
 * incident in somebody else's name.
 */
export interface IncidentCreate {
  title: string
  severity: IncidentSeverity
  description?: string | null
  /** ISO 8601 with a time zone. Left out, it means now. */
  opened_at?: string | null
}

export interface IncidentListParams {
  state: IncidentState
  offset?: number
  limit?: number
}

/** Matches the backend's page size default. */
export const INCIDENT_PAGE_SIZE = 20

/** Match the backend's limits, so a form cannot offer what will be refused. */
export const MIN_TITLE_LENGTH = 3
export const MAX_TITLE_LENGTH = 200
export const MAX_DETAILS_LENGTH = 5000
