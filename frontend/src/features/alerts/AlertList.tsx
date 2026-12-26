/**
 * What exactly is wrong, in the words of the monitoring system.
 *
 * For an incident that nobody has described, this is the description.
 */

import { useState } from 'react'

import { isWebAddress } from '../../lib/links'
import { durationBetween, formatMoment } from '../../lib/time'
import type { Alert } from './types'

/** Fifty pods with the same problem would push everything else off the page. */
const SHOWN_AT_FIRST = 5

export function AlertList({ alerts, total }: { alerts: Alert[]; total: number }) {
  const [isOpen, setIsOpen] = useState(false)
  const shown = isOpen ? alerts : alerts.slice(0, SHOWN_AT_FIRST)

  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-white text-sm">
      <ul className="divide-y divide-slate-100">
        {shown.map((alert) => (
          <AlertRow key={alert.id} alert={alert} />
        ))}
      </ul>
      {total > shown.length && (
        <p className="border-t border-slate-100 px-4 py-3 text-slate-500">
          {isOpen ? (
            `The other ${total - shown.length} are not listed.`
          ) : (
            <button
              type="button"
              onClick={() => setIsOpen(true)}
              className="font-medium text-slate-800 underline underline-offset-2"
            >
              Show {total - shown.length} more
            </button>
          )}
        </p>
      )}
    </div>
  )
}

function AlertRow({ alert }: { alert: Alert }) {
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <p className="min-w-0 font-medium break-words text-slate-800">{alert.name}</p>
        <p className="text-slate-500">
          {alert.ended_at === null
            ? `Since ${formatMoment(alert.started_at)}`
            : `Stopped after ${durationBetween(alert.started_at, alert.ended_at)}`}
        </p>
      </div>

      {alert.description && (
        <p className="mt-1 break-words whitespace-pre-wrap text-slate-700">
          {alert.description}
        </p>
      )}

      <dl className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {/* Always in the same order, so that the difference between two pods is
            in the same place in both rows. The database does not keep one. */}
        {Object.keys(alert.labels)
          .sort()
          .map((label) => (
            <div key={label} className="min-w-0">
              <dt className="inline text-slate-500">{label}</dt>{' '}
              <dd className="inline font-mono break-all text-slate-700">
                {alert.labels[label]}
              </dd>
            </div>
          ))}
      </dl>

      {alert.source_url && isWebAddress(alert.source_url) && (
        <a
          href={alert.source_url}
          target="_blank"
          rel="noreferrer"
          className="mt-1 inline-block text-xs text-slate-600 underline underline-offset-2 hover:text-slate-900"
        >
          Open in monitoring
        </a>
      )}
    </li>
  )
}
