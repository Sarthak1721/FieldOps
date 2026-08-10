/**
 * Log an inspection against an asset.
 *
 * THE PERMISSION STORY THIS FORM TELLS: technicians may submit it.
 *
 * It is the only write in the system they are trusted with, and that is
 * correct — logging inspections is their job, editing the asset register is
 * not. Permissions should follow what people actually do rather than a single
 * "can write" flag, and this is the screen where that shows.
 */

import { useState, type FormEvent } from 'react'

import { ResultBadge } from '../../components/Badge'
import { describeError } from '../../components/Feedback'
import { humanise } from '../assets/types'
import { useCreateInspection } from './queries'
import { INSPECTION_RESULTS, type InspectionResult } from './types'

export function InspectionForm({
  assetId,
  disabled,
  disabledReason,
}: {
  assetId: number
  disabled?: boolean
  disabledReason?: string
}) {
  const create = useCreateInspection(assetId)

  const [result, setResult] = useState<InspectionResult>('pass')
  const [findings, setFindings] = useState('')
  const [performedAt, setPerformedAt] = useState('')
  const [error, setError] = useState<string | null>(null)

  if (disabled) {
    return (
      <p className="rounded border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600">
        {disabledReason ?? 'Inspections cannot be logged for this asset.'}
      </p>
    )
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setError(null)

    try {
      await create.mutateAsync({
        result,
        // Empty textarea means "nothing to note", which is null on the wire.
        // Sending "" would store an empty string, and then every consumer has
        // to check for two different kinds of nothing.
        findings: findings.trim() === '' ? null : findings.trim(),
        // A datetime-local value has no timezone. new Date() interprets it in
        // the BROWSER's zone, and toISOString converts to UTC — which is what
        // the server stores. Sending the raw string would record 09:00 UTC
        // for someone who meant 09:00 local, and the error is invisible until
        // someone in another timezone reads the record.
        performed_at: performedAt === '' ? null : new Date(performedAt).toISOString(),
      })

      setFindings('')
      setPerformedAt('')
      setResult('pass')
    } catch (err) {
      // The backend 422s a future date and a decommissioned asset, with a
      // specific message for each. Surfacing it beats "could not save".
      setError(describeError(err).message)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="rounded-lg border border-slate-200 bg-white p-4">
      <h3 className="text-sm font-semibold text-slate-900">Log an inspection</h3>

      <fieldset className="mt-3">
        <legend className="text-xs font-medium text-slate-600">Result</legend>
        {/* RADIOS, NOT A DROPDOWN. Three options, all of which should be
            visible at once: the outcome is the most consequential field on
            the form, and a closed <select> hides two thirds of the decision
            behind a click. */}
        <div className="mt-2 flex flex-wrap gap-4">
          {INSPECTION_RESULTS.map((option) => (
            <label key={option} className="flex items-center gap-2 text-sm">
              <input
                type="radio"
                name="result"
                value={option}
                checked={result === option}
                onChange={() => setResult(option)}
              />
              <ResultBadge value={option} />
            </label>
          ))}
        </div>
      </fieldset>

      <label htmlFor="findings" className="mt-4 block text-xs font-medium text-slate-600">
        Findings <span className="font-normal text-slate-400">(optional)</span>
      </label>
      <textarea
        id="findings"
        rows={3}
        maxLength={5000}
        value={findings}
        onChange={(e) => setFindings(e.target.value)}
        placeholder="What did you observe?"
        className="mt-1 w-full rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
      />

      <label htmlFor="performed_at" className="mt-4 block text-xs font-medium text-slate-600">
        Performed at{' '}
        <span className="font-normal text-slate-400">(optional — defaults to now)</span>
      </label>
      <input
        id="performed_at"
        type="datetime-local"
        value={performedAt}
        onChange={(e) => setPerformedAt(e.target.value)}
        className="mt-1 rounded border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none"
      />

      {error && (
        <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      <button
        type="submit"
        disabled={create.isPending}
        className="mt-4 rounded bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
      >
        {create.isPending ? 'Saving…' : `Log ${humanise(result).toLowerCase()}`}
      </button>
    </form>
  )
}
