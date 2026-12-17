"""Tests for the store module."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from verificador_bot.store import InviteLink, Store

ALPHA: str = "hash-alpha"
URL_ALPHA: str = "https://t.me/+alpha"
URL_BETA: str = "https://t.me/+beta"
USER_A: int = 42
USER_B: int = 7
TWO: int = 2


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
