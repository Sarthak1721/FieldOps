/**
 * Tests for the post-login redirect guard.
 *
 * Every case below is a real open-redirect bypass that has worked against
 * real applications. The naive check — "does it start with a slash?" — passes
 * three of them.
 */

import { describe, expect, it } from 'vitest'

import { DEFAULT_REDIRECT, safeRedirectPath } from '../src/lib/redirect'

describe('safeRedirectPath', () => {
  it('keeps an ordinary in-app path', () => {
    expect(safeRedirectPath('/services/42')).toBe('/services/42')
  })

  it('keeps a path with a query string and hash', () => {
    expect(safeRedirectPath('/services?sort=slug#top')).toBe('/services?sort=slug#top')
  })

  it('falls back when there is no destination', () => {
    expect(safeRedirectPath(undefined)).toBe(DEFAULT_REDIRECT)
    expect(safeRedirectPath(null)).toBe(DEFAULT_REDIRECT)
  })

  it('rejects a non-string, whatever it is', () => {
    // location.state is typed `any` by the router and comes from history,
    // which anyone can write to via history.pushState. An object here would
    // otherwise reach navigate() and throw somewhere unhelpful.
    expect(safeRedirectPath({ pathname: '/services' })).toBe(DEFAULT_REDIRECT)
    expect(safeRedirectPath(42)).toBe(DEFAULT_REDIRECT)
  })

  it('rejects an absolute URL to another origin', () => {
    expect(safeRedirectPath('https://evil.example/login')).toBe(DEFAULT_REDIRECT)
  })

  it('rejects a javascript: URL', () => {
    // THE "LEADING TO XSS" HALF of both CVE titles. A javascript: URL handed
    // to a router is not navigation, it is execution.
    expect(safeRedirectPath('javascript:alert(document.cookie)')).toBe(
      DEFAULT_REDIRECT,
    )
  })

  it('rejects a protocol-relative URL', () => {
    // PASSES startsWith('/'). Goes to evil.example. One extra character is the
    // entire difference, and it is the shape of CVE-2026-53668.
    expect(safeRedirectPath('//evil.example')).toBe(DEFAULT_REDIRECT)
  })

  it('rejects a backslash protocol-relative URL', () => {
    // The WHATWG URL standard treats \ as / for http(s), so browsers read
    // this as //evil.example. Passes startsWith('/') AND passes a naive
    // startsWith('//') check.
    expect(safeRedirectPath('/\\evil.example')).toBe(DEFAULT_REDIRECT)
    expect(safeRedirectPath('\\\\evil.example')).toBe(DEFAULT_REDIRECT)
  })

  it('rejects a URL hiding behind stripped control characters', () => {
    // Browsers REMOVE tab, newline and carriage return while parsing a URL.
    // A check that runs before stripping is checking a string that never
    // reaches the network.
    expect(safeRedirectPath('/\t/evil.example')).toBe(DEFAULT_REDIRECT)
    expect(safeRedirectPath('/\n/evil.example')).toBe(DEFAULT_REDIRECT)
    expect(safeRedirectPath('java\tscript:alert(1)')).toBe(DEFAULT_REDIRECT)
  })

  it('returns the string it actually validated, not the original', () => {
    // THE ONE THAT MATTERS MOST.
    //
    // Validating one form of a value and then using a different form is the
    // mechanism behind nearly every bypass above. If this returned the raw
    // input, a caller would navigate to something no check ever looked at.
    expect(safeRedirectPath('/ser\tvices/1')).toBe('/services/1')
  })
})
