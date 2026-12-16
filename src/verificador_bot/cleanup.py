"""Delete join and leave service messages from the approved group.

Service messages announcing members who join or leave the group are
removed when the setting is enabled. Other chats and normal messages
are never touched.
"""

import logging
from typing import Final

from telegram import Update
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from verificador_bot.state import get_state

_LOGGER: logging.Logger = logging.getLogger(__name__)

_SERVICE_FILTER: Final[filters.BaseFilter] = (
    filters.StatusUpdate.NEW_CHAT_MEMBERS
    | filters.StatusUpdate.LEFT_CHAT_MEMBER
)


async def on_service_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Delete a join or leave service message in the approved group.

    Does nothing when the cleanup is disabled or the update comes from
    another chat. Failures are logged without any user data.

    Args:
        update: The incoming update carrying the service message.
        context: Callback context holding the shared application state.
    """
    settings = get_state(context).settings
    chat = update.effective_chat
    message = update.effective_message
    if (
        not settings.clean_service_messages
        or chat is None
        or message is None
        or chat.id != settings.group_id
    ):
        return
    try:
        await message.delete()
    except TelegramError as err:
        _LOGGER.warning(
            "Could not delete service message in chat %d (%s); the bot "
            "needs the 'Delete messages' admin right",
            chat.id,
            type(err).__name__,
        )


def build_cleanup_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers that clean up group service messages.

    Returns:
        Handlers to register on the PTB application.
    """
    return [
        MessageHandler(_SERVICE_FILTER, on_service_message),
    ]
