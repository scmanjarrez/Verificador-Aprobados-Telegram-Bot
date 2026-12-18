"""Tests for the invite link generation and the '/enlaces' command."""

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, call, patch

import pytest
from telegram import Bot, Chat, Message, Update, User
from telegram.error import RetryAfter, TimedOut
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.config import Settings
from verificador_bot.links import (
    OUTPUT_NAME,
    LinkContext,
    LinkRow,
    format_txt,
    generate_links,
    on_enlaces,
    run_generation,
    write_links_file,
)
from verificador_bot.normalize import canonical_key, token
from verificador_bot.roster import RosterEntry, read_entries
from verificador_bot.state import AppState
from verificador_bot.store import Store

_BOT_ID: str = "123:abc-sample"
_PEPPER: str = "p" * 16
_GROUP_ID: int = -1001234567890
_ADMIN_ID: int = 111
_OTHER_USER_ID: int = 333
_URL: str = "https://t.me/+sample"
_PAIR_COUNT: int = 2
_PROGRESS_ENTRIES: int = 120
_OWNER_ONLY: int = 0o600
_TRIES_AFTER_TIMEOUTS: int = 3
_MAX_ATTEMPTS: int = 5
_BACKOFF_WAITS: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)
_READ_TIMEOUT: float = 30.0
_NO_PACE: float = 0.0
_TEST_PACE: float = 1.0
_HIGH_PACE: float = 20.0
_FLOOD_WAIT: int = 3
_SHORT_FLOOD_WAIT: int = 1
_DOUBLED_PACE: float = 2.0
_QUADRUPLED_PACE: float = 4.0
_MAX_PACE: float = 30.0
_ROSTER_SIZE: int = 60
_PARTIAL_SIZE: int = 50
_PER_MINUTE: int = 20
_PACE_MINUTES: int = 1


def _settings(
    roster_path: Path,
    db_path: Path = Path("data/verificador.db"),
) -> Settings:
    """Build settings with a known group and roster path.

    Args:
        roster_path: Path of the roster file used by the generation.
        db_path: Path of the database, whose folder holds the export.

    Returns:
        The application settings used by the link tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_ids=(_ADMIN_ID,),
        convocatoria="Convocatoria 2026",
        pepper=_PEPPER,
        roster_path=roster_path,
        db_path=db_path,
        log_level="INFO",
    )


def _context(store: Store, settings: Settings) -> LinkContext:
    """Build the link context used by the generation.

    Args:
        store: Storage where the invite links are kept.
        settings: Application settings used by the generation.

    Returns:
        The context holding the bot, settings and store.
    """
    return LinkContext(bot=Bot(_BOT_ID), settings=settings, store=store)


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


def test_write_links_file_writes_utf8_content(tmp_path: Path) -> None:
    """Check that the export is written as UTF-8 text.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    path = tmp_path / OUTPUT_NAME
    rows = [LinkRow(name="Ana Pérez", digits="1234", url=_URL)]

    write_links_file(path, rows)

    assert path.read_bytes() == f"Ana Pérez;1234;{_URL}\n".encode()


def test_write_links_file_uses_owner_only_permissions(tmp_path: Path) -> None:
    """Check that the export is readable and writable by the owner only.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    path = tmp_path / OUTPUT_NAME

    write_links_file(path, [LinkRow(name="ANA", digits="1234", url=_URL)])

    assert path.stat().st_mode & 0o777 == _OWNER_ONLY


def test_write_links_file_overwrites_previous_export(tmp_path: Path) -> None:
    """Check that a new export replaces the content of the previous one.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    path = tmp_path / OUTPUT_NAME
    write_links_file(path, [LinkRow(name="ANA", digits="1234", url=_URL)])

    write_links_file(path, [LinkRow(name="LUIS", digits="5678", url=_URL)])

    assert path.read_text(encoding="utf-8") == f"LUIS;5678;{_URL}\n"


