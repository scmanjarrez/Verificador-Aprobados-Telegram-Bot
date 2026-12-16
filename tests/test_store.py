"""Tests for the store module."""

import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from verificador_bot.store import Claim, Conflict, Store

ALPHA: str = "hash-alpha"
USER_A: int = 42
USER_B: int = 7
PAIR_SIZE: int = 2


@pytest.fixture
def store() -> Iterator[Store]:
    """Provide an in-memory store and close it after the test."""
    db = Store(":memory:")
    yield db
    db.close()


def test_get_claim_returns_none_when_missing(store: Store) -> None:
    """Return None for a token that was never claimed."""
    assert store.get_claim(ALPHA) is None


def test_add_claim_stores_claim(store: Store) -> None:
    """Store a claim and read it back with a current timestamp."""
    before = int(time.time())
    store.add_claim(ALPHA, USER_A)
    after = int(time.time())

    claim = store.get_claim(ALPHA)
    assert claim is not None
    assert claim.token == ALPHA
    assert claim.user_id == USER_A
    assert before <= claim.claimed_at <= after


def test_add_claim_rejects_duplicate_token(store: Store) -> None:
    """Raise an integrity error when a token is claimed twice."""
    store.add_claim(ALPHA, USER_A)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        store.add_claim(ALPHA, USER_B)


def test_reassign_claim_changes_user(store: Store) -> None:
    """Move an existing claim to another user."""
    store.add_claim(ALPHA, USER_A)
    store.reassign_claim(ALPHA, USER_B)

    claim = store.get_claim(ALPHA)
    assert claim is not None
    assert claim.user_id == USER_B


def test_reassign_claim_ignores_unknown_token(store: Store) -> None:
    """Leave the store untouched when reassigning a missing token."""
    store.reassign_claim("missing", USER_B)
    assert store.get_claim("missing") is None


def test_add_conflict_returns_increasing_ids(store: Store) -> None:
    """Return a new id for each recorded conflict."""
    first = store.add_conflict(ALPHA, USER_A)
    second = store.add_conflict(ALPHA, USER_B)
    assert second > first


def test_pop_conflict_returns_and_deletes(store: Store) -> None:
    """Return the stored conflict once and then delete it."""
    before = int(time.time())
    conflict_id = store.add_conflict(ALPHA, USER_A)
    after = int(time.time())

    conflict = store.pop_conflict(conflict_id)
    assert conflict is not None
    assert conflict.id == conflict_id
    assert conflict.token == ALPHA
    assert conflict.user_id == USER_A
    assert before <= conflict.created_at <= after

    assert store.pop_conflict(conflict_id) is None


def test_pop_conflict_returns_none_when_missing(store: Store) -> None:
    """Return None for a conflict id that does not exist."""
    assert store.pop_conflict(999) is None


def test_claimed_user_ids_empty(store: Store) -> None:
    """Return an empty frozen set when nothing is claimed."""
    assert store.claimed_user_ids() == frozenset()


def test_claimed_user_ids_distinct(store: Store) -> None:
    """Return each claiming user once, even with several tokens."""
    store.add_claim(ALPHA, USER_A)
    store.add_claim("def", USER_A)
    store.add_claim("ghi", USER_B)

    result = store.claimed_user_ids()
    assert isinstance(result, frozenset)
    assert result == frozenset({USER_A, USER_B})


def test_add_warnings_inserts_new_users(store: Store) -> None:
    """Warn each new user and return how many were inserted."""
    inserted = store.add_warnings([USER_A, USER_B], warned_at=100)
    assert inserted == PAIR_SIZE
    assert store.warned_user_ids() == frozenset({USER_A, USER_B})


def test_add_warnings_defaults_to_now(store: Store) -> None:
    """Stamp warnings with the current time when none is given."""
    before = int(time.time())
    store.add_warnings([USER_A])
    after = int(time.time())

    assert store.expired_warnings(before - 1) == []
    assert store.expired_warnings(after) == [USER_A]


def test_add_warnings_does_not_reset_clock(store: Store) -> None:
    """Keep the first warning time when the same user is warned again."""
    store.add_warnings([USER_A], warned_at=100)
    inserted = store.add_warnings([USER_A], warned_at=500)

    assert inserted == 0
    assert store.expired_warnings(100) == [USER_A]
    assert store.expired_warnings(499) == [USER_A]


