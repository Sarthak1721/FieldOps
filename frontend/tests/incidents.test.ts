/** The pure parts of the incident screens: no rendering, no network. */

import { act, renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import {
  askLink,
  buildIncidentQuery,
  describeSituation,
  parseState,
} from '../src/features/incidents/api'
import { durationBetween, formatDuration, useNow } from '../src/lib/time'

describe('describeSituation', () => {
  it('names what is down', () => {
    expect(describeSituation(['Checkout API'], 1)).toBe('Checkout API is down')
    expect(describeSituation(['Checkout API', 'Orders database'], 2)).toBe(
      'Checkout API and Orders database are down',
    )
  })

  it('counts them once naming them stops being readable', () => {
    expect(describeSituation(['A', 'B', 'C'], 3)).toBe('3 services are down')
  })

  it('does not call it all clear while there is a warning', () => {
    expect(describeSituation([], 2)).toBe('Nothing is down')
    expect(describeSituation([], 0)).toBe('Nothing is broken right now')
  })
})

describe('the state filter', () => {
  it('shows what is broken for a link nobody can make sense of', () => {
    expect(parseState(null)).toBe('unresolved')
    expect(parseState('banana')).toBe('unresolved')
    // A real status, but not something the list can be narrowed to.
    expect(parseState('acknowledged')).toBe('unresolved')
    expect(parseState('resolved')).toBe('resolved')
  })

  it('leaves "all" out, because the API refuses the word', () => {
    expect(buildIncidentQuery({ state: 'all' })).toBe('?limit=20&offset=0')
    expect(buildIncidentQuery({ state: 'unresolved', offset: 20 })).toBe(
      '?state=unresolved&limit=20&offset=20',
    )
  })
})

describe('askLink', () => {
  const service = { id: 4, slug: 'orders-db', name: 'Orders', status: 'down' as const }
  const question = (title: string) =>
    new URLSearchParams(askLink({ title, service }).split('?')[1]).get('q')

  it('keeps the service, so only its guides are searched', () => {
    expect(askLink({ title: 'Disk full', service })).toContain('service=4')
  })

  it('makes a question out of the title', () => {
    expect(question('Disk is 85% full')).toBe('Disk is 85% full: what should I do?')
  })

  it('does not end up with two kinds of punctuation in a row', () => {
    expect(question('Why is it slow? ')).toBe('Why is it slow: what should I do?')
    expect(question('It is on fire!!!')).toBe('It is on fire: what should I do?')
  })

  it('survives characters that mean something in a URL', () => {
    expect(question('Cards & refunds #2 fail + retry')).toBe(
      'Cards & refunds #2 fail + retry: what should I do?',
    )
  })
})

describe('formatDuration', () => {
  const MIN = 60_000

  it.each([
    [59_999, '< 1 min'],
    [MIN, '1 min'],
    [59 * MIN, '59 min'],
    [60 * MIN, '1 h'],
    [185 * MIN, '3 h 5 min'],
    [24 * 60 * MIN, '1 day'],
    [(2 * 24 + 4) * 60 * MIN, '2 days 4 h'],
  ])('%i ms is "%s"', (milliseconds, expected) => {
    expect(formatDuration(milliseconds)).toBe(expected)
  })

  it('never shows a negative time', () => {
    // Two clocks are never quite the same, so an incident opened a moment ago
    // can lie slightly in this computer's future.
    expect(formatDuration(-90_000)).toBe('< 1 min')
  })

  it('compares instants, whatever zone they are written in', () => {
    expect(durationBetween('2026-01-05T04:00:00Z', '2026-01-05T09:42:00+05:30')).toBe('12 min')
  })
})

describe('useNow', () => {
  it('moves on by itself, so "12 min" does not stay "12 min"', () => {
    vi.useFakeTimers()
    try {
      const { result } = renderHook(() => useNow())
      const before = result.current

      act(() => vi.advanceTimersByTime(60_000))

      expect(result.current - before).toBe(60_000)
    } finally {
      vi.useRealTimers()
    }
  })
})