def test_write_links_file_leaves_no_temporary_files(tmp_path: Path) -> None:
    """Check that only the export remains in the folder after writing.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    path = tmp_path / OUTPUT_NAME

    write_links_file(path, [LinkRow(name="ANA", digits="1234", url=_URL)])

    assert list(tmp_path.iterdir()) == [path]


def test_write_links_file_raises_when_folder_is_missing(
    tmp_path: Path,
) -> None:
    """Check that a write into a missing folder raises an error.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    path = tmp_path / "missing" / OUTPUT_NAME

    rows = [LinkRow(name="ANA", digits="1234", url=_URL)]

    with pytest.raises(FileNotFoundError):
        write_links_file(path, rows)

    assert not path.exists()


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
                _context(store, _settings(Path("unused.txt"))),
                entries,
                pace_seconds=_NO_PACE,
            ),
        )

    assert len(rows) == _PAIR_COUNT
    assert create.await_count == _PAIR_COUNT
    first = create.await_args_list[0].kwargs
    assert first["chat_id"] == _GROUP_ID
    assert first["creates_join_request"] is True
    assert first["name"] == "ap0001"
    assert first["read_timeout"] == _READ_TIMEOUT
    assert rows[0] == LinkRow(name="ANA PEREZ", digits="1234", url=_URL)
    key = canonical_key("ANA PEREZ", "1234")
    stored = store.get_invite(token(_PEPPER, key))
    assert stored is not None
    assert stored.url == _URL


def test_generate_links_reports_rows_after_each_new_link() -> None:
    """Check that the callback gets the growing rows after each new link."""
    store = Store(":memory:")
    entries = [_entry("ANA PEREZ"), _entry("LUIS GOMEZ", "5678")]
    seen: list[int] = []
    with patch.object(
        Bot,
        "create_chat_invite_link",
        new_callable=AsyncMock,
        return_value=_link(),
    ):
        _ = asyncio.run(
            generate_links(
                _context(store, _settings(Path("unused.txt"))),
                entries,
                pace_seconds=_NO_PACE,
                on_new_link=lambda rows: seen.append(len(rows)),
            ),
        )

    assert seen == [1, _PAIR_COUNT]


def test_generate_links_reuses_stored_link() -> None:
    """Check that an entry with a stored link does not call Telegram."""
    store = Store(":memory:")
    key = canonical_key("ANA PEREZ", "1234")
    store.add_invite(token(_PEPPER, key), "https://t.me/+old")
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            return_value=_link(),
        ) as create,
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
    ):
        rows = asyncio.run(
            generate_links(
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ")],
                pace_seconds=_TEST_PACE,
            ),
        )

    create.assert_not_awaited()
    sleep.assert_not_awaited()
    assert rows == [
        LinkRow(name="ANA PEREZ", digits="1234", url="https://t.me/+old"),
    ]


def test_generate_links_paces_only_new_links() -> None:
    """Check that the pause follows each new link but not a stored one."""
    store = Store(":memory:")
    key = canonical_key("ANA PEREZ", "1234")
    store.add_invite(token(_PEPPER, key), "https://t.me/+old")
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            return_value=_link(),
        ),
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
    ):
        _ = asyncio.run(
            generate_links(
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ"), _entry("LUIS GOMEZ", "5678")],
                pace_seconds=_TEST_PACE,
            ),
        )

    assert sleep.await_args_list == [call(_TEST_PACE)]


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
                _context(store, _settings(Path("unused.txt"))),
                entries,
                pace_seconds=_NO_PACE,
            ),
        )

    create.assert_awaited_once()
    assert [row.name for row in rows] == ["ANA PEREZ"]


def test_generate_links_retries_after_flood_control() -> None:
    """Check that RetryAfter waits and then retries the same link."""
    store = Store(":memory:")
    side_effects = [RetryAfter(_FLOOD_WAIT), _link()]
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
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ")],
                pace_seconds=_NO_PACE,
            ),
        )

    assert create.await_count == _PAIR_COUNT
    assert sleep.await_args_list == [
        call(float(_FLOOD_WAIT)),
        call(_NO_PACE),
    ]
    assert rows[0].url == _URL


