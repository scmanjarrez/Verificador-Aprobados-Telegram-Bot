"""Telegram handlers for join requests and the verification dialogue.

A user who requests to join the group receives a private message and
replies with a name and four digits. Valid pairs are approved, unknown
pairs are counted as failures, and duplicated pairs go to the admins.
Typed text is never logged or stored.
"""

import logging
from typing import Final

from telegram import Message, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    ChatJoinRequestHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from verificador_bot.admin import is_admin, send_conflict_card
from verificador_bot.commands import help_text
from verificador_bot.normalize import parse_digits
from verificador_bot.state import AppState, get_state
from verificador_bot.verify import Duplicate, NotFound, Ok

_LOGGER: logging.Logger = logging.getLogger(__name__)

ASK: Final[int] = 0
_PENDING_KEY: Final[str] = "pending"
_MEMBER_STATUSES: Final[frozenset[str]] = frozenset(
    {"member", "administrator", "creator"},
)
_PRIVACY_NOTICE: Final[str] = (
    "Lo que escribas no se guarda; solo se comprueba contra el "
    "listado oficial."
)
EXAMPLE_TEXT: Final[str] = "Ejemplo: Juan Fulano Mengano 1234"
ASK_TEXT: Final[str] = (
    "Escribe en UN solo mensaje tu nombre y apellidos y las 4 cifras "
    "visibles del DNI/NIE, tal como aparecen en el listado oficial. "
    "El orden de nombre y apellidos no importa; las tildes son "
    f"opcionales.\n\n{EXAMPLE_TEXT}"
)
_HELP_HINT: Final[str] = "Usa /ayuda para ver los comandos."
_REPROMPT_TEXT: Final[str] = f"No he encontrado las 4 cifras.\n\n{ASK_TEXT}"


def _pending(
    context: ContextTypes.DEFAULT_TYPE,
) -> dict[int, tuple[int, int]]:
    """Return the in-memory map of pending join requests.

    Args:
        context: Callback context of the current handler.

    Returns:
        Map from user identifier to (group chat id, user chat id).
    """
    pending: dict[int, tuple[int, int]] = context.bot_data.setdefault(
        _PENDING_KEY,
        {},
    )
    return pending


async def _is_member(
    context: ContextTypes.DEFAULT_TYPE,
    group_id: int,
    user_id: int,
) -> bool:
    """Tell whether a user is currently a member of the group.

    Args:
        context: Callback context of the current handler.
        group_id: Telegram identifier of the group.
        user_id: Telegram identifier of the user.

    Returns:
        True if the user is a member, administrator or creator.
    """
    try:
        member = await context.bot.get_chat_member(group_id, user_id)
    except TelegramError:
        _LOGGER.warning("membership check failed user_id=%s", user_id)
        return False
    return member.status in _MEMBER_STATUSES


async def _handle_ok(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    token: str,
    user_id: int,
) -> int:
    """Store the claim and approve or confirm the user.

    Args:
        message: Private message sent by the user.
        context: Callback context of the current handler.
        token: HMAC token of the verified roster entry.
        user_id: Telegram identifier of the user.

    Returns:
        The conversation state that ends the dialogue.
    """
    state = get_state(context)
    if state.store.get_claim(token) is None:
        state.store.add_claim(token, user_id)
    state.attempts.reset(user_id)
    _LOGGER.info("verified user_id=%s", user_id)

    entry = _pending(context).pop(user_id, None)
    if entry is not None:
        group_id, _ = entry
        try:
            _ = await context.bot.approve_chat_join_request(group_id, user_id)
        except TelegramError:
            _LOGGER.warning("approve failed user_id=%s", user_id)
            _ = await message.reply_text(
                "No se pudo aprobar la solicitud. Vuelve a pedir acceso "
                "con el enlace del grupo.",
            )
            return ConversationHandler.END
        _ = await message.reply_text("Verificado. Solicitud aprobada.")
        return ConversationHandler.END

    if await _is_member(context, state.settings.group_id, user_id):
        _ = await message.reply_text("Verificado. Ya eres miembro del grupo.")
    else:
        _ = await message.reply_text(
            "Verificado. Pide acceso al grupo con el enlace de invitación.",
        )
    return ConversationHandler.END


async def _handle_not_found(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
) -> int:
    """Count a failed attempt and decline when attempts run out.

    Args:
        message: Private message sent by the user.
        context: Callback context of the current handler.
        user_id: Telegram identifier of the user.

    Returns:
        ASK to keep the dialogue open, or the end state when exhausted.
    """
    state: AppState = get_state(context)
    failures = state.attempts.register_failure(user_id)
    _LOGGER.info("failed attempt user_id=%s failures=%s", user_id, failures)
    if not state.attempts.exhausted(user_id):
        remaining = max(state.settings.max_attempts - failures, 0)
        _ = await message.reply_text(
            f"No figuras en el listado. Te quedan {remaining} intentos.",
        )
        return ASK

    entry = _pending(context).pop(user_id, None)
    if entry is not None:
        group_id, _ = entry
        try:
            _ = await context.bot.decline_chat_join_request(group_id, user_id)
        except TelegramError:
            _LOGGER.warning("decline failed user_id=%s", user_id)
    _ = await message.reply_text(
        "Has agotado los intentos. Contacta con un admin.",
    )
    return ConversationHandler.END


