"""Tests for the invite link generation and the '/enlaces' command."""

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

from telegram import Bot, Chat, Message, Update, User
from telegram.error import RetryAfter
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.config import Settings
from verificador_bot.links import (
    LinkRow,
    format_txt,
    generate_links,
    on_enlaces,
    run_generation,
)
from verificador_bot.normalize import canonical_key, token
from verificador_bot.roster import RosterEntry
from verificador_bot.state import AppState
from verificador_bot.store import Store

_BOT_ID: str = "123:abc-sample"
_PEPPER: str = "p" * 16
_GROUP_ID: int = -1001234567890
_ADMIN_CHAT_ID: int = -1009999999999
_ADMIN_ID: int = 111
_OTHER_USER_ID: int = 333
_URL: str = "https://t.me/+sample"
_PAIR_COUNT: int = 2
_PROGRESS_ENTRIES: int = 120


def _settings(roster_path: Path) -> Settings:
    """Build settings with a known group, admin chat and roster path.

    Args:
        roster_path: Path of the roster file used by the generation.

    Returns:
        The application settings used by the link tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_chat_id=_ADMIN_CHAT_ID,
        admin_ids=(_ADMIN_ID,),
        convocatoria="Convocatoria 2026",
        pepper=_PEPPER,
        roster_path=roster_path,
        db_path=Path("data/verificador.db"),
        log_level="INFO",
    )


def _link(url: str = _URL) -> SimpleNamespace:
    """Build a fake Telegram chat invite link object.

    Args:
        url: The invite link URL.

    Returns:
        An object exposing the invite_link attribute.
    """
    return SimpleNamespace(invite_link=url)


def _entry(name: str, digits: str = "1234") -> RosterEntry:
    """Build a roster entry.

    Args:
        name: Name of the person.
        digits: Four digits of the record.

    Returns:
        The roster entry.
    """
    return RosterEntry(name=name, digits=digits)


def _run_closing(coro: Coroutine[Any, Any, object]) -> None:
    """Close a coroutine that would otherwise never be awaited.

    Args:
        coro: The coroutine passed to the patched create_task.
    """
    coro.close()


def test_format_txt_writes_three_fields_per_line() -> None:
    """Check that each row becomes one 'NOMBRE;CIFRAS;URL' line."""
    rows = [
        LinkRow(name="Ana Pérez", digits="1234", url="https://t.me/+a"),
        LinkRow(name="Luis;Gómez", digits="5678", url="https://t.me/+b"),
    ]

    text = format_txt(rows)

    assert text == (
        "Ana Pérez;1234;https://t.me/+a\nLuis Gómez;5678;https://t.me/+b\n"
    )


def test_format_txt_empty_rows_gives_empty_text() -> None:
    """Check that no rows produce an empty document."""
    assert format_txt([]) == ""


def test_generate_links_creates_one_link_per_entry() -> None:
    """Check that every new entry gets a join-request invite link."""
    store = Store(":memory:")
    entries = [_entry("ANA PEREZ"), _entry("LUIS GOMEZ", "5678")]
    with patch.object(
        Bot,
        "create_chat_invite_link",
        new_callable=AsyncMock,
        return_value=_link(),
    ) as create:
        rows = asyncio.run(
            generate_links(
                Bot(_BOT_ID),
                _settings(Path("unused.txt")),
                store,
                entries,
            ),
        )

    assert len(rows) == _PAIR_COUNT
    assert create.await_count == _PAIR_COUNT
    first = create.await_args_list[0].kwargs
    assert first["chat_id"] == _GROUP_ID
    assert first["creates_join_request"] is True
    assert first["name"] == "ap0001"
    assert rows[0] == LinkRow(name="ANA PEREZ", digits="1234", url=_URL)
    key = canonical_key("ANA PEREZ", "1234")
    stored = store.get_invite(token(_PEPPER, key))
    assert stored is not None
    assert stored.url == _URL


def test_generate_links_reuses_stored_link() -> None:
    """Check that an entry with a stored link does not call Telegram."""
    store = Store(":memory:")
    key = canonical_key("ANA PEREZ", "1234")
    store.add_invite(token(_PEPPER, key), "https://t.me/+old")
    with patch.object(
        Bot,
        "create_chat_invite_link",
        new_callable=AsyncMock,
        return_value=_link(),
    ) as create:
        rows = asyncio.run(
            generate_links(
                Bot(_BOT_ID),
                _settings(Path("unused.txt")),
                store,
                [_entry("ANA PEREZ")],
            ),
        )

    create.assert_not_awaited()
    assert rows == [
        LinkRow(name="ANA PEREZ", digits="1234", url="https://t.me/+old"),
    ]


def test_generate_links_processes_duplicate_tokens_once() -> None:
    """Check that entries with the same canonical token are deduplicated."""
    store = Store(":memory:")
    entries = [_entry("ANA PEREZ"), _entry("perez ana")]
    with patch.object(
        Bot,
        "create_chat_invite_link",
        new_callable=AsyncMock,
        return_value=_link(),
    ) as create:
        rows = asyncio.run(
            generate_links(
                Bot(_BOT_ID),
                _settings(Path("unused.txt")),
                store,
                entries,
            ),
        )

    create.assert_awaited_once()
    assert [row.name for row in rows] == ["ANA PEREZ"]


def test_generate_links_retries_after_flood_control() -> None:
    """Check that RetryAfter waits and then retries the same link."""
    store = Store(":memory:")
    side_effects = [RetryAfter(3), _link()]
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            side_effect=side_effects,
        ) as create,
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
    ):
        rows = asyncio.run(
            generate_links(
                Bot(_BOT_ID),
                _settings(Path("unused.txt")),
                store,
                [_entry("ANA PEREZ")],
            ),
        )

    assert create.await_count == _PAIR_COUNT
    sleep.assert_awaited_once_with(3.0)
    assert rows[0].url == _URL


def test_generate_links_reports_progress_every_fifty() -> None:
    """Check that the progress callback runs every 50 processed entries."""
    store = Store(":memory:")
    entries = [
        _entry(f"PERSONA {index:03d}") for index in range(_PROGRESS_ENTRIES)
    ]
    progress: list[tuple[int, int]] = []

    async def record(done: int, total: int) -> None:
        """Record a progress report.

        Args:
            done: Number of entries processed so far.
            total: Number of entries to process.
        """
        progress.append((done, total))

    with patch.object(
        Bot,
        "create_chat_invite_link",
        new_callable=AsyncMock,
        return_value=_link(),
    ):
        rows = asyncio.run(
            generate_links(
                Bot(_BOT_ID),
                _settings(Path("unused.txt")),
                store,
                entries,
                on_progress=record,
            ),
        )

    assert len(rows) == _PROGRESS_ENTRIES
    assert progress == [(50, _PROGRESS_ENTRIES), (100, _PROGRESS_ENTRIES)]


def test_run_generation_sends_txt_to_admin_chat(tmp_path: Path) -> None:
    """Check that the generated TXT is sent to the admin chat.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    roster = tmp_path / "aprobados.txt"
    roster.write_text("ANA PEREZ|1234\n", encoding="utf-8")
    store = Store(":memory:")
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            return_value=_link(),
        ),
        patch.object(
            Bot,
            "send_document",
            new_callable=AsyncMock,
        ) as send_document,
    ):
        asyncio.run(run_generation(Bot(_BOT_ID), _settings(roster), store))

    send_document.assert_awaited_once()
    kwargs = send_document.await_args_list[0].kwargs
    assert kwargs["chat_id"] == _ADMIN_CHAT_ID
    assert kwargs["filename"] == "aprobados-enlaces.txt"
    document = kwargs["document"]
    assert document.getvalue() == f"ANA PEREZ;1234;{_URL}\n".encode()


