/** Types mirroring the backend's inspection schemas. */

export const INSPECTION_RESULTS = ['pass', 'needs_attention', 'fail'] as const
export type InspectionResult = (typeof INSPECTION_RESULTS)[number]

/**
 * Just enough about the inspector to render a row.
 *
 * The backend deliberately returns this rather than its full user schema —
 * no email, no role, no is_active. A technician reading inspection history
 * needs a name; everything else is personal data they have no reason to see.
 * Expose the minimum each context requires rather than reusing whatever
 * schema already exists.
 */
export interface InspectorSummary {
  id: number
  full_name: string
}

export interface Inspection {
  id: number
  asset_id: number
  result: InspectionResult
  findings: string | null
  performed_at: string
  created_at: string
  inspector: InspectorSummary
}

export interface InspectionPage {
  items: Inspection[]
  total: number
  limit: number
  offset: number
}

/**
 * Body of POST /assets/{id}/inspections.
 *
 * NOTE WHAT IS ABSENT: `asset_id` and `inspector_id`.
 *
 * The asset comes from the URL, because an inspection is a sub-resource. The
 * inspector comes from the ACCESS TOKEN — letting a client name the inspector
 * would let any technician file work under a colleague's name. Identity is
 * never taken from a request body when the server already knows it, and the
 * type enforces that by having nowhere to put it.
 */
export interface InspectionCreate {
  result: InspectionResult
  findings?: string | null
  /** ISO 8601. Omitted means "now" — supplied by clients syncing offline work. */
  performed_at?: string | null
}
