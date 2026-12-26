/**
 * One service: what it is, what is wrong with it, and how to fix it.
 *
 * Everybody sees the same thing, and only leads and admins can change it.
 * Visibility and mutability are separate questions, and conflating them is how
 * you end up hiding information from people who need it in order to hide a
 * button from them.
 */

import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { StatusBadge } from '../../components/Badge'
import {
  describeError,
  EmptyState,
  ErrorState,
  NotFound,
  Spinner,
} from '../../components/Feedback'
import { Pagination } from '../../components/Pagination'
import { AlertsPanel } from '../alerts/AlertsPanel'
import { useAuth } from '../auth/AuthContext'
import { GuidesPanel } from '../guides/GuidesPanel'
import { IncidentRows } from '../incidents/IncidentRows'
import { REFRESH_MS, useServiceIncidents } from '../incidents/queries'
import { useChangeServiceStatus, useDeleteService, useService } from './queries'
import { humanise, type Service, type ServiceStatus } from './types'

const outlined =
  'rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-100 disabled:opacity-50'

export default function ServiceDetailPage() {
  const { serviceId } = useParams()
  const { user } = useAuth()

  // Number('abc') is NaN, and the `enabled` guard in useService stops a
  // request for /services/NaN. Parsing at the boundary means the rest of the
  // component works with a number, not a string that is usually a number.
  const id = Number(serviceId)
  // As often as the incidents below it. Somebody else's incident changes this
  // status, and "Healthy" above an outage makes both halves look wrong.
  const service = useService(id, { refetchInterval: REFRESH_MS })
  const canEdit = user?.role === 'lead' || user?.role === 'admin'

  if (!Number.isFinite(id)) return <NotFound />
  if (service.isLoading) return <Spinner label="Loading service" />
  // Not `isError`, which is also true when one refresh fails while there is
  // still a perfectly good page to show.
  if (!service.data) {
    return <ErrorState error={service.error} onRetry={() => void service.refetch()} />
  }

  const record = service.data

  return (
    <div>
      <Link to="/services" className="text-sm text-slate-500 hover:text-slate-900">
        ← All services
      </Link>

      <div className="mt-3 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            {record.name}
          </h1>
          <p className="mt-1 text-sm text-slate-500">{record.slug}</p>
          <div className="mt-2">
            <StatusBadge value={record.status} />
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          {/* Carries the service through to the Ask page as a URL parameter.
              Restricting the corpus is not a performance nicety — a narrower
              set of guides retrieves better passages, and better passages
              are what make the answer correct rather than merely fluent. */}
          <Link to={`/ask?service=${record.id}`} className={outlined}>
            Ask the guides
          </Link>
          {canEdit && (
            <Link to={`/services/${record.id}/edit`} className={outlined}>
              Edit
            </Link>
          )}
        </div>
      </div>

      <dl className="mt-6 grid grid-cols-2 gap-x-8 gap-y-4 rounded-lg border border-slate-200 bg-white p-4 text-sm sm:grid-cols-4">
        <Field label="Type">{humanise(record.service_type)}</Field>
        <Field label="Team">{record.team}</Field>
        <Field label="Importance">{humanise(record.criticality)}</Field>
        <Field label="Address">{record.url && <WebAddress url={record.url} />}</Field>
      </dl>

      {record.notes && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-xs font-medium text-slate-600">Notes</h2>
          {/* whitespace-pre-wrap so line breaks the user typed survive. React
              escapes the content, so this is safe — but note it is safe
              because of ESCAPING, not because of this class. */}
          <p className="mt-1 text-sm break-words whitespace-pre-wrap text-slate-700">
            {record.notes}
          </p>
        </div>
      )}

      <IncidentHistory service={record} />
      {/* Nothing can go wrong with a retired service, so no alert is accepted. */}
      {record.status !== 'retired' && <AlertsPanel service={record} canEdit={canEdit} />}
      <GuidesPanel serviceId={record.id} canUpload={canEdit} />
      {canEdit && <ManageService service={record} />}
    </div>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-medium text-slate-500">{label}</dt>
      {/* An em dash, not an empty cell. "Nothing recorded" and "the page
          failed to render this" look identical when both are blank. */}
      <dd className="mt-1 break-words text-slate-800">{children || '—'}</dd>
    </div>
  )
}

