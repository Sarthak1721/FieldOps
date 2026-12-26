/**
 * Service API calls, plus the two pure functions worth testing on their own.
 *
 * The transport lives in lib/apiClient. This file knows only about URLs and
 * shapes, which is what makes `buildServiceListQuery` and `buildServicePatch`
 * testable with no network, no React and no mocks.
 */

import { api } from '../../lib/apiClient'
import type {
  Service,
  ServiceCreate,
  ServiceListParams,
  ServicePage,
  ServiceStatus,
  ServiceUpdate,
} from './types'

/**
 * Turn list parameters into a query string, omitting anything empty.
 *
 * OMITTING IS NOT COSMETIC. `?search=` is a present-but-empty parameter, and
 * the backend declares `search` with `min_length=1` — so sending the empty
 * string is a 422, while sending nothing at all is "no filter". Clearing a
 * search box is exactly how you reach that state, which makes it a bug users
 * find immediately and developers never do.
 *
 * Sorted keys so the same view always produces the same string. That matters
 * more than it looks: this string ends up inside a React Query cache key, and
 * `?a=1&b=2` and `?b=2&a=1` would otherwise be two cache entries for one view.
 */
export function buildServiceListQuery(params: ServiceListParams): string {
  const search = new URLSearchParams()

  for (const [key, value] of Object.entries(params).sort(([a], [b]) =>
    a.localeCompare(b),
  )) {
    if (value === undefined || value === null) continue
    const asString = String(value).trim()
    if (asString === '') continue
    search.set(key, asString)
  }

  const query = search.toString()
  return query === '' ? '' : `?${query}`
}

/**
 * Build a PATCH body containing ONLY the fields that actually changed.
 *
 * THREE REASONS, in increasing order of how much they will cost you:
 *
 * 1. It is what PATCH means. The backend reads it with
 *    `model_dump(exclude_unset=True)` — the keys the client actually sent —
 *    so an absent key means "leave it alone" and an explicit null means
 *    "clear it". Sending everything makes those two indistinguishable.
 *
 * 2. `ServiceUpdate` sets `extra="forbid"` and contains neither `slug` nor
 *    `status`. Posting the form's full contents back is therefore a 422, not
 *    a harmless no-op — the slug is what alerts and scripts call it, and
 *    status is a state transition with its own endpoint and its own rules.
 *
 * 3. LOST UPDATES. Sending every field means sending values you last read
 *    thirty seconds ago, silently overwriting a colleague's edit to a field
 *    you never touched. A diff can only clobber what you actually changed.
 */
export function buildServicePatch(
  original: Service,
  edited: ServiceUpdate,
): ServiceUpdate {
  const patch: Record<string, unknown> = {}
  const before = original as unknown as Record<string, unknown>
  const after = edited as unknown as Record<string, unknown>

  for (const key of Object.keys(after)) {
    // Normalise "" to null on BOTH sides before comparing. An emptied text
    // input yields "" while the server stores null, so a strict comparison
    // would report a change on every save and send fields nobody touched —
    // quietly turning a diff back into a full overwrite.
    const next = after[key] === '' ? null : after[key]
    const current = before[key] === '' ? null : before[key]

    if (next !== current) {
      patch[key] = next
    }
  }

  return patch as ServiceUpdate
}

export function listServices(params: ServiceListParams): Promise<ServicePage> {
  return api.get<ServicePage>(`/services${buildServiceListQuery(params)}`)
}

export function getService(id: number): Promise<Service> {
  return api.get<Service>(`/services/${id}`)
}

export function createService(body: ServiceCreate): Promise<Service> {
  return api.post<Service>('/services', body)
}

export function updateService(id: number, body: ServiceUpdate): Promise<Service> {
  return api.patch<Service>(`/services/${id}`, body)
}

/**
 * Status is its own endpoint, not a field in the PATCH above.
 *
 * Changing status is a TRANSITION with rules attached: a service with a
 * critical incident is not healthy, whatever anyone clicks. Folding it into
 * the generic update would mean re-checking all of that on a request that might
 * only be fixing a typo in `notes`.
 */
export function changeServiceStatus(
  id: number,
  status: ServiceStatus,
  reason?: string,
): Promise<Service> {
  return api.patch<Service>(`/services/${id}/status`, { status, reason: reason || null })
}

export function deleteService(id: number): Promise<void> {
  return api.delete<void>(`/services/${id}`)
}
