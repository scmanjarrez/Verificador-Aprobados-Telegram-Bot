"""Persist invitation links in a SQLite database.

Each roster entry gets one invite link to the group. The link is bound
to the Telegram user that first uses it. Offline codes are handed out by
admins and bound to a user before they receive an invite link.
"""

import sqlite3
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

_SCHEMA: str = """
CREATE TABLE IF NOT EXISTS invite_links (
    token TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    user_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS offline_codes (
    code TEXT PRIMARY KEY,
    admin_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    user_id INTEGER,
    bound_at INTEGER,
    used_at INTEGER,
    invite_token TEXT
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    text TEXT,
    admin_id INTEGER,
    code TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS tickets_one_open
    ON tickets(user_id) WHERE status IN ('pending', 'accepted');
CREATE TABLE IF NOT EXISTS ticket_cards (
    admin_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    ticket_id INTEGER NOT NULL,
    PRIMARY KEY (admin_id, message_id)
);
"""

_TICKET_SELECT: str = """
SELECT id, user_id, status, created_at, updated_at, text, admin_id, code
FROM tickets
"""


@dataclass(slots=True, frozen=True)
class InviteLink:
    """An invitation link generated for a roster entry.

    Attributes:
        token: HMAC token identifying the roster entry.
        url: Invitation link to the group.
        user_id: Telegram user bound to the link, or None if unused.
        created_at: Unix timestamp when the link was stored.
    """

    token: str
    url: str
    user_id: int | None
    created_at: int


class BindResult(StrEnum):
    """Outcome of binding an offline code to a Telegram user."""

    OK = "ok"
    NOT_FOUND = "not_found"
    EXPIRED = "expired"
    USED = "used"
    OTHER_USER = "other_user"


@dataclass(slots=True, frozen=True)
class CodeStats:
    """Counters summarising the offline codes.

    Attributes:
        created: Total number of codes ever added.
        bound: Codes bound to a user that were not used yet.
        used: Codes already used to obtain an invitation.
        expired: Unused codes whose validity period has ended.
    """

    created: int
    bound: int
    used: int
    expired: int


