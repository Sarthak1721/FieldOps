/** Types mirroring the backend's guide schemas. */

/**
 * The ingestion state machine.
 *
 * `pending` and `processing` are the reason the upload endpoint returns 202
 * ACCEPTED rather than 201 CREATED: the row exists, but reading and embedding
 * a 200-page PDF takes tens of seconds and the guide is not searchable until
 * it is done. 201 would promise a resource that is ready. This field is the
 * client's only way to know when to stop waiting.
 */
export const GUIDE_STATUSES = ['pending', 'processing', 'ready', 'failed'] as const
export type GuideStatus = (typeof GUIDE_STATUSES)[number]

/** States from which nothing further will happen without another upload. */
export const TERMINAL_STATUSES: readonly GuideStatus[] = ['ready', 'failed']

export function isTerminal(status: GuideStatus): boolean {
  return TERMINAL_STATUSES.includes(status)
}

/**
 * `stored_filename` and `content_hash` are absent, deliberately, on the
 * server side. One is a filesystem path component and the other a
 * deduplication key — neither is the client's business, and exposing a stored
 * path invites someone to try fetching it directly.
 */
export interface Guide {
  id: number
  service_id: number
  title: string
  original_filename: string
  byte_size: number
  /** A PDF is read as a file, Markdown as text. */
  is_pdf: boolean
  /** Null for Markdown, which has no pages, and until a PDF has been read. */
  page_count: number | null
  status: GuideStatus
  error_message: string | null
  created_at: string
}

/** One section of a Markdown guide. */
export interface GuideSection {
  /** The same as `section` in a search result. Null above the first heading. */
  name: string | null
  text: string
}

/** One piece of a guide, as the search returns it. */
export interface SearchResult {
  chunk_id: number
  guide_id: number
  guide_title: string
  page_number: number | null
  section: string | null
  content: string
  similarity: number
}

export interface SearchResponse {
  query: string
  results: SearchResult[]
  total: number
}

/** Must match MAX_UPLOAD_BYTES in the backend's settings. */
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024

/** Must match recognise() in the backend's guide service. */
export const UPLOAD_EXTENSIONS = ['.pdf', '.md', '.markdown', '.txt'] as const
