/**
 * Split a generated answer into text and citation markers.
 *
 * WHY THIS IS A PURE FUNCTION AND NOT A REGEX INSIDE A COMPONENT
 *
 * It is the seam where model output becomes UI, and model output is the least
 * trustworthy input in the system. The manuals it was written from can be
 * uploaded by anyone with supervisor rights, so the answer text may contain
 * anything a document author wanted the model to say — that is second-order
 * prompt injection, and it means this string gets the same suspicion as a URL
 * or a form field.
 *
 * Splitting it here means the renderer only ever handles a list of already
 * classified pieces, and it can render text as TEXT. React escapes by
 * default, so the injection cannot become markup — but the temptation with
 * anything that looks like markdown is `dangerouslySetInnerHTML`, and that
 * single call is what would turn "the model repeated a hostile sentence" into
 * "the model executed one".
 */

export interface TextSegment {
  kind: 'text'
  value: string
}

export interface CitationSegment {
  kind: 'citation'
  /** The number inside the brackets, matching Citation.number. */
  number: number
}

export type AnswerSegment = TextSegment | CitationSegment

/** `[1]`, `[12]`. Nothing else — not `[a]`, not `[1-2]`, not `[ 1 ]`. */
const MARKER = /\[(\d{1,3})\]/g

/**
 * Turn `"Stop the drive [1]. Usually lubrication [2]."` into alternating
 * text and citation segments.
 *
 * `known` is the set of citation numbers the API actually returned. A marker
 * outside it stays as PLAIN TEXT rather than becoming a broken link.
 *
 * THAT RULE MATTERS MORE THAN IT LOOKS. The backend already discards
 * out-of-range citations, so a `[9]` against three sources never reaches us
 * as a Citation — but the model still wrote `[9]` into the prose. Rendering
 * it as a link to nothing would be worse than leaving it alone: a citation
 * that appears to resolve is what makes a wrong answer MORE convincing than
 * one with no source at all.
 */
export function splitAnswer(
  answer: string,
  known: ReadonlySet<number>,
): AnswerSegment[] {
  const segments: AnswerSegment[] = []
  let lastIndex = 0

  // Reset lastIndex explicitly. A module-level regex with /g carries state
  // between calls, so the second invocation would start mid-string and
  // silently drop the first citation. A classic, and invisible in a test that
  // only calls it once.
  MARKER.lastIndex = 0

  let match: RegExpExecArray | null
  while ((match = MARKER.exec(answer)) !== null) {
    const raw = match[1]
    if (raw === undefined) continue

    const number = Number(raw)
    if (!known.has(number)) {
      // Leave it embedded in the surrounding text; do not split here.
      continue
    }

    if (match.index > lastIndex) {
      segments.push({ kind: 'text', value: answer.slice(lastIndex, match.index) })
    }
    segments.push({ kind: 'citation', number })
    lastIndex = match.index + match[0].length
  }

  if (lastIndex < answer.length) {
    segments.push({ kind: 'text', value: answer.slice(lastIndex) })
  }

  return segments
}
