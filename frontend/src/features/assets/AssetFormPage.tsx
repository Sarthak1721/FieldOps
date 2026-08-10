/**
 * Create and edit an asset. One component, two modes.
 *
 * WHY ONE COMPONENT: the fields, the labels, the validation and the layout
 * are identical. Two files would be one file plus a copy that drifts — the
 * second field added to "create" and forgotten in "edit" is a bug nobody
 * notices for a month.
 *
 * WHERE THE MODES GENUINELY DIFFER is `tag`, and that difference is a domain
 * rule rather than a UI preference. See below.
 */

import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { ApiError } from '../../lib/apiClient'
import { describeError, ErrorState, Spinner } from '../../components/Feedback'
import { buildAssetPatch } from './api'
import { useAsset, useCreateAsset, useUpdateAsset } from './queries'
import {
  ASSET_CRITICALITIES,
  ASSET_TYPES,
  humanise,
  type AssetCriticality,
  type AssetType,
} from './types'

interface FormState {
  tag: string
  name: string
  asset_type: AssetType
  location: string
  manufacturer: string
  model_number: string
  serial_number: string
  installed_on: string
  criticality: AssetCriticality
  notes: string
}

const BLANK: FormState = {
  tag: '',
  name: '',
  asset_type: 'pump',
  location: '',
  manufacturer: '',
  model_number: '',
  serial_number: '',
  installed_on: '',
  criticality: 'medium',
  notes: '',
}

