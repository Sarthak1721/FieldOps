/**
 * The asset register.
 *
 * THE ONE DESIGN DECISION THAT SHAPES THIS WHOLE FILE: every piece of view
 * state — search, filters, sort, page — lives in the URL, not in useState.
 *
 * Four things fall out of that for free, and all four are bugs if you use
 * component state instead:
 *
 *   1. The view is SHAREABLE. "Look at the failed pumps in Building 4" is a
 *      link, not a set of instructions.
 *   2. The BACK BUTTON works. Filter, open an asset, press back — you return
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

import { CriticalityBadge, StatusBadge } from '../../components/Badge'
import { EmptyState, ErrorState, Spinner } from '../../components/Feedback'
import { useAuth } from '../auth/AuthContext'
import { pageFromOffset, parseListParams } from './listParams'
import { useAssets } from './queries'
import {
  ASSET_SORT_FIELDS,
  ASSET_STATUSES,
  ASSET_TYPES,
  PAGE_SIZE,
  humanise,
} from './types'

export default function AssetListPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const { user } = useAuth()
  const params = parseListParams(searchParams)
  const query = useAssets(params)

  const canEdit = user?.role === 'supervisor' || user?.role === 'admin'
  const page = pageFromOffset(params.offset)

  /**
   * The search box is the one control that cannot write straight to the URL.
   *
   * Typing "pump" would otherwise be four navigations and four requests, and
   * — worse — four history entries, so Back walks backwards through the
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
  const hasFilters = Boolean(params.search || params.status || params.asset_type)

  return (
    <div>
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Assets</h1>
          <p className="mt-1 text-sm text-slate-500">
            {query.isLoading ? 'Loading…' : `${total} asset${total === 1 ? '' : 's'}`}
          </p>
        </div>

        {/* ROLE-GATED, AND NOT SECURITY. Hiding this button stops a
            technician reaching a form that would 403 on submit — a UX
            improvement. The enforcement is require_role on the backend, and
            a frontend that hides the button while the API allows the POST is
            not protected at all. */}
        {canEdit && (
          <Link
            to="/assets/new"
            className="rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            New asset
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
            placeholder="Tag or name"
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          />
        </div>

        <Select
          id="status"
          label="Status"
          value={params.status ?? ''}
          options={ASSET_STATUSES}
          onChange={(v) => setParam('status', v)}
        />
        <Select
          id="type"
          label="Type"
          value={params.asset_type ?? ''}
          options={ASSET_TYPES}
          onChange={(v) => setParam('type', v)}
        />
        <Select
          id="sort"
          label="Sort by"
          value={params.sort_by ?? 'created_at'}
          options={ASSET_SORT_FIELDS}
          includeBlank={false}
          onChange={(v) => setParam('sort', v)}
        />
        <button
          type="button"
          onClick={() => setParam('order', params.sort_order === 'asc' ? 'desc' : 'asc')}
          className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-100"
          aria-label={`Sort ${params.sort_order === 'asc' ? 'descending' : 'ascending'}`}
        >
          {params.sort_order === 'asc' ? '↑ Asc' : '↓ Desc'}
        </button>
      </div>

      <div className="mt-6">
        {query.isLoading && <Spinner label="Loading assets" />}

        {query.isError && (
          <ErrorState error={query.error} onRetry={() => void query.refetch()} />
        )}

        {query.data && query.data.items.length === 0 && (
          <EmptyState
            title={hasFilters ? 'No assets match these filters' : 'No assets yet'}
            hint={
              hasFilters
                ? 'Try clearing the search or filters.'
                : canEdit
                  ? 'Create the first one to get started.'
                  : 'A supervisor needs to add one.'
            }
          />
        )}

        {query.data && query.data.items.length > 0 && (
          <div className="overflow-hidden rounded-lg border border-slate-200 bg-white">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
                <tr>
                  <th scope="col" className="px-4 py-2">Tag</th>
                  <th scope="col" className="px-4 py-2">Name</th>
                  <th scope="col" className="px-4 py-2">Type</th>
                  <th scope="col" className="px-4 py-2">Location</th>
                  <th scope="col" className="px-4 py-2">Status</th>
                  <th scope="col" className="px-4 py-2">Criticality</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {query.data.items.map((asset) => (
                  <tr key={asset.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2 font-medium">
                      <Link
                        to={`/assets/${asset.id}`}
                        className="text-slate-900 underline-offset-2 hover:underline"
                      >
                        {asset.tag}
                      </Link>
                    </td>
                    <td className="px-4 py-2 text-slate-700">{asset.name}</td>
                    <td className="px-4 py-2 text-slate-500">
                      {humanise(asset.asset_type)}
                    </td>
                    <td className="px-4 py-2 text-slate-500">{asset.location}</td>
                    <td className="px-4 py-2"><StatusBadge value={asset.status} /></td>
                    <td className="px-4 py-2">
                      <CriticalityBadge value={asset.criticality} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {lastPage > 1 && (
        <div className="mt-4 flex items-center justify-between text-sm">
          <span className="text-slate-500">
            Page {page} of {lastPage}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setParam('page', String(page - 1))}
              className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={page >= lastPage}
              onClick={() => setParam('page', String(page + 1))}
              className="rounded border border-slate-300 px-3 py-1 disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      )}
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
        className="mt-1 rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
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
