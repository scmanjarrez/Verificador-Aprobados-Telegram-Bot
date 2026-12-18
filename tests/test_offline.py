"""Tests for the offline code helpers and the offline /start redemption."""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram import Bot, Chat, Message, Update, User
from telegram.error import NetworkError
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.config import Settings
from verificador_bot.normalize import canonical_key, token
from verificador_bot.offline import (
    find_roster_keys,
    generate_code,
    handle_offline_start,
    normalize_code,
    offline_hash,
    offline_mac,
)
from verificador_bot.state import AppState
from verificador_bot.store import Store

_BOT_ID: str = "123:abc-sample"
_USER_ID: int = 424242
_OTHER_USER_ID: int = 515151
_ADMIN_ID: int = 111
_GROUP_ID: int = -1001234567890
_CODE_KEY: str = "k" * 32
_PEPPER: str = "p" * 16
_INVITE_URL: str = "https://t.me/+sample-offline"
_FIXTURES: Path = Path(__file__).parent / "fixtures"
_VECTORS_PATH: Path = _FIXTURES / "offline_vectors.json"
_CODE_RE: re.Pattern[str] = re.compile(r"[A-Z2-7]{8}")
_PERSON_NAME: str = "GARCÍA JUAN LÓPEZ"
_PERSON_DIGITS: str = "1234"
_PERSON_LINE: str = f"{_PERSON_NAME}|{_PERSON_DIGITS}"
_PERSON_KEY: str = "GARCIA JUAN LOPEZ|1234"
_OTHER_NAME: str = "ANA MARTÍNEZ"
_OTHER_DIGITS: str = "5678"
_OTHER_LINE: str = f"{_OTHER_NAME}|{_OTHER_DIGITS}"
_REPLY_ATTEMPTS: int = 2


def _vectors() -> list[dict[str, str]]:
    """Load the shared offline test vectors.

    Returns:
        The vectors stored in the offline fixture file.
    """
    return cast(
        "list[dict[str, str]]",
        json.loads(_VECTORS_PATH.read_text(encoding="utf-8")),
    )


def _settings(
    roster_path: Path,
    web_url: str = "https://web.test",
) -> Settings:
    """Build settings with the offline method enabled.

    Args:
        roster_path: Path to the roster used by the redemption.
        web_url: URL of the offline web, empty to disable the method.

    Returns:
        The application settings used by the offline tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_ids=(_ADMIN_ID,),
        convocatoria="Convocatoria 2026",
        pepper=_PEPPER,
        roster_path=roster_path,
        db_path=Path("data/verificador.db"),
        log_level="INFO",
        offline_web_url=web_url,
        offline_code_key=_CODE_KEY,
        offline_code_ttl_seconds=86400,
    )


def _roster(path: Path, lines: list[str]) -> Path:
    """Write a roster file with the given lines.

    Args:
        path: File path where the roster is written.
        lines: Roster lines in the 'NAME|DDDD' form.

    Returns:
        The path of the written roster.
    """
    _ = path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _context(store: Store, settings: Settings) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the application state.

    Args:
        store: SQLite store used by the handlers under test.
        settings: Application settings used by the handlers under test.

    Returns:
        A callback context whose bot data holds the application state.
    """
    application = Application.builder().token(_BOT_ID).build()
    context = CallbackContext(application)
    context.bot_data["state"] = AppState(settings=settings, store=store)
    return context


def _update(user_id: int, first_name: str = "Ana") -> Update:
    """Build an update with a private message from a user.

    Args:
        user_id: Telegram identifier of the sender.
        first_name: First name of the sender.

    Returns:
        A mocked update whose message replies through an AsyncMock.
    """
    user = User(id=user_id, first_name=first_name, is_bot=False)
    chat = Chat(id=user_id, type=Chat.PRIVATE)
    message = MagicMock(spec=Message)
    message.reply_text = AsyncMock()
    update = MagicMock(spec=Update)
    update.effective_user = user
    update.effective_chat = chat
    update.effective_message = message
    return update


