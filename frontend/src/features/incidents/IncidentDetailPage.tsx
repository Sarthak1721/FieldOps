/**
 * One incident, from "something is wrong" to "this is what fixed it".
 *
 * Two people use this page at different times. The first is fixing it now, and
 * needs the guides and the two buttons. The second reads it in three months,
 * when the same thing happens again, and needs the last paragraph.
 */

import { Fragment, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'

import { SeverityBadge, StatusBadge } from '../../components/Badge'
import {
  describeError,
  ErrorState,
  NotFound,
  Spinner,
} from '../../components/Feedback'
import { durationBetween, formatMoment, useNow } from '../../lib/time'
import { AlertList } from '../alerts/AlertList'
import type { IncidentAlerts } from '../alerts/types'
import { guideLink } from '../guides/api'
import { askLink } from './api'
import { useAcknowledge, useIncident, useIncidentAlerts, useResolve } from './queries'
import { MAX_DETAILS_LENGTH, MIN_TITLE_LENGTH, type Incident } from './types'

export default function IncidentDetailPage() {
  const { incidentId } = useParams()
  // Number('abc') is NaN, and useIncident sends nothing for NaN.
  const id = Number(incidentId)
  const query = useIncident(id)
  const alerts = useIncidentAlerts(query.data)
  const now = useNow()

  if (!Number.isFinite(id)) return <NotFound />
  // Both, or the button for the guide would push the others aside just when
  // somebody reaches for them.
  if (query.isLoading || alerts.isLoading) return <Spinner label="Loading incident" />
  if (!query.data) {
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} />
  }

  const incident = query.data
  const isResolved = incident.status === 'resolved'

  return (
    <div className="max-w-3xl">
      <Link to="/" className="text-sm text-slate-500 hover:text-slate-900">
        ← Incidents
      </Link>

      <h1 className="mt-3 text-2xl font-semibold tracking-tight break-words text-slate-900">
        {incident.title}
      </h1>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-slate-600">
        <SeverityBadge value={incident.severity} />
        <span>
          {isResolved ? 'Took ' : 'Going on for '}
          {durationBetween(incident.opened_at, incident.resolved_at ?? now)}
        </span>
        <span className="flex items-center gap-2">
          <Link
            to={`/services/${incident.service.id}`}
            className="font-medium text-slate-800 underline underline-offset-2"
          >
            {incident.service.name}
          </Link>
          <StatusBadge value={incident.service.status} />
        </span>
      </div>

      {incident.description && (
        <p className="mt-5 text-sm leading-relaxed break-words whitespace-pre-wrap text-slate-700">
          {incident.description}
        </p>
      )}

      {!isResolved && <NextSteps incident={incident} guides={alerts.data?.guides ?? []} />}

      {alerts.isError && !alerts.data && (
        <div className="mt-8">
          <ErrorState error={alerts.error} onRetry={() => void alerts.refetch()} />
        </div>
      )}
      {alerts.data && (
        <>
          <h2 className="mt-8 text-sm font-semibold text-slate-900">Alerts</h2>
          <AlertList alerts={alerts.data.alerts} total={alerts.data.total} />
        </>
      )}

      <h2 className="mt-8 text-sm font-semibold text-slate-900">What happened</h2>
      <Timeline incident={incident} />

      {!isResolved && <ResolveForm incident={incident} />}
    </div>
  )
}

const filled =
  'max-w-full rounded border border-slate-900 bg-slate-900 px-3 py-2 text-sm font-medium break-words text-white hover:bg-slate-800'
const outlined =
  'rounded border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50'

