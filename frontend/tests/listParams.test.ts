/**
 * Tests for the URL → API-parameter encoding.
 *
 * A URL IS UNTRUSTED INPUT. Hand-edited, bookmarked from an older build,
 * pasted from a colleague, or crafted. Everything here is a value a real
 * browser can carry to this function, and most of them are 422s or worse if
 * they reach the API unfiltered.
 */

import { describe, expect, it } from 'vitest'

import { pageFromOffset, parseListParams } from '../src/features/services/listParams'
import { PAGE_SIZE } from '../src/features/services/types'

const parse = (query: string) => parseListParams(new URLSearchParams(query))

describe('parseListParams', () => {
  it('defaults to newest first, page one', () => {
    expect(parse('')).toEqual({
      search: undefined,
      status: undefined,
      service_type: undefined,
      sort_by: 'created_at',
      sort_order: 'desc',
      limit: PAGE_SIZE,
      offset: 0,
    })
  })

  it('reads valid filters', () => {
    const params = parse('q=checkout&status=down&type=database&sort=slug&order=asc')

    expect(params.search).toBe('checkout')
    expect(params.status).toBe('down')
    expect(params.service_type).toBe('database')
    expect(params.sort_by).toBe('slug')
    expect(params.sort_order).toBe('asc')
  })

  it('discards a status that is not in the allowlist', () => {
    // Would be a 422 from the API. Falling back shows a sensible list, which
    // is the right behaviour for a stale bookmark.
    expect(parse('status=banana').status).toBeUndefined()
  })

  it('discards a sort field that is not in the allowlist', () => {
    // THE SECURITY-ADJACENT ONE. A sort key is an SQL IDENTIFIER and cannot
    // be parameterised, so the backend defends with an Enum allowlist.
    // Mirroring it here means the client cannot even ask.
    expect(parse('sort=notes').sort_by).toBe('created_at')
    expect(parse('sort=password').sort_by).toBe('created_at')
  })

  it('treats any order other than asc as desc', () => {
    expect(parse('order=asc').sort_order).toBe('asc')
    expect(parse('order=sideways').sort_order).toBe('desc')
    expect(parse('order=ASC').sort_order).toBe('desc')
  })

  it('turns a blank search into no filter at all', () => {
    // `search` is declared min_length=1 on the backend, so "" is a 422 while
    // absent means "no filter". Clearing the search box produces exactly this.
    expect(parse('q=').search).toBeUndefined()
    expect(parse('q=%20%20').search).toBeUndefined()
  })

  it('trims the search term', () => {
    expect(parse('q=%20checkout%20').search).toBe('checkout')
  })

  it('never produces a negative offset', () => {
    // A negative offset is a 422, and `?page=0` is a URL anyone can type or
    // arrive at by decrementing a page number one time too many.
    expect(parse('page=0').offset).toBe(0)
    expect(parse('page=-5').offset).toBe(0)
  })

  it('survives a page that is not a whole number', () => {
    expect(parse('page=abc').offset).toBe(0)
    expect(parse('page=NaN').offset).toBe(0)
    // 1.5 used to become offset 10, and 1.51 offset 10.2, which is a 422.
    expect(parse('page=1.5').offset).toBe(0)
    expect(parse('page=1e300').offset).toBe(0)
  })

  it('computes the offset from the page', () => {
    expect(parse('page=3').offset).toBe(PAGE_SIZE * 2)
  })

  it('always sends our page size, never one taken from the URL', () => {
    // `limit` is deliberately NOT read from the URL. The backend caps it at
    // 100, but a client that asks for 100 rows because a bookmark said so is
    // still doing something nobody chose.
    expect(parse('limit=99999').limit).toBe(PAGE_SIZE)
  })
})

describe('pageFromOffset', () => {
  it('is the inverse of the page → offset calculation', () => {
    for (const page of [1, 2, 7, 42]) {
      expect(pageFromOffset(parse(`page=${page}`).offset)).toBe(page)
    }
  })

  it('treats a missing offset as page one', () => {
    expect(pageFromOffset(undefined)).toBe(1)
  })
})
