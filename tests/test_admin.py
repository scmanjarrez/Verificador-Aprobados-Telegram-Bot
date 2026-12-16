"""Tests for the admin authorization helper."""

from pathlib import Path

import pytest

from verificador_bot.admin import is_admin
from verificador_bot.config import Settings

_BOT_ID: str = "123:abc-sample"
_ADMIN_CHAT_ID: int = -1009999999999
_GROUP_ID: int = -1001234567890
_ADMIN_IDS: tuple[int, ...] = (111, 222)
_OTHER_USER_ID: int = 333
_OTHER_CHAT_ID: int = -1005555555555


def _settings() -> Settings:
    """Build settings with a known admin chat and admin user identifiers.

    Returns:
        The application settings used by the admin tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_chat_id=_ADMIN_CHAT_ID,
        admin_ids=_ADMIN_IDS,
        group_invite_url="https://t.me/+invite",
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        max_attempts=3,
        attempts_ttl_seconds=3600,
        log_level="INFO",
    )


@pytest.mark.parametrize(
    ("chat_id", "user_id", "expected"),
    [
        (_ADMIN_CHAT_ID, _ADMIN_IDS[0], True),
        (_ADMIN_CHAT_ID, _ADMIN_IDS[1], True),
        (_ADMIN_CHAT_ID, _OTHER_USER_ID, False),
        (_OTHER_CHAT_ID, _ADMIN_IDS[0], False),
        (_OTHER_CHAT_ID, _OTHER_USER_ID, False),
        (_GROUP_ID, _ADMIN_IDS[0], False),
    ],
)
def test_is_admin_truth_table(
    *,
    chat_id: int,
    user_id: int,
    expected: bool,
) -> None:
    """Allow only admin users acting inside the admin chat.

    Args:
        chat_id: Chat where the action happened.
        user_id: User that triggered the action.
        expected: Whether the action must be authorized.
    """
    assert is_admin(_settings(), chat_id, user_id) is expected
