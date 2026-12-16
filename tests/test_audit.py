"""Tests for the pure helpers of the read-only member audit."""

from verificador_bot.audit import Member, find_unverified, format_report


def _member(user_id: int, name: str, username: str | None) -> Member:
    """Build a member for the tests.

    Args:
        user_id: Telegram user identifier.
        name: Display name.
        username: Telegram username, or None.

    Returns:
        The member built from the given values.
    """
    return Member(user_id=user_id, name=name, username=username)


def test_find_unverified_excludes_claimed_ids() -> None:
    """Exclude members whose id is already verified."""
    members = [_member(1, "Ana", None), _member(2, "Luis", "luis")]
    result = find_unverified(members, frozenset({1}))
    assert result == [_member(2, "Luis", "luis")]


def test_find_unverified_sorts_by_name_then_id() -> None:
    """Sort by casefolded name and break ties by id."""
    members = [
        _member(3, "bea", None),
        _member(2, "Ana", None),
        _member(1, "ana", None),
    ]
    result = find_unverified(members, frozenset())
    assert [m.user_id for m in result] == [1, 2, 3]


def test_find_unverified_empty_input() -> None:
    """Return an empty list when there are no members."""
    assert find_unverified([], frozenset({1})) == []


def test_format_report_counts_and_lines() -> None:
    """Show the counters and one line per unverified member."""
    unverified = [_member(2, "Luis", "luis"), _member(3, "Eva", None)]
    report = format_report(5, unverified)
    assert report.split("\n") == [
        "Miembros (sin admins ni bots): 5",
        "Verificados: 3",
        "Sin verificar: 2",
        "2 | Luis | @luis",
        "3 | Eva | -",
    ]


def test_format_report_empty_list() -> None:
    """Report zero unverified members when the list is empty."""
    report = format_report(4, [])
    assert report.split("\n") == [
        "Miembros (sin admins ni bots): 4",
        "Verificados: 4",
        "Sin verificar: 0",
    ]
