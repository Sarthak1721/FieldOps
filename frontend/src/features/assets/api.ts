/**
 * Asset API calls, plus the two pure functions worth testing on their own.
 *
 * The transport lives in lib/apiClient. This file knows only about URLs and
 * shapes, which is what makes `buildAssetListQuery` and `buildAssetPatch`
 * testable with no network, no React and no mocks.
 */

import { api } from '../../lib/apiClient'
import type {
  Asset,
  AssetCreate,
  AssetListParams,
  AssetPage,
  AssetStatus,
  AssetUpdate,
} from './types'

/**
 * Turn list parameters into a query string, omitting anything empty.
 *
 * OMITTING IS NOT COSMETIC. `?search=` is a present-but-empty parameter, and
 * the backend declares `search` with `min_length=1` — so sending the empty
 * string is a 422, while sending nothing at all is "no filter". Clearing a
 * search box is exactly how you reach that state, which makes it a bug users
 * find immediately and developers never do.
 *
 * Sorted keys so the same view always produces the same string. That matters
 * more than it looks: this string ends up inside a React Query cache key, and
 * `?a=1&b=2` and `?b=2&a=1` would otherwise be two cache entries for one view.
 */
export function buildAssetListQuery(params: AssetListParams): string {
  const search = new URLSearchParams()

  for (const [key, value] of Object.entries(params).sort(([a], [b]) =>
    a.localeCompare(b),
  )) {
    if (value === undefined || value === null) continue
    const asString = String(value).trim()
    if (asString === '') continue
    search.set(key, asString)
  }

  const query = search.toString()
  return query === '' ? '' : `?${query}`
}

/**
 * Build a PATCH body containing ONLY the fields that actually changed.
 *
 * THREE REASONS, in increasing order of how much they will cost you:
 *
 * 1. It is what PATCH means. The backend reads it with
 *    `model_dump(exclude_unset=True)` — the keys the client actually sent —
 *    so an absent key means "leave it alone" and an explicit null means
 *    "clear it". Sending everything makes those two indistinguishable.
 *
 * 2. `AssetUpdate` sets `extra="forbid"` and contains neither `tag` nor
 *    `status`. Posting the form's full contents back is therefore a 422, not
 *    a harmless no-op — tag is physical identity, and status is a state
 *    transition with its own endpoint and its own rules.
 *
 * 3. LOST UPDATES. Sending every field means sending values you last read
 *    thirty seconds ago, silently overwriting a colleague's edit to a field
 *    you never touched. A diff can only clobber what you actually changed.
 */
export function buildAssetPatch(
  original: Asset,
  edited: AssetUpdate,
): AssetUpdate {
  const patch: Record<string, unknown> = {}
  const before = original as unknown as Record<string, unknown>
  const after = edited as unknown as Record<string, unknown>

  for (const key of Object.keys(after)) {
    // Normalise "" to null on BOTH sides before comparing. An emptied text
    // input yields "" while the server stores null, so a strict comparison
    // would report a change on every save and send fields nobody touched —
    // quietly turning a diff back into a full overwrite.
    const next = after[key] === '' ? null : after[key]
    const current = before[key] === '' ? null : before[key]

    if (next !== current) {
      patch[key] = next
    }
  }

  return patch as AssetUpdate
}

export function listAssets(params: AssetListParams): Promise<AssetPage> {
  return api.get<AssetPage>(`/assets${buildAssetListQuery(params)}`)
}

export function getAsset(id: number): Promise<Asset> {
  return api.get<Asset>(`/assets/${id}`)
}

export function createAsset(body: AssetCreate): Promise<Asset> {
  return api.post<Asset>('/assets', body)
}

export function updateAsset(id: number, body: AssetUpdate): Promise<Asset> {
  return api.patch<Asset>(`/assets/${id}`, body)
}

/**
 * Status is its own endpoint, not a field in the PATCH above.
 *
 * Changing status is a TRANSITION with rules attached — and later with side
 * effects like closing open work orders. Folding it into the generic update
 * would mean re-evaluating all of that on a request that might only be fixing
 * a typo in `notes`.
 */
export function changeAssetStatus(
  id: number,
  status: AssetStatus,
  reason?: string,
): Promise<Asset> {
  return api.patch<Asset>(`/assets/${id}/status`, { status, reason: reason || null })
}

export function deleteAsset(id: number): Promise<void> {
  return api.delete<void>(`/assets/${id}`)
}
