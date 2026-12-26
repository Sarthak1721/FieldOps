/** The alerts of an incident, and the keys that let them in. */

import { api, API_URL } from '../../lib/apiClient'
import type { AlertKey, IncidentAlerts, NewAlertKey } from './types'

export function getIncidentAlerts(incidentId: number): Promise<IncidentAlerts> {
  return api.get<IncidentAlerts>(`/incidents/${incidentId}/alerts`)
}

export function getAlertKey(serviceId: number): Promise<AlertKey | null> {
  return api.get<AlertKey | null>(`/services/${serviceId}/alert-key`)
}

export function createAlertKey(serviceId: number): Promise<NewAlertKey> {
  return api.post<NewAlertKey>(`/services/${serviceId}/alert-key`)
}

export function deleteAlertKey(serviceId: number): Promise<void> {
  return api.delete<void>(`/services/${serviceId}/alert-key`)
}

/** Where a monitoring system sends its alerts. */
export const ALERTS_ADDRESS = `${API_URL}/alerts`

/**
 * What to add to alertmanager.yml.
 *
 * One receiver for each service, because the key is what says which service it
 * is about.
 */
export function alertmanagerReceiver(slug: string, key: string): string {
  return `receivers:
  - name: fieldops-${slug}
    webhook_configs:
      - url: ${ALERTS_ADDRESS}
        http_config:
          authorization:
            credentials: ${key}
`
}
