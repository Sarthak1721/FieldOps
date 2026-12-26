/**
 * Ask a question, get an answer grounded in the uploaded guides.
 *
 * THE MOST IMPORTANT RENDERING DECISION IN THIS PROJECT IS ON THIS PAGE.
 *
 * `grounded: false` arrives as a 200 with an answer field, and it means the
 * system declined: nothing relevant enough was found, or the generated answer
 * cited no page and was withheld. Render that identically to a real answer
 * and every safeguard behind it is wasted at the last inch: the backend
 * refused to guess, and the UI presented the refusal as though it had not.
 *
 * It also must not look like a FAILURE. Nothing went wrong. "The guides do
 * not cover this" is a correct, useful answer, and an engineer needs to be
 * able to act on it — by uploading the right guide, or by asking someone.
 *
 * THE THIRD POSSIBILITY is that there is no AI to ask. Then the page shows the
 * parts of the guides that fit the question, and says that this is what it is
 * doing. See `useAsk`.
 */

import { useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'

import { describeError, Spinner } from '../../components/Feedback'
import { guideLink } from '../guides/api'
import { GuideText } from '../guides/GuideText'
import type { SearchResult } from '../guides/types'
import { useServices } from '../services/queries'
import { useAsk } from './queries'
import { splitAnswer } from './answerSegments'
import {
  MAX_QUESTION_LENGTH,
  MIN_QUESTION_LENGTH,
  type AskResponse,
} from './types'

export default function AskPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const ask = useAsk()

  // An incident links here with its problem as `?q=`. That only fills in the
  // box. NOTHING IS SENT until somebody presses Ask: every question costs money
  // and counts towards a daily limit, and following a link should do neither.
  const [question, setQuestion] = useState(() =>
    (searchParams.get('q') ?? '').slice(0, MAX_QUESTION_LENGTH),
  )
  const [error, setError] = useState<string | null>(null)

  // The service filter lives in the URL so a narrowed Ask page is shareable in
  // the same way the service list is. It is also linkable from a service page.
  const serviceParam = Number(searchParams.get('service') ?? '')
  const serviceId = Number.isFinite(serviceParam) && serviceParam > 0 ? serviceParam : null

  // A big page of services purely to populate the selector. Fine at this scale;
  // it becomes a typeahead the moment a customer has more than a hundred.
  const services = useServices({ limit: 100, sort_by: 'slug', sort_order: 'asc' })

  const tooShort = question.trim().length < MIN_QUESTION_LENGTH

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)

    try {
      await ask.mutateAsync({ question: question.trim(), service_id: serviceId })
    } catch (err) {
      setError(describeError(err).message)
    }
  }

  return (
    <div className="max-w-3xl">
      <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
        Ask the guides
      </h1>
      <p className="mt-1 text-sm text-slate-500">
        Every answer comes from your team&rsquo;s guides and shows you where. If they do not
        cover it, you are told so.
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
          placeholder="Why does checkout return 502 after a deploy?"
          className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
        />

        <label
          htmlFor="service"
          className="mt-3 block text-xs font-medium text-slate-600"
        >
          Which service?
        </label>
        <div className="mt-1 flex flex-wrap gap-3">
          <select
            id="service"
            value={serviceId ?? ''}
            onChange={(e) =>
              setSearchParams((previous) => {
                const next = new URLSearchParams(previous)
                if (e.target.value === '') next.delete('service')
                else next.set('service', e.target.value)
                return next
              })
            }
            aria-describedby="service-hint"
            className="max-w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          >
            <option value="">All services</option>
            {services.data?.items.map((service) => (
              <option key={service.id} value={service.id}>
                {service.name} ({service.slug})
              </option>
            ))}
          </select>

          <button
            type="submit"
            disabled={ask.isPending || tooShort}
            className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {ask.isPending ? 'Thinking…' : 'Ask'}
          </button>
        </div>
        {/* STRONGLY RECOMMENDED, and the reason is not performance. A narrower
            corpus retrieves better passages, and better passages are what make
            the answer correct. Searching every guide there is for a question
            about one database is how an answer ends up grounded in the guide
            for a different one. */}
        <p id="service-hint" className="mt-1 text-xs text-slate-500">
          Choosing one gives better answers.
        </p>
      </form>

      {error && (
        <p
          role="alert"
          className="mt-6 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
        >
          {error}
        </p>
      )}

      {ask.isPending && <Spinner label="Searching the guides" />}

      {ask.data?.kind === 'answer' && !ask.isPending && (
        <Answer response={ask.data.response} />
      )}
      {ask.data?.kind === 'guides' && !ask.isPending && (
        <GuidesOnly reason={ask.data.reason} results={ask.data.results} />
      )}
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
            ? 'Nothing in the guides was close enough to this question. Try another service, or ask a lead to upload the guide that covers it.'
            : `${response.retrieved_count} passage${
                response.retrieved_count === 1 ? ' was' : 's were'
              } read, but none could be cited in an answer.`}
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
            documents anyone with lead rights can upload — second-order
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
            {response.citations.length} of the {response.retrieved_count} passages that
            were read
          </span>
        )}
      </h2>

      <ol className="mt-2 space-y-3">
        {response.citations.map((citation) => (
          <Passage
            key={citation.number}
            number={citation.number}
            guideId={citation.guide_id}
            title={citation.guide_title}
            page={citation.page_number}
            section={citation.section}
            text={citation.excerpt}
            similarity={citation.similarity}
          />
        ))}
      </ol>

      {/* Cost, visible where it is incurred rather than only in a monthly
          invoice. A per-token feature whose cost is invisible at the point of
          use is one nobody can reason about until the bill arrives. */}
      <p className="mt-4 text-xs text-slate-500">
        Cost: {response.usage.input_tokens} tokens read, {response.usage.output_tokens}{' '}
        written
      </p>
    </div>
  )
}