async def _handle_duplicate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    token: str,
    owner_id: int,
    name: str,
) -> int:
    """Send a conflict card to the admins for manual review.

    Args:
        update: Incoming private text message from the user.
        context: Callback context of the current handler.
        token: HMAC token of the contested roster entry.
        owner_id: Telegram identifier of the current claim owner.
        name: Name typed by the user.

    Returns:
        The conversation state that ends the dialogue.
    """
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return ConversationHandler.END
    state = get_state(context)
    conflict_id = state.store.add_conflict(token, user.id)
    _LOGGER.info("conflict recorded user_id=%s", user.id)
    await send_conflict_card(
        context,
        conflict_id,
        user,
        owner_id,
        name,
    )
    _ = await message.reply_text(
        "Tu caso requiere revisión manual por un admin.",
    )
    return ConversationHandler.END


async def on_join_request(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Open a private dialogue with a user who requested to join.

    Ignores requests for other chats. Stores the pending request in
    memory and asks the user to send /start to start the verification.

    Args:
        update: Incoming update carrying the join request.
        context: Callback context of the current handler.
    """
    request = update.chat_join_request
    if request is None:
        return
    state = get_state(context)
    if request.chat.id != state.settings.group_id:
        return
    user_id = request.from_user.id
    _pending(context)[user_id] = (request.chat.id, request.user_chat_id)
    try:
        _ = await context.bot.send_message(
            chat_id=request.user_chat_id,
            text=f"{_PRIVACY_NOTICE}\n\n{ASK_TEXT}",
        )
    except TelegramError:
        _LOGGER.warning("cannot message user_id=%s", user_id)
        return
    _LOGGER.info("join request received user_id=%s", user_id)


async def on_start(
    update: Update,
    _context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """Ask a private user for their name and digits.

    Args:
        update: Incoming /start or /verificar command.
        _context: Callback context of the current handler, unused.

    Returns:
        The ASK state to wait for the user's answer.
    """
    if update.effective_message is not None:
        _ = await update.effective_message.reply_text(
            f"{_PRIVACY_NOTICE}\n\n{ASK_TEXT}\n\n{_HELP_HINT}",
        )
    return ASK


async def on_help(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Reply with the commands available to the user.

    Args:
        update: Incoming /ayuda command.
        context: Callback context of the current handler.
    """
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if message is None or user is None or chat is None:
        return
    state = get_state(context)
    admin = is_admin(state.settings, chat.id, user.id)
    _ = await message.reply_text(
        help_text(admin=admin),
        parse_mode=ParseMode.HTML,
    )


async def on_pending_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """Verify the first text of a user with a pending join request.

    Users without a pending join request are ignored. Pending users get
    their text verified at once, so the first message is not lost.

    Args:
        update: Incoming private text message.
        context: Callback context of the current handler.

    Returns:
        The state returned by on_answer for pending users, otherwise the
        end state so that nothing is started.
    """
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return ConversationHandler.END
    if user.id not in _pending(context):
        return ConversationHandler.END
    return await on_answer(update, context)


async def on_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Verify the name and digits sent by the user.

    Invalid input is reprompted without counting as a failed attempt.

    Args:
        update: Incoming private text message.
        context: Callback context of the current handler.

    Returns:
        The conversation state for the next step.
    """
    message = update.effective_message
    user = update.effective_user
    if message is None or message.text is None or user is None:
        return ASK
    text = message.text
    digits = parse_digits(text)
    if digits is None:
        _ = await message.reply_text(_REPROMPT_TEXT)
        return ASK
    name = text.replace(digits, " ").strip()
    if not name:
        _ = await message.reply_text(_REPROMPT_TEXT)
        return ASK

    state = get_state(context)
    result = state.verifier.check(name, digits, user.id)
    match result:
        case Ok(token=token):
            return await _handle_ok(message, context, token, user.id)
        case NotFound():
            return await _handle_not_found(message, context, user.id)
        case Duplicate(token=token, owner_id=owner_id):
            return await _handle_duplicate(
                update,
                context,
                token,
                owner_id,
                name,
            )


def build_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for join requests and verification.

    Returns:
        Handlers to register on the PTB application.
    """
    private = filters.ChatType.PRIVATE
    conversation = ConversationHandler(
        entry_points=[
            CommandHandler("start", on_start, filters=private),
            CommandHandler("verificar", on_start, filters=private),
            MessageHandler(
                private & filters.TEXT & ~filters.COMMAND,
                on_pending_text,
            ),
        ],
        states={
            ASK: [
                MessageHandler(
                    private & filters.TEXT & ~filters.COMMAND,
                    on_answer,
                ),
            ],
        },
        fallbacks=[],
    )
    help_command = CommandHandler[ContextTypes.DEFAULT_TYPE, object](
        "ayuda",
        on_help,
    )
    return [
        ChatJoinRequestHandler(on_join_request),
        help_command,
        conversation,
    ]