def test_run_generation_reports_error_without_roster_content(
    tmp_path: Path,
) -> None:
    """Check that a missing roster sends a short error to the admin chat.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    store = Store(":memory:")
    with (
        patch.object(
            Bot,
            "send_document",
            new_callable=AsyncMock,
        ) as send_document,
        patch.object(
            Bot,
            "send_message",
            new_callable=AsyncMock,
        ) as send_message,
    ):
        asyncio.run(
            run_generation(
                Bot(_BOT_ID),
                _settings(tmp_path / "missing.txt"),
                store,
            ),
        )

    send_document.assert_not_awaited()
    send_message.assert_awaited_once()
    kwargs = send_message.await_args_list[0].kwargs
    assert kwargs["chat_id"] == _ADMIN_CHAT_ID
    assert "Error generando" in str(kwargs["text"])


def _command_context(
    store: Store,
    settings: Settings,
) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the application state.

    Args:
        store: SQLite store used by the handler.
        settings: Application settings used by the handler.

    Returns:
        A callback context whose bot data holds the application state.
    """
    application = Application.builder().token(_BOT_ID).build()
    context = CallbackContext(application)
    context.bot_data["state"] = AppState(settings=settings, store=store)
    return context


def _command_update(user_id: int, chat_id: int) -> Update:
    """Build a '/enlaces' command update sent in the given chat.

    Args:
        user_id: Telegram identifier of the sender.
        chat_id: Telegram identifier of the chat.

    Returns:
        An update carrying the command message.
    """
    chat_type = Chat.SUPERGROUP if chat_id < 0 else Chat.PRIVATE
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(id=user_id, first_name="Test", is_bot=False),
        text="/enlaces",
    )
    return Update(update_id=1, message=message)


