"""Authorize admin users and report invite link usage.

Only the admin chat may request the '/estado' report.
"""

from telegram import Update
from telegram.ext import (
    BaseHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot.config import Settings
from verificador_bot.state import get_state


def is_admin(settings: Settings, chat_id: int, user_id: int) -> bool:
    """Tell whether a user is an administrator acting in the admin chat.

    Args:
        settings: Application settings with the admin chat and user ids.
        chat_id: Telegram chat identifier where the action happened.
        user_id: Telegram user identifier that triggered the action.

    Returns:
        True when the chat is the admin chat and the user is an admin.
    """
    return chat_id == settings.admin_chat_id and user_id in settings.admin_ids


def estado_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Build the invite link usage report for the admin chat.

    Args:
        context: Callback context of the current handler.

    Returns:
        The report with generated, used and unused invite link counts.
    """
    store = get_state(context).store
    generated = store.count_invites()
    used = store.count_used()
    return (
        f"Enlaces generados: {generated}\n"
        f"Enlaces usados: {used}\n"
        f"Sin usar: {generated - used}"
    )


async def on_estado(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Reply with invite link counts for the admin chat only.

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
