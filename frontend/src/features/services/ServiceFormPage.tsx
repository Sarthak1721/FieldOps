/**
 * Add and edit a service. One component, two modes.
 *
 * WHY ONE COMPONENT: the fields, the labels, the validation and the layout
 * are identical. Two files would be one file plus a copy that drifts — the
 * second field added to "create" and forgotten in "edit" is a bug nobody
 * notices for a month.
 *
 * WHERE THE MODES GENUINELY DIFFER is `slug`, and that difference is a domain
 * rule rather than a UI preference. See below.
 */

import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import {
  describeError,
  ErrorState,
  fieldErrors,
  NotFound,
  Spinner,
} from '../../components/Feedback'
import { ApiError } from '../../lib/apiClient'
import { buildServicePatch } from './api'
import { useCreateService, useService, useUpdateService } from './queries'
import {
  SERVICE_CRITICALITIES,
  SERVICE_TYPES,
  humanise,
  type Service,
  type ServiceCriticality,
  type ServiceType,
} from './types'

interface FormState {
  slug: string
  name: string
  service_type: ServiceType
  team: string
  url: string
  criticality: ServiceCriticality
  notes: string
}

const BLANK: FormState = {
  slug: '',
  name: '',
  service_type: 'api',
  team: '',
  url: '',
  criticality: 'medium',
  notes: '',
}

/** Two pages in one route, so that the hooks below never run conditionally. */
export default function ServiceFormPage() {
  const { serviceId } = useParams()
  return serviceId === undefined ? <NewService /> : <EditService id={Number(serviceId)} />
}

function NewService() {
  const navigate = useNavigate()
  const create = useCreateService()

  return (
    <ServiceForm
      title="Add a service"
      cancelTo="/services"
      start={BLANK}
      saving={create.isPending}
      submitLabel="Add service"
      onSubmit={async (values) => {
        const created = await create.mutateAsync({
          ...values,
          url: values.url || null,
          notes: values.notes || null,
        })
        void navigate(`/services/${created.id}`, { replace: true })
      }}
    />
  )
}

function EditService({ id }: { id: number }) {
  const navigate = useNavigate()
  const existing = useService(id)
  const update = useUpdateService(id)

  /**
   * THE RECORD THIS FORM STARTED FROM, kept even when a newer one arrives.
   *
   * What gets sent is the difference between this and the form. Comparing with
   * the LATEST record instead looks equivalent and is not: if a colleague
   * changes the team while this form is open, the old team still in the form
   * would count as an edit, and saving a typo fix in the notes would silently
   * put the old team back.
   */
  const [original, setOriginal] = useState<Service | null>(null)
  if (original === null && existing.data) setOriginal(existing.data)

  if (!Number.isFinite(id)) return <NotFound />
  if (existing.isError && !original) {
    return (
      <ErrorState error={existing.error} onRetry={() => void existing.refetch()} />
    )
  }
  if (!original) return <Spinner label="Loading service" />

  return (
    <ServiceForm
      title={`Edit ${original.name}`}
      cancelTo={`/services/${id}`}
      start={{ ...original, url: original.url ?? '', notes: original.notes ?? '' }}
      slugIsFixed
      saving={update.isPending}
      submitLabel="Save changes"
      onSubmit={async ({ slug: _slug, ...values }) => {
        // A DIFF, not the form's contents. ServiceUpdate sets extra="forbid"
        // and contains neither slug nor status, so posting everything back is
        // a 422 as well as a lost update.
        const patch = buildServicePatch(original, values)

        // Nothing changed. Sending an empty PATCH would still be a round trip
        // and a new updated_at for an edit that did not happen.
        if (Object.keys(patch).length > 0) await update.mutateAsync(patch)
        void navigate(`/services/${id}`, { replace: true })
      }}
    />
  )
}

