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
    ReplyKeyboardMarkup,
    Update,
    User,
)
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.commands import admin_keyboard
from verificador_bot.config import Settings
from verificador_bot.handlers import REPO_URL, on_help, on_source, on_start
from verificador_bot.state import AppState
from verificador_bot.store import Store
from verificador_bot.ticket_views import TICKET_NEW_DATA

_BOT_ID: str = "123:abc-sample"
_USER_ID: int = 424242
_ADMIN_ID: int = 111
_GROUP_ID: int = -1001234567890
_VERIFICATION_URL: str = "https://verify.example.test"


def _settings(
    verification_url: str,
    convocatoria: str = "Convocatoria 2026",
    offline_web_url: str = "",
) -> Settings:
    """Build settings with a known group and verification URL.

    Args:
        verification_url: URL of the web verifier, empty when unset.
        convocatoria: Name of the call shown in the intro text.
        offline_web_url: URL of the offline verifier, empty when unset.

    Returns:
        The application settings used by the handler tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_ids=(111,),
        convocatoria=convocatoria,
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        log_level="INFO",
        verification_url=verification_url,
        offline_web_url=offline_web_url,
    )


def _context(
    store: Store,
    verification_url: str,
    convocatoria: str = "Convocatoria 2026",
    offline_web_url: str = "",
) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the application state.

    Args:
        store: SQLite store used by the handlers under test.
        verification_url: URL of the web verifier, empty when unset.
        convocatoria: Name of the call shown in the intro text.
        offline_web_url: URL of the offline verifier, empty when unset.

    Returns:
        A callback context whose bot data holds the application state.
    """
    application = Application.builder().token(_BOT_ID).build()
    context = CallbackContext(application)
    context.bot_data["state"] = AppState(
        settings=_settings(verification_url, convocatoria, offline_web_url),
        store=store,
    )
    return context


Reply = tuple[str, object, object]


def _recorder(sink: list[Reply]) -> Callable[..., Awaitable[None]]:
    """Build a fake Message.reply_text that stores what it receives.

    Args:
        sink: List that receives one (text, markup, parse_mode) per reply.

    Returns:
        An async function usable as a replacement of reply_text.
    """

    async def _reply(
        _message: Message,
        text: str,
        *,
        reply_markup: object = None,
        parse_mode: object = None,
        **_kwargs: object,
    ) -> None:
        sink.append((text, reply_markup, parse_mode))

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


def _update(chat_type: str, user_id: int = _USER_ID) -> Update:
    """Build a text update sent by a user in the given chat type.

    Args:
        chat_type: Telegram chat type, private or supergroup.
        user_id: Identifier of the user sending the message.

    Returns:
        An update carrying a /start message from the user.
    """
    user = User(id=user_id, first_name="Test", is_bot=False)
    chat_id = user_id if chat_type == Chat.PRIVATE else _GROUP_ID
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
    text, markup, _parse_mode = replies[0]
    assert isinstance(text, str)
    assert "Convocatoria 2026" in text
    assert (
        "👇 Pulsa el botón de abajo 👇 para verificar tu identidad con "
        "certificado digital"
    ) in text
    assert (
        f'debes antes <a href="{_VERIFICATION_URL}">verificar tu '
        "identidad</a> mediante certificado digital, sólo a modo de "
        "consulta comparando con la lista de aprobados."
    ) in text
    assert "<b>un solo uso</b>" in text
    assert "👉" not in text
    assert _parse_mode == ParseMode.HTML
    button = _assert_button(markup, _VERIFICATION_URL)
    assert button.text == "➡️ Verificar mi identidad ⬅️"
    store.close()


def test_start_with_url_puts_button_prompt_last(tmp_path: Path) -> None:
    """Place the button prompt after the invite and offline blocks."""
    store = Store(tmp_path / "invites.db")
    context = _context(
        store,
        _VERIFICATION_URL,
        offline_web_url="https://offline.example.test",
    )
    update = _update(Chat.PRIVATE)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(update, context))

    assert len(replies) == 1
    text, _markup, _parse_mode = replies[0]
    assert isinstance(text, str)
    intro_pos = text.index("debes antes")
    invite_pos = text.index("<b>un solo uso</b>")
    offline_pos = text.index("¿Sin certificado?")
    prompt_pos = text.index("👇 Pulsa el botón de abajo")
    assert intro_pos < invite_pos < offline_pos < prompt_pos
    assert "Pide a la organización" not in text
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
    text, markup, _parse_mode = replies[0]
    assert isinstance(text, str)
    assert (
        "debes antes verificar tu identidad mediante certificado digital, "
        "sólo a modo de consulta comparando con la lista de aprobados.\n\n"
        "Pide a la organización el enlace de verificación."
    ) in text
    assert "<a href" not in text
    assert "certificado digital 👇" not in text
    assert _parse_mode == ParseMode.HTML
    assert markup is None
    store.close()


