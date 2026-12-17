"""Load the approved roster from a UTF-8 TXT file.

Each non-blank line that does not start with '#' holds one record in the
form 'NAME|DDDD'. Records are turned into peppered tokens so that the
bot never keeps raw names in memory after loading.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from verificador_bot.normalize import canonical_key, token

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


def load_roster(path: Path, pepper: str) -> frozenset[str]:
    """Read the roster file and return the token of every entry.

    Args:
        path: Path to the UTF-8 TXT roster.
        pepper: Secret value used as the HMAC key for the tokens.

    Returns:
        The frozen set of tokens, one per roster entry.

    Raises:
        ValueError: If a line is malformed or has an empty name. The
            message includes the line number but never the content.
    """
    return frozenset(
        token(pepper, canonical_key(entry.name, entry.digits))
        for entry in _iter_entries(path)
    )


def check_roster(path: Path, *, verbose: bool = False) -> str:
    """Summarize the roster file for the check-roster command.

    Args:
        path: Path to the UTF-8 TXT roster.
        verbose: If True, include names and digits in the report.

    Returns:
        A multi-line report with counts and problematic line numbers.
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    valid: list[str] = []
    malformed: list[tuple[int, str]] = []
    empty_name: list[tuple[int, str]] = []
    for lineno, line in enumerate(lines, start=1):
        if _is_skipped(line):
            continue
        parsed = _parse_line(line)
        if parsed is None:
            malformed.append((lineno, line.strip()))
            continue
        name, digits = parsed
        if not name:
            empty_name.append((lineno, line.strip()))
            continue
        valid.append(f"{name}|{digits}")

    report = [
        f"Total lines: {len(lines)}",
        f"Valid entries: {len(valid)}",
        f"Malformed lines: {len(malformed)}",
        f"Empty name entries: {len(empty_name)}",
    ]
    if malformed:
        report.append(
            "Malformed line numbers: "
            + ", ".join(str(lineno) for lineno, _ in malformed),
        )
    if empty_name:
        report.append(
            "Empty name line numbers: "
            + ", ".join(str(lineno) for lineno, _ in empty_name),
        )
    if verbose:
        report.append("Valid entries:")
        report.extend(valid)
        report.extend(f"Malformed line {n}: {c}" for n, c in malformed)
        report.extend(f"Empty name line {n}: {c}" for n, c in empty_name)
    return "\n".join(report)
