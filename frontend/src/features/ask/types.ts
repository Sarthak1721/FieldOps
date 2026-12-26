/** Types mirroring the backend's question-answering schemas. */

import type { SearchResult } from '../guides/types'

export interface Citation {
  /**
   * Matches the `[n]` marker in the answer text.
   *
   * NOT AN ARRAY INDEX. The backend numbers citations by their position among
   * the RETRIEVED passages and then filters to those actually cited, so a
   * response can carry numbers 1 and 3 with nothing in between. Rendering
   * `citations.map((c, i) => i + 1)` would relabel source 3 as source 2 and
   * point every reader at the wrong page — a mislabelled citation being
   * strictly worse than no citation.
   */
  number: number
  guide_id: number
  guide_title: string
  /** Where it is in a PDF. */
  page_number: number | null
  /** Where it is in a Markdown guide, as in "Mitigation › Defrag". */
  section: string | null
  excerpt: string
  /**
   * Null for a passage that the search did not find by itself. Short guides are
   * read whole, and the best part of an answer is often next to the part that
   * matched the question.
   */
  similarity: number | null
}

export interface AskResponse {
  question: string
  answer: string
  /**
   * FALSE MEANS THE SYSTEM DECLINED, AND IT ARRIVES AS A 200.
   *
   * Either no guide passage was relevant enough, or the generated answer
   * cited none and was withheld. The text is a constant from the server, not a
   * generation. That is a success: the system looked, found nothing it could
   * stand behind, and said so.
   *
   * A client that renders this identically to an answer throws away the
   * property the entire retrieval architecture exists to provide. It must
   * look like a refusal — not like an answer, and not like a failure.
   */
  grounded: boolean
  citations: Citation[]
  /**
   * How many passages the model was given. May exceed citations.length, which
   * is useful for spotting an ignored context.
   */
  retrieved_count: number
  usage: { input_tokens: number; output_tokens: number }
}

/**
 * What came of a question: an answer, or the guides themselves.
 *
 * The second one is for when there is no AI to write an answer. See `useAsk`.
 */
export type AskOutcome =
  | { kind: 'answer'; response: AskResponse }
  | { kind: 'guides'; reason: string; results: SearchResult[] }

export interface AskRequest {
  question: string
  service_id?: number | null
}

/** Matches the backend's Field(min_length=3, max_length=1000). */
export const MIN_QUESTION_LENGTH = 3
export const MAX_QUESTION_LENGTH = 1000
