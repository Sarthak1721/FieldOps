/**
 * Types mirroring the backend's asset schemas.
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

export const ASSET_TYPES = [
  'pump',
  'compressor',
  'valve',
  'motor',
  'heat_exchanger',
  'turbine',
] as const
export type AssetType = (typeof ASSET_TYPES)[number]

export const ASSET_STATUSES = [
  'operational',
  'under_maintenance',
  'decommissioned',
] as const
export type AssetStatus = (typeof ASSET_STATUSES)[number]

export const ASSET_CRITICALITIES = ['low', 'medium', 'high', 'critical'] as const
export type AssetCriticality = (typeof ASSET_CRITICALITIES)[number]

/**
 * Sortable columns. NOT every column — the backend rejects anything outside
 * this list with a 422, because a sort key is an SQL IDENTIFIER and cannot be
 * parameterised. Mirroring the allowlist here means the UI cannot even offer
 * an option the server will refuse.
 */
export const ASSET_SORT_FIELDS = [
  'tag',
  'name',
  'status',
  'criticality',
  'installed_on',
  'created_at',
  'updated_at',
] as const
export type AssetSortField = (typeof ASSET_SORT_FIELDS)[number]

export type SortOrder = 'asc' | 'desc'

/** What the API returns. Dates arrive as ISO strings, not Date objects. */
export interface Asset {
  id: number
  tag: string
  name: string
  asset_type: AssetType
  status: AssetStatus
  criticality: AssetCriticality
  location: string
  manufacturer: string | null
  model_number: string | null
  serial_number: string | null
  installed_on: string | null
  notes: string | null
  created_at: string
  updated_at: string
}

/**
 * A page, not a bare array. The backend wraps collections deliberately —
 * there is nowhere to put `total` in an array, and nowhere to add a cursor
 * later without a breaking change.
 */
export interface AssetPage {
  items: Asset[]
  total: number
  limit: number
  offset: number
}

/** Body of POST /assets. `tag` is settable ONCE, at creation. */
export interface AssetCreate {
  tag: string
  name: string
  asset_type: AssetType
  location: string
  manufacturer?: string | null
  model_number?: string | null
  serial_number?: string | null
  installed_on?: string | null
  criticality?: AssetCriticality
  notes?: string | null
}

/**
 * Body of PATCH /assets/{id}. Every field optional, and `tag` and `status`
 * are ABSENT — not forgotten.
 *
 * The backend schema sets `extra="forbid"`, so sending the whole asset object
 * back is a 422, not a harmless no-op: `tag` is physical identity and `status`
 * is a state transition with its own endpoint. That constraint is why the
 * edit form sends a DIFF rather than the form's contents. See buildAssetPatch.
 */
export interface AssetUpdate {
  name?: string
  asset_type?: AssetType
  location?: string
  manufacturer?: string | null
  model_number?: string | null
  serial_number?: string | null
  installed_on?: string | null
  criticality?: AssetCriticality
  notes?: string | null
}

/** Everything that describes one view of the list. */
export interface AssetListParams {
  search?: string
  status?: AssetStatus
  asset_type?: AssetType
  sort_by?: AssetSortField
  sort_order?: SortOrder
  limit?: number
  offset?: number
}

/** Matches the backend's PaginationParams default and its `le=100` ceiling. */
export const PAGE_SIZE = 20

const LABELS: Record<string, string> = {
  heat_exchanger: 'Heat exchanger',
  under_maintenance: 'Under maintenance',
  needs_attention: 'Needs attention',
}

/**
 * `under_maintenance` -> `Under maintenance`.
 *
 * The wire format is snake_case because that is what the database stores and
 * what the API contract says. Presentation is a separate concern, and doing
 * this conversion in ONE place stops half the UI saying "heat_exchanger".
 */
export function humanise(value: string): string {
  return LABELS[value] ?? value.charAt(0).toUpperCase() + value.slice(1)
}
