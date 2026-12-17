"""Persist invitation links in a SQLite database.

Each roster entry gets one invite link to the group. The link is bound
to the Telegram user that first uses it.
"""

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

_SCHEMA: str = """
CREATE TABLE IF NOT EXISTS invite_links (
    token TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    user_id INTEGER,
    created_at INTEGER NOT NULL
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
            "INSERT OR IGNORE INTO invite_links "
            "(token, url, user_id, created_at) VALUES (?, ?, NULL, ?)",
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
            "SELECT token, url, user_id, created_at FROM invite_links "
            "WHERE token = ?",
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
            "SELECT token, url, user_id, created_at FROM invite_links "
            "WHERE url = ?",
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
            "UPDATE invite_links SET user_id = ? "
            "WHERE url = ? AND user_id IS NULL",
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
            "SELECT token, url, user_id, created_at FROM invite_links "
            "ORDER BY rowid",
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
