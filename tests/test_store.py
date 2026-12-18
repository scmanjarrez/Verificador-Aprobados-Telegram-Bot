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
    TicketStats,
    TicketStatus,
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


TICKET_TEXT: str = "no tengo certificado"
ADMIN_TWO: int = 3
USER_C: int = 9
CARD_ONE: int = 100
CARD_TWO: int = 101


def test_create_ticket_stores_pending(store: Store) -> None:
    """Open a pending ticket that keeps the user's description."""
    ticket = store.create_ticket(USER_A, TICKET_TEXT)

    assert ticket is not None
    assert ticket.user_id == USER_A
    assert ticket.status is TicketStatus.PENDING
    assert ticket.text == TICKET_TEXT
    assert ticket.admin_id is None
    assert ticket.code is None


def test_create_ticket_none_when_open(store: Store) -> None:
    """Refuse a second open ticket and keep the first text."""
    _ = store.create_ticket(USER_A, TICKET_TEXT)

    assert store.create_ticket(USER_A, "otro texto") is None
    open_ticket = store.open_ticket_of(USER_A)
    assert open_ticket is not None
    assert open_ticket.text == TICKET_TEXT


def test_open_ticket_of_none_without_ticket(store: Store) -> None:
    """Return None when the user has never opened a ticket."""
    assert store.open_ticket_of(USER_A) is None


def test_accept_ticket_only_once(store: Store) -> None:
    """Accept a pending ticket once and refuse a second decision."""
    ticket = store.create_ticket(USER_A, TICKET_TEXT)
    assert ticket is not None

    assert store.accept_ticket(ticket.id, ADMIN, CODE_ONE) is True
    assert store.accept_ticket(ticket.id, ADMIN_TWO, CODE_TWO) is False
    stored = store.get_ticket(ticket.id)
    assert stored is not None
    assert stored.status is TicketStatus.ACCEPTED
    assert stored.admin_id == ADMIN
    assert stored.code == CODE_ONE


def test_reject_ticket_purges_text_and_cards(store: Store) -> None:
    """Drop the text and the admin cards when a ticket is rejected."""
    ticket = store.create_ticket(USER_A, TICKET_TEXT)
    assert ticket is not None
    store.add_ticket_card(ADMIN, CARD_ONE, ticket.id)

    assert store.reject_ticket(ticket.id, ADMIN) is True
    assert store.reject_ticket(ticket.id, ADMIN) is False
    stored = store.get_ticket(ticket.id)
    assert stored is not None
    assert stored.status is TicketStatus.REJECTED
    assert stored.text is None
    assert store.ticket_cards(ticket.id) == []


def test_close_ticket_by_code_closes_and_purges(store: Store) -> None:
    """Close the accepted ticket of a code and purge its text and cards."""
    ticket = store.create_ticket(USER_A, TICKET_TEXT)
    assert ticket is not None
    _ = store.accept_ticket(ticket.id, ADMIN, CODE_ONE)
    store.add_ticket_card(ADMIN, CARD_ONE, ticket.id)

    closed = store.close_ticket_by_code(CODE_ONE)
    assert closed is not None
    assert closed.status is TicketStatus.CLOSED
    assert closed.text is None
    assert store.ticket_cards(ticket.id) == []
    assert store.close_ticket_by_code(CODE_ONE) is None


def test_has_closed_ticket_after_close(store: Store) -> None:
    """Report a closed ticket only after its code is redeemed."""
    ticket = store.create_ticket(USER_A, TICKET_TEXT)
    assert ticket is not None
    _ = store.accept_ticket(ticket.id, ADMIN, CODE_ONE)
    assert store.has_closed_ticket(USER_A) is False

    _ = store.close_ticket_by_code(CODE_ONE)
    assert store.has_closed_ticket(USER_A) is True


def test_last_rejected_at_reports_rejection(
    store: Store,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Return the timestamp of the latest rejection of a user."""
    assert store.last_rejected_at(USER_A) is None
    _set_clock(monkeypatch, NOW)
    ticket = store.create_ticket(USER_A, TICKET_TEXT)
    assert ticket is not None

    _ = store.reject_ticket(ticket.id, ADMIN)
    assert store.last_rejected_at(USER_A) == NOW


def test_ticket_cards_maps_messages(store: Store) -> None:
    """Map each admin card message to the ticket it shows."""
    first = store.create_ticket(USER_A, TICKET_TEXT)
    second = store.create_ticket(USER_B, TICKET_TEXT)
    assert first is not None
    assert second is not None

    store.add_ticket_card(ADMIN, CARD_ONE, first.id)
    store.add_ticket_card(ADMIN_TWO, CARD_TWO, first.id)
    store.add_ticket_card(ADMIN, CARD_TWO, second.id)

    assert store.ticket_cards(first.id) == [
        (ADMIN, CARD_ONE),
        (ADMIN_TWO, CARD_TWO),
    ]
    assert store.ticket_cards(second.id) == [(ADMIN, CARD_TWO)]


def test_ticket_stats_counts_every_state(store: Store) -> None:
    """Count pending, accepted and rejected tickets separately."""
    assert store.ticket_stats() == TicketStats(
        pending=0, accepted=0, rejected=0, closed=0
    )
    _ = store.create_ticket(USER_A, TICKET_TEXT)
    accepted = store.create_ticket(USER_B, TICKET_TEXT)
    rejected = store.create_ticket(USER_C, TICKET_TEXT)
    assert accepted is not None
    assert rejected is not None
    _ = store.accept_ticket(accepted.id, ADMIN, CODE_ONE)
    _ = store.reject_ticket(rejected.id, ADMIN)

    assert store.ticket_stats() == TicketStats(
        pending=1, accepted=1, rejected=1, closed=0
    )


def test_open_tickets_lists_pending_first(store: Store) -> None:
    """Return pending tickets before accepted ones, each by id."""
    first = store.create_ticket(USER_A, TICKET_TEXT)
    second = store.create_ticket(USER_B, TICKET_TEXT)
    third = store.create_ticket(USER_C, TICKET_TEXT)
    assert first is not None
    assert second is not None
    assert third is not None
    _ = store.accept_ticket(first.id, ADMIN, CODE_ONE)

    ids = [ticket.id for ticket in store.open_tickets(10)]
    assert ids == [second.id, third.id, first.id]
    assert len(store.open_tickets(2)) == TWO
