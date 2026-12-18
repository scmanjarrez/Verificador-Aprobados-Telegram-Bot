"""Authorize admin users, report invite link usage and notify admins.

Admins act through their private chat with the bot, so that commands
never appear in a group where other members could tap them.
"""

import logging

from telegram import Bot, Update
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot.config import Settings
from verificador_bot.state import get_state

_LOGGER: logging.Logger = logging.getLogger(__name__)


def is_admin(settings: Settings, chat_id: int, user_id: int) -> bool:
    """Tell whether a user is an administrator in their private chat.

    In a private chat the chat identifier equals the user identifier,
    so the check only passes when the admin writes to the bot directly.

    Args:
        settings: Application settings with the admin user ids.
        chat_id: Telegram chat identifier where the action happened.
        user_id: Telegram user identifier that triggered the action.

    Returns:
        True when the user is an admin and the chat is their private chat.
    """
    return user_id in settings.admin_ids and chat_id == user_id


async def notify_admins(
    bot: Bot,
    settings: Settings,
    text: str,
    *,
    html: bool = False,
) -> None:
    """Send a private message to every admin.

    A failure for one admin, such as one who never started the bot, is
    logged with the user identifier only and does not stop the rest.

    Args:
        bot: Bot used to send the messages.
        settings: Application settings with the admin user ids.
        text: Message body to send to each admin.
        html: Whether the body uses Telegram HTML formatting.
    """
    parse_mode = "HTML" if html else None
    for admin_id in settings.admin_ids:
        try:
            _ = await bot.send_message(
                chat_id=admin_id,
                text=text,
                parse_mode=parse_mode,
            )
        except TelegramError:
            _LOGGER.warning("admin notification failed user_id=%s", admin_id)


def estado_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Build the invite link usage report for the admin.

    Args:
        context: Callback context of the current handler.

    Returns:
        The report with generated, used and unused invite link counts.
    """
    state = get_state(context)
    store = state.store
    generated = store.count_invites()
    used = store.count_used()
    text = (
        f"Enlaces generados: {generated}\n"
        f"Enlaces usados: {used}\n"
        f"Sin usar: {generated - used}"
    )
    settings = state.settings
    if settings.offline_web_url:
        stats = store.code_stats(settings.offline_code_ttl_seconds)
        text += (
            f"\nCódigos generados: {stats.created}"
            f"\nAtados: {stats.bound}"
            f"\nCanjeados: {stats.used}"
            f"\nCaducados: {stats.expired}"
        )
        tickets = store.ticket_stats()
        text += (
            f"\nTickets pendientes: {tickets.pending}"
            f"\nTickets aceptados: {tickets.accepted}"
            f"\nTickets rechazados: {tickets.rejected}"
            f"\nTickets cerrados: {tickets.closed}"
        )
    return text


async def on_estado(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Reply with invite link counts to an admin in their private chat.

    Args:
        update: Incoming update carrying the command message.
        context: Callback context of the current handler.
    """
    state = get_state(context)
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if chat is None or user is None or message is None:
        return
    if not is_admin(state.settings, chat.id, user.id):
        return

    _ = await message.reply_text(estado_text(context))


def build_admin_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for the '/estado' command.

    Returns:
        The handlers to register on the application.
    """
    return [CommandHandler("estado", on_estado)]
