/**
 * May this address become a link?
 *
 * The server checks the addresses it is given, so this should never matter. It
 * costs one line, and the thing it stops is somebody else's script running in
 * this browser at the first click.
 */
export function isWebAddress(url: string): boolean {
  return /^https?:\/\//i.test(url)
}
