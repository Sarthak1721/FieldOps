/**
 * Everything that is looked after, and what state it is in.
 *
 * THE ONE DESIGN DECISION THAT SHAPES THIS WHOLE FILE: every piece of view
 * state — search, filters, sort, page — lives in the URL, not in useState.
 *
 * Four things fall out of that for free, and all four are bugs if you use
 * component state instead:
 *
 *   1. The view is SHAREABLE. "These are the databases that are down" is a
 *      link, not a set of instructions.
 *   2. The BACK BUTTON works. Filter, open a service, press back — you return
 *      to the filtered list, not to page one of everything.
 *   3. RELOAD preserves the view. F5 on a filtered table is otherwise a
 *      quiet way to lose someone's work.
 *   4. The React Query cache key derives from the URL, so each view caches
 *      independently and revisiting one is instant.
 *
 * The cost is that reading state is a parse rather than a variable, which is
 * why listParams.ts exists and is the only place that knows the encoding.
 */

import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { StatusBadge } from '../../components/Badge'
import { EmptyState, ErrorState, Spinner } from '../../components/Feedback'
import { Pagination } from '../../components/Pagination'
import { useAuth } from '../auth/AuthContext'
import { pageFromOffset, parseListParams } from './listParams'
import { useServices } from './queries'
import {
  SERVICE_SORT_FIELDS,
  SERVICE_STATUSES,
  SERVICE_TYPES,
  PAGE_SIZE,
  humanise,
} from './types'

/**
 * Columns a phone has no room for. They are on the service's own page.
 *
 * All five used to be drawn at every width, inside a box that cut off whatever
 * did not fit, so on a phone the status was simply not there.
 */
const WIDE_ONLY = 'hidden sm:table-cell'

