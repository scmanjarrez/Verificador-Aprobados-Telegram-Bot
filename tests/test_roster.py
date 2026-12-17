"""Tests for the roster module."""

from pathlib import Path

import pytest

from verificador_bot.roster import (
    RosterEntry,
    check_roster,
    load_roster,
    read_entries,
)

_REAL_ROSTER: Path = (
    Path(__file__).resolve().parents[1] / "docs" / "aprobados.txt"
)
_TEST_PEPPER: str = "x" * 16
_MIN_REAL_ENTRIES: int = 400
_TWO_ENTRIES: int = 2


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


def test_load_roster_reads_valid_lines(tmp_path: Path) -> None:
    """Load one token per valid record."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA|1234\nPEREZ, LUIS|5678\n")
    assert len(load_roster(path, _TEST_PEPPER)) == _TWO_ENTRIES


def test_load_roster_skips_blank_and_comment_lines(tmp_path: Path) -> None:
    """Ignore blank lines and lines starting with '#'."""
    path = _write(
        tmp_path,
        "# cabecera\n\nGARCIA LOPEZ, ANA|1234\n   \n# fin\n",
    )
    assert len(load_roster(path, _TEST_PEPPER)) == 1


def test_load_roster_rejects_malformed_line(tmp_path: Path) -> None:
    """Raise ValueError with the line number for a malformed record."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA|1234\nSIN DIGITOS|12\n")
    with pytest.raises(ValueError, match="line 2") as excinfo:
        load_roster(path, _TEST_PEPPER)
    assert "SIN DIGITOS" not in str(excinfo.value)


def test_load_roster_rejects_missing_separator(tmp_path: Path) -> None:
    """Raise ValueError when the separator is missing."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA 1234\n")
    with pytest.raises(ValueError, match="line 1"):
        load_roster(path, _TEST_PEPPER)


def test_load_roster_rejects_empty_name(tmp_path: Path) -> None:
    """Raise ValueError when a record has no name."""
    path = _write(tmp_path, "|1234\n")
    with pytest.raises(ValueError, match="line 1"):
        load_roster(path, _TEST_PEPPER)


def test_token_is_deterministic(tmp_path: Path) -> None:
    """Return the same tokens for the same file and pepper."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA|1234\n")
    assert load_roster(path, _TEST_PEPPER) == load_roster(path, _TEST_PEPPER)


def test_different_pepper_gives_different_tokens(tmp_path: Path) -> None:
    """Produce disjoint tokens when the pepper changes."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA|1234\n")
    first = load_roster(path, _TEST_PEPPER)
    second = load_roster(path, "y" * 16)
    assert first.isdisjoint(second)


def test_check_roster_counts_problems(tmp_path: Path) -> None:
    """Report totals, malformed and empty-name line numbers."""
    path = _write(
        tmp_path,
        "GARCIA LOPEZ, ANA|1234\nMALA|12\n|5678\n",
    )
    report = check_roster(path)
    assert "Valid entries: 1" in report
    assert "Malformed lines: 1" in report
    assert "Malformed line numbers: 2" in report
    assert "Empty name entries: 1" in report
    assert "Empty name line numbers: 3" in report
    assert "GARCIA" not in report


def test_check_roster_verbose_shows_entries(tmp_path: Path) -> None:
    """Include names and digits only in verbose mode."""
    path = _write(tmp_path, "GARCIA LOPEZ, ANA|1234\n")
    assert "GARCIA LOPEZ, ANA|1234" not in check_roster(path)
    assert "GARCIA LOPEZ, ANA|1234" in check_roster(path, verbose=True)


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
    """Load the real roster with at least 400 distinct entries."""
    tokens = load_roster(_REAL_ROSTER, "x" * 16)
    assert len(tokens) >= _MIN_REAL_ENTRIES
