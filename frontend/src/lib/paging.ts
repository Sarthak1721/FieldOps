/**
 * Read a page number out of a URL. Anything that is not one means page 1.
 *
 * `?page=` can hold whatever somebody typed. `0` and `-5` would become a
 * negative offset, `1.5` a fractional one, and `1e300` a number the server
 * refuses, and every one of those is an error page in place of a list.
 */
export function parsePage(value: string | null): number {
  const page = Math.floor(Number(value ?? '1'))
  return page >= 1 && page <= 100_000 ? page : 1
}