function NextSteps({
  incident,
  guides,
}: {
  incident: Incident
  guides: IncidentAlerts['guides']
}) {
  const acknowledge = useAcknowledge(incident.id)
  const [guide, ...otherGuides] = guides

  return (
    <div className="mt-6">
      <div className="flex flex-wrap gap-2">
        {/* It has the name of the alert, so this is the one that was written for
            it. Nobody searched, and nothing could have been misunderstood. */}
        {guide && (
          <Link to={guideLink(guide.id)} className={filled}>
            Read the guide: {guide.title}
          </Link>
        )}
        {/* THE REASON THE TWO HALVES OF THIS APP BELONG TOGETHER. The incident
            already knows which service it is and what is wrong, so nobody has
            to type either one again while something is down. */}
        <Link to={askLink(incident)} className={guide ? outlined : filled}>
          Ask the guides what to do
        </Link>
        {incident.status === 'open' && (
          <button
            type="button"
            disabled={acknowledge.isPending}
            onClick={() => acknowledge.mutate()}
            className={outlined}
          >
            {acknowledge.isPending ? 'Acknowledging…' : 'Acknowledge'}
          </button>
        )}
      </div>

      {otherGuides.length > 0 && (
        <p className="mt-2 text-sm text-slate-600">
          Also about this:{' '}
          {otherGuides.map((other, index) => (
            <Fragment key={other.id}>
              {index > 0 && ', '}
              <Link
                to={guideLink(other.id)}
                className="break-words text-slate-800 underline underline-offset-2"
              >
                {other.title}
              </Link>
            </Fragment>
          ))}
        </p>
      )}

      {incident.status === 'open' && (
        <p className="mt-2 text-sm text-slate-500">
          Acknowledge it to tell everyone else that you are on it.
        </p>
      )}
      {acknowledge.isError && (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {describeError(acknowledge.error).message}
        </p>
      )}
    </div>
  )
}

function Timeline({ incident }: { incident: Incident }) {
  const { opened_at, alert_stopped_at, acknowledged_at, resolved_at } = incident
  const { resolved_by } = incident

  return (
    <ol className="mt-3 border-l-2 border-slate-200 text-sm">
      <Step
        at={opened_at}
        what={
          incident.opened_by ? `${incident.opened_by.full_name} opened it` : 'An alert opened it'
        }
      />
      {acknowledged_at && (
        <Step
          at={acknowledged_at}
          what={`${incident.acknowledged_by?.full_name} acknowledged it`}
          after={durationBetween(opened_at, acknowledged_at)}
        />
      )}
      {/* If nobody resolved it, then this IS how it ended, and the next step
          says so. */}
      {alert_stopped_at && !(resolved_at && !resolved_by) && (
        <Step
          at={alert_stopped_at}
          what="The alert stopped"
          after={durationBetween(opened_at, alert_stopped_at)}
        />
      )}
      {resolved_at && (
        <Step
          at={resolved_at}
          what={resolved_by ? `${resolved_by.full_name} resolved it` : 'It closed by itself'}
          after={durationBetween(opened_at, resolved_at)}
        >
          <p className="mt-2 rounded border border-emerald-200 bg-emerald-50 px-3 py-2 break-words whitespace-pre-wrap text-emerald-950">
            {incident.resolution}
          </p>
        </Step>
      )}
    </ol>
  )
}

function Step({
  at,
  what,
  after,
  children,
}: {
  at: string
  what: string
  after?: string
  children?: ReactNode
}) {
  return (
    <li className="pb-4 pl-4 last:pb-0">
      <p className="text-slate-800">
        {what}
        {after && <span className="text-slate-500">, after {after}</span>}
      </p>
      <time dateTime={at} className="text-slate-500">
        {formatMoment(at)}
      </time>
      {children}
    </li>
  )
}

function ResolveForm({ incident }: { incident: Incident }) {
  const resolve = useResolve(incident.id)
  const [resolution, setResolution] = useState('')
  const isTooShort = resolution.trim().length < MIN_TITLE_LENGTH

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    if (isTooShort) return
    resolve.mutate(resolution.trim())
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="mt-8 rounded-lg border border-slate-200 bg-white p-4"
    >
      <label htmlFor="resolution" className="text-sm font-semibold text-slate-900">
        What fixed it?
      </label>
      {/* REQUIRED, and it says why. Nobody wants to write this at 4 a.m., and
          it is the only part of the record that helps the next person. */}
      <p id="resolution-hint" className="mt-1 text-sm text-slate-500">
        {incident.alert_stopped_at && 'The alert has stopped. '}
        Write it for whoever sees this problem next.
      </p>
      <textarea
        id="resolution"
        rows={3}
        maxLength={MAX_DETAILS_LENGTH}
        value={resolution}
        onChange={(e) => setResolution(e.target.value)}
        aria-describedby="resolution-hint"
        placeholder="Rolled back to the previous release. The new one had the wrong database host."
        className="mt-2 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
      />

      {resolve.isError && (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {describeError(resolve.error).message}
        </p>
      )}

      <button
        type="submit"
        disabled={resolve.isPending || isTooShort}
        className="mt-3 rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
      >
        {resolve.isPending ? 'Resolving…' : 'Resolve'}
      </button>
    </form>
  )
}
