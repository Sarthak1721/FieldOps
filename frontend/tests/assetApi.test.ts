/**
 * The two pure functions in the asset feature.
 *
 * They are extracted from the components precisely so they can be tested
 * like this — no render, no network, no mocks. Everything asserted here is a
 * bug that would otherwise only show up as a 422 in someone's network tab.
 */

import { describe, expect, it } from 'vitest'

import { buildAssetListQuery, buildAssetPatch } from '../src/features/assets/api'
import type { Asset } from '../src/features/assets/types'

const ASSET: Asset = {
  id: 1,
  tag: 'PUMP-014',
  name: 'Feed Pump A',
  asset_type: 'pump',
  status: 'operational',
  criticality: 'high',
  location: 'Building 4',
  manufacturer: 'Grundfos',
  model_number: null,
  serial_number: null,
  installed_on: '2020-03-01',
  notes: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
}

describe('buildAssetListQuery', () => {
  it('returns an empty string when there is nothing to send', () => {
    expect(buildAssetListQuery({})).toBe('')
  })

  it('omits an empty search rather than sending it', () => {
    // THE BUG THIS CATCHES. The backend declares `search` with min_length=1,
    // so `?search=` is a 422 while sending nothing is "no filter". Clearing
    // the search box is exactly how a user reaches that state.
    expect(buildAssetListQuery({ search: '' })).toBe('')
    expect(buildAssetListQuery({ search: '   ' })).toBe('')
  })

  it('omits undefined and null filters', () => {
    expect(buildAssetListQuery({ status: undefined, limit: 20 })).toBe('?limit=20')
  })

  it('orders keys deterministically', () => {
    // This string ends up inside a React Query cache key. Without stable
    // ordering, ?a=1&b=2 and ?b=2&a=1 are two cache entries for one view —
    // double the requests, and a stale table whenever they disagree.
    const a = buildAssetListQuery({ status: 'operational', search: 'pump', limit: 20 })
    const b = buildAssetListQuery({ limit: 20, search: 'pump', status: 'operational' })

    expect(a).toBe(b)
    expect(a).toBe('?limit=20&search=pump&status=operational')
  })

  it('encodes values that need it', () => {
    expect(buildAssetListQuery({ search: 'pump house & valve' })).toContain(
      'search=pump+house+%26+valve',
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
    expect(buildAssetListQuery({ limit: 20, offset: 0 })).toBe('?limit=20&offset=0')
  })
})

describe('buildAssetPatch', () => {
  it('sends only what changed', () => {
    const patch = buildAssetPatch(ASSET, {
      name: 'Feed Pump B',
      location: 'Building 4',
      criticality: 'high',
    })

    expect(patch).toEqual({ name: 'Feed Pump B' })
  })

  it('sends nothing when nothing changed', () => {
    // An empty patch is how the form knows to skip the request entirely.
    // Sending it would be a round trip and a new updated_at for an edit that
    // did not happen.
    expect(buildAssetPatch(ASSET, { name: ASSET.name, location: ASSET.location })).toEqual({})
  })

  it('treats an emptied field as null, not as an empty string', () => {
    // An emptied text input yields "", the server stores null. Sending ""
    // would store an empty string, and then every consumer has to handle two
    // kinds of nothing.
    expect(buildAssetPatch(ASSET, { manufacturer: '' })).toEqual({ manufacturer: null })
  })

  it('does not report a change when both sides are empty', () => {
    // THE ONE THAT SILENTLY UNDOES THE WHOLE POINT. model_number is null on
    // the server and "" in the form. Without normalising both sides, every
    // save reports a change on every nullable field — and the diff quietly
    // becomes a full overwrite, reintroducing the lost-update problem it
    // exists to prevent.
    expect(buildAssetPatch(ASSET, { model_number: '', serial_number: '' })).toEqual({})
  })

  it('fills in a field that was previously empty', () => {
    // The inverse of the clearing case above, and the more common action:
    // someone finally types in the model number nobody recorded at
    // commissioning. null -> "ABC-1" must register as a change, or the save
    // silently does nothing and the user retypes it tomorrow.
    expect(buildAssetPatch(ASSET, { model_number: 'ABC-1' })).toEqual({
      model_number: 'ABC-1',
    })
  })

  it('never includes tag or status', () => {
    // AssetUpdate sets extra="forbid" and omits both. They are not missing by
    // oversight: tag is physical identity, status is a transition with its own
    // endpoint. A patch containing either is a 422.
    const patch = buildAssetPatch(ASSET, { name: 'Changed' })

    expect(patch).not.toHaveProperty('tag')
    expect(patch).not.toHaveProperty('status')
  })
})
