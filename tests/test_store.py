"""Tests for the store module."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from verificador_bot.store import (
    BindResult,
    CodeStats,
    InviteLink,
    Store,
)

ALPHA: str = "hash-alpha"
URL_ALPHA: str = "https://t.me/+alpha"
URL_BETA: str = "https://t.me/+beta"
USER_A: int = 42
USER_B: int = 7
TWO: int = 2
CODE_ONE: str = "code-one"
CODE_TWO: str = "code-two"
ADMIN: int = 1
TTL: int = 3600
NOW: int = 1000
LATER: int = 3000
EARLIER: int = 2000


@pytest.fixture
def store() -> Iterator[Store]:
    """Provide an in-memory store and close it after the test."""
    db = Store(":memory:")
    yield db
    db.close()


def test_get_invite_returns_none_when_missing(store: Store) -> None:
    """Return None for a token that has no invitation link."""
    assert store.get_invite(ALPHA) is None


def test_add_invite_stores_unbound_link(store: Store) -> None:
    """Store a link with no user and a current timestamp."""
    before = int(time.time())
    store.add_invite(ALPHA, URL_ALPHA)
    after = int(time.time())

    invite = store.get_invite(ALPHA)
    assert invite is not None
    assert invite.token == ALPHA
    assert invite.url == URL_ALPHA
    assert invite.user_id is None
    assert before <= invite.created_at <= after


def test_add_invite_ignores_duplicate_token(store: Store) -> None:
    """Keep the first link when the same token is added twice."""
    store.add_invite(ALPHA, URL_ALPHA)
    store.add_invite(ALPHA, URL_BETA)

    invite = store.get_invite(ALPHA)
    assert invite is not None
    assert invite.url == URL_ALPHA
    assert store.count_invites() == 1


def test_get_invite_by_url_returns_link(store: Store) -> None:
    """Find a stored link by its URL and return None for unknown URLs."""
    store.add_invite(ALPHA, URL_ALPHA)

    invite = store.get_invite_by_url(URL_ALPHA)
    assert invite is not None
    assert invite.token == ALPHA
    assert store.get_invite_by_url(URL_BETA) is None


def test_bind_invite_binds_free_link(store: Store) -> None:
    """Bind a free link to a user and report success."""
    store.add_invite(ALPHA, URL_ALPHA)

    assert store.bind_invite(URL_ALPHA, USER_A) is True
    invite = store.get_invite(ALPHA)
    assert invite is not None
    assert invite.user_id == USER_A


def test_bind_invite_accepts_same_user(store: Store) -> None:
    """Accept a repeated use of a link by the user already bound to it."""
    store.add_invite(ALPHA, URL_ALPHA)
    _ = store.bind_invite(URL_ALPHA, USER_A)

    assert store.bind_invite(URL_ALPHA, USER_A) is True
    assert store.count_used() == 1


def test_bind_invite_rejects_other_user(store: Store) -> None:
    """Reject a user different from the one bound and keep the binding."""
    store.add_invite(ALPHA, URL_ALPHA)
    _ = store.bind_invite(URL_ALPHA, USER_A)

    assert store.bind_invite(URL_ALPHA, USER_B) is False
    invite = store.get_invite(ALPHA)
    assert invite is not None
    assert invite.user_id == USER_A


def test_bind_invite_rejects_unknown_url(store: Store) -> None:
    """Reject a URL that was never stored."""
    assert store.bind_invite(URL_BETA, USER_A) is False


def test_all_invites_keeps_insertion_order(store: Store) -> None:
    """Return every link in the order it was added."""
    assert store.all_invites() == []
    store.add_invite(ALPHA, URL_ALPHA)
    store.add_invite("def", URL_BETA)

    invites = store.all_invites()
    assert [invite.token for invite in invites] == [ALPHA, "def"]
    assert all(isinstance(invite, InviteLink) for invite in invites)


def test_count_invites_tracks_links(store: Store) -> None:
    """Count stored links as they are added."""
    assert store.count_invites() == 0
    store.add_invite(ALPHA, URL_ALPHA)
    store.add_invite("def", URL_BETA)
    assert store.count_invites() == TWO


def test_count_used_tracks_bound_links(store: Store) -> None:
    """Count only the links that are bound to a user."""
    store.add_invite(ALPHA, URL_ALPHA)
    store.add_invite("def", URL_BETA)
    assert store.count_used() == 0

    _ = store.bind_invite(URL_ALPHA, USER_A)
    assert store.count_used() == 1


def test_store_creates_missing_parent_dir(tmp_path: Path) -> None:
    """Create the parent directory of the database file when missing."""
    path = tmp_path / "nested" / "x.db"
    db = Store(path)
    try:
        assert path.parent.is_dir()
        db.add_invite(ALPHA, URL_ALPHA)
        assert db.get_invite(ALPHA) is not None
    finally:
        db.close()


def test_store_persists_to_file(tmp_path: Path) -> None:
    """Keep invitation links across connections to the same file."""
    path = tmp_path / "store.db"
    first = Store(path)
    first.add_invite(ALPHA, URL_ALPHA)
    _ = first.bind_invite(URL_ALPHA, USER_A)
    first.close()

    second = Store(path)
    try:
        invite = second.get_invite(ALPHA)
        assert invite is not None
        assert invite.user_id == USER_A
    finally:
        second.close()


def _set_clock(monkeypatch: pytest.MonkeyPatch, now: int) -> None:
    """Freeze the time seen by the store module at a Unix timestamp.

    Args:
        monkeypatch: Pytest fixture used to patch time.time.
        now: Unix timestamp to return from time.time.
    """
    monkeypatch.setattr("verificador_bot.store.time.time", lambda: now)


def test_bind_code_binds_usable_code(store: Store) -> None:
    """Bind a fresh code to a user and report success."""
    store.add_code(CODE_ONE, ADMIN)

    assert store.bind_code(CODE_ONE, USER_A, TTL) is BindResult.OK
    assert store.active_code(USER_A, TTL) == CODE_ONE


def test_bind_code_accepts_same_user(store: Store) -> None:
    """Accept a repeated bind by the user already bound to the code."""
    store.add_code(CODE_ONE, ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)

    assert store.bind_code(CODE_ONE, USER_A, TTL) is BindResult.OK
    assert store.code_stats(TTL).bound == 1


def test_bind_code_rejects_unknown_code(store: Store) -> None:
    """Report NOT_FOUND for a code that was never stored."""
    assert store.bind_code(CODE_ONE, USER_A, TTL) is BindResult.NOT_FOUND


def test_bind_code_rejects_used_code(store: Store) -> None:
    """Report USED for a code that already produced an invitation."""
    store.add_code(CODE_ONE, ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)
    store.mark_code_used(CODE_ONE, ALPHA)

    assert store.bind_code(CODE_ONE, USER_A, TTL) is BindResult.USED


def test_bind_code_rejects_other_user(store: Store) -> None:
    """Report OTHER_USER and keep the binding to the first user."""
    store.add_code(CODE_ONE, ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)

    assert store.bind_code(CODE_ONE, USER_B, TTL) is BindResult.OTHER_USER
    assert store.active_code(USER_A, TTL) == CODE_ONE
    assert store.active_code(USER_B, TTL) is None


def test_bind_code_rejects_expired_code(store: Store) -> None:
    """Report EXPIRED once the validity period has ended."""
    store.add_code(CODE_ONE, ADMIN)

    assert store.bind_code(CODE_ONE, USER_A, 0) is BindResult.EXPIRED


def test_active_code_none_without_binding(store: Store) -> None:
    """Return None when the user has no bound code."""
    store.add_code(CODE_ONE, ADMIN)

    assert store.active_code(USER_A, TTL) is None


def test_active_code_none_after_use(store: Store) -> None:
    """Return None once the bound code has been used."""
    store.add_code(CODE_ONE, ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)
    store.mark_code_used(CODE_ONE, ALPHA)

    assert store.active_code(USER_A, TTL) is None


def test_active_code_none_when_expired(store: Store) -> None:
    """Return None for a bound code whose validity period has ended."""
    store.add_code(CODE_ONE, ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)

    assert store.active_code(USER_A, 0) is None


def test_active_code_returns_most_recent_binding(
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prefer the code bound most recently, not the one added last."""
    _set_clock(monkeypatch, NOW)
    store.add_code(CODE_ONE, ADMIN)
    store.add_code(CODE_TWO, ADMIN)
    _set_clock(monkeypatch, LATER)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)
    _set_clock(monkeypatch, EARLIER)
    _ = store.bind_code(CODE_TWO, USER_A, TTL)

    assert store.active_code(USER_A, TTL) == CODE_ONE


