"""Tests for the attempts module."""

from verificador_bot.attempts import Attempts


class FakeClock:
    """Manually advanced clock for deterministic TTL tests.

    Attributes:
        now: Current fake time in seconds.
    """

    def __init__(self, now: float = 0.0) -> None:
        """Create a fake clock at the given time.

        Args:
            now: Initial time in seconds.
        """
        self.now: float = now

    def __call__(self) -> float:
        """Return the current fake time.

        Returns:
            The current time in seconds.
        """
        return self.now


def test_register_failure_counts_up() -> None:
    """Return the running failure count for a user."""
    attempts = Attempts(max_attempts=3, clock=FakeClock())
    counts = [attempts.register_failure(1) for _ in range(3)]
    assert counts == [1, 2, 3]


def test_counts_are_per_user() -> None:
    """Keep failure counts separate for each user."""
    attempts = Attempts(max_attempts=3, clock=FakeClock())
    _ = attempts.register_failure(1)
    _ = attempts.register_failure(1)
    assert attempts.register_failure(2) == 1


def test_exhausted_at_max_attempts() -> None:
    """Report exhaustion once the limit is reached."""
    attempts = Attempts(max_attempts=2, clock=FakeClock())
    assert attempts.exhausted(1) is False
    _ = attempts.register_failure(1)
    assert attempts.exhausted(1) is False
    _ = attempts.register_failure(1)
    assert attempts.exhausted(1) is True


def test_exhausted_unknown_user_is_false() -> None:
    """Report no exhaustion for a user without failures."""
    attempts = Attempts(max_attempts=1, clock=FakeClock())
    assert attempts.exhausted(42) is False


def test_window_expires_and_resets_count() -> None:
    """Start a new count once the TTL has passed."""
    clock = FakeClock()
    attempts = Attempts(max_attempts=2, ttl_seconds=60, clock=clock)
    _ = attempts.register_failure(1)
    _ = attempts.register_failure(1)
    assert attempts.exhausted(1) is True

    clock.now = 59.0
    assert attempts.exhausted(1) is True

    clock.now = 60.0
    assert attempts.exhausted(1) is False
    assert attempts.register_failure(1) == 1


def test_window_starts_at_first_failure() -> None:
    """Measure the TTL from the first failure, not the last one."""
    clock = FakeClock()
    attempts = Attempts(max_attempts=3, ttl_seconds=60, clock=clock)
    _ = attempts.register_failure(1)
    clock.now = 30.0
    _ = attempts.register_failure(1)
    clock.now = 60.0
    assert attempts.register_failure(1) == 1


def test_reset_clears_user_failures() -> None:
    """Forget failures and exhaustion after a reset."""
    attempts = Attempts(max_attempts=1, clock=FakeClock())
    _ = attempts.register_failure(1)
    assert attempts.exhausted(1) is True
    attempts.reset(1)
    assert attempts.exhausted(1) is False
    assert attempts.register_failure(1) == 1


def test_reset_unknown_user_is_noop() -> None:
    """Accept a reset for a user without failures."""
    attempts = Attempts(max_attempts=1, clock=FakeClock())
    attempts.reset(99)
    assert attempts.exhausted(99) is False
