"""Render support ticket cards, keyboards and fixed texts.

Pure builders for the messages of the ticket flow, plus the async helpers
that send a card to the admins and refresh or drop the cards shown.
"""

import html
import logging
from collections.abc import Sequence
from contextlib import suppress

from telegram import (
    Bot,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from telegram.constants import ParseMode
from telegram.error import TelegramError

from verificador_bot.store import Store, Ticket, TicketStatus

_LOGGER: logging.Logger = logging.getLogger(__name__)

TICKET_NEW_DATA = "tk:new"
_ACCEPT_PREFIX = "tk:a:"
_REJECT_PREFIX = "tk:r:"
_CLOSE_PREFIX = "tk:c:"
_RENEW_PREFIX = "tk:n:"
_VIEW_PREFIX = "tk:v:"
TICKET_LIST_DATA = "tk:l"
_NAME_MAX = 32
_NO_TEXT = "(texto eliminado)"
_STATUS_LABELS: dict[TicketStatus, str] = {
    TicketStatus.PENDING: "⏳ Pendiente",
    TicketStatus.ACCEPTED: "✅ Aceptado",
    TicketStatus.REJECTED: "❌ Rechazado",
    TicketStatus.CLOSED: "🔒 Cerrado",
}

OPEN_TICKET_TEXT = (
    "Ya tienes un caso abierto (#{ticket_id}). Un admin lo revisará."
)
RECEIVED_TEXT = (
    "Recibido (#{ticket_id}). Un admin revisará tu caso. "
    "No hace falta que escribas más."
)
ALREADY_VERIFIED_TEXT = "Ya completaste la verificación."
COOLDOWN_TEXT = (
    "Tu caso anterior no ha podido validarse. "
    "Podrás abrir otro dentro de 24 h."
)
TOO_LONG_TEXT = "Demasiado largo. Resúmelo en 1000 caracteres o menos."
STEPS_TEXT = (
    "El método alternativo consiste en validarte con el PDF del "
    "justificante (modelo 790) de inscripción, se puede descargar "
    "<b>ÍNTEGRO</b> del correo de inscripción del IPS remitente "
    "<code>ips.portal060@correo.gob.es</code>. Alternativamente, puedes "
    "descargarlo desde ips.redsara.es (inicia sesión -> Mis Inscripciones "
    "-> Justificante de Registro). No hace falta que lo envíes al bot: la "
    "validación se hace en tu propio navegador, sin enviarlo a ninguna "
    "parte. Si todo es correcto, la web te devolverá a este chat.\n\n"
    "Para empezar, pulsa el botón que acaba de aparecer en tu teclado."
)
REJECTED_TEXT = (
    "Tu caso no ha podido validarse. "
    "Si crees que es un error, inténtalo de nuevo dentro de 24 h."
)
ONLY_TEXT_TEXT = "Solo texto. No envíes el PDF ni tu DNI."
NO_TICKET_TEXT = (
    "Si no tienes certificado, pulsa «🙋 No tengo certificado 🙋» en /start."
)
ASK_DESCRIPTION_TEXT = (
    "Describe tu problema en un mensaje (solo texto, sin DNI ni PDF)."
)
ALREADY_HANDLED_TEXT = "Ya gestionado por otro admin."
CODE_STILL_VALID_TEXT = "El código sigue vigente."
OFFLINE_UNAVAILABLE_TEXT = "No disponible."
NO_OPEN_TICKETS_TEXT = "No hay tickets abiertos."


def card_text(
    ticket: Ticket,
    user_label: str,
    footer: str | None = None,
) -> str:
    """Build the HTML text of an admin card for a ticket.

    Args:
        ticket: Ticket shown by the card.
        user_label: Already escaped HTML label that identifies the user.
        footer: Optional HTML line appended at the end of the card.

    Returns:
        The card text ready for a message with HTML parse mode.
    """
    body = html.escape(ticket.text) if ticket.text else _NO_TEXT
    status = _STATUS_LABELS[ticket.status]
    lines = [
        f"<b>Ticket #{ticket.id}</b> · {status}",
        f"Usuario: {user_label}",
        "",
        body,
    ]
    if footer:
        lines.extend(["", footer])
    return "\n".join(lines)


def _back_row() -> list[InlineKeyboardButton]:
    """Build the row with the button that returns to the ticket list.

    Returns:
        A one-button row pointing to the list of open tickets.
    """
    return [InlineKeyboardButton("« Lista", callback_data=TICKET_LIST_DATA)]


def card_keyboard(
    ticket: Ticket,
    *,
    expired: bool = False,
) -> InlineKeyboardMarkup:
    """Build the buttons of a ticket card.

    Args:
        ticket: Ticket shown by the card.
        expired: Whether the code of an accepted ticket has expired.

    Returns:
        Accept and reject buttons for a pending ticket, close (and new
        code when expired) buttons for an accepted one, and always the
        button that returns to the list.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if ticket.status is TicketStatus.PENDING:
        rows.append(
            [
                InlineKeyboardButton(
                    "✅ Aceptar y generar código",
                    callback_data=f"{_ACCEPT_PREFIX}{ticket.id}",
                ),
            ],
        )
        rows.append(
            [
                InlineKeyboardButton(
                    "❌ Rechazar",
                    callback_data=f"{_REJECT_PREFIX}{ticket.id}",
                ),
            ],
        )
    elif ticket.status is TicketStatus.ACCEPTED:
        if expired:
            rows.append(
                [
                    InlineKeyboardButton(
                        "🔁 Nuevo código",
                        callback_data=f"{_RENEW_PREFIX}{ticket.id}",
                    ),
                ],
            )
        rows.append(
            [
                InlineKeyboardButton(
                    "🔒 Cerrar ticket",
                    callback_data=f"{_CLOSE_PREFIX}{ticket.id}",
                ),
            ],
        )
    rows.append(_back_row())
    return InlineKeyboardMarkup(rows)


def list_button_text(ticket: Ticket, name: str, *, expired: bool) -> str:
    """Build the text of the list button that opens a ticket.

    Args:
        ticket: Open ticket the button opens.
        name: Plain name of the user, shortened here.
        expired: Whether the code of an accepted ticket has expired.

    Returns:
        The button text with the state icon, the id and the user name.
    """
    if ticket.status is TicketStatus.PENDING:
        icon = "⏳"
    elif expired:
        icon = "⌛"
    else:
        icon = "✅"
    short = name if len(name) <= _NAME_MAX else name[: _NAME_MAX - 1] + "…"
    return f"{icon} #{ticket.id} · {short}"


def list_keyboard(
    entries: Sequence[tuple[int, str]],
) -> InlineKeyboardMarkup:
    """Build the list of open tickets, one button per ticket.

    Args:
        entries: Pairs of ticket identifier and button text.

    Returns:
        A keyboard with one row per ticket.
    """
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text,
                    callback_data=f"{_VIEW_PREFIX}{ticket_id}",
                ),
            ]
            for ticket_id, text in entries
        ],
    )


def settled_card(
    ticket: Ticket,
    footer: str,
) -> tuple[str, InlineKeyboardMarkup]:
    """Build the card shown after an admin acted on a ticket.

    Args:
        ticket: Ticket with its current state.
        footer: Already escaped HTML line shown at the end of the card.

    Returns:
        The card text and its keyboard.
    """
    user_label = (
        f'<a href="tg://user?id={ticket.user_id}">usuario {ticket.user_id}</a>'
    )
    return card_text(ticket, user_label, footer), card_keyboard(ticket)


def offline_keyboard(formatted_code: str) -> ReplyKeyboardMarkup:
    """Build the one-button keyboard that sends the offline command.

    Args:
        formatted_code: Offline code already written as 'XXXX-XXXX'.

    Returns:
        A one-time reply keyboard with the '/offline CODE' button.
    """
    return ReplyKeyboardMarkup(
        [[KeyboardButton(f"/offline {formatted_code}")]],
        one_time_keyboard=True,
        resize_keyboard=True,
    )


def open_ticket_text(ticket_id: int) -> str:
    """Return the reply for a user who already has an open ticket.

    Args:
        ticket_id: Identifier of the open ticket.

    Returns:
        The fixed text that points to the open case.
    """
    return OPEN_TICKET_TEXT.format(ticket_id=ticket_id)


def received_text(ticket_id: int) -> str:
    """Return the confirmation sent after a ticket is opened.

    Args:
        ticket_id: Identifier of the new ticket.

    Returns:
        The fixed confirmation text.
    """
    return RECEIVED_TEXT.format(ticket_id=ticket_id)


def admin_sent_text(
    user_label: str,
    formatted_code: str,
    ttl_hours: int,
) -> str:
    """Return the admin feedback when the steps reached the user.

    Args:
        user_label: Already escaped HTML label of the user.
        formatted_code: Offline code written as 'XXXX-XXXX'.
        ttl_hours: Hours the code stays valid.

    Returns:
        The HTML feedback text for the admin who accepted the ticket.
    """
    return (
        f"✅ Pasos enviados a {user_label}. "
        f"Código: <code>{html.escape(formatted_code)}</code> · "
        f"caduca en {ttl_hours} h"
    )


def admin_send_failed_text(user_label: str, formatted_code: str) -> str:
    """Return the admin feedback when the steps could not be delivered.

    Args:
        user_label: Already escaped HTML label of the user.
        formatted_code: Offline code written as 'XXXX-XXXX'.

    Returns:
        The HTML warning text for the admin who accepted the ticket.
    """
    return (
        f"⚠️ No se pudo enviar a {user_label}. "
        f"Código: <code>{html.escape(formatted_code)}</code> · "
        "entrégalo por otra vía"
    )


async def send_card(
    bot: Bot,
    admin_id: int,
    text: str,
    markup: InlineKeyboardMarkup | None,
) -> int:
    """Send a ticket card to one admin.

    Args:
        bot: Telegram bot used to send the message.
        admin_id: Telegram identifier of the admin receiving the card.
        text: HTML text of the card, built with 'card_text'.
        markup: Buttons of the card, built with 'card_keyboard'.

    Returns:
        The identifier of the sent card message.
    """
    message = await bot.send_message(
        chat_id=admin_id,
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
    )
    return message.message_id


async def notify_new_ticket(
    bot: Bot,
    store: Store,
    admin_ids: Sequence[int],
    ticket: Ticket,
    user_label: str,
) -> None:
    """Send the card of a new ticket to every admin.

    A failure for one admin, such as one who never started the bot, is
    logged and does not stop the rest.

    Args:
        bot: Telegram bot used to send the messages.
        store: Store where the cards are registered.
        admin_ids: Telegram identifiers of the admins to notify.
        ticket: Newly opened ticket.
        user_label: Already escaped HTML label of the user.
    """
    text = card_text(ticket, user_label)
    for admin_id in admin_ids:
        try:
            message_id = await send_card(
                bot,
                admin_id,
                text,
                card_keyboard(ticket),
            )
            store.add_ticket_card(admin_id, message_id, ticket.id)
        except TelegramError:
            _LOGGER.warning("ticket card failed user_id=%s", admin_id)


async def drop_cards(
    bot: Bot,
    store: Store,
    ticket: Ticket,
    footer: str,
    cards: list[tuple[int, int]],
) -> None:
    """Delete cards of a ticket, or neutralise those that cannot be deleted.

    Args:
        bot: Telegram bot used to delete or edit the messages.
        store: Store where the cards are forgotten.
        ticket: Ticket with its current state.
        footer: Already escaped HTML line used if a card cannot be deleted.
        cards: Pairs of admin and message identifiers to drop.
    """
    user_label = (
        f'<a href="tg://user?id={ticket.user_id}">usuario {ticket.user_id}</a>'
    )
    text = card_text(ticket, user_label, footer)
    for admin_id, message_id in cards:
        try:
            _ = await bot.delete_message(
                chat_id=admin_id,
                message_id=message_id,
            )
        except TelegramError:
            with suppress(TelegramError):
                _ = await bot.edit_message_text(
                    chat_id=admin_id,
                    message_id=message_id,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=None,
                )
        store.remove_ticket_card(admin_id, message_id)


async def refresh_cards(
    bot: Bot,
    store: Store,
    ticket: Ticket,
    footer: str,
    *,
    cards: list[tuple[int, int]] | None = None,
) -> None:
    """Edit every card shown for a ticket and refresh its buttons.

    Args:
        bot: Telegram bot used to edit the messages.
        store: Store holding the cards of the ticket.
        ticket: Ticket with its current state.
        footer: Already escaped HTML line shown at the end of each card.
        cards: Pairs of admin and message identifiers to edit. When None,
            the cards stored for the ticket are used.
    """
    text, markup = settled_card(ticket, footer)
    if cards is None:
        cards = store.ticket_cards(ticket.id)
    for admin_id, message_id in cards:
        with suppress(TelegramError):
            _ = await bot.edit_message_text(
                chat_id=admin_id,
                message_id=message_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