export default function ServiceListPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { user } = useAuth()
  const params = parseListParams(searchParams)
  const query = useServices(params)

  const canEdit = user?.role === 'lead' || user?.role === 'admin'
  const page = pageFromOffset(params.offset)

  /**
   * The search box is the one control that cannot write straight to the URL.
   *
   * Typing "checkout" would otherwise be eight navigations and eight requests,
   * and — worse — eight history entries, so Back walks backwards through the
   * letters. Local state drives the input; a debounce writes the URL.
   */
  const [draft, setDraft] = useState(params.search ?? '')

  // Re-sync when the URL changes from OUTSIDE this input — a Back press, or
  // the "Clear filters" button. Without it the box keeps showing a search
  // that is no longer applied, which is a lie about what the table contains.
  useEffect(() => {
    setDraft(params.search ?? '')
  }, [params.search])

  useEffect(() => {
    if (draft === (params.search ?? '')) return

    const timer = setTimeout(() => {
      setSearchParams(
        (previous) => {
          const next = new URLSearchParams(previous)
          if (draft.trim() === '') next.delete('q')
          else next.set('q', draft.trim())
          // Any filter change resets to page one. Staying on page 4 of a
          // result set that now has one page shows an empty table and looks
          // exactly like "no matches".
          next.delete('page')
          return next
        },
        // replace, so the history stack holds views the user chose rather
        // than every intermediate search string.
        { replace: true },
      )
    }, 300)

    return () => clearTimeout(timer)
  }, [draft, params.search, setSearchParams])

  function setParam(key: string, value: string) {
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous)
      if (value === '') next.delete(key)
      else next.set(key, value)
      if (key !== 'page') next.delete('page')
      return next
    })
  }

  const total = query.data?.total ?? 0
  const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const hasFilters = Boolean(params.search || params.status || params.service_type)

  return (
    <div>
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            Services
          </h1>
          <p className="mt-1 text-sm text-slate-500">
            {/* Silent when the request failed. "0 services" is not what that means. */}
            {query.isLoading && 'Loading…'}
            {query.data && `${total} service${total === 1 ? '' : 's'}`}
          </p>
        </div>

        {/* ROLE-GATED, AND NOT SECURITY. Hiding this button stops an
            engineer reaching a form that would 403 on submit — a UX
            improvement. The enforcement is require_role on the backend, and
            a frontend that hides the button while the API allows the POST is
            not protected at all. */}
        {canEdit && (
          <Link
            to="/services/new"
            className="rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            Add a service
          </Link>
        )}
      </div>

      <div className="mt-6 flex flex-wrap items-end gap-3">
        <div className="grow">
          <label htmlFor="q" className="block text-xs font-medium text-slate-600">
            Search
          </label>
          <input
            id="q"
            type="search"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Name or short name"
            className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          />
        </div>

        <Select
          id="status"
          label="Status"
          value={params.status ?? ''}
          options={SERVICE_STATUSES}
          onChange={(v) => setParam('status', v)}
        />
        <Select
          id="type"
          label="Type"
          value={params.service_type ?? ''}
          options={SERVICE_TYPES}
          onChange={(v) => setParam('type', v)}
        />
        <Select
          id="sort"
          label="Sort by"
          value={params.sort_by ?? 'created_at'}
          options={SERVICE_SORT_FIELDS}
          includeBlank={false}
          onChange={(v) => setParam('sort', v)}
        />
        <button
          type="button"
          onClick={() => setParam('order', params.sort_order === 'asc' ? 'desc' : 'asc')}
          className="rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-100"
          title="Reverse the order"
        >
          {params.sort_order === 'asc' ? 'Ascending' : 'Descending'}
        </button>
      </div>

      <div className="mt-6">
        {query.isLoading && <Spinner label="Loading services" />}

        {query.isError && (
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        )}

        {query.data && query.data.items.length === 0 && (
          <EmptyState
            title={hasFilters ? 'No services match these filters' : 'No services yet'}
            hint={
              hasFilters
                ? 'Try clearing the search or filters.'
                : canEdit
                  ? 'Add the first one to get started.'
                  : 'A lead needs to add one.'
            }
          />
        )}

        {query.data && query.data.items.length > 0 && (
          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-600">
                <tr>
                  <th scope="col" className="px-4 py-2 font-medium">Service</th>
                  <th scope="col" className="px-4 py-2 font-medium">Status</th>
                  <th scope="col" className={`px-4 py-2 font-medium ${WIDE_ONLY}`}>Type</th>
                  <th scope="col" className={`px-4 py-2 font-medium ${WIDE_ONLY}`}>Team</th>
                  <th scope="col" className={`px-4 py-2 font-medium ${WIDE_ONLY}`}>
                    Importance
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {query.data.items.map((service) => (
                  <tr key={service.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2.5">
                      <Link
                        to={`/services/${service.id}`}
                        className="font-medium text-slate-900 underline-offset-2 hover:underline"
                      >
                        {service.name}
                      </Link>
                      <span className="block text-xs text-slate-500">{service.slug}</span>
                    </td>
                    <td className="px-4 py-2.5">
                      <StatusBadge value={service.status} />
                      {service.unresolved_incidents > 0 && (
                        <span className="mt-1 block text-xs whitespace-nowrap text-slate-600">
                          {service.unresolved_incidents} unresolved incident
                          {service.unresolved_incidents === 1 ? '' : 's'}
                        </span>
                      )}
                    </td>
                    <td className={`px-4 py-2.5 text-slate-600 ${WIDE_ONLY}`}>
                      {humanise(service.service_type)}
                    </td>
                    <td className={`px-4 py-2.5 text-slate-600 ${WIDE_ONLY}`}>
                      {service.team}
                    </td>
                    <td className={`px-4 py-2.5 text-slate-600 ${WIDE_ONLY}`}>
                      {humanise(service.criticality)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Pagination
        page={page}
        lastPage={lastPage}
        onChange={(next) => setParam('page', String(next))}
      />
    </div>
  )
}

function Select({
  id,
  label,
  value,
  options,
  onChange,
  includeBlank = true,
}: {
  id: string
  label: string
  value: string
  options: readonly string[]
  onChange: (value: string) => void
  includeBlank?: boolean
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-medium text-slate-600">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
      >
        {includeBlank && <option value="">All</option>}
        {options.map((option) => (
          <option key={option} value={option}>
            {humanise(option)}
          </option>
        ))}
      </select>
    </div>
  )
}
