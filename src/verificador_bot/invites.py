"""Join request handling for the single-use invite links.

Each person receives a private invite link created by the bot. A join
request is approved only when it arrives through a link that was never
bound to another user; the link is then revoked. Any other request to the
group is declined.
"""

import html
import logging

from telegram import Bot, Update, User
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    ChatJoinRequestHandler,
    ContextTypes,
)

from verificador_bot.state import get_state

_LOGGER: logging.Logger = logging.getLogger(__name__)


async def _decline(bot: Bot, chat_id: int, user_id: int) -> None:
    """Decline a pending join request, logging Telegram failures.

    Args:
        bot: Telegram bot that answers the join request.
        chat_id: Identifier of the group receiving the request.
        user_id: Telegram identifier of the requesting user.
    """
    try:
        _ = await bot.decline_chat_join_request(
            chat_id=chat_id,
            user_id=user_id,
        )
    except TelegramError:
        _LOGGER.warning("decline failed user_id=%s", user_id)
        return
    _LOGGER.info("join declined user_id=%s", user_id)


async def _alert_admin(bot: Bot, admin_chat_id: int, user: User) -> None:
    """Warn the admin chat that a used link received another request.

    Args:
        bot: Telegram bot that sends the warning.
        admin_chat_id: Identifier of the admin chat.
        user: User who sent the request with an already used link.
    """
    mention = (
        f'<a href="tg://user?id={user.id}">{html.escape(user.first_name)}</a>'
    )
    text = f"⚠️ Un enlace ya usado ha recibido otra solicitud de {mention}"
    try:
        _ = await bot.send_message(
            chat_id=admin_chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
        )
    except TelegramError:
        _LOGGER.warning("admin alert failed user_id=%s", user.id)


async def _approve(bot: Bot, chat_id: int, user_id: int, url: str) -> None:
    """Approve a join request and revoke the link that was used.

    Telegram failures are logged and never abort the handler.

    Args:
        bot: Telegram bot that answers the join request.
        chat_id: Identifier of the group receiving the request.
        user_id: Telegram identifier of the requesting user.
        url: Invite link used by the requesting user.
    """
    try:
        _ = await bot.approve_chat_join_request(
            chat_id=chat_id,
            user_id=user_id,
        )
    except TelegramError:
        _LOGGER.warning("approve failed user_id=%s", user_id)
    else:
        _LOGGER.info("join approved user_id=%s", user_id)
    try:
        _ = await bot.revoke_chat_invite_link(
            chat_id=chat_id,
            invite_link=url,
        )
    except TelegramError:
        _LOGGER.warning("revoke failed user_id=%s", user_id)


async def on_join_request(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Approve or decline a join request to the monitored group.

    Requests for other chats are ignored. Requests without a known invite
    link are declined. A link is bound to the first user who uses it: that
    user is approved and the link is revoked. Any other user using an
    already bound link is declined and the admin chat is warned.

    Args:
        update: Update carrying the join request.
        context: Callback context of the current handler.
    """
    request = update.chat_join_request
    if request is None:
        return
    state = get_state(context)
    settings = state.settings
    if request.chat.id != settings.group_id:
        return

    chat_id = request.chat.id
    user = request.from_user
    link = request.invite_link
    if link is None or state.store.get_invite_by_url(link.invite_link) is None:
        await _decline(context.bot, chat_id, user.id)
        return
    if not state.store.bind_invite(link.invite_link, user.id):
        await _decline(context.bot, chat_id, user.id)
        await _alert_admin(context.bot, settings.admin_chat_id, user)
        return
    await _approve(context.bot, chat_id, user.id, link.invite_link)


def build_invite_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for invite-based join requests.

    Returns:
        Handlers to register on the PTB application.
    """
    return [ChatJoinRequestHandler(on_join_request)]
