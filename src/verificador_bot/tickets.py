"""Handlers of the support ticket flow.

A user opens a ticket from the /start keyboard and describes the case in
one text message. Admins accept it, which issues an offline code for the
user, or reject it. Every admin gets the card of a new ticket; once one
admin decides, the cards of the others are deleted. Admins can also list
the open tickets with the /tickets command.
"""

import html
import logging
import time
from contextlib import suppress

from telegram import (
    Bot,
    CallbackQuery,
    ForceReply,
    InlineKeyboardMarkup,
    Message,
    Update,
)
from telegram.constants import ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from verificador_bot.admin import is_admin
from verificador_bot.offline import format_code, generate_code
from verificador_bot.state import get_state
from verificador_bot.store import Store, Ticket, TicketStatus
from verificador_bot.ticket_views import (
    ALREADY_HANDLED_TEXT,
    ALREADY_VERIFIED_TEXT,
    ASK_DESCRIPTION_TEXT,
    CODE_STILL_VALID_TEXT,
    COOLDOWN_TEXT,
    NO_OPEN_TICKETS_TEXT,
    NO_TICKET_TEXT,
    OFFLINE_UNAVAILABLE_TEXT,
    ONLY_TEXT_TEXT,
    REJECTED_TEXT,
    STEPS_TEXT,
    TICKET_LIST_DATA,
    TICKET_NEW_DATA,
    TOO_LONG_TEXT,
    admin_send_failed_text,
    admin_sent_text,
    card_keyboard,
    card_text,
    drop_cards,
    list_button_text,
    list_keyboard,
    notify_new_ticket,
    offline_keyboard,
    open_ticket_text,
    received_text,
    refresh_cards,
    settled_card,
)

_LOGGER: logging.Logger = logging.getLogger(__name__)

_AWAITING_KEY: str = "awaiting_ticket"
_MAX_TEXT_LENGTH: int = 1000
_COOLDOWN_SECONDS: int = 24 * 3600
_LIST_LIMIT: int = 10
_SECONDS_PER_HOUR: int = 3600
_DECISION_PARTS: int = 3


def _mention(user_id: int, name: str) -> str:
    """Build an HTML mention that links to a user profile.

    Args:
        user_id: Telegram identifier of the user.
        name: Name shown in the mention, escaped here.

    Returns:
        An HTML anchor with the escaped name.
    """
    return f'<a href="tg://user?id={user_id}">{html.escape(name)}</a>'


def _in_cooldown(store: Store, user_id: int) -> bool:
    """Tell whether a user was rejected too recently to open a ticket.

    Args:
        store: Store holding the tickets.
        user_id: Telegram identifier of the user.

    Returns:
        True when the last rejection is younger than the cooldown.
    """
    rejected_at = store.last_rejected_at(user_id)
    if rejected_at is None:
        return False
    return int(time.time()) - rejected_at < _COOLDOWN_SECONDS


def _refusal_for_new(store: Store, user_id: int) -> str | None:
    """Return the reason why a user cannot open a new ticket.

    Args:
        store: Store holding the tickets.
        user_id: Telegram identifier of the user.

    Returns:
        The fixed text to answer the user, or None when a ticket may open.
    """
    open_ticket = store.open_ticket_of(user_id)
    if open_ticket is not None:
        return open_ticket_text(open_ticket.id)
    if store.has_closed_ticket(user_id):
        return ALREADY_VERIFIED_TEXT
    if _in_cooldown(store, user_id):
        return COOLDOWN_TEXT
    return None