def test_generate_links_doubles_pace_after_flood_control() -> None:
    """Check that each flood control error doubles the pace for the run."""
    store = Store(":memory:")
    side_effects = [
        RetryAfter(_FLOOD_WAIT),
        _link(),
        RetryAfter(_SHORT_FLOOD_WAIT),
        _link(),
    ]
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            side_effect=side_effects,
        ),
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
    ):
        _ = asyncio.run(
            generate_links(
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ"), _entry("LUIS GOMEZ", "5678")],
                pace_seconds=_TEST_PACE,
            ),
        )

    assert sleep.await_args_list == [
        call(float(_FLOOD_WAIT)),
        call(_DOUBLED_PACE),
        call(float(_SHORT_FLOOD_WAIT)),
        call(_QUADRUPLED_PACE),
    ]


def test_generate_links_caps_pace_after_flood_control() -> None:
    """Check that the pace never grows above the maximum."""
    store = Store(":memory:")
    side_effects = [RetryAfter(_SHORT_FLOOD_WAIT), _link()]
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            side_effect=side_effects,
        ),
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
    ):
        _ = asyncio.run(
            generate_links(
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ")],
                pace_seconds=_HIGH_PACE,
            ),
        )

    assert sleep.await_args_list == [
        call(float(_SHORT_FLOOD_WAIT)),
        call(_MAX_PACE),
    ]


def test_generate_links_retries_after_timeouts() -> None:
    """Check that timeouts retry with growing waits until a link exists."""
    store = Store(":memory:")
    side_effects = [TimedOut(), TimedOut(), _link()]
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
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ")],
                pace_seconds=_NO_PACE,
            ),
        )

    assert create.await_count == _TRIES_AFTER_TIMEOUTS
    assert sleep.await_args_list == [
        call(_BACKOFF_WAITS[0]),
        call(_BACKOFF_WAITS[1]),
        call(_NO_PACE),
    ]
    assert rows[0].url == _URL


def test_generate_links_fails_after_five_timeouts() -> None:
    """Check that timeouts stop after five attempts and propagate."""
    store = Store(":memory:")
    side_effects = [TimedOut() for _ in range(_MAX_ATTEMPTS)]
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
        pytest.raises(TimedOut),
    ):
        asyncio.run(
            generate_links(
                _context(store, _settings(Path("unused.txt"))),
                [_entry("ANA PEREZ")],
                pace_seconds=_NO_PACE,
            ),
        )

    assert create.await_count == _MAX_ATTEMPTS
    assert sleep.await_args_list == [call(wait) for wait in _BACKOFF_WAITS]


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
                _context(store, _settings(Path("unused.txt"))),
                entries,
                on_progress=record,
                pace_seconds=_NO_PACE,
            ),
        )

    assert len(rows) == _PROGRESS_ENTRIES
    assert progress == [(50, _PROGRESS_ENTRIES), (100, _PROGRESS_ENTRIES)]


