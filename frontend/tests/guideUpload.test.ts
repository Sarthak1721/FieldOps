/**
 * Tests for upload validation and byte formatting.
 *
 * The validation is a COURTESY, not a control — the server checks size while
 * streaming and verifies content rather than trusting a filename. These cases
 * are about not wasting four minutes of a site connection on a file that was
 * never going to be accepted.
 */

import { describe, expect, it } from 'vitest'

import { formatBytes, validateUploadFile } from '../src/features/guides/api'
import { withUploaded } from '../src/features/guides/queries'
import { MAX_UPLOAD_BYTES, type Guide } from '../src/features/guides/types'

/** A File of a given size without allocating the bytes. */
function fakeFile(name: string, size: number): File {
  const file = new File(['x'], name, { type: 'application/pdf' })
  Object.defineProperty(file, 'size', { value: size })
  return file
}

describe('validateUploadFile', () => {
  it('accepts a reasonable PDF', () => {
    expect(validateUploadFile(fakeFile('guide.pdf', 2_000_000))).toBeNull()
  })

  it('accepts an uppercase extension', () => {
    // Windows produces these constantly, and rejecting them would look like
    // a broken uploader rather than a rule.
    expect(validateUploadFile(fakeFile('GUIDE.PDF', 1_000))).toBeNull()
  })

  it.each(['runbook.md', 'RUNBOOK.MD', 'runbook.markdown', 'notes.txt'])(
    'accepts %s',
    (name) => {
      expect(validateUploadFile(fakeFile(name, 1_000))).toBeNull()
    },
  )

  it('rejects anything else and says what works', () => {
    const message = validateUploadFile(fakeFile('notes.docx', 1_000))

    expect(message).toMatch(/PDF/)
    expect(message).toMatch(/\.md/)
  })

  it('rejects an empty file', () => {
    // Usually a failed copy or a stalled sync. It would upload fine and fail
    // during parsing minutes later, with an error pointing at the parser.
    expect(validateUploadFile(fakeFile('guide.pdf', 0))).toMatch(/empty/i)
  })

  it('rejects a file over the limit and says how big it is', () => {
    const message = validateUploadFile(fakeFile('guide.pdf', 40 * 1024 * 1024))

    expect(message).toContain('40 MB')
    expect(message).toContain('20 MB')
  })

  it('does not produce a self-contradictory message one byte over', () => {
    // THE BUG NEITHER FUNCTION HAS. formatBytes is correct and the size check
    // is correct; composing them yielded "That file is 20 MB. The limit is
    // 20 MB." — a sentence that reads as a malfunction. Found by running it,
    // not by reading it, which is the only way this kind ever surfaces.
    const message = validateUploadFile(fakeFile('guide.pdf', MAX_UPLOAD_BYTES + 1))

    expect(message).toBe('That file is just over the 20 MB limit.')
  })

  it('accepts a file exactly at the limit', () => {
    // OFF-BY-ONE AT THE BOUNDARY. The backend rejects strictly ABOVE the
    // limit, so a client that rejected at exactly the limit would refuse a
    // file the server would have taken — and the disagreement would only ever
    // show up on one file, once.
    expect(validateUploadFile(fakeFile('guide.pdf', MAX_UPLOAD_BYTES))).toBeNull()
  })

  it('does not treat a .pdf inside the name as the extension', () => {
    // "report.pdf.exe" is the oldest filename trick there is. It matters
    // little here because the check is a courtesy and the server verifies
    // content — but a check that can be fooled by its own test case is not
    // worth having.
    expect(validateUploadFile(fakeFile('report.pdf.exe', 1_000))).toMatch(/PDF/)
  })
})

describe('withUploaded', () => {
  const guide = (id: number, status: Guide['status']): Guide => ({
    id,
    service_id: 1,
    title: `Guide ${id}`,
    original_filename: 'guide.pdf',
    byte_size: 1_000,
    is_pdf: true,
    page_count: null,
    status,
    error_message: null,
    created_at: '2026-08-10T00:00:00Z',
  })

  it('puts a new guide first', () => {
    const list = withUploaded([guide(1, 'ready')], guide(2, 'pending'))

    expect(list.map((m) => m.id)).toEqual([2, 1])
  })

  it('replaces a failed guide that is being retried', () => {
    // A retry comes back with the SAME id. Prepending it showed one guide as
    // both "Queued" and "Failed" until the next poll.
    const list = withUploaded(
      [guide(2, 'ready'), guide(1, 'failed')],
      guide(1, 'pending'),
    )

    expect(list.map((m) => [m.id, m.status])).toEqual([
      [1, 'pending'],
      [2, 'ready'],
    ])
  })

  it('starts a list when none is cached yet', () => {
    expect(withUploaded(undefined, guide(1, 'pending'))).toHaveLength(1)
  })
})

describe('formatBytes', () => {
  it('uses bytes below a kilobyte', () => {
    expect(formatBytes(512)).toBe('512 B')
  })

  it('uses one decimal below ten', () => {
    expect(formatBytes(1536)).toBe('1.5 KB')
  })

  it('drops the decimal above ten', () => {
    // "9.4 MB" is useful. "24.0 MB" is noise, and "9.4372 MB" is worse.
    expect(formatBytes(25 * 1024 * 1024)).toBe('25 MB')
  })

  it('matches the limit the backend enforces', () => {
    expect(formatBytes(MAX_UPLOAD_BYTES)).toBe('20 MB')
  })
})
