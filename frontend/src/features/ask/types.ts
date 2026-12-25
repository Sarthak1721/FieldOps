/** Types mirroring the backend's question-answering schemas. */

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
  manual_id: number
  manual_title: string
  page_number: number | null
  excerpt: string
  similarity: number
}

export interface AskResponse {
  question: string
  answer: string
  /**
   * FALSE MEANS THE SYSTEM DECLINED, AND IT ARRIVES AS A 200.
   *
   * Either no manual passage was relevant enough, or the generated answer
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
  /** May exceed citations.length — useful for spotting an ignored context. */
  retrieved_count: number
  usage: { input_tokens: number; output_tokens: number }
}

export interface AskRequest {
  question: string
  asset_id?: number | null
  min_similarity?: number
}

/** The backend's own floor, calibrated for BAAI/bge-small-en-v1.5. */
export const DEFAULT_MIN_SIMILARITY = 0.6

/** Matches the backend's Field(min_length=5, max_length=1000). */
export const MIN_QUESTION_LENGTH = 5
export const MAX_QUESTION_LENGTH = 1000
