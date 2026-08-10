/**
 * The encoding between the browser's URL and the API's list parameters.
 *
 * WHY THIS IS NOT INSIDE THE COMPONENT
 *
 * It is pure, it is the only place that knows the URL vocabulary, and it
 * parses UNTRUSTED INPUT. A URL is user input in the fullest sense — typed,
 * bookmarked from an older build of the app, pasted from a colleague, or
 * crafted. Extracting it means the validation can be tested exhaustively
 * without rendering anything.
 *
 * The short URL names (`q`, `type`, `sort`) are deliberate and are NOT the
 * API's names. The URL is a user-facing surface that people read and edit;
 * the API contract is a separate thing that can change without breaking
 * everyone's bookmarks. This function is the seam between them.
 */

import {
  ASSET_SORT_FIELDS,
  ASSET_STATUSES,
  ASSET_TYPES,
  PAGE_SIZE,
  type AssetListParams,
  type AssetSortField,
  type AssetStatus,
  type AssetType,
} from './types'

function inList<T extends string>(
  list: readonly T[],
  value: string | null,
): T | undefined {
  if (value === null) return undefined
  return (list as readonly string[]).includes(value) ? (value as T) : undefined
}

/**
 * Read list parameters out of a URL, discarding anything invalid.
 *
 * FALLING BACK RATHER THAN ERRORING is the right choice here: a stale
 * bookmark should show a sensible list, not an error page. But note that
 * "discard" is doing real work — `?status=banana` would otherwise reach the
 * API and come back 422, and `?limit=99999` is a request to materialise the
 * table into memory that the client should never even attempt. The backend
 * caps both; the client should not be relying on that.
 */
export function parseListParams(search: URLSearchParams): AssetListParams {
  // `Number('abc')` is NaN and `NaN || 1` is 1, which is why the `|| 1` is
  // there rather than a separate isNaN check. Math.max then handles `?page=0`
  // and `?page=-5`, both of which would otherwise produce a negative offset.
  const page = Math.max(1, Number(search.get('page') ?? '1') || 1)

  return {
    // An empty or whitespace-only `q` becomes undefined, not "". The backend
    // declares search with min_length=1, so sending the empty string is a
    // 422 while omitting it means "no filter" — and clearing the search box
    // is exactly how a user reaches that state.
    search: search.get('q')?.trim() || undefined,
    status: inList<AssetStatus>(ASSET_STATUSES, search.get('status')),
    asset_type: inList<AssetType>(ASSET_TYPES, search.get('type')),
    sort_by:
      inList<AssetSortField>(ASSET_SORT_FIELDS, search.get('sort')) ?? 'created_at',
    sort_order: search.get('order') === 'asc' ? 'asc' : 'desc',
    limit: PAGE_SIZE,
    offset: (page - 1) * PAGE_SIZE,
  }
}

/** Which page number an offset represents, for rendering "Page 3 of 7". */
export function pageFromOffset(offset: number | undefined): number {
  return Math.floor((offset ?? 0) / PAGE_SIZE) + 1
}
