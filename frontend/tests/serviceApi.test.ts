/**
 * The two pure functions in the service feature.
 *
 * They are extracted from the components precisely so they can be tested
 * like this — no render, no network, no mocks. Everything asserted here is a
 * bug that would otherwise only show up as a 422 in someone's network tab.
 */

import { describe, expect, it } from 'vitest'

import { buildServiceListQuery, buildServicePatch } from '../src/features/services/api'
import type { Service } from '../src/features/services/types'

const SERVICE: Service = {
  id: 1,
  slug: 'checkout-api',
  name: 'Checkout API',
  service_type: 'api',
  status: 'healthy',
  criticality: 'high',
  team: 'Payments',
  url: 'https://api.example.com/checkout',
  notes: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

describe('buildServiceListQuery', () => {
  it('returns an empty string when there is nothing to send', () => {
    expect(buildServiceListQuery({})).toBe('')
  })

  it('omits an empty search rather than sending it', () => {
    // THE BUG THIS CATCHES. The backend declares `search` with min_length=1,
    // so `?search=` is a 422 while sending nothing is "no filter". Clearing
    // the search box is exactly how a user reaches that state.
    expect(buildServiceListQuery({ search: '' })).toBe('')
    expect(buildServiceListQuery({ search: '   ' })).toBe('')
  })

  it('omits undefined and null filters', () => {
    expect(buildServiceListQuery({ status: undefined, limit: 20 })).toBe('?limit=20')
  })

  it('orders keys deterministically', () => {
    // This string ends up inside a React Query cache key. Without stable
    // ordering, ?a=1&b=2 and ?b=2&a=1 are two cache entries for one view —
    // double the requests, and a stale table whenever they disagree.
    const a = buildServiceListQuery({ status: 'healthy', search: 'api', limit: 20 })
    const b = buildServiceListQuery({ limit: 20, search: 'api', status: 'healthy' })

    expect(a).toBe(b)
    expect(a).toBe('?limit=20&search=api&status=healthy')
  })

  it('encodes values that need it', () => {
    expect(buildServiceListQuery({ search: 'cards & refunds' })).toContain(
      'search=cards+%26+refunds',
    )
  })

  it('keeps a zero rather than treating it as empty', () => {
    // THE FALSY-ZERO TRAP, pinned so a refactor cannot reintroduce it.
    //
    // The guard is `=== undefined || === null` and deliberately NOT a
    // truthiness check. `if (!value) continue` reads cleaner and silently
    // drops `offset: 0` — the first page of every list. It is harmless today
    // only because the backend happens to default offset to 0, which is
    // exactly the kind of accidental correctness that stops being true when
    // someone adds a parameter where 0 is a real, non-default value.
    expect(buildServiceListQuery({ limit: 20, offset: 0 })).toBe('?limit=20&offset=0')
  })
})

describe('buildServicePatch', () => {
  it('sends only what changed', () => {
    const patch = buildServicePatch(SERVICE, {
      name: 'Checkout',
      team: 'Payments',
      criticality: 'high',
    })

    expect(patch).toEqual({ name: 'Checkout' })
  })

  it('sends nothing when nothing changed', () => {
    // An empty patch is how the form knows to skip the request entirely.
    // Sending it would be a round trip and a new updated_at for an edit that
    // did not happen.
    expect(buildServicePatch(SERVICE, { name: SERVICE.name, team: SERVICE.team })).toEqual({})
  })

  it('treats an emptied field as null, not as an empty string', () => {
    // An emptied text input yields "", the server stores null. Sending ""
    // would store an empty string, and then every consumer has to handle two
    // kinds of nothing.
    expect(buildServicePatch(SERVICE, { url: '' })).toEqual({ url: null })
  })

  it('does not report a change when both sides are empty', () => {
    // THE ONE THAT SILENTLY UNDOES THE WHOLE POINT. The notes are null on
    // the server and "" in the form. Without normalising both sides, every
    // save reports a change on every nullable field — and the diff quietly
    // becomes a full overwrite, reintroducing the lost-update problem it
    // exists to prevent.
    expect(buildServicePatch(SERVICE, { notes: '' })).toEqual({})
  })

  it('fills in a field that was previously empty', () => {
    // The inverse of the clearing case above, and the more common action:
    // someone finally writes down what nobody recorded when the service was
    // added. null -> "Asha built it" must register as a change, or the save
    // silently does nothing and they type it again tomorrow.
    expect(buildServicePatch(SERVICE, { notes: 'Asha built it' })).toEqual({
      notes: 'Asha built it',
    })
  })

  it('never includes slug or status', () => {
    // ServiceUpdate sets extra="forbid" and omits both. They are not missing by
    // oversight: alerts use the slug, and status is a transition with its own
    // endpoint. A patch containing either is a 422.
    const patch = buildServicePatch(SERVICE, { name: 'Changed' })

    expect(patch).not.toHaveProperty('slug')
    expect(patch).not.toHaveProperty('status')
  })
})