def test_run_generation_stores_txt_and_notifies_counts(
    tmp_path: Path,
) -> None:
    """Check that the TXT is stored on the server and only counts are sent.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    roster = tmp_path / "aprobados.txt"
    roster.write_text("ANA PEREZ|1234\n", encoding="utf-8")
    settings = _settings(roster, tmp_path / "verificador.db")
    store = Store(":memory:")
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            return_value=_link(),
        ),
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ),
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
        asyncio.run(run_generation(Bot(_BOT_ID), settings, store, _ADMIN_ID))

    send_document.assert_not_awaited()
    exported = tmp_path / OUTPUT_NAME
    assert exported.read_bytes() == f"ANA PEREZ;1234;{_URL}\n".encode()
    assert exported.stat().st_mode & 0o777 == _OWNER_ONLY
    assert send_message.await_count == _PAIR_COUNT
    start = send_message.await_args_list[0].kwargs
    assert start["chat_id"] == _ADMIN_ID
    assert start["text"] == (
        f"Generando enlaces… quedan 1; ~{_PACE_MINUTES} min "
        f"a {_PER_MINUTE} por minuto."
    )
    kwargs = send_message.await_args_list[-1].kwargs
    assert kwargs["chat_id"] == _ADMIN_ID
    assert kwargs["text"] == (
        "Enlaces generados: 1 (1 nuevos). "
        f"Guardados en el servidor: {OUTPUT_NAME} (carpeta de datos)."
    )
    for sent in send_message.await_args_list:
        assert _URL not in str(sent.kwargs["text"])
        assert "ANA" not in str(sent.kwargs["text"])


def test_run_generation_says_when_nothing_is_pending(tmp_path: Path) -> None:
    """Check that a run with only stored links says so and writes the TXT.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    roster = tmp_path / "aprobados.txt"
    roster.write_text("ANA PEREZ|1234\n", encoding="utf-8")
    settings = _settings(roster, tmp_path / "verificador.db")
    store = Store(":memory:")
    store.add_invite(token(_PEPPER, canonical_key("ANA PEREZ", "1234")), _URL)
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
        ) as create,
        patch.object(
            Bot,
            "send_message",
            new_callable=AsyncMock,
        ) as send_message,
    ):
        asyncio.run(run_generation(Bot(_BOT_ID), settings, store, _ADMIN_ID))

    create.assert_not_awaited()
    start = send_message.await_args_list[0].kwargs
    assert start["text"] == "Generando enlaces… no quedan pendientes."
    assert (tmp_path / OUTPUT_NAME).read_bytes() == (
        f"ANA PEREZ;1234;{_URL}\n".encode()
    )


def test_run_generation_error_reports_saved_count(tmp_path: Path) -> None:
    """Check that an interrupted run writes the partial TXT and counts it.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    roster = tmp_path / "aprobados.txt"
    roster.write_text("ANA PEREZ|1234\nLUIS GOMEZ|5678\n", encoding="utf-8")
    settings = _settings(roster, tmp_path / "verificador.db")
    store = Store(":memory:")
    side_effects = [_link(), *[TimedOut() for _ in range(_MAX_ATTEMPTS)]]
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            side_effect=side_effects,
        ),
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ),
        patch.object(
            Bot,
            "send_message",
            new_callable=AsyncMock,
        ) as send_message,
    ):
        asyncio.run(run_generation(Bot(_BOT_ID), settings, store, _ADMIN_ID))

    assert (tmp_path / OUTPUT_NAME).read_bytes() == (
        f"ANA PEREZ;1234;{_URL}\n".encode()
    )
    text = str(send_message.await_args_list[-1].kwargs["text"])
    assert text == (
        "Interrumpido: 1 de 2 guardados (TXT parcial escrito). "
        "Vuelve a enviar /enlaces para continuar."
    )
    assert _URL not in text
    assert "ANA" not in text


def test_run_generation_writes_partial_txt_on_progress(
    tmp_path: Path,
) -> None:
    """Check that the partial TXT is written at progress and on error.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    roster = tmp_path / "aprobados.txt"
    roster.write_text(
        "".join(
            f"PERSONA {index:03d}|1234\n" for index in range(_ROSTER_SIZE)
        ),
        encoding="utf-8",
    )
    settings = _settings(roster, tmp_path / "verificador.db")
    store = Store(":memory:")
    links = [_link(f"https://t.me/+{index}") for index in range(_PARTIAL_SIZE)]
    side_effects = [*links, *[TimedOut() for _ in range(_MAX_ATTEMPTS)]]
    with (
        patch.object(
            Bot,
            "create_chat_invite_link",
            new_callable=AsyncMock,
            side_effect=side_effects,
        ),
        patch(
            "verificador_bot.links.asyncio.sleep",
            new_callable=AsyncMock,
        ),
        patch.object(
            Bot,
            "send_message",
            new_callable=AsyncMock,
        ) as send_message,
    ):
        asyncio.run(run_generation(Bot(_BOT_ID), settings, store, _ADMIN_ID))

    exported = (
        (tmp_path / OUTPUT_NAME).read_text(encoding="utf-8").splitlines()
    )
    assert len(exported) == _PARTIAL_SIZE
    assert exported[0] == "PERSONA 000;1234;https://t.me/+0"
    texts = [str(sent.kwargs["text"]) for sent in send_message.await_args_list]
    assert texts[1] == f"Progreso: {_PARTIAL_SIZE}/{_ROSTER_SIZE}"
    assert texts[-1] == (
        f"Interrumpido: {_PARTIAL_SIZE} de {_ROSTER_SIZE} guardados "
        "(TXT parcial escrito). Vuelve a enviar /enlaces para continuar."
    )