def test_add_warnings_counts_only_new_rows(store: Store) -> None:
    """Count only users that were not already warned."""
    store.add_warnings([USER_A], warned_at=100)
    inserted = store.add_warnings([USER_A, USER_B], warned_at=200)
    assert inserted == 1


def test_add_warnings_empty_iterable(store: Store) -> None:
    """Insert nothing and return zero for an empty input."""
    assert store.add_warnings([]) == 0
    assert store.warned_user_ids() == frozenset()


def test_warned_user_ids_empty(store: Store) -> None:
    """Return an empty frozen set when no one is warned."""
    assert store.warned_user_ids() == frozenset()


def test_expired_warnings_cutoff_boundary(store: Store) -> None:
    """Include warnings exactly at the cutoff and exclude later ones."""
    store.add_warnings([USER_A], warned_at=100)
    store.add_warnings([USER_B], warned_at=101)

    assert store.expired_warnings(99) == []
    assert store.expired_warnings(100) == [USER_A]
    assert store.expired_warnings(101) == [USER_B, USER_A]


def test_expired_warnings_sorted_ascending(store: Store) -> None:
    """Return expired user identifiers in ascending order."""
    store.add_warnings([USER_A, USER_B, 99], warned_at=10)
    assert store.expired_warnings(10) == [USER_B, USER_A, 99]


def test_clear_warnings_all(store: Store) -> None:
    """Delete every warning when no ids are given."""
    store.add_warnings([USER_A, USER_B], warned_at=100)
    deleted = store.clear_warnings()

    assert deleted == PAIR_SIZE
    assert store.warned_user_ids() == frozenset()


def test_clear_warnings_some(store: Store) -> None:
    """Delete only the given users and report the count."""
    store.add_warnings([USER_A, USER_B], warned_at=100)
    deleted = store.clear_warnings([USER_A, 999])

    assert deleted == 1
    assert store.warned_user_ids() == frozenset({USER_B})


def test_clear_warnings_empty_iterable_deletes_nothing(store: Store) -> None:
    """Leave warnings untouched when the id list is empty."""
    store.add_warnings([USER_A], warned_at=100)
    assert store.clear_warnings([]) == 0
    assert store.warned_user_ids() == frozenset({USER_A})


def test_add_claim_removes_warning(store: Store) -> None:
    """Drop the claimant's warning when a claim is stored."""
    store.add_warnings([USER_A, USER_B], warned_at=100)
    store.add_claim(ALPHA, USER_A)

    assert store.warned_user_ids() == frozenset({USER_B})


def test_reassign_claim_removes_warning(store: Store) -> None:
    """Drop the new owner's warning when a claim is reassigned."""
    store.add_claim(ALPHA, USER_A)
    store.add_warnings([USER_B], warned_at=100)
    store.reassign_claim(ALPHA, USER_B)

    assert store.warned_user_ids() == frozenset()


def test_records_are_value_objects() -> None:
    """Compare claim and conflict records by their field values."""
    assert Claim(token=ALPHA, user_id=USER_A, claimed_at=1) == Claim(
        token=ALPHA,
        user_id=USER_A,
        claimed_at=1,
    )
    assert Conflict(
        id=1,
        token=ALPHA,
        user_id=USER_A,
        created_at=1,
    ) == Conflict(
        id=1,
        token=ALPHA,
        user_id=USER_A,
        created_at=1,
    )


def test_store_creates_missing_parent_dir(tmp_path: Path) -> None:
    """Create the parent directory of the database file when missing."""
    path = tmp_path / "nested" / "x.db"
    db = Store(path)
    try:
        assert path.parent.is_dir()
        db.add_claim(ALPHA, USER_A)
        claim = db.get_claim(ALPHA)
        assert claim is not None
        assert claim.user_id == USER_A
    finally:
        db.close()


def test_store_persists_to_file(tmp_path: Path) -> None:
    """Keep claims across connections to the same database file."""
    path = tmp_path / "store.db"
    first = Store(path)
    first.add_claim(ALPHA, USER_A)
    first.close()

    second = Store(path)
    try:
        claim = second.get_claim(ALPHA)
        assert claim is not None
        assert claim.user_id == USER_A
    finally:
        second.close()
