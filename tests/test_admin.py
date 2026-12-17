"""Tests for the admin authorization and the '/estado' report."""

from pathlib import Path

import pytest
from telegram.ext import Application, CallbackContext, CommandHandler

from verificador_bot.admin import (
    build_admin_handlers,
    estado_text,
    is_admin,
)
from verificador_bot.config import Settings
from verificador_bot.state import AppState
from verificador_bot.store import Store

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
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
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


def test_estado_text_counts_generated_used_and_unused(
    tmp_path: Path,
) -> None:
    """Report generated, used and unused invite link counts.

    Args:
        tmp_path: Temporary directory for the SQLite database.
    """
    store = Store(tmp_path / "estado.db")
    try:
        store.add_invite("tok-a", "https://t.me/+a")
        store.add_invite("tok-b", "https://t.me/+b")
        store.add_invite("tok-c", "https://t.me/+c")
        _ = store.bind_invite("https://t.me/+a", _ADMIN_IDS[0])

        application = Application.builder().token(_BOT_ID).build()
        application.bot_data["state"] = AppState(
            settings=_settings(),
            store=store,
        )
        context = CallbackContext(application=application)

        assert estado_text(context) == (
            "Enlaces generados: 3\nEnlaces usados: 1\nSin usar: 2"
        )
    finally:
        store.close()


def test_build_admin_handlers_registers_estado_command() -> None:
    """Register only the '/estado' command handler."""
    handlers = build_admin_handlers()

    assert len(handlers) == 1
    handler = handlers[0]
    assert isinstance(handler, CommandHandler)
    assert "estado" in handler.commands
