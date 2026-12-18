"""Tests for the admin authorization, notifications and '/estado' report."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from telegram import Bot, Chat, Message, Update, User
from telegram.error import TelegramError
from telegram.ext import Application, CallbackContext, CommandHandler

from verificador_bot.admin import (
    build_admin_handlers,
    estado_text,
    is_admin,
    notify_admins,
    on_estado,
)
from verificador_bot.config import Settings
from verificador_bot.state import AppState
from verificador_bot.store import Store

_BOT_ID: str = "123:abc-sample"
_GROUP_ID: int = -1001234567890
_ADMIN_IDS: tuple[int, ...] = (111, 222)
_OTHER_USER_ID: int = 333


def _settings() -> Settings:
    """Build settings with known admin user identifiers.

    Returns:
        The application settings used by the admin tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_ids=_ADMIN_IDS,
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        log_level="INFO",
    )


def _recorder(
    replies: list[str],
) -> Callable[..., Awaitable[None]]:
    """Build a fake Message.reply_text that stores the reply text.

    Args:
        replies: List where each received reply text is appended.

    Returns:
        An async function usable as a replacement of reply_text.
    """

    async def _reply(
        _self: Message,
        text: str,
        **_kwargs: object,
    ) -> None:
        """Store the reply text.

        Args:
            _self: Message receiving the reply.
            text: Reply body.
            **_kwargs: Extra reply options, ignored.
        """
        replies.append(text)

    return _reply


def _command_update(chat_id: int, user_id: int) -> Update:
    """Build a '/estado' update sent by a user in a given chat.

    Args:
        chat_id: Chat where the command was sent.
        user_id: User who sent the command.

    Returns:
        An update carrying the '/estado' message.
    """
    chat_type = Chat.PRIVATE if chat_id == user_id else Chat.SUPERGROUP
    message = Message(
        message_id=1,
        date=datetime.now(tz=UTC),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(id=user_id, first_name="Test", is_bot=False),
        text="/estado",
    )
    return Update(update_id=1, message=message)


@pytest.mark.parametrize(
    ("chat_id", "user_id", "expected"),
    [
        (_ADMIN_IDS[0], _ADMIN_IDS[0], True),
        (_ADMIN_IDS[1], _ADMIN_IDS[1], True),
        (_GROUP_ID, _ADMIN_IDS[0], False),
        (_ADMIN_IDS[0], _ADMIN_IDS[1], False),
        (_OTHER_USER_ID, _OTHER_USER_ID, False),
        (_GROUP_ID, _OTHER_USER_ID, False),
    ],
)
def test_is_admin_truth_table(
    *,
    chat_id: int,
    user_id: int,
    expected: bool,
) -> None:
    """Allow only admin users acting in their own private chat.

    Args:
        chat_id: Chat where the action happened.
        user_id: User that triggered the action.
        expected: Whether the action must be authorized.
    """
    assert is_admin(_settings(), chat_id, user_id) is expected


def test_notify_admins_sends_to_all_and_tolerates_failures() -> None:
    """Send to every admin and keep going after one failed send."""
    sent: list[tuple[int, str, str | None]] = []

    async def _send(
        _self: Bot,
        *,
        chat_id: int,
        text: str,
        parse_mode: str | None = None,
        **_kwargs: object,
    ) -> None:
        """Record the message, failing for the first admin.

        Args:
            _self: Bot sending the message.
            chat_id: Admin chat receiving the message.
            text: Message body.
            parse_mode: Telegram formatting mode, if any.
            **_kwargs: Extra send options, ignored.

        Raises:
            TelegramError: For the first admin, to simulate a failure.
        """
        if chat_id == _ADMIN_IDS[0]:
            msg = "chat not found"
            raise TelegramError(msg)
        sent.append((chat_id, text, parse_mode))

    bot = Bot(token=_BOT_ID)
    with patch.object(Bot, "send_message", new=_send):
        asyncio.run(notify_admins(bot, _settings(), "hola", html=True))

    assert sent == [(_ADMIN_IDS[1], "hola", "HTML")]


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


def test_estado_text_shows_ticket_counters_when_offline_enabled(
    tmp_path: Path,
) -> None:
    """Report ticket counters only when the offline method is active.

    Args:
        tmp_path: Temporary directory for the SQLite database.
    """
    store = Store(tmp_path / "estado-tickets.db")
    try:
        application = Application.builder().token(_BOT_ID).build()
        context = CallbackContext(application=application)

        application.bot_data["state"] = AppState(
            settings=_settings().model_copy(
                update={"offline_web_url": "https://offline.example"},
            ),
            store=store,
        )
        text = estado_text(context)
        assert "Tickets pendientes: 0" in text
        assert "Tickets aceptados: 0" in text
        assert "Tickets rechazados: 0" in text
        assert "Tickets cerrados: 0" in text

        application.bot_data["state"] = AppState(
            settings=_settings(),
            store=store,
        )
        assert "Tickets pendientes" not in estado_text(context)
    finally:
        store.close()


def _run_estado(
    tmp_path: Path,
    chat_id: int,
    user_id: int,
) -> list[str]:
    """Run the '/estado' handler for a command sent by a user.

    Args:
        tmp_path: Temporary directory for the SQLite database.
        chat_id: Chat where the command was sent.
        user_id: User who sent the command.

    Returns:
        The replies sent by the handler.
    """
    store = Store(tmp_path / "estado-handler.db")
    replies: list[str] = []
    try:
        application = Application.builder().token(_BOT_ID).build()
        application.bot_data["state"] = AppState(
            settings=_settings(),
            store=store,
        )
        context = CallbackContext(application=application)
        update = _command_update(chat_id, user_id)
        with patch.object(Message, "reply_text", new=_recorder(replies)):
            asyncio.run(on_estado(update, context))
    finally:
        store.close()
    return replies


def test_on_estado_replies_to_admin_in_private(tmp_path: Path) -> None:
    """Reply with the report when an admin writes in their private chat.

    Args:
        tmp_path: Temporary directory for the SQLite database.
    """
    replies = _run_estado(tmp_path, _ADMIN_IDS[0], _ADMIN_IDS[0])

    assert len(replies) == 1
    assert replies[0].startswith("Enlaces generados: 0")


def test_on_estado_ignores_admin_in_group(tmp_path: Path) -> None:
    """Stay silent when an admin sends the command inside a group.

    Args:
        tmp_path: Temporary directory for the SQLite database.
    """
    assert _run_estado(tmp_path, _GROUP_ID, _ADMIN_IDS[0]) == []


def test_on_estado_ignores_non_admin_in_private(tmp_path: Path) -> None:
    """Stay silent when a non-admin sends the command in private.

    Args:
        tmp_path: Temporary directory for the SQLite database.
    """
    assert _run_estado(tmp_path, _OTHER_USER_ID, _OTHER_USER_ID) == []


def test_build_admin_handlers_registers_estado_command() -> None:
    """Register only the '/estado' command handler."""
    handlers = build_admin_handlers()

    assert len(handlers) == 1
    handler = handlers[0]
    assert isinstance(handler, CommandHandler)
    assert "estado" in handler.commands
