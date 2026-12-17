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

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()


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
