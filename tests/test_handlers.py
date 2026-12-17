"""Tests for the private /start, /ayuda and /fuente command handlers."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from telegram import (
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.config import Settings
from verificador_bot.handlers import REPO_URL, on_help, on_source, on_start
from verificador_bot.state import AppState
from verificador_bot.store import Store

_BOT_ID: str = "123:abc-sample"
_USER_ID: int = 424242
_GROUP_ID: int = -1001234567890
_VERIFICATION_URL: str = "https://verify.example.test"


def _settings(verification_url: str) -> Settings:
    """Build settings with a known group and verification URL.

    Args:
        verification_url: URL of the web verifier, empty when unset.

    Returns:
        The application settings used by the handler tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_chat_id=-1009999999999,
        admin_ids=(111,),
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        log_level="INFO",
        verification_url=verification_url,
    )


def _context(
    store: Store,
    verification_url: str,
) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the application state.

    Args:
        store: SQLite store used by the handlers under test.
        verification_url: URL of the web verifier, empty when unset.

    Returns:
        A callback context whose bot data holds the application state.
    """
    application = Application.builder().token(_BOT_ID).build()
    context = CallbackContext(application)
    context.bot_data["state"] = AppState(
        settings=_settings(verification_url),
        store=store,
    )
    return context


Reply = tuple[str, object]


def _recorder(sink: list[Reply]) -> Callable[..., Awaitable[None]]:
    """Build a fake Message.reply_text that stores what it receives.

    Args:
        sink: List that receives one (text, markup) pair per reply.

    Returns:
        An async function usable as a replacement of reply_text.
    """

    async def _reply(
        _message: Message,
        text: str,
        *,
        reply_markup: object = None,
        **_kwargs: object,
    ) -> None:
        sink.append((text, reply_markup))

    return _reply


def _assert_button(markup: object, url: str) -> InlineKeyboardButton:
    """Assert the reply carries a single URL button pointing to url.

    Args:
        markup: Reply markup received by the fake reply_text.
        url: Expected target of the single button.

    Returns:
        The only button of the keyboard.
    """
    assert isinstance(markup, InlineKeyboardMarkup)
    assert len(markup.inline_keyboard) == 1
    assert len(markup.inline_keyboard[0]) == 1
    button = markup.inline_keyboard[0][0]
    assert button.url == url
    return button


def _update(chat_type: str) -> Update:
    """Build a text update sent by the test user in the given chat type.

    Args:
        chat_type: Telegram chat type, private or supergroup.

    Returns:
        An update carrying a /start message from the test user.
    """
    user = User(id=_USER_ID, first_name="Test", is_bot=False)
    chat_id = _USER_ID if chat_type == Chat.PRIVATE else _GROUP_ID
    chat = Chat(id=chat_id, type=chat_type)
    message = Message(
        message_id=1,
        date=datetime.now(tz=UTC),
        chat=chat,
        from_user=user,
        text="/start",
    )
    return Update(update_id=1, message=message)


def test_start_with_url_includes_verification_link(tmp_path: Path) -> None:
    """Include the configured verification URL in the reply."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    update = _update(Chat.PRIVATE)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(update, context))

    assert len(replies) == 1
    text, markup = replies[0]
    assert isinstance(text, str)
    assert "Convocatoria 2026" in text
    assert "Pulsa el botón para verificar tu identidad." in text
    assert _VERIFICATION_URL not in text
    button = _assert_button(markup, _VERIFICATION_URL)
    assert button.text == "Verificar mi identidad"
    store.close()


def test_start_without_url_asks_for_link(tmp_path: Path) -> None:
    """Ask the user to request the verification link when URL is empty."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, "")
    update = _update(Chat.PRIVATE)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(update, context))

    assert len(replies) == 1
    text, markup = replies[0]
    assert isinstance(text, str)
    assert "Pide a la organización el enlace de verificación." in text
    assert "Verifícate aquí" not in text
    assert markup is None
    store.close()


def test_start_in_group_is_ignored(tmp_path: Path) -> None:
    """Ignore /start sent in a group chat."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    update = _update(Chat.SUPERGROUP)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(update, context))

    assert replies == []
    store.close()


def test_help_replies_with_help_text(tmp_path: Path) -> None:
    """Reply with the help text for a public user."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    update = _update(Chat.PRIVATE)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_help(update, context))

    assert len(replies) == 1
    text, markup = replies[0]
    assert isinstance(text, str)
    assert "Comandos disponibles" in text
    assert markup is None
    store.close()


def test_source_replies_with_repo_button(tmp_path: Path) -> None:
    """Reply with a button pointing to the source repository."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    update = _update(Chat.PRIVATE)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_source(update, context))

    assert len(replies) == 1
    text, markup = replies[0]
    assert text == "Código fuente del bot:"
    _assert_button(markup, REPO_URL)
    store.close()
