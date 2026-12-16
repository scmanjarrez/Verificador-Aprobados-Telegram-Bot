"""Track failed verification attempts per user within a time window.

Counters live in memory only. Each user's window starts at their first
failure and expires after the configured TTL, after which the count
starts over.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class _Window:
    """Failure counter for a single user.

    Attributes:
        count: Number of failures registered inside the window.
        started_at: Clock reading when the first failure was registered.
    """

    count: int
    started_at: float


class Attempts:
    """In-memory TTL counter of failed attempts per user.

    Attributes:
        max_attempts: Failures allowed before a user is exhausted.
        ttl_seconds: Length of each failure window in seconds.
        clock: Callable returning the current time in seconds.
    """

    def __init__(
        self,
        max_attempts: int,
        ttl_seconds: int = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create an empty attempts counter.

        Args:
            max_attempts: Failures allowed before a user is exhausted.
            ttl_seconds: Length of each failure window in seconds.
            clock: Callable returning the current time in seconds.
        """
        self.max_attempts: int = max_attempts
        self.ttl_seconds: int = ttl_seconds
        self.clock: Callable[[], float] = clock
        self._windows: dict[int, _Window] = {}

    def register_failure(self, user_id: int) -> int:
        """Register one failed attempt for a user.

        Starts a new window if the user has none or the previous one
        has expired.

        Args:
            user_id: Telegram identifier of the user.

        Returns:
            The number of failures in the current window.
        """
        now = self.clock()
        window = self._active_window(user_id, now)
        count = 1 if window is None else window.count + 1
        started_at = now if window is None else window.started_at
        self._windows[user_id] = _Window(count=count, started_at=started_at)
        return count

    def exhausted(self, user_id: int) -> bool:
        """Check whether a user reached the failure limit in the window.

        Args:
            user_id: Telegram identifier of the user.

        Returns:
            True if the user has at least max_attempts failures inside
            the active window, otherwise False.
        """
        window = self._active_window(user_id, self.clock())
        return window is not None and window.count >= self.max_attempts

    def reset(self, user_id: int) -> None:
        """Forget all failures registered for a user.

        Args:
            user_id: Telegram identifier of the user.
        """
        _ = self._windows.pop(user_id, None)

    def _active_window(self, user_id: int, now: float) -> _Window | None:
        """Return the user's window if it has not expired.

        Expired windows are removed from the counter.

        Args:
            user_id: Telegram identifier of the user.
            now: Current clock reading in seconds.

        Returns:
            The active window, or None if the user has no live window.
        """
        window = self._windows.get(user_id)
        if window is None:
            return None
        if now - window.started_at >= self.ttl_seconds:
            del self._windows[user_id]
            return None
        return window
