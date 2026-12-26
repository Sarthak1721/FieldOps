/**
 * Upload guides for a service and watch them become searchable.
 *
 * LEADS AND ADMINS ONLY, and the reason is worth stating: guides are the
 * evidence base every future answer is grounded in. Anyone who can upload one
 * can influence what the system tells every engineer — a higher bar than
 * opening an incident, which only records what somebody saw.
 */

import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'

import {
  describeError,
  EmptyState,
  ErrorState,
  Spinner,
} from '../../components/Feedback'
import { formatBytes, guideLink, validateUploadFile } from './api'
import { useGuides, useUploadGuide } from './queries'
import {
  MAX_UPLOAD_BYTES,
  UPLOAD_EXTENSIONS,
  type Guide,
  type GuideStatus,
} from './types'

const STATUS_TEXT: Record<GuideStatus, string> = {
  pending: 'Queued',
  processing: 'Indexing…',
  ready: 'Searchable',
  failed: 'Failed',
}

const STATUS_CLASS: Record<GuideStatus, string> = {
  pending: 'bg-slate-100 text-slate-700 ring-slate-500/20',
  processing: 'bg-amber-50 text-amber-800 ring-amber-600/20',
  ready: 'bg-emerald-50 text-emerald-800 ring-emerald-600/20',
  failed: 'bg-red-50 text-red-800 ring-red-600/20',
}

export function GuidesPanel({ serviceId, canUpload }: { serviceId: number; canUpload: boolean }) {
  const guides = useGuides(serviceId)
  const upload = useUploadGuide(serviceId)

  const fileInput = useRef<HTMLInputElement>(null)
  const [title, setTitle] = useState('')
  const [error, setError] = useState<string | null>(null)

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)

    const file = fileInput.current?.files?.[0]
    if (!file) {
      setError('Choose a file first.')
      return
    }

    // Client-side check first, so a 40MB file fails in a millisecond rather
    // than after four minutes on hotel wifi. The server still enforces it
    // while streaming — this is a courtesy, not a control.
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
      <h2 className="text-base font-semibold text-slate-900">Guides</h2>
      <p className="mt-1 text-sm text-slate-500">
        How to fix this service when it breaks. The Ask page answers from these.
      </p>

      {canUpload && (
        <form
          onSubmit={handleSubmit}
          className="mt-3 rounded-lg border border-slate-200 bg-white p-4"
        >
          <label htmlFor="guide-file" className="block text-xs font-medium text-slate-600">
            PDF or Markdown file <span className="text-red-600">*</span>
          </label>
          <input
            id="guide-file"
            ref={fileInput}
            type="file"
            // A hint to the file picker, nothing more. It filters the dialog;
            // it does not stop anyone selecting "All files", and it certainly
            // does not verify content.
            accept={UPLOAD_EXTENSIONS.join(',')}
            className="mt-1 block w-full text-sm text-slate-600 file:mr-3 file:rounded file:border-0 file:bg-slate-900 file:px-3 file:py-2 file:text-sm file:font-medium file:text-white hover:file:bg-slate-800"
          />
          <p className="mt-1 text-xs text-slate-500">
            Up to {formatBytes(MAX_UPLOAD_BYTES)}. A Markdown file is searched section by
            section, so give it headings.
          </p>

          <label htmlFor="guide-title" className="mt-3 block text-xs font-medium text-slate-600">
            Title <span className="font-normal text-slate-500">(optional)</span>
          </label>
          <input
            id="guide-title"
            maxLength={300}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Defaults to the filename"
            className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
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
            {upload.isPending ? 'Uploading…' : 'Upload guide'}
          </button>
        </form>
      )}

      <div className="mt-4">
        {guides.isLoading && <Spinner label="Loading guides" />}
        {guides.isError && (
          <ErrorState error={guides.error} onRetry={() => void guides.refetch()} />
        )}

        {guides.data && guides.data.length === 0 && (
          <EmptyState
            title="No guides yet"
            hint={
              canUpload
                ? 'Upload one, and questions can be answered from it.'
                : 'A lead needs to upload one.'
            }
          />
        )}

        {guides.data && guides.data.length > 0 && (
          <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
            {guides.data.map((guide) => (
              <GuideRow key={guide.id} guide={guide} />
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

function GuideRow({ guide }: { guide: Guide }) {
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <span
          className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_CLASS[guide.status]}`}
        >
          {STATUS_TEXT[guide.status]}
        </span>
        <Link
          to={guideLink(guide.id)}
          className="min-w-0 font-medium break-words text-slate-800 underline underline-offset-2 hover:text-slate-950"
        >
          {guide.title}
        </Link>
        <span className="text-slate-500">{formatBytes(guide.byte_size)}</span>
        {guide.page_count !== null && (
          <span className="text-slate-500">{guide.page_count} pages</span>
        )}
      </div>

      {/* THE FAILURE MESSAGE IS SHOWN, not swallowed. A guide that silently
          sits at "failed" with no explanation is the worst outcome: the
          uploader assumes it worked, engineers get "not in the guides" for
          questions the guide answers, and nobody connects the two. */}
      {guide.status === 'failed' && guide.error_message && (
        <p className="mt-1 text-xs text-red-700">{guide.error_message}</p>
      )}

      {/* Two different waits. "Queued" can also mean that the worker is not
          running, and then no amount of patience helps, so it says what it is
          waiting FOR. */}
      {guide.status === 'pending' && (
        <p className="mt-1 text-xs text-slate-500">
          Waiting for the indexing worker to pick it up.
        </p>
      )}
      {guide.status === 'processing' && (
        <p className="mt-1 text-xs text-slate-500">
          Not searchable yet — a long guide takes a while.
        </p>
      )}
    </li>
  )
}