/** No AI, but the guides are still there. */
function GuidesOnly({ reason, results }: { reason: string; results: SearchResult[] }) {
  return (
    <div className="mt-6">
      <div
        role="status"
        className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
      >
        <p className="font-semibold">No answer, but you can read the guides</p>
        <p className="mt-1">{reason}</p>
      </div>

      <h2 className="mt-6 text-sm font-semibold text-slate-900">
        {results.length === 0
          ? 'Nothing in the guides is close to this question'
          : 'What fits your question best'}
      </h2>
      <ol className="mt-2 space-y-3">
        {results.map((result) => (
          <Passage
            key={result.chunk_id}
            guideId={result.guide_id}
            title={result.guide_title}
            page={result.page_number}
            section={result.section}
            text={result.content}
            similarity={result.similarity}
          />
        ))}
      </ol>
    </div>
  )
}

/** A piece of a guide, with where it comes from. Numbered if an answer cites it. */
function Passage({
  number,
  guideId,
  title,
  page,
  section,
  text,
  similarity,
}: {
  number?: number
  guideId: number
  title: string
  page: number | null
  section: string | null
  text: string
  similarity: number | null
}) {
  return (
    <li
      id={number === undefined ? undefined : `citation-${number}`}
      className="rounded-lg border border-slate-200 bg-white p-3 target:ring-2 target:ring-slate-400"
    >
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
        {number !== undefined && (
          <span className="rounded bg-slate-900 px-1.5 py-0.5 text-xs font-medium text-white">
            {number}
          </span>
        )}
        {/* IN A NEW TAB. The answer lives on this page only, and getting it back
            means asking, and paying, again. */}
        <a
          href={guideLink(guideId, { section, page })}
          target="_blank"
          className="min-w-0 break-words font-medium text-slate-800 underline underline-offset-2 hover:text-slate-950"
        >
          {title}
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
        {/* WHERE IT IS WRITTEN IS THE FEATURE. "See page 42" is something an
            engineer can check before running a command; "somewhere in this
            guide" is a research project in the middle of an outage. A PDF has
            pages, a Markdown guide has sections. */}
        {page !== null && <span className="text-slate-500">page {page}</span>}
        {section !== null && <span className="text-slate-500">{section}</span>}
        {similarity !== null && (
          <span className="ml-auto text-xs text-slate-500">
            {(similarity * 100).toFixed(0)}% match
          </span>
        )}
      </div>
      <GuideText text={text} className="text-xs text-slate-600" />
    </li>
  )
}
