"""Resolve duplicate-access conflicts and report membership counts.

Conflict cards are sent to the admin chat with inline buttons. Only the
admin chat may act on them or request the '/estado' report.
"""

import html

from telegram import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot.config import Settings
from verificador_bot.state import AppState, get_state

_ACTIVE_STATUSES: frozenset[str] = frozenset(
    {
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    },
)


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


def _mention(user_id: int, label: str) -> str:
    """Build an HTML mention link for a Telegram account.

    Args:
        user_id: Telegram user identifier to mention.
        label: Visible text of the link, escaped before use.

    Returns:
        An HTML anchor pointing to the account.
    """
    return f'<a href="tg://user?id={user_id}">{html.escape(label)}</a>'


async def send_conflict_card(
    context: ContextTypes.DEFAULT_TYPE,
    conflict_id: int,
    new_user: User,
    owner_id: int,
    listed_name: str,
) -> None:
    """Post a conflict card with resolution buttons to the admin chat.

    Args:
        context: Callback context of the current handler.
        conflict_id: Database identifier of the conflict.
        new_user: Telegram user that attempted the duplicate claim.
        owner_id: Telegram user identifier that already holds the claim.
        listed_name: Name typed by the user, shown only in the admin chat.
    """
    state: AppState = get_state(context)
    text = (
        f"<b>Acceso duplicado</b> (conflicto {conflict_id})\n"
        f"Nombre: {html.escape(listed_name)}\n"
        f"Cuenta previa: {_mention(owner_id, str(owner_id))}\n"
        f"Cuenta nueva: {_mention(new_user.id, new_user.full_name)}"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Aprobar nueva (reasignar)",
                    callback_data=f"cf:ok:{conflict_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    "Aprobar y expulsar anterior",
                    callback_data=f"cf:kick:{conflict_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    "Rechazar",
                    callback_data=f"cf:no:{conflict_id}",
                ),
            ],
        ],
    )
    _ = await context.bot.send_message(
        chat_id=state.settings.admin_chat_id,
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def _approve_and_reassign(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    token: str,
    user_id: int,
) -> str:
    """Move the claim to a user and approve their pending join request.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        token: HMAC token whose claim is reassigned.
        user_id: Telegram user identifier taking over the claim.

    Returns:
        A short human-readable result for the admin card.
    """
    state.store.reassign_claim(token, user_id)
    try:
        _ = await context.bot.approve_chat_join_request(
            chat_id=state.settings.group_id,
            user_id=user_id,
        )
    except TelegramError:
        await _notify_user(
            context,
            user_id,
            "No se pudo aprobar tu solicitud. Vuelve a pedir acceso "
            "desde el enlace del grupo.",
        )
        return "claim reasignado; solicitud caducada, usuario avisado"
    return "claim reasignado y solicitud aprobada"


async def _notify_user(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    text: str,
) -> None:
    """Send a private message to a user, ignoring delivery failures.

    Args:
        context: Callback context of the current handler.
        user_id: Telegram user identifier to notify.
        text: Message body to send.
    """
    try:
        _ = await context.bot.send_message(chat_id=user_id, text=text)
    except TelegramError:
        return


async def _resolve(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    action: str,
    conflict_user_id: int,
    token: str,
) -> str:
    """Apply the admin decision to a conflict.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        action: Decision code: 'ok', 'kick' or 'no'.
        conflict_user_id: Telegram user that made the duplicate attempt.
        token: HMAC token of the conflict.

    Returns:
        A short human-readable result for the admin card.
    """
    if action == "no":
        try:
            _ = await context.bot.decline_chat_join_request(
                chat_id=state.settings.group_id,
                user_id=conflict_user_id,
            )
        except TelegramError:
            return "rechazado (solicitud ya no existe)"
        return "rechazado"

    claim = state.store.get_claim(token)
    result = await _approve_and_reassign(
        context,
        state,
        token,
        conflict_user_id,
    )
    if action == "ok" or claim is None:
        return result

    try:
        _ = await context.bot.ban_chat_member(
            chat_id=state.settings.group_id,
            user_id=claim.user_id,
        )
        _ = await context.bot.unban_chat_member(
            chat_id=state.settings.group_id,
            user_id=claim.user_id,
            only_if_banned=True,
        )
    except TelegramError:
        return f"{result}; no se pudo expulsar la cuenta previa"
    return f"{result}; cuenta previa expulsada"


def _card_text(query: CallbackQuery) -> str:
    """Return the HTML text of the card a callback belongs to.

    Args:
        query: Callback query that triggered the handler.

    Returns:
        The card HTML, or an empty string if the message is unavailable.
    """
    message = query.message
    if isinstance(message, Message):
        return message.text_html
    return ""


async def on_conflict_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Handle an admin decision on a conflict card.

    Args:
        update: Incoming update carrying the callback query.
        context: Callback context of the current handler.
    """
    query = update.callback_query
    if query is None or query.data is None:
        return
    state = get_state(context)
    chat = update.effective_chat
    if chat is None or not is_admin(
        state.settings,
        chat.id,
        query.from_user.id,
    ):
        await query.answer("No autorizado", show_alert=True)
        return
    await query.answer()

    _, action, raw_id = query.data.split(":", maxsplit=2)
    conflict_id = int(raw_id)
    conflict = state.store.pop_conflict(conflict_id)
    base = _card_text(query)
    if conflict is None:
        result = "ya resuelto"
    else:
        result = await _resolve(
            context,
            state,
            action,
            conflict.user_id,
            conflict.token,
        )
    _ = await query.edit_message_text(
        text=f"{base}\n\n<b>Resultado:</b> {html.escape(result)}",
        parse_mode=ParseMode.HTML,
        reply_markup=None,
    )


async def estado_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Build the membership counts report for the admin chat.

    Args:
        context: Callback context of the current handler.

    Returns:
        The report with member, verified and pending counts only.
    """
    state = get_state(context)
    group_id = state.settings.group_id
    total = await context.bot.get_chat_member_count(group_id)
    admins = await context.bot.get_chat_administrators(group_id)
    humans = max(total - len(admins), 0)

    active = 0
    for user_id in state.store.claimed_user_ids():
        try:
            member = await context.bot.get_chat_member(group_id, user_id)
        except TelegramError:
            continue
        if member.status in _ACTIVE_STATUSES:
            active += 1

    return (
        f"Miembros sin admins ni bots: {humans}\n"
        f"Verificados activos: {active}\n"
        f"Pendientes de verificar: {max(humans - active, 0)}"
    )


async def on_estado(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Reply with membership counts for the admin chat only.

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

    _ = await message.reply_text(await estado_text(context))


def build_admin_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for conflict callbacks and the '/estado' command.

    Returns:
        The handlers to register on the application.
    """
    return [
        CallbackQueryHandler(on_conflict_callback, pattern=r"^cf:"),
        CommandHandler("estado", on_estado),
    ]
