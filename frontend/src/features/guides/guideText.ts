/**
 * Split the text of a guide into prose and blocks of commands.
 *
 * NOT A MARKDOWN RENDERER, on purpose. A guide is a file that somebody
 * uploaded, and turning it into HTML would mean trusting it or cleaning it.
 * What a reader needs from the formatting in the middle of an outage is one
 * thing: to see at a glance where a command starts and ends. Everything else
 * is perfectly readable the way it was written.
 */

export interface GuidePart {
  kind: 'prose' | 'code'
  text: string
}

/** ``` or ~~~, and whatever follows it on the line. */
const FENCE = /^\s*(`{3,}|~{3,})([^`]*)$/

export function splitGuideText(text: string): GuidePart[] {
  const parts: GuidePart[] = []
  let lines: string[] = []
  let fence: string | null = null

  function close(kind: GuidePart['kind']) {
    const joined = lines.join('\n').replace(/^\n+|\s+$/g, '')
    if (joined.trim() !== '') parts.push({ kind, text: joined })
    lines = []
  }

  for (const line of text.split('\n')) {
    const [, marks, rest = ''] = FENCE.exec(line) ?? []

    if (fence === null && marks !== undefined) {
      close('prose')
      fence = marks
    } else if (fence !== null && marks?.startsWith(fence) && rest.trim() === '') {
      close('code')
      fence = null
    } else {
      lines.push(line)
    }
  }

  // Still open: a very long script comes in several pieces, and the first of
  // them has no end. Better shown as the commands that it is.
  close(fence === null ? 'prose' : 'code')
  return parts
}
