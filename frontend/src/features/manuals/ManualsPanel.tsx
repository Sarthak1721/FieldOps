/**
 * Upload manuals for an asset and watch them become searchable.
 *
 * SUPERVISORS AND ADMINS ONLY, and the reason is worth stating: manuals are
 * the evidence base every future answer is grounded in. Anyone who can upload
 * one can influence what the system tells every technician — a higher bar
 * than logging an inspection, which only records what someone saw.
 */

import { useRef, useState, type FormEvent } from 'react'

import {
  describeError,
  EmptyState,
  ErrorState,
  Spinner,
} from '../../components/Feedback'
import { formatBytes, validateUploadFile } from './api'
import { useManuals, useUploadManual } from './queries'
import { MAX_UPLOAD_BYTES, type Manual, type ManualStatus } from './types'

const STATUS_TEXT: Record<ManualStatus, string> = {
  pending: 'Queued',
  processing: 'Indexing…',
  ready: 'Searchable',
  failed: 'Failed',
}

const STATUS_CLASS: Record<ManualStatus, string> = {
  pending: 'bg-slate-100 text-slate-700 ring-slate-500/20',
  processing: 'bg-amber-50 text-amber-800 ring-amber-600/20',
  ready: 'bg-emerald-50 text-emerald-800 ring-emerald-600/20',
  failed: 'bg-red-50 text-red-800 ring-red-600/20',
}

export function ManualsPanel({ assetId, canUpload }: { assetId: number; canUpload: boolean }) {
  const manuals = useManuals(assetId)
  const upload = useUploadManual(assetId)

  const fileInput = useRef<HTMLInputElement>(null)
  const [title, setTitle] = useState('')
  const [error, setError] = useState<string | null>(null)

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)

    const file = fileInput.current?.files?.[0]
    if (!file) {
      setError('Choose a PDF first.')
      return
    }

    // Client-side check first, so a 40MB file fails in a millisecond rather
    // than after four minutes of someone's site connection. The server still
    // enforces it while streaming — this is a courtesy, not a control.
    const problem = validateUploadFile(file)
    if (problem) {
      setError(problem)
      return
    }

    try {
      await upload.mutateAsync({ file, title })
      setTitle('')
      if (fileInput.current) fileInput.current.value = ''
    } catch (err) {
      setError(describeError(err).message)
    }
  }

  return (
    <section className="mt-8">
      <h2 className="text-sm font-semibold text-slate-900">Manuals</h2>
      <p className="mt-1 text-xs text-slate-500">
        Indexed manuals are what the Ask page answers from.
      </p>

      {canUpload && (
        <form
          onSubmit={handleSubmit}
          className="mt-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <label htmlFor="manual-file" className="block text-xs font-medium text-slate-600">
            PDF <span className="text-red-600">*</span>
          </label>
          <input
            id="manual-file"
            ref={fileInput}
            type="file"
            // A hint to the file picker, nothing more. It filters the dialog;
            // it does not stop anyone selecting "All files", and it certainly
            // does not verify content.
            accept="application/pdf,.pdf"
            className="mt-1 block w-full text-sm text-slate-600 file:mr-3 file:rounded file:border-0 file:bg-slate-900 file:px-3 file:py-2 file:text-sm file:font-medium file:text-white hover:file:bg-slate-800"
          />
          <p className="mt-1 text-xs text-slate-500">
            Up to {formatBytes(MAX_UPLOAD_BYTES)}.
          </p>

          <label htmlFor="manual-title" className="mt-3 block text-xs font-medium text-slate-600">
            Title <span className="font-normal text-slate-400">(optional)</span>
          </label>
          <input
            id="manual-title"
            maxLength={300}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Defaults to the filename"
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          />

          {error && (
            <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={upload.isPending}
            className="mt-3 rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {upload.isPending ? 'Uploading…' : 'Upload manual'}
          </button>
        </form>
      )}

      <div className="mt-4">
        {manuals.isLoading && <Spinner label="Loading manuals" />}
        {manuals.isError && (
          <ErrorState error={manuals.error} onRetry={() => void manuals.refetch()} />
        )}

        {manuals.data && manuals.data.length === 0 && (
          <EmptyState
            title="No manuals uploaded"
            hint={
              canUpload
                ? 'Upload a PDF to make it searchable.'
                : 'A supervisor needs to upload one.'
            }
          />
        )}

        {manuals.data && manuals.data.length > 0 && (
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
            {manuals.data.map((manual) => (
              <ManualRow key={manual.id} manual={manual} />
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

function ManualRow({ manual }: { manual: Manual }) {
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span
          className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_CLASS[manual.status]}`}
        >
          {STATUS_TEXT[manual.status]}
        </span>
        <span className="font-medium text-slate-800">{manual.title}</span>
        <span className="text-slate-500">{formatBytes(manual.byte_size)}</span>
        {manual.page_count !== null && (
          <span className="text-slate-500">{manual.page_count} pages</span>
        )}
      </div>

      {/* THE FAILURE MESSAGE IS SHOWN, not swallowed. A manual that silently
          sits at "failed" with no explanation is the worst outcome: the
          uploader assumes it worked, technicians get "not in the manuals" for
          questions the manual answers, and nobody connects the two. */}
      {manual.status === 'failed' && manual.error_message && (
        <p className="mt-1 text-xs text-red-700">{manual.error_message}</p>
      )}

      {/* Two different waits. "Queued" can also mean that the worker is not
          running, and then no amount of patience helps, so it says what it is
          waiting FOR. */}
      {manual.status === 'pending' && (
        <p className="mt-1 text-xs text-slate-500">
          Waiting for the indexing worker to pick it up.
        </p>
      )}
      {manual.status === 'processing' && (
        <p className="mt-1 text-xs text-slate-500">
          Not searchable yet — parsing and embedding a long PDF takes a while.
        </p>
      )}
    </li>
  )
}
