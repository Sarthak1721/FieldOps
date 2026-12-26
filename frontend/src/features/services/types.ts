/**
 * Types mirroring the backend's service schemas.
 *
 * WHY THESE ARE HAND-WRITTEN AND NOT GENERATED
 *
 * FastAPI publishes an OpenAPI document, and generating a client from it is
 * the right answer once the API stops moving. Hand-writing them now is a
 * deliberate trade: the types stay small enough to read, and every mismatch
 * with the server shows up as a typecheck failure in a file we own rather
 * than in generated code nobody looks at. Phase 8 revisits it.
 *
 * WHY `as const` OBJECTS AND NOT `enum`
 *
 * A TypeScript `enum` emits a runtime object AND a type, which fights
 * `isolatedModules` and cannot be tree-shaken. A frozen object plus a derived
 * union gives the same safety, erases cleanly, and — the part that matters
 * here — lets us iterate the values to build a <select>, which a bare union
 * type cannot do.
 */

export const SERVICE_TYPES = [
  'website',
  'api',
  'database',
  'queue',
  'cache',
  'server',
] as const
export type ServiceType = (typeof SERVICE_TYPES)[number]

export const SERVICE_STATUSES = ['healthy', 'down', 'retired'] as const
export type ServiceStatus = (typeof SERVICE_STATUSES)[number]

export const SERVICE_CRITICALITIES = ['low', 'medium', 'high', 'critical'] as const
export type ServiceCriticality = (typeof SERVICE_CRITICALITIES)[number]

/**
 * Sortable columns. NOT every column — the backend rejects anything outside
 * this list with a 422, because a sort key is an SQL IDENTIFIER and cannot be
 * parameterised. Mirroring the allowlist here means the UI cannot even offer
 * an option the server will refuse.
 */
export const SERVICE_SORT_FIELDS = [
  'slug',
  'name',
  'status',
  'criticality',
  'team',
  'created_at',
  'updated_at',
] as const
export type ServiceSortField = (typeof SERVICE_SORT_FIELDS)[number]

export type SortOrder = 'asc' | 'desc'

/** What the API returns. Dates arrive as ISO strings, not Date objects. */
export interface Service {
  id: number
  /** The short name, like `checkout-api`. What alerts and scripts call it. */
  slug: string
  name: string
  service_type: ServiceType
  status: ServiceStatus
  criticality: ServiceCriticality
  team: string
  url: string | null
  notes: string | null
  created_at: string
  updated_at: string
}

/** A row in the list, with the one extra number that matters there. */
export interface ServiceListItem extends Service {
  unresolved_incidents: number
}

/**
 * A page, not a bare array. The backend wraps collections deliberately —
 * there is nowhere to put `total` in an array, and nowhere to add a cursor
 * later without a breaking change.
 */
export interface ServicePage {
  items: ServiceListItem[]
  total: number
  limit: number
  offset: number
}

/** Body of POST /services. `slug` is settable ONCE, at creation. */
export interface ServiceCreate {
  slug: string
  name: string
  service_type: ServiceType
  team: string
  url?: string | null
  criticality?: ServiceCriticality
  notes?: string | null
}

/**
 * Body of PATCH /services/{id}. Every field optional, and `slug` and `status`
 * are ABSENT — not forgotten.
 *
 * The backend schema sets `extra="forbid"`, so sending the whole service object
 * back is a 422, not a harmless no-op: `slug` is what everything else calls it
 * and `status` is a state transition with its own endpoint. That constraint is
 * why the edit form sends a DIFF rather than the form's contents. See
 * buildServicePatch.
 */
export interface ServiceUpdate {
  name?: string
  service_type?: ServiceType
  team?: string
  url?: string | null
  criticality?: ServiceCriticality
  notes?: string | null
}

/** Everything that describes one view of the list. */
export interface ServiceListParams {
  search?: string
  status?: ServiceStatus
  service_type?: ServiceType
  sort_by?: ServiceSortField
  sort_order?: SortOrder
  limit?: number
  offset?: number
}

/** Matches the backend's PaginationParams default and its `le=100` ceiling. */
export const PAGE_SIZE = 20

const LABELS: Record<string, string> = {
  api: 'API',
  // What the columns are called here is not what they are called to a reader.
  slug: 'Short name',
  criticality: 'Importance',
  created_at: 'Date added',
  updated_at: 'Last change',
}

/**
 * `healthy` -> `Healthy`, `api` -> `API`, `created_at` -> `Date added`.
 *
 * The wire format is lowercase because that is what the database stores and
 * what the API contract says. Presentation is a separate concern, and doing
 * this conversion in ONE place stops half the screens saying "Api".
 */
export function humanise(value: string): string {
  return LABELS[value] ?? value.charAt(0).toUpperCase() + value.slice(1)
}
