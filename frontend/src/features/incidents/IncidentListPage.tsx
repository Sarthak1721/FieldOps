/**
 * The home page: what is broken right now, and who is on it.
 *
 * It used to be the list of services. That is the right page for somebody who
 * knows what they are looking for, and the wrong one for somebody who has just
 * been woken up, which is when this gets opened.
 */

import { Link, Navigate, useNavigate, useSearchParams } from 'react-router'

import { EmptyState, ErrorState, Spinner } from '../../components/Feedback'
import { Pagination } from '../../components/Pagination'
import { parsePage } from '../../lib/paging'
import { useServices } from '../services/queries'
import { describeSituation, parseState } from './api'
import { IncidentRows } from './IncidentRows'
import { REFRESH_MS, useIncidents } from './queries'
import { INCIDENT_PAGE_SIZE, INCIDENT_STATES, type IncidentState } from './types'

const TAB: Record<IncidentState, string> = {
  unresolved: 'Unresolved',
  resolved: 'Resolved',
  all: 'All',
}

const EMPTY: Record<IncidentState, string> = {
  unresolved: 'No unresolved incidents',
  resolved: 'Nothing has been resolved yet',
  all: 'No incidents yet',
}

/** The unresolved list is the home page itself, so its link stays clean. */
function linkTo(state: IncidentState, page = 1): string {
  const search = new URLSearchParams()
  if (state !== 'unresolved') search.set('state', state)
  if (page > 1) search.set('page', String(page))
  const query = search.toString()
  return query === '' ? '/' : `/?${query}`
}

export default function IncidentListPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const state = parseState(searchParams.get('state'))
  const page = parsePage(searchParams.get('page'))

  const incidents = useIncidents({ state, offset: (page - 1) * INCIDENT_PAGE_SIZE })

  // THE HEADLINE IS ABOUT NOW, whatever the list below is filtered to, so it
  // asks for itself. On the page people actually open this is the same query as
  // the list, and TanStack sends it once.
  const current = useIncidents({ state: 'unresolved', offset: 0 })
  const down = useServices(
    { status: 'down', sort_by: 'name', sort_order: 'asc', limit: 100 },
    { refetchInterval: REFRESH_MS },
  )
  const servicesDown = down.data?.items.map((service) => service.name) ?? []
  const unresolved = current.data?.total ?? 0
  const known = down.data !== undefined && current.data !== undefined

  // While another filter loads, `data` is still the previous list. Showing it
  // greyed out is fine. Drawing conclusions from it is not.
  const { data, isPlaceholderData } = incidents
  const lastPage = Math.ceil((data?.total ?? 0) / INCIDENT_PAGE_SIZE)
  const isEmpty = data !== undefined && data.items.length === 0

  // Resolving the only incident on page 2 leaves page 2 empty, and "no
  // unresolved incidents" would then be said with twenty of them on page 1.
  if (isEmpty && !isPlaceholderData && data.total > 0) {
    return <Navigate to={linkTo(state, lastPage)} replace />
  }

  return (
    <div>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            {/* Until the answer is known, say what this page is. Claiming that
                nothing is broken for half a second is still a false claim. */}
            {known ? describeSituation(servicesDown, unresolved) : 'Incidents'}
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            {known
              ? `${unresolved} unresolved incident${unresolved === 1 ? '' : 's'}`
              : 'Checking…'}
          </p>
        </div>

        {/* For everyone, not only for leads. The person who notices an outage
            is rarely the one with the right role. */}
        <Link
          to="/incidents/new"
          className="rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          Open an incident
        </Link>
      </div>

      <nav aria-label="Filter incidents" className="mt-6 flex gap-5 text-sm">
        {INCIDENT_STATES.map((option) => (
          <Link
            key={option}
            to={linkTo(option)}
            aria-current={option === state ? 'page' : undefined}
            className={`border-b-2 pb-1.5 ${
              option === state
                ? 'border-slate-900 font-medium text-slate-900'
                : 'border-transparent text-slate-500 hover:text-slate-900'
            }`}
          >
            {TAB[option]}
          </Link>
        ))}
      </nav>

      <div className="mt-4">
        {/* ONLY WHEN THERE IS NOTHING TO SHOW. This page asks again every few
            seconds, and one lost request must not replace a list that somebody
            is working from. */}
        {incidents.isError && !data && (
          <ErrorState error={incidents.error} onRetry={() => void incidents.refetch()} />
        )}
        {incidents.isError && data && (
          <p role="status" className="mb-3 text-sm text-amber-800">
            Could not refresh. This list may be out of date.
          </p>
        )}

        {(incidents.isLoading || (isEmpty && isPlaceholderData)) && (
          <Spinner label="Loading incidents" />
        )}

        {isEmpty && !isPlaceholderData && (
          <EmptyState
            title={EMPTY[state]}
            hint={
              state === 'unresolved' && servicesDown.length > 0
                ? 'Somebody marked the service as down by hand, on its own page.'
                : undefined
            }
          />
        )}

        {data && !isEmpty && (
          <div className={isPlaceholderData ? 'opacity-50' : undefined}>
            <IncidentRows incidents={data.items} />
          </div>
        )}
      </div>

      <Pagination
        page={page}
        lastPage={lastPage}
        onChange={(next) => void navigate(linkTo(state, next))}
      />
    </div>
  )
}
