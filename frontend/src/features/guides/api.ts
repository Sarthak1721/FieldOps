/**
 * Guide upload and listing, plus two pure functions worth testing.
 */

import { api, request } from '../../lib/apiClient'
import {
  MAX_UPLOAD_BYTES,
  UPLOAD_EXTENSIONS,
  type Guide,
  type GuideSection,
} from './types'

/**
 * Reject a file before spending twenty megabytes of someone's upstream on it.
 *
 * THIS IS A COURTESY, NOT A CONTROL — the same relationship route guards have
 * to `require_role`. The backend checks the size WHILE STREAMING, stopping 64KB
 * past the limit rather than after the whole body is resident, and it verifies
 * the content rather than trusting the name. Anyone can rename `payload.exe`
 * to `guide.pdf`, and anyone can skip this function entirely by using curl.
 *
 * It exists because an engineer on a slow connection should learn about a
 * 40MB file in a millisecond rather than after a four-minute upload that ends
 * in a 413. That is worth a function; it is not worth confusing with security.
 */
export function validateUploadFile(file: File): string | null {
  const name = file.name.toLowerCase()

  if (!UPLOAD_EXTENSIONS.some((extension) => name.endsWith(extension))) {
    return 'Only PDF and Markdown (.md) files can be uploaded.'
  }

  if (file.size === 0) {
    // A zero-byte file is usually a failed copy or a stalled sync. It would
    // upload fine and then fail during parsing, minutes later, with an error
    // that points at the parser rather than at the file.
    return 'That file is empty.'
  }

  if (file.size > MAX_UPLOAD_BYTES) {
    const size = formatBytes(file.size)
    const limit = formatBytes(MAX_UPLOAD_BYTES)

    // A BUG THAT ONLY APPEARS WHEN YOU RUN IT. Both functions are correct and
    // composing them is not: a file one byte over the limit formats to
    // exactly the same string as the limit, producing "That file is 20 MB.
    // The limit is 20 MB." — a sentence that contradicts itself and makes the
    // uploader look broken.
    //
    // The fix is the phrasing rather than more decimal places, because at
    // that size the exact number tells the user nothing they can act on.
    return size === limit
      ? `That file is just over the ${limit} limit.`
      : `That file is ${size}. The limit is ${limit}.`
  }

  return null
}

/** 1536 -> "1.5 KB". Binary units, because that is what the limit is in. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB']
  let value = bytes / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  // One decimal below 10, none above: "9.4 MB" is useful, "9.4372 MB" is not,
  // and "512.0 KB" is noise.
  const rounded = value < 10 ? value.toFixed(1) : Math.round(value).toString()
  return `${rounded} ${units[unit] ?? 'GB'}`
}

/**
 * Upload a guide. Returns 202 — accepted, not finished.
 *
 * NOTE WHAT IS *NOT* HERE: a Content-Type header. FormData sets its own
 * multipart type WITH a boundary parameter, and setting it manually omits the
 * boundary, leaving the server unable to parse a body it can see perfectly
 * well. The API client special-cases FormData for exactly this reason; the
 * failure is a 422 that looks like a validation bug and is a transport one.
 */
export function uploadGuide(
  serviceId: number,
  file: File,
  title?: string,
): Promise<Guide> {
  const body = new FormData()
  body.append('file', file)
  if (title && title.trim() !== '') {
    body.append('title', title.trim())
  }

  return request<Guide>(`/services/${serviceId}/guides`, { method: 'POST', body })
}

export function listGuides(serviceId: number): Promise<Guide[]> {
  return api.get<Guide[]>(`/services/${serviceId}/guides`)
}

export function getGuide(guideId: number): Promise<Guide> {
  return api.get<Guide>(`/guides/${guideId}`)
}

export function readGuide(guideId: number): Promise<GuideSection[]> {
  return api.get<GuideSection[]>(`/guides/${guideId}/text`)
}

/** What was uploaded. Not a plain link, because that would not be signed in. */
export function getGuideFile(guideId: number): Promise<Blob> {
  return api.getFile(`/guides/${guideId}/file`)
}

/** Where to read a guide, opened at the place that something was found in. */
export function guideLink(
  guideId: number,
  place: { section?: string | null; page?: number | null } = {},
): string {
  const params = new URLSearchParams()
  if (place.section) params.set('section', place.section)
  if (place.page) params.set('page', String(place.page))
  const query = params.toString()
  return query === '' ? `/guides/${guideId}` : `/guides/${guideId}?${query}`
}
