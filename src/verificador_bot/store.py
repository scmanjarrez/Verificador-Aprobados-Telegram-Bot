"""Persist claims and conflicts in a SQLite database.

Claims map a roster token to the Telegram user that holds it. Conflicts
record attempts that collide with an existing claim until an admin
resolves them.
"""

import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_SCHEMA: str = """
CREATE TABLE IF NOT EXISTS claims (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    claimed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS warnings (
    user_id INTEGER PRIMARY KEY,
    warned_at INTEGER NOT NULL
);
"""


@dataclass(slots=True, frozen=True)
class Claim:
    """A roster token claimed by a Telegram user.

    Attributes:
        token: HMAC token identifying the roster entry.
        user_id: Telegram user identifier that holds the claim.
        claimed_at: Unix timestamp when the claim was stored.
    """

    token: str
    user_id: int
    claimed_at: int


@dataclass(slots=True, frozen=True)
class Conflict:
    """An attempt to claim a token that is already taken.

    Attributes:
        id: Database identifier of the conflict.
        token: HMAC token that was attempted.
        user_id: Telegram user identifier that made the attempt.
        created_at: Unix timestamp when the conflict was recorded.
    """

    id: int
    token: str
    user_id: int
    created_at: int


class Store:
    """SQLite-backed storage for claims and conflicts.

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

    def get_claim(self, token: str) -> Claim | None:
        """Return the claim stored for a token.

        Args:
            token: HMAC token to look up.

        Returns:
            The matching claim, or None if the token is not claimed.
        """
        row: tuple[str, int, int] | None = self._conn.execute(
            "SELECT token, user_id, claimed_at FROM claims WHERE token = ?",
            (token,),
        ).fetchone()
        if row is None:
            return None
        return Claim(token=row[0], user_id=row[1], claimed_at=row[2])

    def add_claim(self, token: str, user_id: int) -> None:
        """Store a new claim for a token, stamped with the current time.

        Args:
            token: HMAC token to claim.
            user_id: Telegram user identifier claiming the token.
        """
        _ = self._conn.execute(
            "INSERT INTO claims (token, user_id, claimed_at) VALUES (?, ?, ?)",
            (token, user_id, int(time.time())),
        )
        _ = self._conn.execute(
            "DELETE FROM warnings WHERE user_id = ?",
            (user_id,),
        )
        self._conn.commit()

    def reassign_claim(self, token: str, user_id: int) -> None:
        """Move an existing claim to another user, restamping it.

        Args:
            token: HMAC token whose claim is reassigned.
            user_id: Telegram user identifier that takes over the claim.
        """
        _ = self._conn.execute(
            "UPDATE claims SET user_id = ?, claimed_at = ? WHERE token = ?",
            (user_id, int(time.time()), token),
        )
        _ = self._conn.execute(
            "DELETE FROM warnings WHERE user_id = ?",
            (user_id,),
        )
        self._conn.commit()

    def add_conflict(self, token: str, user_id: int) -> int:
        """Record a conflicting claim attempt.

        Args:
            token: HMAC token that was attempted.
            user_id: Telegram user identifier that made the attempt.

        Returns:
            The database identifier of the new conflict.

        Raises:
            RuntimeError: If the database does not report a row id.
        """
        cursor = self._conn.execute(
            "INSERT INTO conflicts (token, user_id, created_at) "
            "VALUES (?, ?, ?)",
            (token, user_id, int(time.time())),
        )
        self._conn.commit()
        row_id: int | None = cursor.lastrowid
        if row_id is None:
            msg = "insert into conflicts did not return a row id"
            raise RuntimeError(msg)
        return row_id

    def pop_conflict(self, conflict_id: int) -> Conflict | None:
        """Delete a conflict and return it.

        Args:
            conflict_id: Database identifier of the conflict.

        Returns:
            The deleted conflict, or None if no conflict has that id.
        """
        row: tuple[int, str, int, int] | None = self._conn.execute(
            "DELETE FROM conflicts WHERE id = ? "
            "RETURNING id, token, user_id, created_at",
            (conflict_id,),
        ).fetchone()
        self._conn.commit()
        if row is None:
            return None
        return Conflict(
            id=row[0],
            token=row[1],
            user_id=row[2],
            created_at=row[3],
        )

    def claimed_user_ids(self) -> frozenset[int]:
        """Return the identifiers of all users holding a claim.

        Returns:
            A frozen set of distinct Telegram user identifiers.
        """
        rows: list[tuple[int]] = self._conn.execute(
            "SELECT DISTINCT user_id FROM claims",
        ).fetchall()
        return frozenset(row[0] for row in rows)

    def add_warnings(
        self,
        user_ids: Iterable[int],
        warned_at: int | None = None,
    ) -> int:
        """Record a warning for each user that has none yet.

        The clock starts at the first warning and is never reset by
        later calls for the same user.

        Args:
            user_ids: Telegram user identifiers to warn.
            warned_at: Unix timestamp of the warning. Defaults to now.

        Returns:
            The number of users newly warned.
        """
        stamp: int = int(time.time()) if warned_at is None else warned_at
        cursor = self._conn.executemany(
            "INSERT OR IGNORE INTO warnings (user_id, warned_at) "
            "VALUES (?, ?)",
            [(user_id, stamp) for user_id in user_ids],
        )
        self._conn.commit()
        return cursor.rowcount

    def warned_user_ids(self) -> frozenset[int]:
        """Return the identifiers of all users holding a warning.

        Returns:
            A frozen set of distinct Telegram user identifiers.
        """
        rows: list[tuple[int]] = self._conn.execute(
            "SELECT user_id FROM warnings",
        ).fetchall()
        return frozenset(row[0] for row in rows)

    def expired_warnings(self, cutoff: int) -> list[int]:
        """Return the users whose warning was issued at or before a cutoff.

        Args:
            cutoff: Unix timestamp; warnings at or before it have expired.

        Returns:
            Telegram user identifiers in ascending order.
        """
        rows: list[tuple[int]] = self._conn.execute(
            "SELECT user_id FROM warnings WHERE warned_at <= ? "
            "ORDER BY user_id ASC",
            (cutoff,),
        ).fetchall()
        return [row[0] for row in rows]

    def clear_warnings(self, user_ids: Iterable[int] | None = None) -> int:
        """Delete warnings for the given users, or for all users.

        Args:
            user_ids: Telegram user identifiers to clear. None clears
                every warning.

        Returns:
            The number of warnings deleted.
        """
        if user_ids is None:
            cursor = self._conn.execute("DELETE FROM warnings")
        else:
            cursor = self._conn.executemany(
                "DELETE FROM warnings WHERE user_id = ?",
                [(user_id,) for user_id in user_ids],
            )
        self._conn.commit()
        return cursor.rowcount

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()