def _awaiting(context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Tell whether the user was asked for a ticket description.

    Args:
        context: Callback context of the current handler.

    Returns:
        True when the awaiting marker is set for this user.
    """
    user_data = context.user_data
    return user_data is not None and user_data.get(_AWAITING_KEY) is True


def _arm(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Mark that the next text of the user is a ticket description.

    Args:
        context: Callback context of the current handler.
    """
    if context.user_data is not None:
        context.user_data[_AWAITING_KEY] = True


def _disarm(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Clear the marker that expects a ticket description.

    Args:
        context: Callback context of the current handler.
    """
    if context.user_data is not None:
        _ = context.user_data.pop(_AWAITING_KEY, None)


def _open_reply(store: Store, user_id: int) -> str | None:
    """Return the reply for a user who already has an open ticket.

    Args:
        store: Store holding the tickets.
        user_id: Telegram identifier of the user.

    Returns:
        The open case text, or None when the user has no open ticket.
    """
    open_ticket = store.open_ticket_of(user_id)
    if open_ticket is None:
        return None
    return open_ticket_text(open_ticket.id)


def _intake_reply(
    context: ContextTypes.DEFAULT_TYPE,
    store: Store,
    user_id: int,
    text: str,
) -> tuple[str | None, Ticket | None]:
    """Open a ticket from a user text and return the reply to send.

    Args:
        context: Callback context holding the awaiting marker.
        store: Store where the ticket is created.
        user_id: Telegram identifier of the user.
        text: Text message sent by the user.

    Returns:
        The text to reply with, or None when nothing must be answered,
        and the ticket when this call opened a new one.
    """
    reply = _open_reply(store, user_id)
    if reply is not None:
        _disarm(context)
        return reply, None
    if not _awaiting(context):
        return NO_TICKET_TEXT, None
    if len(text) > _MAX_TEXT_LENGTH:
        return TOO_LONG_TEXT, None
    _disarm(context)
    refusal = _refusal_for_new(store, user_id)
    if refusal is not None:
        return refusal, None
    ticket = store.create_ticket(user_id, text)
    if ticket is None:
        return _open_reply(store, user_id), None
    _LOGGER.info("ticket opened ticket_id=%s", ticket.id)
    return received_text(ticket.id), ticket


async def on_ticket_new(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Start a ticket by asking the user to describe the problem.

    Refusals are shown as a callback answer. The button only works in the
    private chat of the user.

    Args:
        update: Incoming press of the 'no certificate' button.
        context: Callback context of the current handler.
    """
    query = update.callback_query
    chat = update.effective_chat
    user = update.effective_user
    if query is None or chat is None or user is None:
        return
    state = get_state(context)
    if not state.settings.offline_web_url:
        _ = await query.answer(OFFLINE_UNAVAILABLE_TEXT)
        return
    if chat.type != ChatType.PRIVATE:
        _ = await query.answer()
        return
    refusal = _refusal_for_new(state.store, user.id)
    if refusal is not None:
        _ = await query.answer(refusal)
        return
    _ = await query.answer()
    _arm(context)
    _ = await context.bot.send_message(
        chat_id=chat.id,
        text=ASK_DESCRIPTION_TEXT,
        reply_markup=ForceReply(),
    )


async def on_ticket_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Open a ticket with the text that follows the button press.

    Text without the awaiting marker never opens a ticket, and a user with
    an open ticket never has a second text stored. Admins are ignored.

    Args:
        update: Incoming text message in a private chat.
        context: Callback context of the current handler.
    """
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    state = get_state(context)
    settings = state.settings
    if is_admin(settings, chat.id, user.id) or not settings.offline_web_url:
        return
    text = message.text
    if text is None:
        return
    reply, ticket = _intake_reply(context, state.store, user.id, text)
    if reply is not None:
        _ = await message.reply_text(reply)
    if ticket is not None:
        label = await _user_label(context.bot, user.id)
        await notify_new_ticket(
            context.bot,
            state.store,
            settings.admin_ids,
            ticket,
            label,
        )


async def on_ticket_other(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Explain that only text is accepted when a user sends media.

    Admins get no reply, and nothing is answered while offline is disabled.

    Args:
        update: Incoming non-text message in a private chat.
        context: Callback context of the current handler.
    """
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    settings = get_state(context).settings
    if is_admin(settings, chat.id, user.id) or not settings.offline_web_url:
        return
    _ = await message.reply_text(ONLY_TEXT_TEXT)


async def _send_steps(bot: Bot, user_id: int, code: str) -> bool:
    """Send the offline steps and the command button to a user.

    Args:
        bot: Bot used to send the message.
        user_id: Telegram identifier of the user who owns the ticket.
        code: Offline code already bound to the user.

    Returns:
        True when the message was delivered, False when Telegram refused.
    """
    try:
        _ = await bot.send_message(
            chat_id=user_id,
            text=STEPS_TEXT,
            parse_mode=ParseMode.HTML,
            reply_markup=offline_keyboard(format_code(code)),
        )
    except TelegramError:
        _LOGGER.warning("ticket steps delivery failed user_id=%s", user_id)
        return False
    return True


async def _deliver_code(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    code: str,
) -> None:
    """Register a code for a ticket user, send the steps and tell the admin.

    Args:
        update: Incoming press of a card button of the admin.
        context: Callback context of the current handler.
        user_id: Telegram identifier of the user who owns the ticket.
        code: New offline code issued for the user.
    """
    query = update.callback_query
    admin = update.effective_user
    if query is None or admin is None:
        return
    state = get_state(context)
    ttl = state.settings.offline_code_ttl_seconds
    state.store.add_code(code, admin.id)
    _ = state.store.bind_code(code, user_id, ttl)
    sent = await _send_steps(context.bot, user_id, code)
    user_label = _mention(user_id, f"usuario {user_id}")
    feedback = (
        admin_sent_text(
            user_label,
            format_code(code),
            ttl // _SECONDS_PER_HOUR,
        )
        if sent
        else admin_send_failed_text(user_label, format_code(code))
    )
    message = query.message
    _ = await context.bot.send_message(
        chat_id=admin.id,
        text=feedback,
        parse_mode=ParseMode.HTML,
        reply_to_message_id=None if message is None else message.message_id,
    )


async def _renew(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    ticket_id: int,
) -> None:
    """Issue a new code for an accepted ticket whose code has expired.

    Args:
        update: Incoming press of the new code button of a card.
        context: Callback context of the current handler.
        ticket_id: Identifier of the accepted ticket.
    """
    query = update.callback_query
    admin = update.effective_user
    if query is None or admin is None:
        return
    state = get_state(context)
    store = state.store
    ticket = store.get_ticket(ticket_id)
    ttl = state.settings.offline_code_ttl_seconds
    if (
        ticket is None
        or ticket.status is not TicketStatus.ACCEPTED
        or ticket.code is None
    ):
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        return
    if not store.code_expired(ticket.code, ttl):
        _ = await query.answer(CODE_STILL_VALID_TEXT)
        return
    code = generate_code()
    if not store.renew_ticket_code(ticket_id, code):
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        return
    _ = await query.answer()
    _LOGGER.info("ticket code renewed ticket_id=%s", ticket_id)
    await _deliver_code(update, context, ticket.user_id, code)
    renewed = store.get_ticket(ticket_id)
    if renewed is not None:
        await refresh_cards(
            context.bot,
            store,
            renewed,
            f"🔁 Código renovado por {_mention(admin.id, admin.first_name)}",
        )
        await _show_result(
            query,
            renewed,
            f"🔁 Código renovado por {_mention(admin.id, admin.first_name)}",
        )


async def _accept(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    ticket_id: int,
) -> None:
    """Accept a pending ticket, issue its offline code and notify.

    Args:
        update: Incoming decision of an admin on a ticket card.
        context: Callback context of the current handler.
        ticket_id: Identifier of the ticket being accepted.
    """
    query = update.callback_query
    admin = update.effective_user
    if query is None or admin is None:
        return
    state = get_state(context)
    store = state.store
    ticket = store.get_ticket(ticket_id)
    code = generate_code()
    if ticket is None or not store.accept_ticket(ticket_id, admin.id, code):
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        return
    _ = await query.answer()
    _LOGGER.info("ticket accepted ticket_id=%s", ticket_id)
    await _deliver_code(update, context, ticket.user_id, code)
    accepted = store.get_ticket(ticket_id)
    if accepted is not None:
        await _settle_cards(
            context,
            accepted,
            f"✅ Aceptado por {_mention(admin.id, admin.first_name)}",
            store.ticket_cards(ticket_id),
            admin.id,
        )
        await _show_result(
            query,
            accepted,
            f"✅ Aceptado por {_mention(admin.id, admin.first_name)}",
        )


async def _reject(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    ticket_id: int,
) -> None:
    """Reject a pending ticket, notify the user and update the cards.

    The cards are read before the rejection, because rejecting purges them
    from the store.

    Args:
        update: Incoming decision of an admin on a ticket card.
        context: Callback context of the current handler.
        ticket_id: Identifier of the ticket being rejected.
    """
    query = update.callback_query
    admin = update.effective_user
    if query is None or admin is None:
        return
    store = get_state(context).store
    ticket = store.get_ticket(ticket_id)
    if ticket is None or ticket.status is not TicketStatus.PENDING:
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        return
    cards = store.ticket_cards(ticket_id)
    if not store.reject_ticket(ticket_id, admin.id):
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        return
    _ = await query.answer()
    _LOGGER.info("ticket rejected ticket_id=%s", ticket_id)
    with suppress(TelegramError):
        _ = await context.bot.send_message(
            chat_id=ticket.user_id,
            text=REJECTED_TEXT,
        )
    rejected = store.get_ticket(ticket_id)
    if rejected is not None:
        await _settle_cards(
            context,
            rejected,
            f"❌ Rechazado por {_mention(admin.id, admin.first_name)}",
            cards,
            admin.id,
        )
        await _show_result(
            query,
            rejected,
            f"❌ Rechazado por {_mention(admin.id, admin.first_name)}",
        )


async def _show_result(
    query: CallbackQuery,
    ticket: Ticket,
    footer: str,
) -> None:
    """Show the settled card in the message where the admin pressed.

    Args:
        query: Callback query of the pressed button.
        ticket: Ticket with its new state.
        footer: Already escaped HTML line shown at the end of the card.
    """
    text, markup = settled_card(ticket, footer)
    with suppress(TelegramError):
        _ = await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )


async def _close(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    ticket_id: int,
) -> None:
    """Close an accepted ticket by hand and update its cards.

    The cards are read before closing, because closing purges them.

    Args:
        update: Incoming press of the close button of a card.
        context: Callback context of the current handler.
        ticket_id: Identifier of the ticket being closed.
    """
    query = update.callback_query
    admin = update.effective_user
    if query is None or admin is None:
        return
    store = get_state(context).store
    cards = store.ticket_cards(ticket_id)
    if not store.close_ticket(ticket_id):
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        return
    _ = await query.answer()
    _LOGGER.info("ticket closed by admin ticket_id=%s", ticket_id)
    closed = store.get_ticket(ticket_id)
    if closed is not None:
        await refresh_cards(
            context.bot,
            store,
            closed,
            f"🔒 Cerrado por {_mention(admin.id, admin.first_name)}",
            cards=cards,
        )
        await _show_result(
            query,
            closed,
            f"🔒 Cerrado por {_mention(admin.id, admin.first_name)}",
        )


async def _settle_cards(
    context: ContextTypes.DEFAULT_TYPE,
    ticket: Ticket,
    footer: str,
    cards: list[tuple[int, int]],
    admin_id: int,
) -> None:
    """Keep the card of the deciding admin and delete the other cards.

    Args:
        context: Callback context giving the bot and the store.
        ticket: Ticket with its decided state.
        footer: Already escaped HTML line shown at the end of the card.
        cards: Pairs of admin and message identifiers shown for the ticket.
        admin_id: Telegram identifier of the admin who decided.
    """
    bot = context.bot
    store = get_state(context).store
    mine = [card for card in cards if card[0] == admin_id]
    others = [card for card in cards if card[0] != admin_id]
    await refresh_cards(bot, store, ticket, footer, cards=mine)
    await drop_cards(bot, store, ticket, footer, others)


def _parse_decision(data: object) -> tuple[str, int] | None:
    """Split the callback data of a ticket decision button.

    Args:
        data: Callback data received from Telegram.

    Returns:
        The action letter 'a' or 'r' and the ticket identifier, or None if
        the data does not follow the 'tk:<action>:<id>' form.
    """
    if not isinstance(data, str):
        return None
    parts = data.split(":")
    if len(parts) != _DECISION_PARTS:
        return None
    try:
        ticket_id = int(parts[2])
    except ValueError:
        return None
    return parts[1], ticket_id


async def on_ticket_decision(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Accept or reject a ticket from its card, for admins only.

    Args:
        update: Incoming press of an accept or reject button.
        context: Callback context of the current handler.
    """
    query = update.callback_query
    chat = update.effective_chat
    user = update.effective_user
    if query is None or chat is None or user is None:
        return
    settings = get_state(context).settings
    decision = _parse_decision(query.data)
    if decision is None or not is_admin(settings, chat.id, user.id):
        _ = await query.answer()
        return
    action, ticket_id = decision
    if action == "a":
        await _accept(update, context, ticket_id)
    elif action == "v":
        await _view(update, context, ticket_id)
    elif action == "n":
        await _renew(update, context, ticket_id)
    elif action == "c":
        await _close(update, context, ticket_id)
    else:
        await _reject(update, context, ticket_id)


async def _user_name(bot: Bot, user_id: int) -> str:
    """Look up the plain name of a user.

    Args:
        bot: Bot used to look up the user name.
        user_id: Telegram identifier of the user.

    Returns:
        The full name, or 'usuario <id>' if it is unknown.
    """
    name = f"usuario {user_id}"
    with suppress(TelegramError):
        chat = await bot.get_chat(user_id)
        name = chat.full_name or name
    return name


async def _user_label(bot: Bot, user_id: int) -> str:
    """Build the HTML label of a user for an admin card.

    Args:
        bot: Bot used to look up the user name.
        user_id: Telegram identifier of the user.

    Returns:
        A mention with the user name, or 'usuario <id>' if it is unknown.
    """
    return _mention(user_id, await _user_name(bot, user_id))


def _expired(store: Store, ticket: Ticket, ttl_seconds: int) -> bool:
    """Tell whether an accepted ticket has an expired offline code.

    Args:
        store: Store holding the offline codes.
        ticket: Ticket to check.
        ttl_seconds: Validity period of an offline code, in seconds.

    Returns:
        True when the ticket is accepted and its code is past its validity.
    """
    return (
        ticket.status is TicketStatus.ACCEPTED
        and ticket.code is not None
        and store.code_expired(ticket.code, ttl_seconds)
    )


async def _list_view(
    bot: Bot,
    store: Store,
    ttl_seconds: int,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Build the list of open tickets, one button per ticket.

    Args:
        bot: Bot used to look up the user names.
        store: Store holding the tickets.
        ttl_seconds: Validity period of an offline code, in seconds.

    Returns:
        The list text and its keyboard, or the empty text and no keyboard.
    """
    tickets = store.open_tickets(_LIST_LIMIT)
    if not tickets:
        return NO_OPEN_TICKETS_TEXT, None
    stats = store.ticket_stats()
    entries: list[tuple[int, str]] = []
    for ticket in tickets:
        name = await _user_name(bot, ticket.user_id)
        expired = _expired(store, ticket, ttl_seconds)
        entries.append(
            (ticket.id, list_button_text(ticket, name, expired=expired)),
        )
    text = f"Pendientes: {stats.pending} · Aceptados: {stats.accepted}"
    return text, list_keyboard(entries)


async def _card_view(
    bot: Bot,
    store: Store,
    ticket: Ticket,
    ttl_seconds: int,
) -> tuple[str, InlineKeyboardMarkup]:
    """Build the card of an open ticket with its buttons.

    Args:
        bot: Bot used to look up the user names.
        store: Store holding the offline codes.
        ticket: Ticket shown by the card.
        ttl_seconds: Validity period of an offline code, in seconds.

    Returns:
        The card text and its keyboard.
    """
    label = await _user_label(bot, ticket.user_id)
    footer = None
    expired = _expired(store, ticket, ttl_seconds)
    if ticket.status is TicketStatus.ACCEPTED and ticket.admin_id:
        by = await _user_label(bot, ticket.admin_id)
        footer = f"✅ Aceptado por {by}"
        if expired:
            footer += "\n⌛ Código caducado"
    return card_text(ticket, label, footer), card_keyboard(
        ticket,
        expired=expired,
    )


async def on_tickets(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Show the open support tickets to the admin who asks for them.

    Args:
        update: Incoming /tickets command.
        context: Callback context of the current handler.
    """
    message: Message | None = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    state = get_state(context)
    settings = state.settings
    if not is_admin(settings, chat.id, user.id):
        return
    if not settings.offline_web_url:
        _ = await message.reply_text(OFFLINE_UNAVAILABLE_TEXT)
        return
    text, markup = await _list_view(
        context.bot,
        state.store,
        settings.offline_code_ttl_seconds,
    )
    _ = await message.reply_text(text, reply_markup=markup)


async def on_ticket_list(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Return from a ticket card to the list, for admins only.

    Args:
        update: Incoming press of the back button of a card.
        context: Callback context of the current handler.
    """
    query = update.callback_query
    chat = update.effective_chat
    user = update.effective_user
    if query is None or chat is None or user is None:
        return
    state = get_state(context)
    if not is_admin(state.settings, chat.id, user.id):
        _ = await query.answer()
        return
    _ = await query.answer()
    text, markup = await _list_view(
        context.bot,
        state.store,
        state.settings.offline_code_ttl_seconds,
    )
    with suppress(TelegramError):
        _ = await query.edit_message_text(text, reply_markup=markup)


async def _view(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    ticket_id: int,
) -> None:
    """Open the card of an open ticket in the message of the list.

    Args:
        update: Incoming press of a ticket button of the list.
        context: Callback context of the current handler.
        ticket_id: Identifier of the ticket to show.
    """
    query = update.callback_query
    if query is None:
        return
    state = get_state(context)
    ticket = state.store.get_ticket(ticket_id)
    ttl = state.settings.offline_code_ttl_seconds
    if ticket is None or ticket.status not in {
        TicketStatus.PENDING,
        TicketStatus.ACCEPTED,
    }:
        _ = await query.answer(ALREADY_HANDLED_TEXT)
        text, markup = await _list_view(context.bot, state.store, ttl)
        with suppress(TelegramError):
            _ = await query.edit_message_text(text, reply_markup=markup)
        return
    _ = await query.answer()
    text, markup = await _card_view(context.bot, state.store, ticket, ttl)
    with suppress(TelegramError):
        _ = await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )


def build_ticket_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers of the support ticket flow.

    Returns:
        The handlers to register on the application.
    """
    private = filters.ChatType.PRIVATE
    return [
        CallbackQueryHandler(on_ticket_new, pattern=f"^{TICKET_NEW_DATA}$"),
        CallbackQueryHandler(on_ticket_decision, pattern="^tk:[arcnv]:"),
        CallbackQueryHandler(on_ticket_list, pattern=f"^{TICKET_LIST_DATA}$"),
        CommandHandler("tickets", on_tickets),
        MessageHandler(
            private & filters.TEXT & ~filters.COMMAND,
            on_ticket_text,
        ),
        MessageHandler(
            private
            & ~filters.TEXT
            & ~filters.COMMAND
            & ~filters.StatusUpdate.ALL,
            on_ticket_other,
        ),
    ]