def test_run_generation_reports_error_without_roster_content(
    tmp_path: Path,
) -> None:
    """Check that a missing roster sends a short error to the admin.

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
                _settings(tmp_path / "missing.txt", tmp_path / "db.sqlite"),
                store,
                _ADMIN_ID,
            ),
        )

    send_document.assert_not_awaited()
    send_message.assert_awaited_once()
    kwargs = send_message.await_args_list[0].kwargs
    assert kwargs["chat_id"] == _ADMIN_ID
    assert "Error generando" in str(kwargs["text"])
    assert not (tmp_path / OUTPUT_NAME).exists()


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
    update = _command_update(_OTHER_USER_ID, _OTHER_USER_ID)
    with patch.object(
        Message,
        "reply_text",
        new_callable=AsyncMock,
    ) as reply:
        asyncio.run(on_enlaces(update, context))

    reply.assert_not_awaited()
    assert "links_running" not in context.bot_data


def test_on_enlaces_ignores_admin_in_group(tmp_path: Path) -> None:
    """Check that an admin asking inside a group gets no reply.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    settings = _settings(tmp_path / "aprobados.txt")
    context = _command_context(Store(":memory:"), settings)
    update = _command_update(_ADMIN_ID, _GROUP_ID)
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

    reply.assert_not_awaited()
    create_task.assert_not_called()
    assert "links_running" not in context.bot_data


def test_on_enlaces_refuses_when_running(tmp_path: Path) -> None:
    """Check that a second request while a generation runs is refused.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    settings = _settings(tmp_path / "aprobados.txt")
    context = _command_context(Store(":memory:"), settings)
    context.bot_data["links_running"] = True
    update = _command_update(_ADMIN_ID, _ADMIN_ID)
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
    update = _command_update(_ADMIN_ID, _ADMIN_ID)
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


def test_on_enlaces_refuses_when_all_links_exist(tmp_path: Path) -> None:
    """Check that /enlaces is refused when every person has a link.

    Args:
        tmp_path: Temporary directory provided by pytest.
    """
    roster = tmp_path / "aprobados.txt"
    _ = roster.write_text("ANA PEREZ|1234\n", encoding="utf-8")
    settings = _settings(roster, db_path=tmp_path / "verificador.db")
    store = Store(":memory:")
    entries = read_entries(roster)
    tok = token(
        settings.pepper, canonical_key(entries[0].name, entries[0].digits)
    )
    _ = store.add_invite(tok, _URL)
    context = _command_context(store, settings)
    update = _command_update(_ADMIN_ID, _ADMIN_ID)
    with (
        patch.object(
            Message,
            "reply_text",
            new_callable=AsyncMock,
        ) as reply,
        patch("verificador_bot.links.asyncio.create_task") as create_task,
    ):
        asyncio.run(on_enlaces(update, context))

    reply.assert_awaited_once()
    create_task.assert_not_called()
    assert "links_running" not in context.bot_data
