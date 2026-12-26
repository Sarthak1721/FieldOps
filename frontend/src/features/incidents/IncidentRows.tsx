/**
 * Incidents as a list, on the home page and on a service's own page.
 *
 * TIME COMES FIRST, because it decides what to do. The same outage is a
 * different problem after two minutes and after two hours. For an incident that
 * is over, the number that matters is how long it took.
 */

import { Link } from 'react-router'

import { SeverityBadge } from '../../components/Badge'
import { describeError } from '../../components/Feedback'
import { durationBetween, formatMoment, useNow } from '../../lib/time'
import { useAcknowledge } from './queries'
import type { Incident } from './types'

export function IncidentRows({
  incidents,
  showService = true,
}: {
  incidents: Incident[]
  /** Off on a service's own page, where every row would say the same thing. */
  showService?: boolean
}) {
  const now = useNow()

  return (
    <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
      {incidents.map((incident) => (
        <IncidentRow
          key={incident.id}
          incident={incident}
          now={now}
          showService={showService}
        />
      ))}
    </ul>
  )
}

const TIME_COLOUR = {
  critical: 'text-red-700',
  warning: 'text-amber-700',
} as const

function IncidentRow({
  incident,
  now,
  showService,
}: {
  incident: Incident
  now: number
  showService: boolean
}) {
  const acknowledge = useAcknowledge(incident.id)
  const isResolved = incident.status === 'resolved'

  return (
    <li className="flex flex-col gap-x-6 gap-y-2 px-4 py-4 sm:flex-row sm:items-start">
      <div className="shrink-0 sm:w-28">
        <p
          className={`text-lg leading-6 font-semibold tabular-nums ${
            isResolved ? 'text-slate-500' : TIME_COLOUR[incident.severity]
          }`}
        >
          {durationBetween(incident.opened_at, incident.resolved_at ?? now)}
        </p>
      </div>

      <div className="min-w-0 grow">
        <p className="font-medium break-words text-slate-900">
          <Link
            to={`/incidents/${incident.id}`}
            className="underline-offset-2 hover:underline"
          >
            {incident.title}
          </Link>
        </p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-600">
          <SeverityBadge value={incident.severity} />
          {showService && (
            <Link
              to={`/services/${incident.service.id}`}
              className="underline-offset-2 hover:text-slate-900 hover:underline"
            >
              {incident.service.name}
            </Link>
          )}
          <time dateTime={incident.opened_at} className="text-slate-500">
            {formatMoment(incident.opened_at)}
          </time>
        </div>
        {acknowledge.isError && (
          <p role="alert" className="mt-2 text-sm text-red-700">
            {describeError(acknowledge.error).message}
          </p>
        )}
      </div>

      <div className="shrink-0 text-sm sm:text-right">
        {incident.status === 'open' && (
          <button
            type="button"
            disabled={acknowledge.isPending}
            onClick={() => acknowledge.mutate()}
            // Twenty buttons that are all called "Acknowledge" are no help to
            // somebody who hears the page instead of seeing it.
            aria-label={`Acknowledge: ${incident.title}`}
            className="rounded border border-slate-300 px-3 py-1.5 font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
          >
            {acknowledge.isPending ? 'Acknowledging…' : 'Acknowledge'}
          </button>
        )}
        {incident.status === 'acknowledged' && (
          <p className="text-slate-600">{incident.acknowledged_by?.full_name} is on it</p>
        )}
        {/* What is left to do is one sentence, and this is the reminder. */}
        {incident.status === 'acknowledged' && incident.alert_stopped_at && (
          <p className="text-slate-500">The alert has stopped</p>
        )}
        {isResolved && (
          <p className="text-slate-500">
            {incident.resolved_by
              ? `Resolved by ${incident.resolved_by.full_name}`
              : 'Closed by itself'}
          </p>
        )}
      </div>
    </li>
  )
}
