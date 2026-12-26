/** Types mirroring the backend's alert schemas. */

import type { PersonSummary } from '../incidents/types'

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
