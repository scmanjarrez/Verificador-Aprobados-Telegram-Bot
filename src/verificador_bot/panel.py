"""Inline-button admin console for the admin chat.

The '/admin' command shows a keyboard with read-only actions: membership
counts, a membership audit through Telethon and the roster check. Nothing
here bans, kicks or modifies members of the group.
"""

import io
import logging
from typing import Final

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    Update,
)
from telegram.ext import (
    BaseHandler,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot import audit
from verificador_bot.admin import estado_text, is_admin
from verificador_bot.roster import check_roster
from verificador_bot.state import AppState, get_state

_LOGGER: logging.Logger = logging.getLogger(__name__)
_AUDIT_RUNNING_KEY: Final[str] = "audit_running"
_CALLBACK_PREFIX: Final[str] = "ad:"
_MAX_TEXT_CHARS: Final[int] = 3500
_REPORT_FILENAME: Final[str] = "no_verificados.txt"
_PANEL_TEXT: Final[str] = "Panel de administración"
_TELETHON_HINT: Final[str] = (
    "Configura api-id y api-hash en la sección [telethon-settings]."
)
_SESSION_HINT: Final[str] = (
    "Sesión de Telethon no iniciada. Ejecuta en el servidor: "
    "uv run python -m verificador_bot.login"
)
_GROUP_HINT: Final[str] = (
    "La cuenta de Telethon no ve el grupo. Comprueba que es miembro "
    "del grupo de aprobados."
)
_AUDIT_FAILED_TEXT: Final[str] = (
    "La auditoría ha fallado. Revisa los logs del servidor."
)
_AUDIT_BUSY_TEXT: Final[str] = "Ya hay una auditoría en curso."


def _panel_keyboard() -> InlineKeyboardMarkup:
    """Build the inline keyboard of the admin console.

    Returns:
        The keyboard with the estado, audit and roster buttons.
    """
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📊 Estado",
                    callback_data=f"{_CALLBACK_PREFIX}estado",
                ),
            ],
            [
                InlineKeyboardButton(
                    "🔎 Auditar miembros",
                    callback_data=f"{_CALLBACK_PREFIX}audit",
                ),
            ],
            [
                InlineKeyboardButton(
                    "📋 Comprobar listado",
                    callback_data=f"{_CALLBACK_PREFIX}roster",
                ),
            ],
        ],
    )


async def on_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Reply with the admin console keyboard for admins only.

    Args:
        update: Incoming update carrying the '/admin' command.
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

    _ = await message.reply_text(
        _PANEL_TEXT,
        reply_markup=_panel_keyboard(),
    )


async def _send_estado(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
) -> None:
    """Send the membership counts to the admin chat.

    Args:
        context: Callback context of the current handler.
        chat_id: Admin chat identifier to reply to.
    """
    text = await estado_text(context)
    _ = await context.bot.send_message(chat_id=chat_id, text=text)


async def _send_roster(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
) -> None:
    """Send the roster check summary to the admin chat.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
    """
    text = check_roster(state.settings.roster_path)
    _ = await context.bot.send_message(chat_id=chat_id, text=text)


async def _send_report(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    text: str,
) -> None:
    """Send an audit report as text, or as a file when it is long.

    Args:
        context: Callback context of the current handler.
        chat_id: Admin chat identifier to reply to.
        text: Full audit report in plain text.
    """
    if len(text) <= _MAX_TEXT_CHARS:
        _ = await context.bot.send_message(chat_id=chat_id, text=text)
        return
    document = InputFile(
        io.BytesIO(text.encode()),
        filename=_REPORT_FILENAME,
    )
    _ = await context.bot.send_document(chat_id=chat_id, document=document)


async def _run_audit(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
) -> None:
    """Audit the group members and send the report to the admin chat.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
    """
    api_id = state.settings.telethon_api_id
    api_hash = state.settings.telethon_api_hash
    if api_id is None or api_hash is None:
        _ = await context.bot.send_message(
            chat_id=chat_id, text=_TELETHON_HINT
        )
        return

    running: bool = context.bot_data.get(_AUDIT_RUNNING_KEY, False)
    if running:
        _ = await context.bot.send_message(
            chat_id=chat_id, text=_AUDIT_BUSY_TEXT
        )
        return

    context.bot_data[_AUDIT_RUNNING_KEY] = True
    try:
        _ = await context.bot.send_message(chat_id=chat_id, text="Auditando…")
        members = await audit.fetch_members(
            api_id,
            api_hash,
            state.settings.telethon_session_path,
            state.settings.group_id,
        )
        unverified = audit.find_unverified(
            members,
            state.store.claimed_user_ids(),
        )
        report = audit.format_report(len(members), unverified)
        await _send_report(context, chat_id, report)
    except audit.SessionNotAuthorizedError:
        _ = await context.bot.send_message(chat_id=chat_id, text=_SESSION_HINT)
    except audit.GroupNotAccessibleError:
        _LOGGER.warning("audit group not accessible for telethon account")
        _ = await context.bot.send_message(chat_id=chat_id, text=_GROUP_HINT)
    except Exception as err:
        _LOGGER.exception(
            "audit failed error_type=%s",
            type(err).__name__,
        )
        _ = await context.bot.send_message(
            chat_id=chat_id,
            text=_AUDIT_FAILED_TEXT,
        )
    finally:
        context.bot_data[_AUDIT_RUNNING_KEY] = False


async def on_panel_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Run the admin console action selected with an inline button.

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

    chat_id = state.settings.admin_chat_id
    action = query.data.removeprefix(_CALLBACK_PREFIX)
    if action == "estado":
        await _send_estado(context, chat_id)
    elif action == "roster":
        await _send_roster(context, state, chat_id)
    elif action == "audit":
        await _run_audit(context, state, chat_id)


def build_panel_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for the '/admin' command and its buttons.

    Returns:
        The handlers to register on the application.
    """
    return [
        CommandHandler("admin", on_admin),
        CallbackQueryHandler(on_panel_callback, pattern=r"^ad:"),
    ]