/**
 * A link, but only for http(s).
 *
 * The API refuses anything else when a service is saved, so this should never
 * matter. It costs one line, and the thing it stops is somebody else's script
 * running in this browser at the first click.
 */
function WebAddress({ url }: { url: string }) {
  if (!/^https?:\/\//i.test(url)) return url

  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      className="underline underline-offset-2 hover:text-slate-900"
    >
      {url.replace(/^https?:\/\//i, '')}
    </a>
  )
}

const HISTORY_PAGE_SIZE = 10

function IncidentHistory({ service }: { service: Service }) {
  const [page, setPage] = useState(1)
  const incidents = useServiceIncidents(service.id, {
    state: 'all',
    limit: HISTORY_PAGE_SIZE,
    offset: (page - 1) * HISTORY_PAGE_SIZE,
  })
  const items = incidents.data?.items ?? []

  return (
    <section className="mt-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold text-slate-900">Incidents</h2>
        {/* The server refuses this for a retired service. Not offering it is
            better than letting somebody describe a problem first. */}
        {service.status !== 'retired' && (
          <Link to={`/incidents/new?service=${service.id}`} className={outlined}>
            Open an incident
          </Link>
        )}
      </div>

      <div className="mt-3">
        {incidents.isLoading && <Spinner label="Loading incidents" />}
        {incidents.isError && !incidents.data && (
          <ErrorState error={incidents.error} onRetry={() => void incidents.refetch()} />
        )}
        {incidents.data && items.length === 0 && (
          <EmptyState title="Nothing has gone wrong with it yet" />
        )}
        {items.length > 0 && <IncidentRows incidents={items} showService={false} />}
      </div>

      <Pagination
        page={page}
        lastPage={Math.ceil((incidents.data?.total ?? 0) / HISTORY_PAGE_SIZE)}
        onChange={setPage}
      />
    </section>
  )
}

/** What a lead can do by hand. Kept at the bottom: it is rarely needed. */
function ManageService({ service }: { service: Service }) {
  const navigate = useNavigate()
  const changeStatus = useChangeServiceStatus(service.id)
  const remove = useDeleteService()
  const failure = changeStatus.error ?? remove.error

  function moveTo(status: ServiceStatus) {
    remove.reset()
    changeStatus.mutate({ status })
  }

  function handleRetire() {
    // window.confirm is deliberate and temporary. What matters is that the
    // step EXISTS: retiring cannot be undone, and this button sits right next
    // to one that can.
    const question =
      `Retire ${service.name}? It keeps its history, but it can never have ` +
      'another incident. This cannot be undone.'
    if (window.confirm(question)) moveTo('retired')
  }

  function handleDelete() {
    if (!window.confirm(`Delete ${service.name}? It can be restored later.`)) return
    changeStatus.reset()
    remove.mutate(service.id, {
      onSuccess: () => void navigate('/services', { replace: true }),
    })
  }

  return (
    <section className="mt-8 rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="text-sm font-semibold text-slate-900">Change it by hand</h2>
      <p className="mt-1 text-sm text-slate-500">
        {service.status === 'retired'
          ? 'This service is retired. If it comes back, add it as a new one.'
          : 'Critical incidents already mark a service as down, and as healthy again once they are resolved. This is for planned work.'}
      </p>

      <div className="mt-3 flex flex-wrap gap-2">
        {service.status === 'healthy' && (
          <button
            type="button"
            disabled={changeStatus.isPending}
            onClick={() => moveTo('down')}
            className={outlined}
          >
            Mark as down
          </button>
        )}
        {service.status === 'down' && (
          <button
            type="button"
            disabled={changeStatus.isPending}
            onClick={() => moveTo('healthy')}
            className={outlined}
          >
            Mark as healthy
          </button>
        )}
        {service.status !== 'retired' && (
          <button
            type="button"
            disabled={changeStatus.isPending}
            onClick={handleRetire}
            className={outlined}
          >
            Retire
          </button>
        )}
        <button
          type="button"
          disabled={remove.isPending}
          onClick={handleDelete}
          className="rounded border border-red-300 bg-white px-3 py-2 text-sm text-red-700 hover:bg-red-50 disabled:opacity-50"
        >
          Delete
        </button>
      </div>

      {failure && (
        <p role="alert" className="mt-3 text-sm text-red-700">
          {describeError(failure).message}
        </p>
      )}
    </section>
  )
}
