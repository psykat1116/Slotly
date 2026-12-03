"""Per-user request rate limiting."""

import collections
import threading
import time
from typing import Callable


class RateLimiter:
    """Sliding-window limit of N events per user per minute (in memory).

    With several server processes this would move to Redis; one process
    is enough here.

    Args:
        per_minute: Events allowed per key in any 60-second window.
        clock: Returns the current time in seconds. Replaceable in tests.
    """

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._per_minute = per_minute
        self._events: dict[str, collections.deque] = collections.defaultdict(collections.deque)

    def allow(self, key: str) -> bool:
        """Record one event for ``key``; return False if over the limit."""
        now = self._clock()
        with self._lock:
            q = self._events[key]
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= self._per_minute:
                return False
            q.append(now)
            return True