class TicketStatus(StrEnum):
    """Lifecycle state of a support ticket."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CLOSED = "closed"


@dataclass(slots=True, frozen=True)
class Ticket:
    """A support ticket opened by a user.

    Attributes:
        id: Unique ticket identifier.
        user_id: Telegram identifier of the user who opened it.
        status: Current lifecycle state of the ticket.
        created_at: Unix timestamp when the ticket was opened.
        updated_at: Unix timestamp of the last state change.
        text: User description, or None once purged.
        admin_id: Telegram identifier of the admin who decided, if any.
        code: Offline code issued when the ticket was accepted, if any.
    """

    id: int
    user_id: int
    status: TicketStatus
    created_at: int
    updated_at: int
    text: str | None
    admin_id: int | None
    code: str | None


@dataclass(slots=True, frozen=True)
class TicketStats:
    """Counters summarising the support tickets.

    Attributes:
        pending: Tickets waiting for an admin decision.
        accepted: Tickets accepted whose code was not used yet.
        rejected: Tickets rejected by an admin.
        closed: Tickets whose offline code was redeemed.
    """

    pending: int
    accepted: int
    rejected: int
    closed: int


class Store:
    """SQLite-backed storage for invitation links.

    Attributes:
        _conn: Open connection to the SQLite database.
    """

    def __init__(self, db_path: Path | str) -> None:
        """Open the database and create the tables if missing.

        Args:
            db_path: File path of the database, or ':memory:'.
        """
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection = sqlite3.connect(db_path)
        _ = self._conn.executescript(_SCHEMA)

    def add_invite(self, token: str, url: str) -> None:
        """Store an invitation link for a token, ignoring duplicates.

        Args:
            token: HMAC token of the roster entry.
            url: Invitation link to the group.
        """
        _ = self._conn.execute(
            """
            INSERT OR IGNORE INTO invite_links (token, url, user_id,
            created_at) VALUES (?, ?, NULL, ?)
            """,
            (token, url, int(time.time())),
        )
        self._conn.commit()

    def get_invite(self, token: str) -> InviteLink | None:
        """Return the invitation link stored for a token.

        Args:
            token: HMAC token to look up.

        Returns:
            The matching invitation link, or None if there is none.
        """
        row: tuple[str, str, int | None, int] | None = self._conn.execute(
            """
            SELECT token, url, user_id, created_at FROM invite_links WHERE
            token = ?
            """,
            (token,),
        ).fetchone()
        return _to_invite(row)

    def get_invite_by_url(self, url: str) -> InviteLink | None:
        """Return the invitation link with the given URL.

        Args:
            url: Invitation link to look up.

        Returns:
            The matching invitation link, or None if the URL is unknown.
        """
        row: tuple[str, str, int | None, int] | None = self._conn.execute(
            """
            SELECT token, url, user_id, created_at FROM invite_links WHERE
            url = ?
            """,
            (url,),
        ).fetchone()
        return _to_invite(row)

    def bind_invite(self, url: str, user_id: int) -> bool:
        """Bind an unused invitation link to a user.

        Args:
            url: Invitation link being used.
            user_id: Telegram user identifier using the link.

        Returns:
            True if the link was free or already bound to this user,
            False if it is bound to another user or the URL is unknown.
        """
        cursor = self._conn.execute(
            """
            UPDATE invite_links SET user_id = ? WHERE url = ? AND user_id IS
            NULL
            """,
            (user_id, url),
        )
        self._conn.commit()
        if cursor.rowcount == 1:
            return True
        invite = self.get_invite_by_url(url)
        return invite is not None and invite.user_id == user_id

    def all_invites(self) -> list[InviteLink]:
        """Return every invitation link in insertion order.

        Returns:
            The stored invitation links, ordered by row id.
        """
        rows: list[tuple[str, str, int | None, int]] = self._conn.execute(
            """
            SELECT token, url, user_id, created_at FROM invite_links ORDER BY
            rowid
            """,
        ).fetchall()
        return [
            InviteLink(
                token=row[0], url=row[1], user_id=row[2], created_at=row[3]
            )
            for row in rows
        ]

    def count_invites(self) -> int:
        """Return the number of stored invitation links.

        Returns:
            The count of rows in the invite links table.
        """
        row: tuple[int] = self._conn.execute(
            "SELECT COUNT(*) FROM invite_links",
        ).fetchone()
        return row[0]

    def count_used(self) -> int:
        """Return the number of invitation links bound to a user.

        Returns:
            The count of invitation links with a user identifier.
        """
        row: tuple[int] = self._conn.execute(
            "SELECT COUNT(*) FROM invite_links WHERE user_id IS NOT NULL",
        ).fetchone()
        return row[0]

    def code_admin(self, code: str) -> int | None:
        """Return the admin who created an offline code.

        Args:
            code: Offline code to look up.

        Returns:
            Telegram identifier of the admin, or None if the code is unknown.
        """
        row: tuple[int] | None = self._conn.execute(
            "SELECT admin_id FROM offline_codes WHERE code = ?",
            (code,),
        ).fetchone()
        return None if row is None else row[0]

    def code_expired(self, code: str, ttl_seconds: int) -> bool:
        """Tell whether an unused offline code is past its validity.

        Args:
            code: Offline code to check.
            ttl_seconds: Validity period of a code, in seconds.

        Returns:
            True when the code exists, is unused and has expired.
        """
        row: tuple[int] | None = self._conn.execute(
            """
            SELECT created_at FROM offline_codes WHERE code = ? AND used_at
            IS NULL
            """,
            (code,),
        ).fetchone()
        return row is not None and row[0] + ttl_seconds <= int(time.time())

    def renew_ticket_code(self, ticket_id: int, code: str) -> bool:
        """Replace the offline code of an accepted ticket.

        Args:
            ticket_id: Unique ticket identifier.
            code: New offline code issued for the ticket.

        Returns:
            True if the ticket was accepted and now holds the new code.
        """
        cursor = self._conn.execute(
            """
            UPDATE tickets SET code = ?, updated_at = ? WHERE id = ? AND
            status = 'accepted'
            """,
            (code, int(time.time()), ticket_id),
        )
        self._conn.commit()
        return cursor.rowcount == 1

    def add_code(self, code: str, admin_id: int) -> None:
        """Store a new offline code created by an admin.

        Args:
            code: Offline code to store.
            admin_id: Telegram identifier of the admin who created it.
        """
        _ = self._conn.execute(
            """
            INSERT OR IGNORE INTO offline_codes (code, admin_id, created_at)
            VALUES (?, ?, ?)
            """,
            (code, admin_id, int(time.time())),
        )
        self._conn.commit()

    def bind_code(
        self,
        code: str,
        user_id: int,
        ttl_seconds: int,
    ) -> BindResult:
        """Bind an offline code to a user if the code is usable.

        Binding again with the same user is accepted and changes nothing.

        Args:
            code: Offline code sent by the user.
            user_id: Telegram identifier of the user.
            ttl_seconds: Validity period of a code, in seconds.

        Returns:
            The outcome of the binding attempt.
        """
        row: tuple[int | None, int | None, int] | None = self._conn.execute(
            """
            SELECT user_id, used_at, created_at FROM offline_codes WHERE code
            = ?
            """,
            (code,),
        ).fetchone()
        if row is None:
            return BindResult.NOT_FOUND
        bound_user, used_at, created_at = row
        if used_at is not None:
            return BindResult.USED
        now = int(time.time())
        if created_at + ttl_seconds <= now:
            return BindResult.EXPIRED
        if bound_user is not None and bound_user != user_id:
            return BindResult.OTHER_USER
        _ = self._conn.execute(
            """
            UPDATE offline_codes SET user_id = ?, bound_at =
            COALESCE(bound_at, ?) WHERE code = ?
            """,
            (user_id, now, code),
        )
        self._conn.commit()
        return BindResult.OK

    def active_code(self, user_id: int, ttl_seconds: int) -> str | None:
        """Return the most recent usable code bound to a user.

        Args:
            user_id: Telegram identifier of the user.
            ttl_seconds: Validity period of a code, in seconds.

        Returns:
            The newest bound, unused and unexpired code, or None.
        """
        row: tuple[str] | None = self._conn.execute(
            """
            SELECT code FROM offline_codes WHERE user_id = ? AND used_at IS
            NULL AND created_at + ? > ? ORDER BY bound_at DESC, rowid DESC
            LIMIT 1
            """,
            (user_id, ttl_seconds, int(time.time())),
        ).fetchone()
        return None if row is None else row[0]

    def mark_code_used(self, code: str, invite_token: str) -> None:
        """Mark an offline code as used by an invitation.

        Args:
            code: Offline code that was used.
            invite_token: Token of the invitation link issued for it.
        """
        _ = self._conn.execute(
            """
            UPDATE offline_codes SET used_at = ?, invite_token = ? WHERE code
            = ?
            """,
            (int(time.time()), invite_token, code),
        )
        self._conn.commit()

    def code_stats(self, ttl_seconds: int) -> CodeStats:
        """Return counters summarising the offline codes.

        Args:
            ttl_seconds: Validity period of a code, in seconds.

        Returns:
            The counters of created, bound, used and expired codes.
        """
        row: tuple[int, int, int, int] = self._conn.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(user_id IS NOT NULL AND used_at IS
            NULL), 0), COALESCE(SUM(used_at IS NOT NULL), 0),
            COALESCE(SUM(used_at IS NULL AND created_at + ? <= ?), 0) FROM
            offline_codes
            """,
            (ttl_seconds, int(time.time())),
        ).fetchone()
        return CodeStats(
            created=row[0], bound=row[1], used=row[2], expired=row[3]
        )

    def create_ticket(self, user_id: int, text: str) -> Ticket | None:
        """Open a pending ticket with the description sent by a user.

        Args:
            user_id: Telegram identifier of the user opening the ticket.
            text: Description written by the user.

        Returns:
            The new pending ticket, or None if the user already has an
            open ticket.

        Raises:
            RuntimeError: If SQLite does not report the new row id.
        """
        now = int(time.time())
        try:
            cursor = self._conn.execute(
                """
                INSERT INTO tickets (user_id, status, created_at, updated_at,
                text) VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, TicketStatus.PENDING.value, now, now, text),
            )
        except sqlite3.IntegrityError:
            self._conn.rollback()
            return None
        self._conn.commit()
        ticket_id = cursor.lastrowid
        if ticket_id is None:
            msg = "SQLite did not return the ticket id"
            raise RuntimeError(msg)
        return self.get_ticket(ticket_id)

    def open_ticket_of(self, user_id: int) -> Ticket | None:
        """Return the open ticket of a user, if any.

        Args:
            user_id: Telegram identifier of the user.

        Returns:
            The pending or accepted ticket of the user, or None.
        """
        row: _TicketRow | None = self._conn.execute(
            _TICKET_SELECT
            + """
            WHERE user_id = ? AND status IN ('pending', 'accepted')
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        return None if row is None else _to_ticket(row)

    def has_closed_ticket(self, user_id: int) -> bool:
        """Return whether a user has a ticket that was closed.

        Args:
            user_id: Telegram identifier of the user.

        Returns:
            True if the user has at least one closed ticket.
        """
        row: tuple[int] = self._conn.execute(
            """
            SELECT EXISTS(SELECT 1 FROM tickets WHERE user_id = ? AND
            status = 'closed')
            """,
            (user_id,),
        ).fetchone()
        return bool(row[0])

    def last_rejected_at(self, user_id: int) -> int | None:
        """Return when the user's most recent ticket was rejected.

        Args:
            user_id: Telegram identifier of the user.

        Returns:
            Unix timestamp of the latest rejection, or None if none.
        """
        row: tuple[int | None] = self._conn.execute(
            """
            SELECT MAX(updated_at) FROM tickets WHERE user_id = ? AND
            status = 'rejected'
            """,
            (user_id,),
        ).fetchone()
        return row[0]

    def get_ticket(self, ticket_id: int) -> Ticket | None:
        """Return the ticket with the given identifier.

        Args:
            ticket_id: Unique ticket identifier.

        Returns:
            The matching ticket, or None if it does not exist.
        """
        row: _TicketRow | None = self._conn.execute(
            _TICKET_SELECT + " WHERE id = ?",
            (ticket_id,),
        ).fetchone()
        return None if row is None else _to_ticket(row)

    def accept_ticket(self, ticket_id: int, admin_id: int, code: str) -> bool:
        """Accept a pending ticket and attach the offline code to it.

        Args:
            ticket_id: Unique ticket identifier.
            admin_id: Telegram identifier of the deciding admin.
            code: Offline code issued for the ticket.

        Returns:
            True if the ticket was pending and is now accepted.
        """
        cursor = self._conn.execute(
            """
            UPDATE tickets SET status = 'accepted', admin_id = ?, code = ?,
            updated_at = ? WHERE id = ? AND status = 'pending'
            """,
            (admin_id, code, int(time.time()), ticket_id),
        )
        self._conn.commit()
        return cursor.rowcount == 1

    def reject_ticket(self, ticket_id: int, admin_id: int) -> bool:
        """Reject a pending ticket, purging its text and admin cards.

        Args:
            ticket_id: Unique ticket identifier.
            admin_id: Telegram identifier of the deciding admin.

        Returns:
            True if the ticket was pending and is now rejected.
        """
        cursor = self._conn.execute(
            """
            UPDATE tickets SET status = 'rejected', admin_id = ?, text =
            NULL, updated_at = ? WHERE id = ? AND status = 'pending'
            """,
            (admin_id, int(time.time()), ticket_id),
        )
        updated = cursor.rowcount == 1
        if updated:
            _ = self._conn.execute(
                "DELETE FROM ticket_cards WHERE ticket_id = ?",
                (ticket_id,),
            )
        self._conn.commit()
        return updated

    def close_ticket(self, ticket_id: int) -> bool:
        """Close an accepted ticket by hand, purging its text and cards.

        Args:
            ticket_id: Unique ticket identifier.

        Returns:
            True if the ticket was accepted and is now closed.
        """
        cursor = self._conn.execute(
            """
            UPDATE tickets SET status = 'closed', text = NULL, updated_at = ?
            WHERE id = ? AND status = 'accepted'
            """,
            (int(time.time()), ticket_id),
        )
        if cursor.rowcount == 1:
            _ = self._conn.execute(
                "DELETE FROM ticket_cards WHERE ticket_id = ?",
                (ticket_id,),
            )
        self._conn.commit()
        return cursor.rowcount == 1

    def close_ticket_by_code(self, code: str) -> Ticket | None:
        """Close the accepted ticket that owns an offline code.

        Args:
            code: Offline code that was redeemed.

        Returns:
            The closed ticket, or None if no accepted ticket has the code.
        """
        row: _TicketRow | None = self._conn.execute(
            _TICKET_SELECT + " WHERE code = ? AND status = 'accepted'",
            (code,),
        ).fetchone()
        if row is None:
            return None
        ticket = _to_ticket(row)
        _ = self._conn.execute(
            """
            UPDATE tickets SET status = 'closed', text = NULL,
            updated_at = ? WHERE id = ?
            """,
            (int(time.time()), ticket.id),
        )
        _ = self._conn.execute(
            "DELETE FROM ticket_cards WHERE ticket_id = ?",
            (ticket.id,),
        )
        self._conn.commit()
        return self.get_ticket(ticket.id)

    def open_tickets(self, limit: int) -> list[Ticket]:
        """Return open tickets, pending ones first.

        Args:
            limit: Maximum number of tickets to return.

        Returns:
            Pending tickets then accepted ones, each ordered by id.
        """
        rows: list[_TicketRow] = self._conn.execute(
            _TICKET_SELECT
            + """
            WHERE status IN ('pending', 'accepted')
            ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, id
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_to_ticket(row) for row in rows]

    def add_ticket_card(
        self,
        admin_id: int,
        message_id: int,
        ticket_id: int,
    ) -> None:
        """Record an admin message that shows a ticket card.

        Args:
            admin_id: Telegram identifier of the admin who got the card.
            message_id: Identifier of the card message in the admin chat.
            ticket_id: Unique ticket identifier shown by the card.
        """
        _ = self._conn.execute(
            """
            INSERT OR IGNORE INTO ticket_cards (admin_id, message_id,
            ticket_id) VALUES (?, ?, ?)
            """,
            (admin_id, message_id, ticket_id),
        )
        self._conn.commit()

    def remove_ticket_card(self, admin_id: int, message_id: int) -> None:
        """Forget an admin message that showed a ticket card.

        Args:
            admin_id: Telegram identifier of the admin chat.
            message_id: Identifier of the card message in that chat.
        """
        _ = self._conn.execute(
            "DELETE FROM ticket_cards WHERE admin_id = ? AND message_id = ?",
            (admin_id, message_id),
        )
        self._conn.commit()

    def ticket_cards(self, ticket_id: int) -> list[tuple[int, int]]:
        """Return the admin cards shown for a ticket.

        Args:
            ticket_id: Unique ticket identifier.

        Returns:
            Pairs of admin identifier and message identifier, in insertion
            order.
        """
        rows: list[tuple[int, int]] = self._conn.execute(
            """
            SELECT admin_id, message_id FROM ticket_cards WHERE ticket_id =
            ? ORDER BY rowid
            """,
            (ticket_id,),
        ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def ticket_stats(self) -> TicketStats:
        """Return counters summarising the support tickets.

        Returns:
            The counters of pending, accepted, rejected and closed tickets.
        """
        row: tuple[int, int, int, int] = self._conn.execute(
            """
            SELECT COALESCE(SUM(status = 'pending'), 0),
            COALESCE(SUM(status = 'accepted'), 0),
            COALESCE(SUM(status = 'rejected'), 0),
            COALESCE(SUM(status = 'closed'), 0)
            FROM tickets
            """,
        ).fetchone()
        return TicketStats(
            pending=row[0], accepted=row[1], rejected=row[2], closed=row[3]
        )

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()


_TicketRow = tuple[int, int, str, int, int, str | None, int | None, str | None]


def _to_ticket(row: _TicketRow) -> Ticket:
    """Convert a database row into a ticket.

    Args:
        row: Row selected in the column order of _TICKET_SELECT.

    Returns:
        The ticket built from the row.
    """
    return Ticket(
        id=row[0],
        user_id=row[1],
        status=TicketStatus(row[2]),
        created_at=row[3],
        updated_at=row[4],
        text=row[5],
        admin_id=row[6],
        code=row[7],
    )


def _to_invite(
    row: tuple[str, str, int | None, int] | None,
) -> InviteLink | None:
    """Convert a database row into an invitation link.

    Args:
        row: Row selected as token, url, user_id and created_at.

    Returns:
        The invitation link, or None if the row is missing.
    """
    if row is None:
        return None
    return InviteLink(
        token=row[0],
        url=row[1],
        user_id=row[2],
        created_at=row[3],
    )
