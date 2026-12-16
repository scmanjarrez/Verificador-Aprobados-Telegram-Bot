"""Tests for the verify module."""

from collections.abc import Iterator

import pytest

from verificador_bot.normalize import canonical_key
from verificador_bot.normalize import token as make_token
from verificador_bot.store import Store
from verificador_bot.verify import Duplicate, NotFound, Ok, Verifier

PEPPER: str = "test-pepper"
NAME: str = "Juan de la Cruz"
DIGITS: str = "1234"
OWNER_ID: int = 42
OTHER_ID: int = 7


@pytest.fixture
def store() -> Iterator[Store]:
    """Provide an in-memory store and close it after the test."""
    db = Store(":memory:")
    yield db
    db.close()


def _expected_token() -> str:
    """Return the token expected for NAME and DIGITS."""
    return make_token(PEPPER, canonical_key(NAME, DIGITS))


def _verifier(store: Store) -> Verifier:
    """Build a verifier whose roster contains NAME and DIGITS."""
    return Verifier(
        roster=frozenset({_expected_token()}),
        store=store,
        pepper=PEPPER,
    )


def test_invalid_digits_return_not_found(store: Store) -> None:
    """Return NotFound when the digits are malformed."""
    result = _verifier(store).check(NAME, "12", OWNER_ID)
    assert result == NotFound()


def test_token_outside_roster_returns_not_found(store: Store) -> None:
    """Return NotFound when the entry is not in the roster."""
    verifier = Verifier(roster=frozenset(), store=store, pepper=PEPPER)
    result = verifier.check(NAME, DIGITS, OWNER_ID)
    assert result == NotFound()


def test_unclaimed_entry_returns_ok(store: Store) -> None:
    """Return Ok with the token when the entry has no claim."""
    result = _verifier(store).check(NAME, DIGITS, OWNER_ID)
    assert result == Ok(token=_expected_token())


def test_same_user_claim_returns_ok(store: Store) -> None:
    """Return Ok when the entry is already claimed by the same user."""
    store.add_claim(_expected_token(), OWNER_ID)
    result = _verifier(store).check(NAME, DIGITS, OWNER_ID)
    assert result == Ok(token=_expected_token())


def test_other_user_claim_returns_duplicate(store: Store) -> None:
    """Return Duplicate with the owner when another user holds the claim."""
    store.add_claim(_expected_token(), OWNER_ID)
    result = _verifier(store).check(NAME, DIGITS, OTHER_ID)
    assert result == Duplicate(token=_expected_token(), owner_id=OWNER_ID)


def test_check_does_not_write_claims(store: Store) -> None:
    """Leave the store unchanged when checking an unclaimed entry."""
    _ = _verifier(store).check(NAME, DIGITS, OWNER_ID)
    assert store.get_claim(_expected_token()) is None


def test_name_variants_match_same_entry(store: Store) -> None:
    """Match names that differ only in accents, case and word order."""
    result = _verifier(store).check("cruz, juan DE LA", DIGITS, OWNER_ID)
    assert result == Ok(token=_expected_token())
