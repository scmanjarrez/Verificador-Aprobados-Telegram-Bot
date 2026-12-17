"""Read the approved roster from a UTF-8 TXT file.

Each non-blank line that does not start with '#' holds one record in the
form 'NAME|DDDD'.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

_COMMENT_PREFIX: str = "#"
_SEPARATOR: str = "|"
_DIGITS_PATTERN: re.Pattern[str] = re.compile(r"[0-9]{4}")


@dataclass(slots=True, frozen=True)
class RosterEntry:
    """One raw record of the roster file.

    Attributes:
        name: Full name exactly as written in the roster.
        digits: The four identification digits of the record.
    """

    name: str
    digits: str


def _parse_line(line: str) -> tuple[str, str] | None:
    """Split a roster line into its name and digits.

    Args:
        line: One raw line from the roster file, without line ending.

    Returns:
        A tuple of name and digits, or None if the line is malformed.
    """
    name, separator, digits = line.strip().rpartition(_SEPARATOR)
    if not separator or _DIGITS_PATTERN.fullmatch(digits) is None:
        return None
    return name.strip(), digits


def _is_skipped(line: str) -> bool:
    """Tell whether a roster line carries no record.

    Args:
        line: One raw line from the roster file.

    Returns:
        True for blank lines and comment lines, otherwise False.
    """
    stripped = line.strip()
    return not stripped or stripped.startswith(_COMMENT_PREFIX)


def _iter_entries(path: Path) -> Iterator[RosterEntry]:
    """Yield the records of the roster file in file order.

    Args:
        path: Path to the UTF-8 TXT roster.

    Yields:
        One RosterEntry per record, without deduplication.

    Raises:
        ValueError: If a line is malformed or has an empty name. The
            message includes the line number but never the content.
    """
    text = path.read_text(encoding="utf-8")
    for lineno, line in enumerate(text.splitlines(), start=1):
        if _is_skipped(line):
            continue
        parsed = _parse_line(line)
        if parsed is None:
            msg = f"malformed roster line {lineno}"
            raise ValueError(msg)
        name, digits = parsed
        if not name:
            msg = f"empty name in roster line {lineno}"
            raise ValueError(msg)
        yield RosterEntry(name=name, digits=digits)


def read_entries(path: Path) -> list[RosterEntry]:
    """Read the roster file and return its raw records.

    Args:
        path: Path to the UTF-8 TXT roster.

    Returns:
        The records in file order, without deduplication.

    Raises:
        ValueError: If a line is malformed or has an empty name. The
            message includes the line number but never the content.
    """
    return list(_iter_entries(path))