def _payload(name: str, digits: str, code: str) -> str:
    """Build the start payload that the offline web would produce.

    Args:
        name: Full name of the roster entry.
        digits: Four identification digits of the roster entry.
        code: Offline code bound to the user.

    Returns:
        The 44 character payload without the 'off_' prefix.
    """
    h = offline_hash(canonical_key(name, digits))
    return h + offline_mac(_CODE_KEY, code, h)


def _reply_text(update: Update) -> AsyncMock:
    """Return the reply mock of an update message.

    Args:
        update: Update built by '_update'.

    Returns:
        The AsyncMock that replaces the message reply_text.
    """
    message = update.effective_message
    assert message is not None
    return cast("AsyncMock", message.reply_text)


def test_vectors_match_hash_and_mac() -> None:
    """Check the hash, the MAC and the canonical key of every vector."""
    for vector in _vectors():
        key = canonical_key(vector["input"], vector["digits"])
        assert key == vector["key"], vector["name"]
        h = offline_hash(vector["key"])
        assert h == vector["h"], vector["name"]
        mac = offline_mac(vector["code_key"], vector["code"], h)
        assert mac == vector["mac"], vector["name"]


def test_vector_codes_normalize_with_hyphen() -> None:
    """Check that a hyphenated lowercase code normalizes to the code."""
    for vector in _vectors():
        code = vector["code"]
        typed = f"{code[:4].lower()}-{code[4:]}"
        assert normalize_code(typed) == code, vector["name"]


def test_normalize_code_rejects_invalid_input() -> None:
    """Check that wrong lengths and characters are rejected."""
    assert normalize_code("") is None
    assert normalize_code("ABCD") is None
    assert normalize_code("ABCD2345X") is None
    assert normalize_code("ABCD0189") is None


def test_generate_code_uses_the_alphabet() -> None:
    """Check that generated codes have eight characters from the alphabet."""
    code = generate_code()
    assert _CODE_RE.fullmatch(code) is not None
    assert normalize_code(code) == code


def test_find_roster_keys_without_match(tmp_path: Path) -> None:
    """Check that an unknown hash finds no roster key."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    h = offline_hash("NOBODY|0000")
    assert find_roster_keys(roster, h) == []


def test_find_roster_keys_with_one_match(tmp_path: Path) -> None:
    """Check that a single matching entry returns its canonical key."""
    roster = _roster(
        tmp_path / "roster.txt",
        [
            f"{_PERSON_NAME}|{_PERSON_DIGITS}",
            f"{_OTHER_NAME}|{_OTHER_DIGITS}",
        ],
    )
    h = offline_hash(_PERSON_KEY)
    assert find_roster_keys(roster, h) == [_PERSON_KEY]


def test_find_roster_keys_with_several_matches(tmp_path: Path) -> None:
    """Check that distinct keys sharing one hash are all returned."""
    roster = _roster(
        tmp_path / "roster.txt",
        [
            f"{_PERSON_NAME}|{_PERSON_DIGITS}",
            f"{_OTHER_NAME}|{_OTHER_DIGITS}",
        ],
    )
    with patch("verificador_bot.offline.offline_hash", return_value="H"):
        keys = find_roster_keys(roster, "H")
    assert keys == [_PERSON_KEY, canonical_key(_OTHER_NAME, _OTHER_DIGITS)]


def test_find_roster_keys_deduplicates_same_key(tmp_path: Path) -> None:
    """Check that repeated records of one person count as one match."""
    roster = _roster(
        tmp_path / "roster.txt",
        [_PERSON_LINE, "JUAN GARCIA LOPEZ|1234"],
    )
    h = offline_hash(_PERSON_KEY)
    assert find_roster_keys(roster, h) == [_PERSON_KEY]


def test_redeem_happy_path(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_happy_path(tmp_path))


async def _test_redeem_happy_path(tmp_path: Path) -> None:
    """Check that a valid payload hands out the personal invite link."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    code = "ABCD2345"
    store.add_code(code, _ADMIN_ID)
    assert store.bind_code(code, _USER_ID, 86400) == "ok"
    tok = token(_PEPPER, _PERSON_KEY)
    store.add_invite(tok, _INVITE_URL)
    update = _update(_USER_ID)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, code)

    with patch.object(Bot, "send_message", new_callable=AsyncMock) as send:
        await handle_offline_start(update, context, payload)

    _reply_text(update).assert_awaited_once()
    send.assert_awaited_once()
    assert send.await_args is not None
    assert send.await_args.kwargs["chat_id"] == _ADMIN_ID
    assert "canjeado" in send.await_args.kwargs["text"]
    invite = store.get_invite(tok)
    assert invite is not None
    assert invite.user_id is None
    assert store.active_code(_USER_ID, 86400) is None
    store.close()


