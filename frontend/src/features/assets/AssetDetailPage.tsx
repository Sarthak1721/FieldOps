/**
 * One asset: its record, its status controls, and its inspection history.
 *
 * The page is where the two roles meet. A technician sees the record and can
 * log an inspection. A supervisor additionally sees edit, status and delete.
 * Both see the same data — visibility and mutability are separate questions,
 * and conflating them is how you end up hiding information from people who
 * need it in order to hide a button from them.
 */

import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { CriticalityBadge, ResultBadge, StatusBadge } from '../../components/Badge'
import { EmptyState, ErrorState, Spinner } from '../../components/Feedback'
import { InspectionForm } from '../inspections/InspectionForm'
import { useInspections } from '../inspections/queries'
import { ManualsPanel } from '../manuals/ManualsPanel'
import { useAuth } from '../auth/AuthContext'
import { useChangeAssetStatus, useDeleteAsset, useAsset } from './queries'
import { ASSET_STATUSES, humanise, type AssetStatus } from './types'

export default function AssetDetailPage() {
  const { assetId } = useParams()
  const navigate = useNavigate()
  const { user } = useAuth()

  // Number('abc') is NaN, and the `enabled` guard in useAsset stops a
  // request for /assets/NaN. Parsing at the boundary means the rest of the
  // component works with a number, not a string that is usually a number.
  const id = Number(assetId)

  const asset = useAsset(id)
  const inspections = useInspections(id)
  const changeStatus = useChangeAssetStatus(id)
  const remove = useDeleteAsset()

  const [statusError, setStatusError] = useState<string | null>(null)
  const canEdit = user?.role === 'supervisor' || user?.role === 'admin'

  if (asset.isLoading) return <Spinner label="Loading asset" />
  if (asset.isError) {
    return <ErrorState error={asset.error} onRetry={() => void asset.refetch()} />
  }
  if (!asset.data) return null

  const record = asset.data
  const isDecommissioned = record.status === 'decommissioned'

  async function handleStatus(next: AssetStatus) {
    setStatusError(null)
    try {
      await changeStatus.mutateAsync({ status: next })
    } catch (err) {
      setStatusError(err instanceof Error ? err.message : 'Could not change status.')
    }
  }

  async function handleDelete() {
    // window.confirm is deliberate and temporary. A destructive action needs
    // a confirmation step; a native dialog is the honest placeholder until
    // there is a design system to put a proper one in. What matters is that
    // the step EXISTS — a delete button with no gate is the bug.
    if (!window.confirm(`Delete ${record.tag}? It can be restored later.`)) return
    await remove.mutateAsync(record.id)
    void navigate('/', { replace: true })
  }

  return (
    <div>
      <Link to="/" className="text-sm text-slate-500 hover:text-slate-900">
        ← All assets
      </Link>

      <div className="mt-3 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">
            {record.tag} <span className="font-normal text-slate-500">{record.name}</span>
          </h1>
          <div className="mt-2 flex gap-2">
            <StatusBadge value={record.status} />
            <CriticalityBadge value={record.criticality} />
          </div>
        </div>

        <div className="flex gap-2">
          {/* Carries the asset through to the Ask page as a URL parameter.
              Restricting the corpus is not a performance nicety — a narrower
              set of manuals retrieves better passages, and better passages
              are what make the answer correct rather than merely fluent. */}
          <Link
            to={`/ask?asset=${record.id}`}
            className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-100"
          >
            Ask about this asset
          </Link>
        </div>

        {canEdit && (
          <div className="flex gap-2">
            <Link
              to={`/assets/${record.id}/edit`}
              className="rounded border border-slate-300 px-3 py-2 text-sm text-slate-700 hover:bg-slate-100"
            >
              Edit
            </Link>
            <button
              type="button"
              onClick={() => void handleDelete()}
              disabled={remove.isPending}
              className="rounded border border-red-300 px-3 py-2 text-sm text-red-700 hover:bg-red-50 disabled:opacity-50"
            >
              Delete
            </button>
          </div>
        )}
      </div>

      <dl className="mt-6 grid grid-cols-2 gap-x-8 gap-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm sm:grid-cols-3">
        <Field label="Type" value={humanise(record.asset_type)} />
        <Field label="Location" value={record.location} />
        <Field label="Manufacturer" value={record.manufacturer} />
        <Field label="Model" value={record.model_number} />
        <Field label="Serial" value={record.serial_number} />
        <Field label="Installed" value={record.installed_on} />
      </dl>

      {record.notes && (
        <div className="mt-4 rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-xs font-medium text-slate-600">Notes</h2>
          {/* whitespace-pre-wrap so line breaks the user typed survive. React
              escapes the content, so this is safe — but note it is safe
              because of ESCAPING, not because of this class. */}
          <p className="mt-1 whitespace-pre-wrap text-sm text-slate-700">{record.notes}</p>
        </div>
      )}

      {canEdit && (
        <div className="mt-6 rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-sm font-semibold text-slate-900">Lifecycle status</h2>
          <p className="mt-1 text-xs text-slate-500">
            A transition, not a field edit — it has its own endpoint and its own rules.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {ASSET_STATUSES.map((option) => (
              <button
                key={option}
                type="button"
                disabled={option === record.status || changeStatus.isPending}
                onClick={() => void handleStatus(option)}
                className="rounded border border-slate-300 px-3 py-1 text-sm text-slate-700 hover:bg-slate-100 disabled:opacity-40"
              >
                {humanise(option)}
              </button>
            ))}
          </div>
          {statusError && (
            <p role="alert" className="mt-2 text-sm text-red-700">
              {statusError}
            </p>
          )}
        </div>
      )}

      <section className="mt-8">
        <h2 className="text-sm font-semibold text-slate-900">Inspection history</h2>

        <div className="mt-3">
          <InspectionForm
            assetId={record.id}
            disabled={isDecommissioned}
            // The backend 422s this. Saying so BEFORE the submit is better
            // than letting someone type findings for two minutes and then
            // telling them it was never going to be accepted.
            disabledReason="This asset is decommissioned, so new inspections cannot be logged."
          />
        </div>

        <div className="mt-4">
          {inspections.isLoading && <Spinner label="Loading inspections" />}
          {inspections.isError && <ErrorState error={inspections.error} />}

          {inspections.data && inspections.data.items.length === 0 && (
            <EmptyState
              title="No inspections recorded"
              hint="The first one will appear here."
            />
          )}

          {inspections.data && inspections.data.items.length > 0 && (
            <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
              {inspections.data.items.map((inspection) => (
                <li key={inspection.id} className="px-4 py-3">
                  <div className="flex flex-wrap items-center gap-3 text-sm">
                    <ResultBadge value={inspection.result} />
                    <span className="text-slate-700">{inspection.inspector.full_name}</span>
                    <time
                      dateTime={inspection.performed_at}
                      className="text-slate-500"
                    >
                      {new Date(inspection.performed_at).toLocaleString()}
                    </time>
                  </div>
                  {inspection.findings && (
                    <p className="mt-1 whitespace-pre-wrap text-sm text-slate-600">
                      {inspection.findings}
                    </p>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <ManualsPanel assetId={record.id} canUpload={canEdit} />
    </div>
  )
}

function Field({ label, value }: { label: string; value: string | null }) {
  return (
    <div>
      <dt className="text-xs font-medium text-slate-500">{label}</dt>
      {/* An em dash, not an empty cell. "Nothing recorded" and "the page
          failed to render this" look identical when both are blank. */}
      <dd className="mt-0.5 text-slate-800">{value || '—'}</dd>
    </div>
  )
}