def test_start_escapes_convocatoria_in_html(tmp_path: Path) -> None:
    """Escape HTML special characters in the convocatoria name."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL, "A & B <2026>")
    update = _update(Chat.PRIVATE)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(update, context))

    assert len(replies) == 1
    text, _markup, parse_mode = replies[0]
    assert isinstance(text, str)
    assert "grupo de A &amp; B &lt;2026&gt; debes antes" in text
    assert "A & B <2026>" not in text
    assert parse_mode == ParseMode.HTML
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
    text, markup, _parse_mode = replies[0]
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
    text, markup, _parse_mode = replies[0]
    assert text == "Código fuente del bot:"
    _ = _assert_button(markup, REPO_URL)
    store.close()


def _rows(
    markup: object,
) -> tuple[tuple[InlineKeyboardButton, ...], ...]:
    """Return the button rows of an inline keyboard reply.

    Args:
        markup: Reply markup received by the fake reply_text.

    Returns:
        The rows of buttons of the keyboard.
    """
    assert isinstance(markup, InlineKeyboardMarkup)
    return markup.inline_keyboard


def test_start_keyboard_has_both_rows_in_order(tmp_path: Path) -> None:
    """Put the verification row above the ticket row when both are set."""
    store = Store(tmp_path / "invites.db")
    context = _context(
        store,
        _VERIFICATION_URL,
        offline_web_url="https://offline.example.test",
    )
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(_update(Chat.PRIVATE), context))

    _text, markup, _parse_mode = replies[0]
    rows = _rows(markup)
    assert [len(row) for row in rows] == [1, 1]
    assert rows[0][0].url == _VERIFICATION_URL
    assert rows[0][0].text == "➡️ Verificar mi identidad ⬅️"
    assert len(rows[1]) == 1
    assert rows[1][0].text == "🙋 No tengo certificado 🙋"
    assert rows[1][0].callback_data == TICKET_NEW_DATA
    store.close()


def test_start_keyboard_has_only_ticket_row_without_url(
    tmp_path: Path,
) -> None:
    """Offer only the ticket button when the verification URL is unset."""
    store = Store(tmp_path / "invites.db")
    context = _context(
        store,
        "",
        offline_web_url="https://offline.example.test",
    )
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(_update(Chat.PRIVATE), context))

    _text, markup, _parse_mode = replies[0]
    rows = _rows(markup)
    assert len(rows) == 1
    assert rows[0][0].callback_data == TICKET_NEW_DATA
    store.close()


def test_start_keyboard_has_only_url_row_without_offline(
    tmp_path: Path,
) -> None:
    """Omit the ticket button when the offline web is unset."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(_update(Chat.PRIVATE), context))

    _text, markup, _parse_mode = replies[0]
    rows = _rows(markup)
    assert len(rows) == 1
    assert rows[0][0].url == _VERIFICATION_URL
    store.close()


def test_start_without_any_option_has_no_keyboard(tmp_path: Path) -> None:
    """Send no keyboard when neither URL is configured."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, "")
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(_update(Chat.PRIVATE), context))

    _text, markup, _parse_mode = replies[0]
    assert markup is None
    store.close()


def test_start_admin_gets_admin_keyboard_message(tmp_path: Path) -> None:
    """Send a second message with the admin keyboard to admins."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(_update(Chat.PRIVATE, _ADMIN_ID), context))

    assert len(replies) > 1
    _text, markup, _parse_mode = replies[-1]
    assert isinstance(markup, ReplyKeyboardMarkup)
    assert markup == admin_keyboard()
    store.close()


def test_start_user_gets_no_admin_keyboard(tmp_path: Path) -> None:
    """Do not send the admin keyboard to regular users."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_start(_update(Chat.PRIVATE), context))

    assert len(replies) == 1
    assert not isinstance(replies[0][1], ReplyKeyboardMarkup)
    store.close()


def test_help_admin_gets_admin_keyboard(tmp_path: Path) -> None:
    """Attach the admin keyboard to /ayuda for admins."""
    store = Store(tmp_path / "invites.db")
    context = _context(store, _VERIFICATION_URL)
    replies: list[Reply] = []

    with patch.object(Message, "reply_text", new=_recorder(replies)):
        asyncio.run(on_help(_update(Chat.PRIVATE, _ADMIN_ID), context))

    assert len(replies) == 1
    _text, markup, _parse_mode = replies[0]
    assert markup == admin_keyboard()
    store.close()
