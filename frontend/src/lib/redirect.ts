/**
 * Where to send someone after they sign in.
 *
 * WHY THIS IS A FUNCTION AND NOT `location.state.from.pathname` INLINE
 *
 * Both React Router advisories this project migrated away from
 * (CVE-2026-22029, CVE-2026-53668) say the same thing in their descriptions:
 * the library bug only bites applications "creating redirect paths from
 * untrusted content or via an open redirect".
 *
 * Upgrading the library removes the LIBRARY's half of that. This function
 * removes the APPLICATION's half — the half no upgrade can fix for you, and
 * the half that outlives whichever router we happen to be on.
 *
 * Today the value arrives from router state, which travels inside the history
 * entry rather than the URL, so an attacker cannot set it with a crafted
 * link. That is a property of how the route guard happens to pass it RIGHT
 * NOW, and it is exactly the sort of property that changes quietly. The
 * moment anyone adds `/login?next=/services/4` — a completely reasonable
 * feature, and one Phase 7B will want — the same value becomes
 * attacker-controlled, and every caller silently inherits an open redirect.
 *
 * So the check lives at the destination rather than at the source. A
 * validation that depends on where the data came from is a validation that
 * expires without telling you.
 */

/** Where we go when the requested destination is missing or not trustworthy. */
export const DEFAULT_REDIRECT = '/'

/**
 * Reduce an arbitrary value to a path that can only ever stay on this origin.
 *
 * Returns the SAME string it validated. Validating one form and using another
 * is the mechanism behind nearly every open-redirect bypass ever written.
 */
export function safeRedirectPath(candidate: unknown): string {
  if (typeof candidate !== 'string') {
    return DEFAULT_REDIRECT
  }

  // Tab, newline and carriage return are STRIPPED by browsers during URL
  // parsing. So "/\t/evil.example" reaches the network as "//evil.example",
  // and any check that ran before stripping was checking a string the browser
  // never sees. Normalise first, then decide.
  //
  // A backslash is likewise treated as a forward slash for http(s) URLs by
  // the WHATWG URL standard, which makes "/\evil.example" protocol-relative
  // in every current browser while sailing past a naive startsWith('/').
  const normalised = candidate.replace(/[\t\n\r]/g, '').replace(/\\/g, '/')

  // Must be site-relative. "https://evil.example" and "javascript:alert(1)"
  // both fail here — the second is the "leading to XSS" part of the CVE
  // titles, because a javascript: URL handed to a router becomes execution.
  if (!normalised.startsWith('/')) {
    return DEFAULT_REDIRECT
  }

  // PROTOCOL-RELATIVE. "//evil.example" starts with "/" and is a different
  // ORIGIN — the browser fills in the current page's scheme and goes there.
  // This single character is the whole of CVE-2026-53668's shape, and it is
  // why "does it start with a slash?" is not a sufficient check.
  if (normalised.startsWith('//')) {
    return DEFAULT_REDIRECT
  }

  return normalised
}
