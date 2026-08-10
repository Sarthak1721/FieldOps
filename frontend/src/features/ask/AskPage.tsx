/**
 * Ask a question, get an answer grounded in the uploaded manuals.
 *
 * THE MOST IMPORTANT RENDERING DECISION IN THIS PROJECT IS ON THIS PAGE.
 *
 * `grounded: false` arrives as a 200 with an answer field, and it means the
 * system found nothing relevant enough and declined — the model was never
 * called at all, so the text is a constant rather than a generation. Render
 * that identically to a real answer and every safeguard behind it is wasted
 * at the last inch: the backend refused to guess, and the UI presented the
 * refusal as though it had not.
 *
 * It also must not look like a FAILURE. Nothing went wrong. "The manuals do
 * not cover this" is a correct, useful answer, and a technician needs to be
 * able to act on it — by uploading the right manual, or by asking someone.
 */

import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'

import { describeError, Spinner } from '../../components/Feedback'
import { useAssets } from '../assets/queries'
import { useAsk } from './queries'
import { splitAnswer } from './answerSegments'
import {
  MAX_QUESTION_LENGTH,
  MIN_QUESTION_LENGTH,
  type AskResponse,
  type Citation,
} from './types'

export default function AskPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const ask = useAsk()

  const [question, setQuestion] = useState('')
  const [error, setError] = useState<string | null>(null)

  // The asset filter lives in the URL so a narrowed Ask page is shareable in
  // the same way the asset list is. It is also linkable from an asset page.
  const assetParam = Number(searchParams.get('asset') ?? '')
  const assetId = Number.isFinite(assetParam) && assetParam > 0 ? assetParam : null

  // A big page of assets purely to populate the selector. Fine at this scale;
  // it becomes a typeahead the moment a customer has more than a hundred.
  const assets = useAssets({ limit: 100, sort_by: 'tag', sort_order: 'asc' })

  const tooShort = question.trim().length < MIN_QUESTION_LENGTH

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)

    try {
      await ask.mutateAsync({ question: question.trim(), asset_id: assetId })
    } catch (err) {
      setError(describeError(err).message)
    }
  }

  return (
    <div className="max-w-3xl">
      <h1 className="text-xl font-semibold text-slate-900">Ask</h1>
      <p className="mt-1 text-sm text-slate-500">
        Answers come only from manuals uploaded against an asset. Nothing else.
      </p>

      <form onSubmit={handleSubmit} className="mt-6">
        <label htmlFor="question" className="block text-xs font-medium text-slate-600">
          Question
        </label>
        <textarea
          id="question"
          rows={3}
          maxLength={MAX_QUESTION_LENGTH}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Why would the bearing temperature be high on this pump?"
          className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
        />

        <div className="mt-3 flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="asset" className="block text-xs font-medium text-slate-600">
              Restrict to an asset
            </label>
            <select
              id="asset"
              value={assetId ?? ''}
              onChange={(e) =>
                setSearchParams((previous) => {
                  const next = new URLSearchParams(previous)
                  if (e.target.value === '') next.delete('asset')
                  else next.set('asset', e.target.value)
                  return next
                })
              }
              className="mt-1 rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
            >
              <option value="">All assets</option>
              {assets.data?.items.map((asset) => (
                <option key={asset.id} value={asset.id}>
                  {asset.tag} — {asset.name}
                </option>
              ))}
            </select>
            {/* STRONGLY RECOMMENDED, and the reason is not performance. A
                narrower corpus retrieves better passages, and better passages
                are what make the answer correct. Searching every manual in
                the plant for a question about one pump is how an answer ends
                up grounded in the wrong equipment's documentation. */}
            <p className="mt-1 text-xs text-slate-500">
              Narrower is better — it is what makes the answer correct.
            </p>
          </div>

          <button
            type="submit"
            disabled={ask.isPending || tooShort}
            className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {ask.isPending ? 'Thinking…' : 'Ask'}
          </button>
        </div>
      </form>

      {error && (
        <p
          role="alert"
          className="mt-6 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
        >
          {error}
        </p>
      )}

      {ask.isPending && <Spinner label="Searching the manuals" />}

      {ask.data && !ask.isPending && <Answer response={ask.data} />}
    </div>
  )
}

