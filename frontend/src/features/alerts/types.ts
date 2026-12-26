/** Types mirroring the backend's alert schemas. */

import type { PersonSummary } from '../incidents/types'

/** One of the alerts behind an incident. */
export interface Alert {
  id: number
  /** What the guide for it is called as well. */
  name: string
  description: string | null
  /** What exactly is affected, such as { pod: 'checkout-7d9f' }. */
  labels: Record<string, string>
  /** Where the monitoring system shows it. */
  source_url: string | null
  started_at: string
  /** Null while it is firing. */
  ended_at: string | null
}

export interface IncidentAlerts {
  /** What is still firing first. No more than the first hundred. */
  alerts: Alert[]
  total: number
  /** The guides with the same names, in the order of the alerts. */
  guides: { id: number; title: string }[]
}

/** What is known about the key of a service. NOT THE KEY: the server only keeps
 * a hash of it, so nobody can look it up. */
export interface AlertKey {
  created_at: string
  created_by: PersonSummary
  /** When a message last came with it. Null if none has. */
  last_used_at: string | null
}

/** The answer to creating a key, and the only one that ever contains it. */
export interface NewAlertKey extends AlertKey {
  key: string
}