def test_on_enlaces_ignores_non_admin(tmp_path: Path) -> None:
    """Check that a user who is not an admin gets no reply.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    settings = _settings(tmp_path / "aprobados.txt")
    context = _command_context(Store(":memory:"), settings)
    update = _command_update(_OTHER_USER_ID, _ADMIN_CHAT_ID)
    with patch.object(
        Message,
        "reply_text",
        new_callable=AsyncMock,
    ) as reply:
        asyncio.run(on_enlaces(update, context))

    reply.assert_not_awaited()
    assert "links_running" not in context.bot_data


def test_on_enlaces_refuses_when_running(tmp_path: Path) -> None:
    """Check that a second request while a generation runs is refused.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    settings = _settings(tmp_path / "aprobados.txt")
    context = _command_context(Store(":memory:"), settings)
    context.bot_data["links_running"] = True
    update = _command_update(_ADMIN_ID, _ADMIN_CHAT_ID)
    with patch.object(
        Message,
        "reply_text",
        new_callable=AsyncMock,
    ) as reply:
        asyncio.run(on_enlaces(update, context))

    reply.assert_awaited_once()
    assert reply.await_args_list[0].args == ("Ya hay una generación en curso",)


def test_on_enlaces_starts_background_generation(tmp_path: Path) -> None:
    """Check that an admin request starts the generation in background.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    settings = _settings(tmp_path / "aprobados.txt")
    context = _command_context(Store(":memory:"), settings)
    update = _command_update(_ADMIN_ID, _ADMIN_CHAT_ID)
    with (
        patch.object(
            Message,
            "reply_text",
            new_callable=AsyncMock,
        ) as reply,
        patch(
            "verificador_bot.links.asyncio.create_task",
            side_effect=_run_closing,
        ) as create_task,
    ):
        asyncio.run(on_enlaces(update, context))

    reply.assert_awaited_once()
    assert reply.await_args_list[0].args == ("Generando enlaces…",)
    create_task.assert_called_once()
    assert context.bot_data["links_running"] is True
    assert "links_task" in context.bot_data