def test_mark_code_used_sets_usage(store: Store) -> None:
    """Count a code as used once it is marked with an invite token."""
    store.add_code(CODE_ONE, ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)
    store.mark_code_used(CODE_ONE, ALPHA)

    stats = store.code_stats(TTL)
    assert stats.used == 1
    assert stats.bound == 0


def test_code_stats_counts_every_state(
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Count created, bound, used and expired codes separately."""
    _set_clock(monkeypatch, NOW)
    store.add_code(CODE_ONE, ADMIN)
    store.add_code(CODE_TWO, ADMIN)
    store.add_code("code-three", ADMIN)
    store.add_code("code-four", ADMIN)
    _ = store.bind_code(CODE_ONE, USER_A, TTL)
    _ = store.bind_code(CODE_TWO, USER_B, TTL)
    store.mark_code_used(CODE_TWO, ALPHA)

    stats = store.code_stats(TTL)
    assert stats == CodeStats(created=4, bound=1, used=1, expired=0)
    expired = store.code_stats(0)
    assert expired == CodeStats(created=4, bound=1, used=1, expired=3)


def test_code_stats_empty_store(store: Store) -> None:
    """Return zero counters when no code was ever added."""
    assert store.code_stats(TTL) == CodeStats(
        created=0, bound=0, used=0, expired=0
    )
