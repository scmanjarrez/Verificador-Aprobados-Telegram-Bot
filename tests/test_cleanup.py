"""Tests for the group service message cleanup handler."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import Chat, Message, Update, User
from telegram.error import TelegramError
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.attempts import Attempts
from verificador_bot.cleanup import on_service_message
from verificador_bot.config import Settings
from verificador_bot.state import AppState
from verificador_bot.store import Store
from verificador_bot.verify import Verifier

_BOT_ID: str = "123:abc-sample"
_ADMIN_CHAT_ID: int = -1009999999999
_GROUP_ID: int = -1001234567890
_OTHER_CHAT_ID: int = -1005555555555
_NEW_USER_ID: int = 424242
_STATE_KEY: str = "state"


def _settings(*, enabled: bool) -> Settings:
    """Build settings with the service message cleanup toggled.

    Args:
        enabled: Whether service messages should be deleted.

    Returns:
        The application settings used by the cleanup tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_chat_id=_ADMIN_CHAT_ID,
        admin_ids=(111,),
        group_invite_url="https://t.me/+invite",
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        max_attempts=3,
        attempts_ttl_seconds=3600,
        log_level="INFO",
        clean_service_messages=enabled,
    )


def _context(*, enabled: bool = True) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the shared application state.

    Args:
        enabled: Whether service message cleanup is enabled.

    Returns:
        A callback context with the application state in bot data.
    """
    application = Application.builder().token(_BOT_ID).build()
    context = CallbackContext(application)
    context.bot_data[_STATE_KEY] = AppState(
        settings=_settings(enabled=enabled),
        verifier=MagicMock(spec=Verifier),
        store=MagicMock(spec=Store),
        attempts=MagicMock(spec=Attempts),
    )
    return context


def _service_update(chat_id: int) -> Update:
    """Build a service update announcing a new member in a chat.

    Args:
        chat_id: Identifier of the chat where the message arrived.

    Returns:
        An update carrying a new-member service message.
    """
    chat_type = Chat.SUPERGROUP if chat_id < 0 else Chat.PRIVATE
    chat = Chat(id=chat_id, type=chat_type)
    new_user = User(id=_NEW_USER_ID, first_name="Test", is_bot=False)
    message = Message(
        message_id=1,
        date=datetime.now(tz=UTC),
        chat=chat,
        new_chat_members=(new_user,),
    )
    return Update(update_id=1, message=message)


def test_service_message_is_deleted_in_group() -> None:
    """Delete the join service message posted in the approved group."""
    context = _context()
    update = _service_update(_GROUP_ID)
    fake_delete = AsyncMock()

    with patch.object(Message, "delete", new=fake_delete):
        asyncio.run(on_service_message(update, context))

    fake_delete.assert_awaited_once()


def test_service_message_in_other_chat_is_ignored() -> None:
    """Leave service messages from other chats untouched."""
    context = _context()
    update = _service_update(_OTHER_CHAT_ID)
    fake_delete = AsyncMock()

    with patch.object(Message, "delete", new=fake_delete):
        asyncio.run(on_service_message(update, context))

    fake_delete.assert_not_awaited()


def test_service_message_ignored_when_disabled() -> None:
    """Keep the group service message when the cleanup is disabled."""
    context = _context(enabled=False)
    update = _service_update(_GROUP_ID)
    fake_delete = AsyncMock()

    with patch.object(Message, "delete", new=fake_delete):
        asyncio.run(on_service_message(update, context))

    fake_delete.assert_not_awaited()


def test_delete_telegram_error_is_swallowed() -> None:
    """Log and swallow a Telegram error raised while deleting."""
    context = _context()
    update = _service_update(_GROUP_ID)
    fake_delete = AsyncMock(side_effect=TelegramError("forbidden"))

    with patch.object(Message, "delete", new=fake_delete):
        asyncio.run(on_service_message(update, context))

    fake_delete.assert_awaited_once()