function ServiceForm({
  title,
  cancelTo,
  start,
  slugIsFixed = false,
  saving,
  submitLabel,
  onSubmit,
}: {
  title: string
  cancelTo: string
  start: FormState
  slugIsFixed?: boolean
  saving: boolean
  submitLabel: string
  onSubmit: (values: FormState) => Promise<void>
}) {
  const [values, setValues] = useState<FormState>({
    // Field by field: `start` may be a whole Service, and its id, status and
    // dates must not travel through the form and back to the server.
    slug: start.slug,
    name: start.name,
    service_type: start.service_type,
    team: start.team,
    url: start.url,
    criticality: start.criticality,
    notes: start.notes,
  })
  const [problems, setProblems] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)

  function set<K extends keyof FormState>(key: K, value: FormState[K]) {
    setValues((previous) => ({ ...previous, [key]: value }))
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setFormError(null)
    setProblems({})

    try {
      await onSubmit(values)
    } catch (err) {
      // A 409 is ALWAYS the slug — it is the only unique constraint on this
      // table. Attaching the message to the field beats a banner at the top
      // of a form the user then has to search for the cause in.
      if (err instanceof ApiError && err.status === 409) {
        setProblems({ slug: err.message })
        return
      }
      const byField = fieldErrors(err)
      setProblems(byField)
      // Only when nothing below can show it: a dropped connection, or a
      // complaint about a field this form does not have.
      if (!Object.keys(byField).some((field) => field in values)) {
        setFormError(describeError(err).message)
      }
    }
  }

  return (
    <div className="max-w-2xl">
      <Link to={cancelTo} className="text-sm text-slate-500 hover:text-slate-900">
        ← Cancel
      </Link>

      <h1 className="mt-3 text-2xl font-semibold tracking-tight text-slate-900">
        {title}
      </h1>

      <form onSubmit={(event) => void handleSubmit(event)} className="mt-6 space-y-4">
        <Text
          id="name"
          label="Name"
          required
          value={values.name}
          problem={problems.name}
          onChange={(v) => set('name', v)}
          placeholder="Checkout API"
        />
        <Text
          id="slug"
          label="Short name"
          required={!slugIsFixed}
          // READ-ONLY WHEN EDITING, and this is a domain rule, not a UI
          // choice. Alerts and scripts call a service by this name, so
          // renaming it would cut every one of them off. The backend enforces
          // the same rule by leaving `slug` out of ServiceUpdate entirely.
          readOnly={slugIsFixed}
          maxLength={50}
          value={values.slug}
          problem={problems.slug}
          hint={
            slugIsFixed
              ? 'Alerts and scripts use this name, so it cannot be changed.'
              : 'What alerts and scripts will call it. Lowercase letters, numbers and hyphens.'
          }
          onChange={(v) => set('slug', v.toLowerCase())}
          placeholder="checkout-api"
        />
        <Text
          id="team"
          label="Team"
          required
          value={values.team}
          problem={problems.team}
          hint="Who looks after it."
          onChange={(v) => set('team', v)}
          placeholder="Payments"
        />

        <div className="grid gap-4 sm:grid-cols-2">
          <Choice
            id="service_type"
            label="Type"
            value={values.service_type}
            options={SERVICE_TYPES}
            onChange={(v) => set('service_type', v as ServiceType)}
          />
          <Choice
            id="criticality"
            label="Importance"
            value={values.criticality}
            options={SERVICE_CRITICALITIES}
            onChange={(v) => set('criticality', v as ServiceCriticality)}
          />
        </div>

        <Text
          id="url"
          label="Address"
          type="url"
          maxLength={500}
          value={values.url}
          problem={problems.url}
          onChange={(v) => set('url', v)}
          placeholder="https://api.example.com/checkout"
        />

        <div>
          <label htmlFor="notes" className="block text-xs font-medium text-slate-600">
            Notes
          </label>
          <textarea
            id="notes"
            rows={4}
            value={values.notes}
            onChange={(e) => set('notes', e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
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
          {saving ? 'Saving…' : submitLabel}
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
  readOnly = false,
  type = 'text',
  maxLength = 200,
  placeholder,
  hint,
  problem,
}: {
  id: string
  label: string
  value: string
  onChange: (value: string) => void
  required?: boolean
  readOnly?: boolean
  type?: 'text' | 'url'
  maxLength?: number
  placeholder?: string
  hint?: string
  problem?: string
}) {
  const describedBy = [hint && `${id}-hint`, problem && `${id}-problem`]
    .filter(Boolean)
    .join(' ')

  return (
    <div>
      <label htmlFor={id} className="block text-xs font-medium text-slate-600">
        {label} {required && <span className="text-red-600">*</span>}
      </label>
      <input
        id={id}
        type={type}
        required={required}
        readOnly={readOnly}
        maxLength={maxLength}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        aria-invalid={problem !== undefined}
        aria-describedby={describedBy || undefined}
        className={`mt-1 w-full rounded border px-3 py-2 text-sm focus:outline-none ${
          problem ? 'border-red-400' : 'border-slate-300 focus:border-slate-500'
        } ${readOnly ? 'bg-slate-100 text-slate-600' : 'bg-white'}`}
      />
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-xs text-slate-500">
          {hint}
        </p>
      )}
      {problem && (
        <p id={`${id}-problem`} role="alert" className="mt-1 text-xs text-red-700">
          {problem}
        </p>
      )}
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
        className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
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
