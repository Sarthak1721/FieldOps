/** Showing how long things took, and how long they have been going on. */

import { useEffect, useState } from 'react'

const MINUTE = 60_000
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR

/**
 * "12 min", "3 h 5 min", "2 days 4 h". Two units at most: nobody deciding
 * whether to wake somebody up needs the seconds.
 *
 * NEGATIVE BECOMES ZERO, because it does happen. Start times come from the
 * server and "now" comes from this computer, and two clocks are never quite the
 * same. An incident opened a moment ago on a laptop running slow would
 * otherwise be "-1 min" old.
 */
export function formatDuration(milliseconds: number): string {
  const total = Math.max(0, milliseconds)

  if (total < MINUTE) return '< 1 min'
  if (total < HOUR) return `${Math.floor(total / MINUTE)} min`
  if (total < DAY) {
    const minutes = Math.floor((total % HOUR) / MINUTE)
    return joined(`${Math.floor(total / HOUR)} h`, minutes, 'min')
  }

  const days = Math.floor(total / DAY)
  const hours = Math.floor((total % DAY) / HOUR)
  return joined(`${days} day${days === 1 ? '' : 's'}`, hours, 'h')
}

function joined(first: string, rest: number, unit: string): string {
  return rest === 0 ? first : `${first} ${rest} ${unit}`
}

/** From one ISO timestamp to another, or to "now" in milliseconds. */
export function durationBetween(start: string, end: string | number): string {
  const until = typeof end === 'number' ? end : Date.parse(end)
  return formatDuration(until - Date.parse(start))
}

/** "26 Dec 2026, 14:02", in the reader's own language and time zone. */
export function formatMoment(iso: string): string {
  return new Date(iso).toLocaleString([], {
    dateStyle: 'medium',
    timeStyle: 'short',
  })
}

/**
 * The current time, as state, so that "12 min" becomes "13 min" by itself.
 *
 * React only draws again when something changes, and time passing is not a
 * change it knows about. When the list is refreshed and comes back identical,
 * nothing is redrawn either, so a page left open overnight would still say
 * "12 min" in the morning.
 */
export function useNow(everyMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), everyMs)
    return () => clearInterval(timer)
  }, [everyMs])

  return now
}
