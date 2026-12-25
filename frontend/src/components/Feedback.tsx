import { ApiError } from '../lib/apiClient'

/**
 * The three states every remote list has, and one honest error renderer.
 *
 * WHY THESE ARE COMPONENTS AND NOT INLINE JSX
 *
 * "Loading, empty, error" is not boilerplate — it is the part of a data view
 * most likely to be skipped, and skipping it produces the two worst bugs in
 * any table: a blank screen that looks like no data when it is still loading,
 * and a blank screen that looks like no data when the request actually failed.
 * Making them named components means forgetting one is visible in review.
 */

export function Spinner({ label = 'Loading' }: { label?: string }) {
  return (
    <div className="flex justify-center py-12">
      <div
        role="status"
        aria-label={label}
        className="h-6 w-6 animate-spin rounded-full border-4 border-slate-200 border-t-slate-600"
      />
    </div>
  )
}

export function EmptyState({
  title,
  hint,
}: {
  title: string
  hint?: string
}) {
  return (
    <div className="rounded-lg border border-dashed border-slate-300 py-12 text-center">
      <p className="text-sm font-medium text-slate-700">{title}</p>
      {hint && <p className="mt-1 text-sm text-slate-500">{hint}</p>}
    </div>
  )
}

/**
 * Turn an error into something a technician can act on.
 *
 * The rules encode what each status actually MEANS to the person reading it,
 * which is the only useful axis:
 *
 *   403  you are signed in and this will never work — do not offer a retry
 *   503  a dependency is down — retrying is exactly the right move
 *   404  the thing is gone, possibly deleted by someone else
 *   422  the server rejected the content, and its message is specific
 *
 * A single "Something went wrong" for all of these is not humility, it is
 * withholding the one piece of information the user needs to decide what to
 * do next.
 */
export function ErrorState({
  error,
  onRetry,
}: {
  error: unknown
  onRetry?: () => void
}) {
  const { message, retryable } = describeError(error)

  return (
    <div
      role="alert"
      className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      <p>{message}</p>
      {retryable && onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-2 rounded border border-red-300 bg-white px-3 py-1 text-red-700 hover:bg-red-100"
        >
          Try again
        </button>
      )}
    </div>
  )
}

export function describeError(error: unknown): {
  message: string
  retryable: boolean
} {
  if (!(error instanceof ApiError)) {
    // A TypeError from fetch means the network failed or the server is not
    // running — worth saying so, because "check the backend is up" is the
    // actual fix and no status code will ever tell you that.
    return {
      message: 'Could not reach the server. Check your connection and try again.',
      retryable: true,
    }
  }

  if (error.isForbidden) {
    return {
      message: `${error.message} Your role does not permit this action.`,
      retryable: false,
    }
  }

  if (error.isUnavailable) {
    return {
      message: `${error.message} This is usually temporary.`,
      retryable: true,
    }
  }

  if (error.status === 404) {
    return { message: 'Not found. It may have been deleted.', retryable: false }
  }

  // The backend knows which limit was hit, and "wait a moment" is wrong for
  // someone who has used up today's questions.
  if (error.status === 429) {
    return { message: error.message, retryable: true }
  }

  // 422 and 409 carry a specific, human-written message from the backend.
  // Passing it through beats paraphrasing it into something vaguer.
  if (error.status === 422 || error.status === 409) {
    return { message: error.message, retryable: false }
  }

  return { message: error.message, retryable: error.status >= 500 }
}