def test_redeem_rejects_bad_mac(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_rejects_bad_mac(tmp_path))


async def _test_redeem_rejects_bad_mac(tmp_path: Path) -> None:
    """Check that a MAC built with another code is refused."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    store.add_code("ABCD2345", _ADMIN_ID)
    _ = store.bind_code("ABCD2345", _USER_ID, 86400)
    store.add_invite(token(_PEPPER, _PERSON_KEY), _INVITE_URL)
    update = _update(_USER_ID)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, "WXYZ2345")

    with patch(
        "verificador_bot.offline.notify_admins",
        new_callable=AsyncMock,
    ) as notify:
        await handle_offline_start(update, context, payload)

    _reply_text(update).assert_awaited_once()
    notify.assert_not_awaited()
    assert store.active_code(_USER_ID, 86400) == "ABCD2345"
    store.close()


def test_redeem_without_active_code(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_without_active_code(tmp_path))


async def _test_redeem_without_active_code(tmp_path: Path) -> None:
    """Check that a payload without a bound code is refused."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    store.add_code("ABCD2345", _ADMIN_ID)
    store.add_invite(token(_PEPPER, _PERSON_KEY), _INVITE_URL)
    update = _update(_USER_ID)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, "ABCD2345")

    await handle_offline_start(update, context, payload)

    _reply_text(update).assert_awaited_once()
    store.close()


def test_redeem_person_not_on_roster(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_person_not_on_roster(tmp_path))


async def _test_redeem_person_not_on_roster(tmp_path: Path) -> None:
    """Check that a person missing from the roster gets a clear reply."""
    roster = _roster(tmp_path / "roster.txt", [_OTHER_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    code = "ABCD2345"
    store.add_code(code, _ADMIN_ID)
    _ = store.bind_code(code, _USER_ID, 86400)
    update = _update(_USER_ID)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, code)

    await handle_offline_start(update, context, payload)

    _reply_text(update).assert_awaited_once_with(
        "No apareces en el listado.",
    )
    assert store.active_code(_USER_ID, 86400) == code
    store.close()


def test_redeem_invite_bound_to_other_user(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_invite_bound_to_other_user(tmp_path))


async def _test_redeem_invite_bound_to_other_user(tmp_path: Path) -> None:
    """Check that a link bound to another account is refused and kept."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    code = "ABCD2345"
    store.add_code(code, _ADMIN_ID)
    _ = store.bind_code(code, _USER_ID, 86400)
    store.add_invite(token(_PEPPER, _PERSON_KEY), _INVITE_URL)
    _ = store.bind_invite(_INVITE_URL, _OTHER_USER_ID)
    update = _update(_USER_ID)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, code)

    with patch(
        "verificador_bot.offline.notify_admins",
        new_callable=AsyncMock,
    ) as notify:
        await handle_offline_start(update, context, payload)

    _reply_text(update).assert_awaited_once()
    notify.assert_awaited_once()
    assert store.active_code(_USER_ID, 86400) == code
    store.close()


def test_redeem_keeps_code_when_delivery_fails(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_keeps_code_when_delivery_fails(tmp_path))


async def _test_redeem_keeps_code_when_delivery_fails(tmp_path: Path) -> None:
    """Check that a failed link delivery leaves the code active."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    code = "ABCD2345"
    store.add_code(code, _ADMIN_ID)
    _ = store.bind_code(code, _USER_ID, 86400)
    tok = token(_PEPPER, _PERSON_KEY)
    store.add_invite(tok, _INVITE_URL)
    update = _update(_USER_ID)
    _reply_text(update).side_effect = [NetworkError("boom"), None]
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, code)

    with patch(
        "verificador_bot.offline.notify_admins",
        new_callable=AsyncMock,
    ) as notify:
        await handle_offline_start(update, context, payload)

    assert _reply_text(update).await_count == _REPLY_ATTEMPTS
    notify.assert_not_awaited()
    assert store.active_code(_USER_ID, 86400) == code
    invite = store.get_invite(tok)
    assert invite is not None
    assert invite.user_id is None
    store.close()


