/**
 * Connect the monitoring system of a service, so that it opens incidents itself.
 *
 * ONLY LEADS AND ADMINS CAN, but everybody sees whether it is connected and when
 * it last said something. "Why did nobody open an incident?" is a question for
 * whoever was on call, and this is where the answer is.
 */

import { useEffect, useRef, useState } from 'react'

import { describeError, ErrorState, Spinner } from '../../components/Feedback'
import { durationBetween, formatMoment, useNow } from '../../lib/time'
import type { Service } from '../services/types'
import { ALERTS_ADDRESS, alertmanagerReceiver } from './api'
import { useAlertKey, useCreateAlertKey, useDeleteAlertKey } from './queries'
import type { AlertKey } from './types'

const outlined =
  'rounded border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 hover:bg-slate-100 disabled:opacity-50'

export function AlertsPanel({ service, canEdit }: { service: Service; canEdit: boolean }) {
  const alertKey = useAlertKey(service.id)
  const create = useCreateAlertKey(service.id)
  const remove = useDeleteAlertKey(service.id)
  const failure = create.error ?? remove.error

  function handleCreate() {
    remove.reset()
    create.mutate()
  }

  function handleReplace() {
    const question =
      `Replace the key of ${service.name}? The old one stops working at once, and ` +
      'alerts are refused until your monitoring has the new one.'
    if (window.confirm(question)) handleCreate()
  }

  function handleRemove() {
    const question = `Remove the key of ${service.name}? Alerts will no longer open incidents here.`
    if (!window.confirm(question)) return
    create.reset()
    remove.mutate()
  }

  return (
    <section className="mt-8">
      <h2 className="text-base font-semibold text-slate-900">Alerts</h2>

      {alertKey.isLoading && <Spinner label="Loading alerts" />}
      {alertKey.isError && alertKey.data === undefined && (
        <div className="mt-3">
          <ErrorState error={alertKey.error} onRetry={() => void alertKey.refetch()} />
        </div>
      )}

      {alertKey.data === null && (
        <>
          <p className="mt-1 text-sm text-slate-500">
            {canEdit
              ? 'Prometheus Alertmanager, Grafana or a script of your own can open incidents here by itself. It needs a key for that.'
              : 'No monitoring is connected, so somebody has to open every incident. A lead can change that.'}
          </p>
          {canEdit && (
            <button
              type="button"
              disabled={create.isPending}
              onClick={handleCreate}
              className={`mt-3 ${outlined}`}
            >
              Create a key
            </button>
          )}
        </>
      )}

      {alertKey.data && (
        <>
          <Connection alertKey={alertKey.data} />
          {create.data && (
            <NewKey
              key={create.data.key}
              secret={create.data.key}
              slug={service.slug}
              onDone={create.reset}
            />
          )}
          {canEdit && !create.data && (
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={create.isPending}
                onClick={handleReplace}
                className={outlined}
              >
                Replace the key
              </button>
              <button
                type="button"
                disabled={remove.isPending}
                onClick={handleRemove}
                className={outlined}
              >
                Remove the key
              </button>
            </div>
          )}
        </>
      )}

      {failure && (
        <p role="alert" className="mt-3 text-sm text-red-700">
          {describeError(failure).message}
        </p>
      )}
    </section>
  )
}

function Connection({ alertKey }: { alertKey: AlertKey }) {
  const now = useNow()

  return (
    <p className="mt-1 text-sm text-slate-500">
      {/* NOT A WARNING, however long ago it was. A monitoring system has nothing
          to say while nothing is wrong. */}
      {alertKey.last_used_at === null
        ? 'Nothing has arrived yet.'
        : `Alerts open incidents here. The last message came ${durationBetween(alertKey.last_used_at, now)} ago.`}{' '}
      {alertKey.created_by.full_name} created the key on {formatMoment(alertKey.created_at)}.
    </p>
  )
}

function NewKey({
  secret,
  slug,
  onDone,
}: {
  secret: string
  slug: string
  onDone: () => void
}) {
  // The button that somebody has just pressed is gone, and a keyboard or a screen
  // reader would be left standing nowhere.
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => box.current?.focus(), [])

  return (
    <div
      ref={box}
      tabIndex={-1}
      role="group"
      aria-labelledby="new-key"
      className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950 focus:outline-none"
    >
      <p id="new-key" className="font-semibold">
        Copy the key now. It is not shown again.
      </p>

      <dl className="mt-3 grid gap-x-4 gap-y-3 sm:grid-cols-[auto_1fr]">
        <dt>Address</dt>
        <dd className="font-mono break-all">{ALERTS_ADDRESS}</dd>
        <dt>Key</dt>
        <dd>
          <span className="font-mono break-all">{secret}</span>
          <CopyButton text={secret} what="key" />
        </dd>
      </dl>

      <p className="mt-4">
        For Alertmanager, add this to alertmanager.yml, and a route that leads to it:
      </p>
      <pre className="mt-2 rounded bg-white px-3 py-2 font-mono text-xs break-all whitespace-pre-wrap text-slate-800">
        {alertmanagerReceiver(slug, secret)}
      </pre>
      <CopyButton text={alertmanagerReceiver(slug, secret)} what="settings" />

      <button
        type="button"
        onClick={onDone}
        className="mt-4 block rounded bg-slate-900 px-3 py-2 font-medium text-white hover:bg-slate-800"
      >
        I have copied it
      </button>
    </div>
  )
}

function CopyButton({ text, what }: { text: string; what: string }) {
  const [isCopied, setIsCopied] = useState(false)

  // Browsers only have a clipboard on https and on this computer. Everywhere
  // else the text can still be selected.
  if (!navigator.clipboard) return null

  async function handleCopy() {
    await navigator.clipboard.writeText(text)
    setIsCopied(true)
  }

  return (
    <button
      type="button"
      onClick={() => void handleCopy()}
      className="mt-2 block rounded border border-amber-300 bg-white px-3 py-1 text-sm text-amber-950 hover:bg-amber-100"
    >
      {isCopied ? 'Copied' : `Copy the ${what}`}
    </button>
  )
}
