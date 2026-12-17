"""Tests for the roster module."""

from pathlib import Path

import pytest

from verificador_bot.roster import RosterEntry, read_entries

_REAL_ROSTER: Path = (
    Path(__file__).resolve().parents[1] / "docs" / "aprobados.txt"
)
_MIN_REAL_ENTRIES: int = 400


def _write(tmp_path: Path, content: str) -> Path:
    """Write a roster file in the temporary directory.

    Args:
        tmp_path: Pytest temporary directory.
        content: Text to store as the roster.

    Returns:
        The path of the written roster file.
    """
    path = tmp_path / "roster.txt"
    path.write_text(content, encoding="utf-8")
    return path


def test_read_entries_returns_records_in_order(tmp_path: Path) -> None:
    """Return raw records in file order without deduplication."""
    path = _write(
        tmp_path,
        "PEREZ, LUIS|5678\nGARCIA LOPEZ, ANA|1234\nPEREZ, LUIS|5678\n",
    )
    assert read_entries(path) == [
        RosterEntry(name="PEREZ, LUIS", digits="5678"),
        RosterEntry(name="GARCIA LOPEZ, ANA", digits="1234"),
        RosterEntry(name="PEREZ, LUIS", digits="5678"),
    ]


def test_read_entries_skips_blank_and_comment_lines(tmp_path: Path) -> None:
    """Ignore blank lines and lines starting with '#'."""
    path = _write(
        tmp_path,
        "# cabecera\n\nGARCIA LOPEZ, ANA|1234\n   \n# fin\n",
    )
    assert read_entries(path) == [
        RosterEntry(name="GARCIA LOPEZ, ANA", digits="1234"),
    ]


def test_read_entries_rejects_malformed_line(tmp_path: Path) -> None:
    """Raise ValueError with the line number and no line content."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA|1234\nSIN DIGITOS|12\n")
    with pytest.raises(ValueError, match="line 2") as excinfo:
        read_entries(path)
    assert "SIN DIGITOS" not in str(excinfo.value)


def test_read_entries_rejects_empty_name(tmp_path: Path) -> None:
    """Raise ValueError when a record has no name."""
    path = _write(tmp_path, "|1234\n")
    with pytest.raises(ValueError, match="line 1"):
        read_entries(path)


def test_real_roster_loads_all_entries() -> None:
    """Read the real roster with at least 400 entries."""
    assert len(read_entries(_REAL_ROSTER)) >= _MIN_REAL_ENTRIES
