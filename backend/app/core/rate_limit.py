"""A minimal in-process rate limiter.

WHAT THIS IS FOR

An identical-response login endpoint is still brute-forceable. Nothing in
Phase 4A stops an attacker sending ten thousand password guesses a second —
the responses are indistinguishable, but they are also unlimited. Rate
limiting is the control that turns "guess until you win" into "guess until
you give up".

BE HONEST ABOUT WHAT THIS IS NOT

This limiter stores counters in a Python dictionary, in one process. That
means:

  * FOUR UVICORN WORKERS = FOUR SEPARATE LIMITERS. A limit of 5 becomes an
    effective limit of 20, because each worker counts independently.
  * A restart resets every counter.
  * It does not work across machines at all.

For production the counter belongs in Redis, where every worker and every
machine shares one view — normally via `slowapi` or an API gateway rather
than hand-rolled. This implementation exists because the CONCEPT is what
matters here, and because a simple correct thing you understand beats a
dependency you have not read.

The limits are still worth having locally: they stop a laptop-based
brute-force and they make the behaviour testable.
"""

import logging
import math
import time
from collections import defaultdict, deque

logger = logging.getLogger(__name__)


class SlidingWindowRateLimiter:
    """Allow N requests per key per window, using a sliding window.

    WHY SLIDING AND NOT FIXED

    A fixed window ("5 per minute, reset on the minute") has a well-known
    edge: 5 requests at 11:00:59 and 5 more at 11:01:00 is 10 requests in one
    second, all within the rules. An attacker who knows your reset boundary
    gets double the intended rate at exactly the wrong moment.

    A sliding window keeps the timestamps of recent requests and counts how
    many fall inside the last N seconds, so the limit holds no matter where
    the boundary falls. Slightly more memory, no blind spot.
    """

    def __init__(self, *, max_requests: int, window_seconds: float) -> None:
        self._max_requests = max_requests
        self._window = window_seconds
        # deque, not list: expired entries are removed from the LEFT, which
        # is O(1) on a deque and O(n) on a list.
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> bool:
        """Record an attempt. Returns False if the caller is over the limit."""
        now = time.monotonic()
        hits = self._hits[key]

        # Drop everything that has aged out of the window.
        cutoff = now - self._window
        while hits and hits[0] <= cutoff:
            hits.popleft()

        if len(hits) >= self._max_requests:
            return False

        hits.append(now)
        return True

    def retry_after(self, key: str) -> int:
        """Whole seconds until this caller may try again, for `Retry-After`.

        That is when the OLDEST counted request leaves the window, not a full
        window from now. Rounded up, because a client told to wait 0 seconds
        would come straight back and be refused again.
        """
        hits = self._hits.get(key)
        if not hits:
            return 0
        return max(math.ceil(hits[0] + self._window - time.monotonic()), 1)

    def reset(self, key: str | None = None) -> None:
        """Clear counters. Used by tests, and after a successful login.

        Resetting on success matters: a user who mistypes their password
        three times and then gets it right should not stay throttled.
        """
        if key is None:
            self._hits.clear()
        else:
            self._hits.pop(key, None)


# time.monotonic() rather than time.time() throughout, deliberately.
# time.time() can jump backwards — NTP corrections, daylight saving, a manual
# clock change — and a backwards jump would make expired entries look current
# and silently lock users out. monotonic() only ever moves forward.