function Answer({ response }: { response: AskResponse }) {
  // A REFUSAL, RENDERED AS A REFUSAL. Not red — nothing failed. Not the same
  // as an answer — nothing was found.
  if (!response.grounded) {
    return (
      <div className="mt-6 rounded-lg border border-amber-200 bg-amber-50 px-4 py-4">
        <h2 className="text-sm font-semibold text-amber-900">No grounded answer</h2>
        <p className="mt-2 text-sm text-amber-900">{response.answer}</p>
        <p className="mt-3 text-xs text-amber-800">
          {response.retrieved_count === 0
            ? 'Nothing in the indexed manuals was close enough to this question. Upload the relevant manual, or narrow to the right asset.'
            : `${response.retrieved_count} passage${
                response.retrieved_count === 1 ? '' : 's'
              } were retrieved but none answered the question.`}
        </p>
      </div>
    )
  }

  const known = new Set(response.citations.map((citation) => citation.number))
  const segments = splitAnswer(response.answer, known)

  return (
    <div className="mt-6">
      <div className="rounded-lg border border-slate-200 bg-white px-4 py-4">
        {/* Rendered as TEXT. The answer is model output written over
            documents anyone with supervisor rights can upload — second-order
            prompt injection means it may contain anything. React escapes by
            default; the mistake to never make here is dangerouslySetInnerHTML
            because the output "looks like markdown". */}
        <p className="whitespace-pre-wrap text-sm leading-relaxed text-slate-800">
          {segments.map((segment, index) =>
            segment.kind === 'text' ? (
              <span key={index}>{segment.value}</span>
            ) : (
              <a
                key={index}
                href={`#citation-${segment.number}`}
                className="mx-0.5 rounded bg-slate-900 px-1.5 py-0.5 align-baseline text-xs font-medium text-white no-underline"
              >
                {segment.number}
              </a>
            ),
          )}
        </p>
      </div>

      <h2 className="mt-6 text-sm font-semibold text-slate-900">
        Sources
        {response.retrieved_count > response.citations.length && (
          // Worth surfacing: a large gap means the model ignored most of what
          // it was given, which is a signal about the question or the corpus.
          <span className="ml-2 font-normal text-slate-500">
            {response.citations.length} cited of {response.retrieved_count} retrieved
          </span>
        )}
      </h2>

      <ol className="mt-2 space-y-3">
        {response.citations.map((citation) => (
          <CitationCard key={citation.number} citation={citation} />
        ))}
      </ol>

      {/* Cost, visible where it is incurred rather than only in a monthly
          invoice. A per-token feature whose cost is invisible at the point of
          use is one nobody can reason about until the bill arrives. */}
      <p className="mt-4 text-xs text-slate-400">
        {response.usage.input_tokens} in · {response.usage.output_tokens} out
      </p>
    </div>
  )
}

function CitationCard({ citation }: { citation: Citation }) {
  return (
    <li
      id={`citation-${citation.number}`}
      className="rounded-lg border border-slate-200 bg-white p-3 target:ring-2 target:ring-slate-400"
    >
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="rounded bg-slate-900 px-1.5 py-0.5 text-xs font-medium text-white">
          {citation.number}
        </span>
        <span className="font-medium text-slate-800">{citation.manual_title}</span>
        {/* THE PAGE NUMBER IS THE FEATURE. "See page 42" is something a
            technician can walk over and verify; "somewhere in this manual" is
            a research project. In an industrial setting that difference is a
            safety property. */}
        {citation.page_number !== null && (
          <span className="text-slate-500">page {citation.page_number}</span>
        )}
        <span className="ml-auto text-xs text-slate-400">
          {(citation.similarity * 100).toFixed(0)}% match
        </span>
      </div>
      <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-slate-600">
        {citation.excerpt}
      </p>
    </li>
  )
}
