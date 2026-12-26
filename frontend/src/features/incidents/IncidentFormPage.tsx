/**
 * Open an incident.
 *
 * SHORT ON PURPOSE. Three things are required: which service, what is wrong,
 * and how bad it is. Everything else can wait until the problem is over, and a
 * form that asks for more gets skipped in favour of a chat message that nobody
 * will find again.
 */

import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'

import { describeError, ErrorState, Spinner } from '../../components/Feedback'
import { useServices } from '../services/queries'
import { useOpenIncident } from './queries'
import {
  MAX_DETAILS_LENGTH,
  MAX_TITLE_LENGTH,
  MIN_TITLE_LENGTH,
  type IncidentSeverity,
} from './types'

const SEVERITY: Record<IncidentSeverity, { label: string; meaning: string }> = {
  critical: { label: 'Critical', meaning: 'It is not working. Marks the service as down.' },
  warning: { label: 'Warning', meaning: 'It still works, but something is wrong.' },
}

const field =
  'mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none'

export default function IncidentFormPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const open = useOpenIncident()

  // The same query as the Ask page, so it is usually in the cache already.
  const services = useServices({ limit: 100, sort_by: 'slug', sort_order: 'asc' })

  const [serviceId, setServiceId] = useState(searchParams.get('service') ?? '')
  const [title, setTitle] = useState('')
  const [severity, setSeverity] = useState<IncidentSeverity | null>(null)
  const [description, setDescription] = useState('')
  const [startedAt, setStartedAt] = useState('')

  if (services.isLoading) return <Spinner label="Loading services" />
  if (!services.data) {
    return <ErrorState error={services.error} onRetry={() => void services.refetch()} />
  }

  // What has been switched off cannot break, and the server says so as well.
  const choices = services.data.items.filter((service) => service.status !== 'retired')
  const isChosen = choices.some((service) => String(service.id) === serviceId)

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (severity === null) return   // `required` stops this in a browser

    open.mutate(
      {
        serviceId: Number(serviceId),
        body: {
          title: title.trim(),
          severity,
          description: description.trim() || null,
          // A datetime-local value has NO time zone. new Date() reads it as
          // this computer's local time, and toISOString turns that into UTC.
          // Sent as it is, the server would refuse it rather than guess.
          opened_at: startedAt === '' ? null : new Date(startedAt).toISOString(),
        },
      },
      {
        // `replace`, so that Back goes to where they came from and not to a
        // form that is ready to open the same incident a second time.
        onSuccess: (incident) =>
          void navigate(`/incidents/${incident.id}`, { replace: true }),
      },
    )
  }

  return (
    <div className="max-w-2xl">
      <Link to="/" className="text-sm text-slate-500 hover:text-slate-900">
        ← Cancel
      </Link>
      <h1 className="mt-3 text-2xl font-semibold tracking-tight text-slate-900">
        Open an incident
      </h1>

      <form onSubmit={handleSubmit} className="mt-6 space-y-5">
        <div>
          <label htmlFor="service" className="block text-sm font-medium text-slate-700">
            Which service?
          </label>
          <select
            id="service"
            required
            value={isChosen ? serviceId : ''}
            onChange={(e) => setServiceId(e.target.value)}
            className={field}
          >
            <option value="">Choose one</option>
            {choices.map((service) => (
              <option key={service.id} value={service.id}>
                {service.name} ({service.slug})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="title" className="block text-sm font-medium text-slate-700">
            What is wrong?
          </label>
          <input
            id="title"
            required
            minLength={MIN_TITLE_LENGTH}
            maxLength={MAX_TITLE_LENGTH}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Checkout returns 502 for every order"
            className={field}
          />
        </div>

        <fieldset>
          <legend className="text-sm font-medium text-slate-700">How bad is it?</legend>
          {/* RADIOS, AND NOTHING CHOSEN FOR YOU. This answer decides whether
              everyone sees the service as down, so both choices and what they
              do are visible, and one of them has to be picked on purpose. */}
          <div className="mt-1 grid gap-2 sm:grid-cols-2">
            {(Object.keys(SEVERITY) as IncidentSeverity[]).map((option) => (
              <label
                key={option}
                className={`flex cursor-pointer items-start gap-3 rounded border bg-white px-3 py-2 text-sm ${
                  severity === option ? 'border-slate-900' : 'border-slate-300'
                }`}
              >
                <input
                  type="radio"
                  name="severity"
                  required
                  value={option}
                  checked={severity === option}
                  onChange={() => setSeverity(option)}
                  className="mt-1"
                />
                <span>
                  <span className="font-medium text-slate-900">
                    {SEVERITY[option].label}
                  </span>
                  <span className="block text-slate-500">{SEVERITY[option].meaning}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        <div>
          <label htmlFor="description" className="block text-sm font-medium text-slate-700">
            What have you seen so far?{' '}
            <span className="font-normal text-slate-500">(optional)</span>
          </label>
          <textarea
            id="description"
            rows={4}
            maxLength={MAX_DETAILS_LENGTH}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Error messages, what changed recently, who reported it"
            className={field}
          />
        </div>

        <div>
          <label htmlFor="opened_at" className="block text-sm font-medium text-slate-700">
            When did it start?{' '}
            <span className="font-normal text-slate-500">(optional, now if left empty)</span>
          </label>
          <input
            id="opened_at"
            type="datetime-local"
            value={startedAt}
            onChange={(e) => setStartedAt(e.target.value)}
            className="mt-1 rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          />
        </div>

        {open.isError && (
          <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-700">
            {describeError(open.error).message}
          </p>
        )}

        <button
          type="submit"
          disabled={open.isPending}
          className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          {open.isPending ? 'Opening…' : 'Open incident'}
        </button>
      </form>
    </div>
  )
}
