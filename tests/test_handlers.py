"""Tests for the pending join request entry point and prompt texts."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from telegram import Chat, Message, Update, User
from telegram.ext import (
    Application,
    CallbackContext,
    ContextTypes,
    ConversationHandler,
)

from verificador_bot.handlers import (
    ASK,
    ASK_TEXT,
    EXAMPLE_TEXT,
    on_pending_text,
)

_BOT_ID: str = "123:abc-sample"
_USER_ID: int = 424242
_GROUP_ID: int = -1001234567890
_TEXT: str = "Juan Fulano Mengano 1234"
_PENDING_KEY: str = "pending"


def _context() -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context backed by an offline application.

    Returns:
        A callback context with empty bot data.
    """
    application = Application.builder().token(_BOT_ID).build()
    return CallbackContext(application)


def _update(text: str) -> Update:
    """Build a private text update sent by the test user.

    Args:
        text: Text of the private message.

    Returns:
        An update carrying the message from the test user.
    """
    user = User(id=_USER_ID, first_name="Test", is_bot=False)
    chat = Chat(id=_USER_ID, type=Chat.PRIVATE)
    message = Message(
        message_id=1,
        date=datetime.now(tz=UTC),
        chat=chat,
        from_user=user,
        text=text,
    )
    return Update(update_id=1, message=message)


def test_pending_user_text_is_verified_not_reasked() -> None:
    """Route the first text of a pending user to the verification path."""
    context = _context()
    context.bot_data[_PENDING_KEY] = {_USER_ID: (_GROUP_ID, _USER_ID)}
    update = _update(_TEXT)
    fake_answer = AsyncMock(return_value=ConversationHandler.END)

    with patch("verificador_bot.handlers.on_answer", new=fake_answer):
        result = asyncio.run(on_pending_text(update, context))

    fake_answer.assert_awaited_once_with(update, context)
    assert result == ConversationHandler.END


def test_non_pending_user_is_ignored() -> None:
    """Return the end state for a user without a pending join request."""
    context = _context()
    update = _update(_TEXT)
    fake_answer = AsyncMock(return_value=ASK)

    with patch("verificador_bot.handlers.on_answer", new=fake_answer):
        result = asyncio.run(on_pending_text(update, context))

    fake_answer.assert_not_awaited()
    assert result == ConversationHandler.END


def test_ask_text_contains_example() -> None:
    """Include the example message in the prompt sent to users."""
    assert EXAMPLE_TEXT in ASK_TEXT