def test_redeem_closes_accepted_ticket(tmp_path: Path) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(_test_redeem_closes_accepted_ticket(tmp_path))


async def _test_redeem_closes_accepted_ticket(tmp_path: Path) -> None:
    """Check that redeeming a code closes its ticket and edits the cards."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    code = "ABCD2345"
    store.add_code(code, _ADMIN_ID)
    _ = store.bind_code(code, _USER_ID, 86400)
    store.add_invite(token(_PEPPER, _PERSON_KEY), _INVITE_URL)
    update = _update(_USER_ID)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, code)
    ticket = MagicMock(id=7, code=code)
    closed = MagicMock(id=7)

    with (
        patch(
            "verificador_bot.offline.notify_admins",
            new_callable=AsyncMock,
        ),
        patch(
            "verificador_bot.offline.refresh_cards",
            new_callable=AsyncMock,
        ) as refresh,
        patch.object(store, "open_ticket_of", return_value=ticket),
        patch.object(store, "ticket_cards", return_value=["card"]),
        patch.object(
            store,
            "close_ticket_by_code",
            return_value=closed,
        ) as close,
    ):
        await handle_offline_start(update, context, payload)

    close.assert_called_once_with(code)
    refresh.assert_awaited_once()
    assert refresh.await_args is not None
    assert refresh.await_args.args[2] is closed
    assert refresh.await_args.kwargs["cards"] == ["card"]
    store.close()


def test_rejection_logs_reason_without_personal_data(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Run the redemption scenario in an event loop."""
    asyncio.run(
        _test_rejection_logs_reason_without_personal_data(tmp_path, caplog),
    )


async def _test_rejection_logs_reason_without_personal_data(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Check that a rejection logs its reason and no personal data."""
    roster = _roster(tmp_path / "roster.txt", [_PERSON_LINE])
    settings = _settings(roster)
    store = Store(":memory:")
    code = "ABCD2345"
    store.add_code(code, _ADMIN_ID)
    _ = store.bind_code(code, _USER_ID, 86400)
    store.add_invite(token(_PEPPER, _PERSON_KEY), _INVITE_URL)
    update = _update(_USER_ID, _PERSON_NAME)
    context = _context(store, settings)
    payload = _payload(_PERSON_NAME, _PERSON_DIGITS, "WXYZ2345")
    caplog.set_level(logging.INFO, logger="verificador_bot.offline")

    await handle_offline_start(update, context, payload)

    assert (
        f"offline start rejected user_id={_USER_ID} reason=bad_mac"
        in caplog.text
    )
    assert _PERSON_NAME not in caplog.text
    assert code not in caplog.text
    assert payload not in caplog.text
    store.close()
