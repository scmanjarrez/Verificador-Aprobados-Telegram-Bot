"""Tests for the support ticket handlers."""

import asyncio
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, cast
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import (
    Chat,
    ForceReply,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from verificador_bot.config import Settings
from verificador_bot.state import AppState
from verificador_bot.store import Store, TicketStatus
from verificador_bot.ticket_views import (
    ALREADY_HANDLED_TEXT,
    CODE_STILL_VALID_TEXT,
    COOLDOWN_TEXT,
    NO_OPEN_TICKETS_TEXT,
    NO_TICKET_TEXT,
    ONLY_TEXT_TEXT,
    REJECTED_TEXT,
    STEPS_TEXT,
    TICKET_LIST_DATA,
    TOO_LONG_TEXT,
)
from verificador_bot.tickets import (
    build_ticket_handlers,
    on_ticket_decision,
    on_ticket_list,
    on_ticket_new,
    on_ticket_other,
    on_ticket_text,
    on_tickets,
)

_BOT_ID: str = "123:abc-sample"
_USER_ID: int = 424242
_OTHER_USER_ID: int = 515151
_ADMIN_ID: int = 111
_GROUP_ID: int = -1001234567890
_PEPPER: str = "p" * 16
_CODE_KEY: str = "k" * 32
_TTL: int = 86400
_CARD_MESSAGE_ID: int = 77
_OTHER_ADMIN_ID: int = 222
_OTHER_CARD_ID: int = 88
_NEW_TICKET_TEXT: str = "No tengo el certificado"
_TOO_LONG: int = 1001
_CARD_COUNT: int = 2
_HANDLER_COUNT: int = 6
_AWAITING: str = "awaiting_ticket"


def _settings(
    web_url: str = "https://web.test",
    admin_ids: tuple[int, ...] = (_ADMIN_ID,),
) -> Settings:
    """Build settings with the offline method enabled or disabled.

    Args:
        web_url: URL of the offline web, empty to disable the method.
        admin_ids: Telegram identifiers of the admins.

    Returns:
        The application settings used by the ticket tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_ids=admin_ids,
        convocatoria="Convocatoria 2026",
        pepper=_PEPPER,
        roster_path=Path("roster.txt"),
        db_path=Path("data/verificador.db"),
        log_level="INFO",
        offline_web_url=web_url,
        offline_code_key=_CODE_KEY,
        offline_code_ttl_seconds=_TTL,
    )


def _bot(failing_chat: int | None = None) -> AsyncMock:
    """Build a bot mock whose sends return a message with an id.

    Args:
        failing_chat: Chat identifier whose sends raise a TelegramError.

    Returns:
        The AsyncMock that replaces the bot.
    """
    bot = AsyncMock()
    sent = MagicMock(message_id=55)

    async def send(chat_id: int, **_: object) -> MagicMock:
        if chat_id == failing_chat:
            msg = "bot was blocked by the user"
            raise TelegramError(msg)
        return sent

    bot.send_message = AsyncMock(side_effect=send)
    bot.get_chat = AsyncMock(side_effect=TelegramError("unknown"))
    return bot


def _context(
    store: Store,
    bot: AsyncMock,
    web_url: str = "https://web.test",
    admin_ids: tuple[int, ...] = (_ADMIN_ID,),
) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the state and a bot mock.

    Args:
        store: SQLite store used by the handlers under test.
        bot: Bot mock used by the handlers under test.
        web_url: URL of the offline web, empty to disable the method.
        admin_ids: Telegram identifiers of the admins.

    Returns:
        A callback context whose bot data holds the application state.
    """
    context = MagicMock()
    context.bot_data = {
        "state": AppState(settings=_settings(web_url, admin_ids), store=store),
    }
    context.bot = bot
    context.user_data = {}
    return cast("ContextTypes.DEFAULT_TYPE", context)


def _user_data(context: ContextTypes.DEFAULT_TYPE) -> dict[str, object]:
    """Return the user data dict of a callback context.

    Args:
        context: Callback context built by '_context'.

    Returns:
        The mutable user data of the context.
    """
    data = context.user_data
    assert data is not None
    return data


def _update(user_id: int, text: str | None = None) -> MagicMock:
    """Build an update with a private message from a user.

    Args:
        user_id: Telegram identifier of the sender.
        text: Text of the message, or None for a non-text message.

    Returns:
        A mocked update whose message replies through an AsyncMock.
    """
    message = MagicMock(spec=Message)
    message.text = text
    message.reply_text = AsyncMock()
    update = MagicMock(spec=Update)
    update.effective_user = User(id=user_id, first_name="Ana", is_bot=False)
    update.effective_chat = Chat(id=user_id, type=Chat.PRIVATE)
    update.effective_message = message
    update.callback_query = None
    return update


def _callback(user_id: int, data: str) -> MagicMock:
    """Build a button press update from a user.

    Args:
        user_id: Telegram identifier of the user pressing the button.
        data: Callback data of the pressed button.

    Returns:
        A mocked update whose callback query answers through an AsyncMock.
    """
    update = _update(user_id)
    query = MagicMock()
    query.data = data
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.message = MagicMock(message_id=_CARD_MESSAGE_ID)
    update.callback_query = query
    return update


def _reply(update: MagicMock) -> AsyncMock:
    """Return the reply mock of an update message.

    Args:
        update: Update built by '_update'.

    Returns:
        The AsyncMock that replaces the message reply_text.
    """
    return cast("AsyncMock", update.effective_message.reply_text)


def _answer(update: MagicMock) -> AsyncMock:
    """Return the answer mock of a callback query.

    Args:
        update: Update built by '_callback'.

    Returns:
        The AsyncMock that replaces the query answer.
    """
    return cast("AsyncMock", update.callback_query.answer)


def _sent_texts(bot: AsyncMock, chat_id: int) -> list[str]:
    """Collect the texts sent by the bot to one chat.

    Args:
        bot: Bot mock that recorded the sends.
        chat_id: Chat identifier to filter by.

    Returns:
        The texts sent to the chat, in order.
    """
    calls = cast("AsyncMock", bot.send_message).call_args_list
    return [
        str(call.kwargs["text"])
        for call in calls
        if call.kwargs["chat_id"] == chat_id
    ]


def _open_ticket(store: Store, user_id: int = _USER_ID) -> int:
    """Create a pending ticket for a user.

    Args:
        store: Store where the ticket is created.
        user_id: Telegram identifier of the ticket owner.

    Returns:
        The identifier of the new ticket.
    """
    ticket = store.create_ticket(user_id, _NEW_TICKET_TEXT)
    assert ticket is not None
    return ticket.id


def test_new_button_asks_for_description() -> None:
    """Pressing the button asks for a description with a force reply."""

    async def run() -> None:
        store = Store(":memory:")
        bot = _bot()
        context = _context(store, bot)
        update = _callback(_USER_ID, "tk:new")
        await on_ticket_new(update, context)
        _ = _answer(update).assert_awaited_once()
        assert _user_data(context)[_AWAITING] is True
        call = bot.send_message.call_args
        assert isinstance(call.kwargs["reply_markup"], ForceReply)

    asyncio.run(run())


def test_new_button_refused_with_open_ticket() -> None:
    """A user with an open ticket gets the open case text, not a marker."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        context = _context(store, _bot())
        update = _callback(_USER_ID, "tk:new")
        await on_ticket_new(update, context)
        text = str(_answer(update).call_args.args[0])
        assert f"#{ticket_id}" in text
        assert _AWAITING not in _user_data(context)

    asyncio.run(run())


def test_new_button_refused_during_cooldown() -> None:
    """A user rejected a moment ago must wait before opening a ticket."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        _ = store.reject_ticket(ticket_id, _ADMIN_ID)
        context = _context(store, _bot())
        update = _callback(_USER_ID, "tk:new")
        await on_ticket_new(update, context)
        assert _answer(update).call_args.args[0] == COOLDOWN_TEXT

    asyncio.run(run())


def test_text_without_marker_opens_nothing() -> None:
    """Free text without the button press never creates a ticket."""

    async def run() -> None:
        store = Store(":memory:")
        context = _context(store, _bot())
        update = _update(_USER_ID, "hola")
        await on_ticket_text(update, context)
        _ = _reply(update).assert_awaited_once_with(NO_TICKET_TEXT)
        assert store.open_ticket_of(_USER_ID) is None

    asyncio.run(run())


def test_marked_text_creates_ticket_and_notifies_admins() -> None:
    """The text after the button press opens the ticket and pushes a card."""

    async def run() -> None:
        store = Store(":memory:")
        bot = _bot()
        context = _context(store, bot)
        _user_data(context)[_AWAITING] = True
        update = _update(_USER_ID, _NEW_TICKET_TEXT)
        await on_ticket_text(update, context)
        ticket = store.open_ticket_of(_USER_ID)
        assert ticket is not None
        assert ticket.text == _NEW_TICKET_TEXT
        assert _AWAITING not in _user_data(context)
        cards = _sent_texts(bot, _ADMIN_ID)
        assert len(cards) == 1
        assert _NEW_TICKET_TEXT in cards[0]
        assert len(store.ticket_cards(ticket.id)) == 1

    asyncio.run(run())


def test_new_ticket_notifies_every_admin_despite_failures() -> None:
    """A blocked admin does not stop the cards of the other admins."""

    async def run() -> None:
        store = Store(":memory:")
        bot = _bot(failing_chat=_OTHER_ADMIN_ID)
        context = _context(
            store,
            bot,
            admin_ids=(_OTHER_ADMIN_ID, _ADMIN_ID),
        )
        _user_data(context)[_AWAITING] = True
        await on_ticket_text(_update(_USER_ID, _NEW_TICKET_TEXT), context)
        ticket = store.open_ticket_of(_USER_ID)
        assert ticket is not None
        assert len(_sent_texts(bot, _ADMIN_ID)) == 1
        assert [card[0] for card in store.ticket_cards(ticket.id)] == [
            _ADMIN_ID,
        ]

    asyncio.run(run())


def test_decision_deletes_cards_of_other_admins() -> None:
    """Deciding keeps the card of the admin and deletes the others."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        store.add_ticket_card(_ADMIN_ID, _CARD_MESSAGE_ID, ticket_id)
        store.add_ticket_card(_OTHER_ADMIN_ID, _OTHER_CARD_ID, ticket_id)
        bot = _bot()
        context = _context(
            store,
            bot,
            admin_ids=(_ADMIN_ID, _OTHER_ADMIN_ID),
        )
        update = _callback(_ADMIN_ID, f"tk:r:{ticket_id}")
        await on_ticket_decision(update, context)
        delete = cast("AsyncMock", bot.delete_message)
        delete.assert_awaited_once_with(
            chat_id=_OTHER_ADMIN_ID,
            message_id=_OTHER_CARD_ID,
        )
        edit = cast("AsyncMock", bot.edit_message_text)
        assert edit.call_count == 1
        assert edit.call_args.kwargs["chat_id"] == _ADMIN_ID
        assert store.ticket_cards(ticket_id) == []

    asyncio.run(run())


def test_too_long_text_keeps_marker() -> None:
    """A too long description is refused and the marker stays set."""

    async def run() -> None:
        store = Store(":memory:")
        context = _context(store, _bot())
        _user_data(context)[_AWAITING] = True
        update = _update(_USER_ID, "x" * _TOO_LONG)
        await on_ticket_text(update, context)
        _ = _reply(update).assert_awaited_once_with(TOO_LONG_TEXT)
        assert store.open_ticket_of(_USER_ID) is None
        assert _user_data(context)[_AWAITING] is True

    asyncio.run(run())


def test_second_text_with_open_ticket_is_not_stored() -> None:
    """With an open ticket, a later text never overwrites its description."""

    async def run() -> None:
        store = Store(":memory:")
        _ = _open_ticket(store)
        context = _context(store, _bot())
        update = _update(_USER_ID, "otro texto")
        await on_ticket_text(update, context)
        ticket = store.open_ticket_of(_USER_ID)
        assert ticket is not None
        assert ticket.text == _NEW_TICKET_TEXT

    asyncio.run(run())


def test_media_gets_only_text_reply() -> None:
    """A non-text message from a user gets the fixed text-only reply."""

    async def run() -> None:
        context = _context(Store(":memory:"), _bot())
        update = _update(_USER_ID, None)
        await on_ticket_other(update, context)
        _ = _reply(update).assert_awaited_once_with(ONLY_TEXT_TEXT)

    asyncio.run(run())


def test_admin_text_is_ignored() -> None:
    """Admin messages are never turned into tickets or replies."""

    async def run() -> None:
        store = Store(":memory:")
        context = _context(store, _bot())
        _user_data(context)[_AWAITING] = True
        update = _update(_ADMIN_ID, "hola")
        await on_ticket_text(update, context)
        _ = _reply(update).assert_not_awaited()
        assert store.open_ticket_of(_ADMIN_ID) is None

    asyncio.run(run())


def test_accept_issues_code_and_sends_steps() -> None:
    """Accepting binds a code to the user and sends the steps keyboard."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        bot = _bot()
        context = _context(store, bot)
        update = _callback(_ADMIN_ID, f"tk:a:{ticket_id}")
        await on_ticket_decision(update, context)
        ticket = store.get_ticket(ticket_id)
        assert ticket is not None
        assert ticket.status is TicketStatus.ACCEPTED
        assert ticket.code is not None
        assert store.active_code(_USER_ID, _TTL) == ticket.code
        assert _sent_texts(bot, _USER_ID) == [STEPS_TEXT]
        feedback = _sent_texts(bot, _ADMIN_ID)
        assert len(feedback) == 1
        assert "Pasos enviados" in feedback[0]

    asyncio.run(run())


def test_accept_reports_failed_delivery_to_admin() -> None:
    """A user who blocked the bot gets the code reported to the admin."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        bot = _bot(failing_chat=_USER_ID)
        context = _context(store, bot)
        update = _callback(_ADMIN_ID, f"tk:a:{ticket_id}")
        await on_ticket_decision(update, context)
        ticket = store.get_ticket(ticket_id)
        assert ticket is not None
        assert ticket.status is TicketStatus.ACCEPTED
        feedback = _sent_texts(bot, _ADMIN_ID)
        assert "No se pudo enviar" in feedback[0]

    asyncio.run(run())


def test_double_accept_issues_one_code() -> None:
    """A second accept of the same ticket does not create another code."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        bot = _bot()
        context = _context(store, bot)
        await on_ticket_decision(
            _callback(_ADMIN_ID, f"tk:a:{ticket_id}"),
            context,
        )
        second = _callback(_ADMIN_ID, f"tk:a:{ticket_id}")
        await on_ticket_decision(second, context)
        _ = _answer(second).assert_awaited_with(ALREADY_HANDLED_TEXT)
        assert _sent_texts(bot, _USER_ID) == [STEPS_TEXT]

    asyncio.run(run())


def test_reject_notifies_user_and_updates_card() -> None:
    """Rejecting purges the text, notifies the user and edits the card."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        store.add_ticket_card(_ADMIN_ID, _CARD_MESSAGE_ID, ticket_id)
        bot = _bot()
        context = _context(store, bot)
        update = _callback(_ADMIN_ID, f"tk:r:{ticket_id}")
        await on_ticket_decision(update, context)
        ticket = store.get_ticket(ticket_id)
        assert ticket is not None
        assert ticket.status is TicketStatus.REJECTED
        assert ticket.text is None
        assert _sent_texts(bot, _USER_ID) == [REJECTED_TEXT]
        edit = cast("AsyncMock", bot.edit_message_text)
        assert edit.call_args.kwargs["message_id"] == _CARD_MESSAGE_ID
        assert "Rechazado" in edit.call_args.kwargs["text"]

    asyncio.run(run())


def test_non_admin_cannot_decide() -> None:
    """A user pressing a decision button leaves the ticket untouched."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        context = _context(store, _bot())
        update = _callback(_USER_ID, f"tk:a:{ticket_id}")
        await on_ticket_decision(update, context)
        ticket = store.get_ticket(ticket_id)
        assert ticket is not None
        assert ticket.status is TicketStatus.PENDING

    asyncio.run(run())


class _Awaited(NamedTuple):
    """Positional and keyword arguments of an awaited mock call."""

    args: tuple[Any, ...]
    kwargs: Mapping[str, Any]


def _call(mock: AsyncMock) -> _Awaited:
    """Return the last awaited call of a mock, which must exist.

    Args:
        mock: Async mock that was awaited at least once.

    Returns:
        The arguments of the last await.
    """
    call = mock.await_args
    assert call is not None
    return _Awaited(call.args, call.kwargs)


def _buttons(markup: object) -> list[tuple[str, str]]:
    """Flatten an inline keyboard into text and callback pairs.

    Args:
        markup: Inline keyboard markup sent or edited by the bot.

    Returns:
        The text and callback data of every button, in order.
    """
    rows = cast("InlineKeyboardMarkup", markup).inline_keyboard
    return [(b.text, str(b.callback_data)) for row in rows for b in row]


def test_tickets_lists_open_tickets_as_buttons() -> None:
    """The /tickets command shows one button per open ticket."""

    async def run() -> None:
        store = Store(":memory:")
        first = _open_ticket(store, _USER_ID)
        second = _open_ticket(store, _OTHER_USER_ID)
        update = _update(_ADMIN_ID)
        await on_tickets(update, _context(store, _bot()))
        sent = _reply(update).await_args
        assert sent is not None
        assert sent.args[0] == "Pendientes: 2 · Aceptados: 0"
        buttons = _buttons(sent.kwargs["reply_markup"])
        assert [data for _, data in buttons] == [
            f"tk:v:{first}",
            f"tk:v:{second}",
        ]
        assert buttons[0][0].startswith(f"⏳ #{first} · ")

    asyncio.run(run())


def test_view_opens_card_with_back_button() -> None:
    """Pressing a ticket opens its card in the same message."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        update = _callback(_ADMIN_ID, f"tk:v:{ticket_id}")
        await on_ticket_decision(update, _context(store, _bot()))
        edit = cast("AsyncMock", update.callback_query.edit_message_text)
        assert f"Ticket #{ticket_id}" in _call(edit).args[0]
        data = [d for _, d in _buttons(_call(edit).kwargs["reply_markup"])]
        assert data == [f"tk:a:{ticket_id}", f"tk:r:{ticket_id}", "tk:l"]

    asyncio.run(run())


def test_view_of_settled_ticket_returns_to_list() -> None:
    """A ticket decided meanwhile answers handled and shows the list."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        _ = store.reject_ticket(ticket_id, _ADMIN_ID)
        update = _callback(_ADMIN_ID, f"tk:v:{ticket_id}")
        await on_ticket_decision(update, _context(store, _bot()))
        _ = _answer(update).assert_awaited_with(ALREADY_HANDLED_TEXT)
        edit = cast("AsyncMock", update.callback_query.edit_message_text)
        assert _call(edit).args[0] == NO_OPEN_TICKETS_TEXT

    asyncio.run(run())


def test_back_button_returns_to_list() -> None:
    """The back button turns the card into the list of tickets."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        update = _callback(_ADMIN_ID, TICKET_LIST_DATA)
        await on_ticket_list(update, _context(store, _bot()))
        edit = cast("AsyncMock", update.callback_query.edit_message_text)
        data = [d for _, d in _buttons(_call(edit).kwargs["reply_markup"])]
        assert data == [f"tk:v:{ticket_id}"]

    asyncio.run(run())


def test_back_button_ignores_non_admin() -> None:
    """A non-admin pressing back changes nothing."""

    async def run() -> None:
        update = _callback(_USER_ID, TICKET_LIST_DATA)
        await on_ticket_list(update, _context(Store(":memory:"), _bot()))
        edit = cast("AsyncMock", update.callback_query.edit_message_text)
        edit.assert_not_awaited()

    asyncio.run(run())


def test_view_shows_who_accepted() -> None:
    """The card of an accepted ticket names the accepting admin."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _open_ticket(store)
        assert store.accept_ticket(ticket_id, _OTHER_ADMIN_ID, "ABCD2345")
        update = _callback(_ADMIN_ID, f"tk:v:{ticket_id}")
        await on_ticket_decision(update, _context(store, _bot()))
        edit = cast("AsyncMock", update.callback_query.edit_message_text)
        text = _call(edit).args[0]
        assert "Aceptado por" in text
        assert f"tg://user?id={_OTHER_ADMIN_ID}" in text

    asyncio.run(run())


def _accepted_ticket(store: Store, code: str = "ABCD2345") -> int:
    """Create an accepted ticket whose code is registered and bound.

    Args:
        store: Store where the ticket and the code are created.
        code: Offline code issued for the ticket.

    Returns:
        The identifier of the accepted ticket.
    """
    ticket_id = _open_ticket(store)
    assert store.accept_ticket(ticket_id, _ADMIN_ID, code)
    store.add_code(code, _ADMIN_ID)
    return ticket_id


def test_expired_code_is_marked_with_renew_button() -> None:
    """The list marks an expired code and its card offers a new one."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _accepted_ticket(store)
        bot = _bot()
        context = _context(store, bot)
        later = int(time.time()) + _TTL + 10
        listing = _update(_ADMIN_ID)
        view = _callback(_ADMIN_ID, f"tk:v:{ticket_id}")
        with patch("verificador_bot.store.time.time", return_value=later):
            await on_tickets(listing, context)
            await on_ticket_decision(view, context)
        sent = _reply(listing).await_args
        assert sent is not None
        assert _buttons(sent.kwargs["reply_markup"])[0][0].startswith("⌛")
        edit = cast("AsyncMock", view.callback_query.edit_message_text)
        assert "Código caducado" in _call(edit).args[0]
        data = [d for _, d in _buttons(_call(edit).kwargs["reply_markup"])]
        assert data[0] == f"tk:n:{ticket_id}"

    asyncio.run(run())


def test_renew_issues_new_code_for_expired_ticket() -> None:
    """Renewing sends new steps and the new code closes the same ticket."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _accepted_ticket(store)
        bot = _bot()
        context = _context(store, bot)
        later = int(time.time()) + _TTL + 10
        update = _callback(_ADMIN_ID, f"tk:n:{ticket_id}")
        with patch("verificador_bot.store.time.time", return_value=later):
            await on_ticket_decision(update, context)
        ticket = store.get_ticket(ticket_id)
        assert ticket is not None
        assert ticket.code is not None
        assert ticket.code != "ABCD2345"
        assert ticket.status is TicketStatus.ACCEPTED
        assert _sent_texts(bot, _USER_ID) == [STEPS_TEXT]
        assert store.active_code(_USER_ID, _TTL) == ticket.code
        closed = store.close_ticket_by_code(ticket.code)
        assert closed is not None
        assert closed.id == ticket_id

    asyncio.run(run())


def test_renew_refused_while_code_is_valid() -> None:
    """A still valid code is not replaced."""

    async def run() -> None:
        store = Store(":memory:")
        ticket_id = _accepted_ticket(store)
        bot = _bot()
        context = _context(store, bot)
        update = _callback(_ADMIN_ID, f"tk:n:{ticket_id}")
        await on_ticket_decision(update, context)
        _ = _answer(update).assert_awaited_with(CODE_STILL_VALID_TEXT)
        ticket = store.get_ticket(ticket_id)
        assert ticket is not None
        assert ticket.code == "ABCD2345"
        assert _sent_texts(bot, _USER_ID) == []

    asyncio.run(run())


def test_tickets_without_open_tickets() -> None:
    """With no open tickets the admin gets the empty list text."""

    async def run() -> None:
        update = _update(_ADMIN_ID)
        context = _context(Store(":memory:"), _bot())
        await on_tickets(update, context)
        _ = _reply(update).assert_awaited_once_with(
            NO_OPEN_TICKETS_TEXT,
            reply_markup=None,
        )

    asyncio.run(run())


def test_build_ticket_handlers_registers_all_entry_points() -> None:
    """The ticket flow registers six handlers."""
    assert len(build_ticket_handlers()) == _HANDLER_COUNT
