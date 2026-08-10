/** Types mirroring the backend's manual schemas. */

/**
 * The ingestion state machine.
 *
 * `pending` and `processing` are the reason the upload endpoint returns 202
 * ACCEPTED rather than 201 CREATED: the row exists, but parsing and embedding
 * a 200-page PDF takes tens of seconds and the manual is not searchable until
 * it is done. 201 would promise a resource that is ready. This field is the
 * client's only way to know when to stop waiting.
 */
export const MANUAL_STATUSES = ['pending', 'processing', 'ready', 'failed'] as const
export type ManualStatus = (typeof MANUAL_STATUSES)[number]

/** States from which nothing further will happen without another upload. */
export const TERMINAL_STATUSES: readonly ManualStatus[] = ['ready', 'failed']

export function isTerminal(status: ManualStatus): boolean {
  return TERMINAL_STATUSES.includes(status)
}

/**
 * `stored_filename` and `content_hash` are absent, deliberately, on the
 * server side. One is a filesystem path component and the other a
 * deduplication key — neither is the client's business, and exposing a stored
 * path invites someone to try fetching it directly.
 */
export interface Manual {
  id: number
  asset_id: number
  title: string
  original_filename: string
  byte_size: number
  page_count: number | null
  status: ManualStatus
  error_message: string | null
  created_at: string
}

/** Must match MAX_UPLOAD_BYTES in the backend's settings. */
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024