export default function AssetFormPage() {
  const { assetId } = useParams()
  const navigate = useNavigate()

  const isEdit = assetId !== undefined
  const id = Number(assetId)

  const existing = useAsset(isEdit ? id : Number.NaN)
  const create = useCreateAsset()
  const update = useUpdateAsset(id)

  const [form, setForm] = useState<FormState | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [tagError, setTagError] = useState<string | null>(null)

  // Seed the form once the record arrives. Deriving it during render instead
  // would discard the user's typing on every background refetch.
  const record = existing.data
  if (isEdit && record && form === null) {
    setForm({
      tag: record.tag,
      name: record.name,
      asset_type: record.asset_type,
      location: record.location,
      manufacturer: record.manufacturer ?? '',
      model_number: record.model_number ?? '',
      serial_number: record.serial_number ?? '',
      installed_on: record.installed_on ?? '',
      criticality: record.criticality,
      notes: record.notes ?? '',
    })
  }

  const values = form ?? (isEdit ? null : BLANK)

  if (isEdit && existing.isLoading) return <Spinner label="Loading asset" />
  if (isEdit && existing.isError) return <ErrorState error={existing.error} />
  if (!values) return null

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((previous) => ({ ...(previous ?? BLANK), [key]: value }))
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setFormError(null)
    setTagError(null)

    if (!values) return

    try {
      if (isEdit && record) {
        // A DIFF, not the form's contents. AssetUpdate sets extra="forbid"
        // and contains neither tag nor status, so posting everything back is
        // a 422 — and even if it were accepted, it would overwrite fields a
        // colleague changed while this form was open.
        const patch = buildAssetPatch(record, {
          name: values.name,
          asset_type: values.asset_type,
          location: values.location,
          manufacturer: values.manufacturer,
          model_number: values.model_number,
          serial_number: values.serial_number,
          installed_on: values.installed_on,
          criticality: values.criticality,
          notes: values.notes,
        })

        // Nothing changed. Sending an empty PATCH would still be a round trip
        // and a new updated_at for an edit that did not happen.
        if (Object.keys(patch).length > 0) {
          await update.mutateAsync(patch)
        }
        void navigate(`/assets/${record.id}`)
        return
      }

      const created = await create.mutateAsync({
        tag: values.tag,
        name: values.name,
        asset_type: values.asset_type,
        location: values.location,
        manufacturer: values.manufacturer || null,
        model_number: values.model_number || null,
        serial_number: values.serial_number || null,
        installed_on: values.installed_on || null,
        criticality: values.criticality,
        notes: values.notes || null,
      })
      void navigate(`/assets/${created.id}`)
    } catch (err) {
      // A 409 is ALWAYS the tag — it is the only unique constraint on this
      // table. Attaching the message to the field beats a banner at the top
      // of a form the user then has to search for the cause in.
      if (err instanceof ApiError && err.status === 409) {
        setTagError(err.message)
        return
      }
      setFormError(describeError(err).message)
    }
  }

  const saving = create.isPending || update.isPending

  return (
    <div className="max-w-2xl">
      <Link
        to={isEdit ? `/assets/${id}` : '/'}
        className="text-sm text-slate-500 hover:text-slate-900"
      >
        ← Cancel
      </Link>

      <h1 className="mt-3 text-xl font-semibold text-slate-900">
        {isEdit ? `Edit ${values.tag}` : 'New asset'}
      </h1>

      <form onSubmit={handleSubmit} className="mt-6 space-y-4">
        <div>
          <label htmlFor="tag" className="block text-xs font-medium text-slate-600">
            Tag {!isEdit && <span className="text-red-600">*</span>}
          </label>
          <input
            id="tag"
            required={!isEdit}
            // READ-ONLY WHEN EDITING, and this is a domain rule, not a UI
            // choice. The tag is stencilled on the physical equipment.
            // Renaming it in the database desynchronises the record from the
            // thing in the plant, and the backend enforces the same rule by
            // leaving `tag` out of AssetUpdate entirely.
            readOnly={isEdit}
            maxLength={50}
            value={values.tag}
            onChange={(e) => set('tag', e.target.value)}
            placeholder="PUMP-014"
            aria-invalid={tagError !== null}
            aria-describedby={tagError ? 'tag-error' : 'tag-hint'}
            className={`mt-1 w-full rounded border px-3 py-2 text-sm focus:outline-none ${
              tagError ? 'border-red-400' : 'border-slate-300 focus:border-slate-500'
            } ${isEdit ? 'bg-slate-100 text-slate-500' : ''}`}
          />
          <p id="tag-hint" className="mt-1 text-xs text-slate-500">
            {isEdit
              ? 'The tag is physical identity and cannot be changed here.'
              : 'Uppercased automatically. Must be unique.'}
          </p>
          {tagError && (
            <p id="tag-error" role="alert" className="mt-1 text-xs text-red-700">
              {tagError}
            </p>
          )}
        </div>

        <Text id="name" label="Name" required value={values.name} onChange={(v) => set('name', v)} />
        <Text
          id="location"
          label="Location"
          required
          value={values.location}
          onChange={(v) => set('location', v)}
        />

        <div className="grid gap-4 sm:grid-cols-2">
          <Choice
            id="asset_type"
            label="Type"
            value={values.asset_type}
            options={ASSET_TYPES}
            onChange={(v) => set('asset_type', v as AssetType)}
          />
          <Choice
            id="criticality"
            label="Criticality"
            value={values.criticality}
            options={ASSET_CRITICALITIES}
            onChange={(v) => set('criticality', v as AssetCriticality)}
          />
        </div>

        <div className="grid gap-4 sm:grid-cols-3">
          <Text
            id="manufacturer"
            label="Manufacturer"
            value={values.manufacturer}
            onChange={(v) => set('manufacturer', v)}
          />
          <Text
            id="model_number"
            label="Model"
            value={values.model_number}
            onChange={(v) => set('model_number', v)}
          />
          <Text
            id="serial_number"
            label="Serial"
            value={values.serial_number}
            onChange={(v) => set('serial_number', v)}
          />
        </div>

        <div>
          <label htmlFor="installed_on" className="block text-xs font-medium text-slate-600">
            Installed on
          </label>
          <input
            id="installed_on"
            type="date"
            value={values.installed_on}
            onChange={(e) => set('installed_on', e.target.value)}
            className="mt-1 rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          />
        </div>

        <div>
          <label htmlFor="notes" className="block text-xs font-medium text-slate-600">
            Notes
          </label>
          <textarea
            id="notes"
            rows={4}
            value={values.notes}
            onChange={(e) => set('notes', e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
          />
        </div>

        {formError && (
          <p role="alert" className="rounded bg-red-50 px-3 py-2 text-sm text-red-700">
            {formError}
          </p>
        )}

        <button
          type="submit"
          disabled={saving}
          className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          {saving ? 'Saving…' : isEdit ? 'Save changes' : 'Create asset'}
        </button>
      </form>
    </div>
  )
}

function Text({
  id,
  label,
  value,
  onChange,
  required = false,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  required?: boolean
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs font-medium text-slate-600">
        {label} {required && <span className="text-red-600">*</span>}
      </label>
      <input
        id={id}
        required={required}
        maxLength={200}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
      />
    </div>
  )
}

function Choice({
  id,
  label,
  value,
  options,
  onChange,
}: {
  id: string
  label: string
  value: string
  options: readonly string[]
  onChange: (value: string) => void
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
        className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
      >
        {options.map((option) => (
          <option key={option} value={option}>
            {humanise(option)}
          </option>
        ))}
      </select>
    </div>
  )
}
