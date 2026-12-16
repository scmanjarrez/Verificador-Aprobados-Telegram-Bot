"""Inline-button admin console for the admin chat.

The '/admin' command shows a keyboard with membership counts, a membership
audit through Telethon, warnings and removal of unverified members, and
the roster check. Warnings and removals only run after an explicit press,
and removals need a second confirmation before they happen.
"""

import io
import logging
import time
from collections.abc import Awaitable, Callable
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

from verificador_bot import audit, members
from verificador_bot.admin import estado_text, is_admin
from verificador_bot.roster import check_roster
from verificador_bot.state import AppState, get_state

_LOGGER: logging.Logger = logging.getLogger(__name__)
_AUDIT_RUNNING_KEY: Final[str] = "audit_running"
_KICK_PREVIEW_KEY: Final[str] = "kick_preview_at"
_KICK_PREVIEW_TTL: Final[float] = 600.0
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
_NOBODY_TEXT: Final[str] = "No hay nadie sin verificar."
_KICK_EXPIRED_TEXT: Final[str] = (
    "La confirmación caducó. Pulsa Expulsar de nuevo."
)
_KICK_CANCELLED_TEXT: Final[str] = "Expulsión cancelada."
_NO_SERVICE_TEXT: Final[str] = (
    "No hay mensajes de entrada o salida que borrar."
)
_CLEAN_PERMISSION_HINT: Final[str] = (
    "Comprueba que el bot tiene el permiso Eliminar mensajes."
)


def _button(label: str, action: str) -> InlineKeyboardButton:
    """Build an inline button bound to an admin console action.

    Args:
        label: Text shown on the button.
        action: Action name appended to the callback prefix.

    Returns:
        The inline button with its callback data.
    """
    return InlineKeyboardButton(
        label,
        callback_data=f"{_CALLBACK_PREFIX}{action}",
    )


def _panel_keyboard() -> InlineKeyboardMarkup:
    """Build the inline keyboard of the admin console.

    Returns:
        The keyboard with the estado, audit, warn, kick, roster and
        service message cleanup buttons.
    """
    return InlineKeyboardMarkup(
        [
            [
                _button("📊 Estado", "estado"),
                _button("🔎 Auditar miembros", "audit"),
            ],
            [
                _button("📣 Avisar no verificados", "warn"),
                _button("🚫 Expulsar no verificados", "kick"),
            ],
            [
                _button("⏹ Cancelar expulsión automática", "warncancel"),
            ],
            [
                _button("📋 Comprobar listado", "roster"),
                _button("🧹 Limpiar mensajes de servicio", "clean"),
            ],
        ],
    )


def _kick_confirm_keyboard(count: int) -> InlineKeyboardMarkup:
    """Build the confirmation keyboard of a pending removal.

    Args:
        count: Number of unverified members that would be removed.

    Returns:
        The keyboard with the confirm and cancel buttons.
    """
    return InlineKeyboardMarkup(
        [
            [
                _button(f"Confirmar expulsión ({count})", "kickok"),
                _button("Cancelar", "kickno"),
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


async def _unverified(
    state: AppState,
    api_id: int,
    api_hash: str,
) -> tuple[int, list[audit.Member]]:
    """Fetch the group members and select those without verification.

    Config admins and users holding a claim are never selected.

    Args:
        state: Shared application state.
        api_id: Telethon application identifier.
        api_hash: Telethon application hash.

    Returns:
        The total number of audited members and the unverified ones.
    """
    group_members = await audit.fetch_members(
        api_id,
        api_hash,
        state.settings.telethon_session_path,
        state.settings.group_id,
    )
    exempt = state.store.claimed_user_ids() | frozenset(
        state.settings.admin_ids,
    )
    unverified = audit.find_unverified(group_members, exempt)
    return len(group_members), unverified


async def _audit_job(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    api_id: int,
    api_hash: str,
) -> None:
    """Audit the group members and send the report to the admin chat.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        api_id: Telethon application identifier.
        api_hash: Telethon application hash.
    """
    _ = await context.bot.send_message(chat_id=chat_id, text="Auditando…")
    total, unverified = await _unverified(state, api_id, api_hash)
    report = audit.format_report(total, unverified)
    await _send_report(context, chat_id, report)


async def _warn_job(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    api_id: int,
    api_hash: str,
) -> None:
    """Warn the unverified members privately and in the group.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        api_id: Telethon application identifier.
        api_hash: Telethon application hash.
    """
    _, unverified = await _unverified(state, api_id, api_hash)
    pending = state.store.warned_user_ids()
    new = [member for member in unverified if member.user_id not in pending]
    already = len(unverified) - len(new)
    if not new:
        _ = await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"Nadie nuevo que avisar. Ya avisados y pendientes: {already}."
            ),
        )
        return
    grace_seconds = state.settings.verification_grace_seconds
    result = await members.warn_unverified(
        context.bot,
        state.settings.group_id,
        new,
        grace_seconds,
    )
    _ = state.store.add_warnings(member.user_id for member in new)
    grace = members.format_duration(grace_seconds)
    _ = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"Avisados por privado: {result.dm_sent}. "
            f"Mencionados en el grupo: {result.mentioned}. "
            f"Ya avisados antes: {already}. "
            f"Quien siga sin verificar dentro de {grace} "
            "será expulsado automáticamente."
        ),
    )


async def _kick_preview_job(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    api_id: int,
    api_hash: str,
) -> None:
    """Show the unverified members and ask for removal confirmation.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        api_id: Telethon application identifier.
        api_hash: Telethon application hash.
    """
    total, unverified = await _unverified(state, api_id, api_hash)
    if not unverified:
        _ = await context.bot.send_message(chat_id=chat_id, text=_NOBODY_TEXT)
        return
    count = len(unverified)
    await _send_report(
        context, chat_id, audit.format_report(total, unverified)
    )
    _ = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"Se expulsará a {count} miembros sin verificar. "
            "Revisa la lista y confirma."
        ),
        reply_markup=_kick_confirm_keyboard(count),
    )
    context.bot_data[_KICK_PREVIEW_KEY] = time.monotonic()


async def _kick_job(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    api_id: int,
    api_hash: str,
) -> None:
    """Remove the unverified members after a fresh confirmed scan.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        api_id: Telethon application identifier.
        api_hash: Telethon application hash.
    """
    started: float | None = context.bot_data.get(_KICK_PREVIEW_KEY)
    context.bot_data[_KICK_PREVIEW_KEY] = None
    if started is None or time.monotonic() - started > _KICK_PREVIEW_TTL:
        _ = await context.bot.send_message(
            chat_id=chat_id,
            text=_KICK_EXPIRED_TEXT,
        )
        return
    _, unverified = await _unverified(state, api_id, api_hash)
    if not unverified:
        _ = await context.bot.send_message(chat_id=chat_id, text=_NOBODY_TEXT)
        return
    result = await members.kick_unverified(
        context.bot,
        state.settings.group_id,
        unverified,
    )
    _ = state.store.clear_warnings(member.user_id for member in unverified)
    _ = await context.bot.send_message(
        chat_id=chat_id,
        text=f"Expulsados: {result.removed}. Fallidos: {result.failed}.",
    )


async def _clean_job(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    api_id: int,
    api_hash: str,
) -> None:
    """Delete the join and leave service messages of the group.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        api_id: Telethon application identifier.
        api_hash: Telethon application hash.
    """
    ids = await audit.fetch_service_message_ids(
        api_id,
        api_hash,
        state.settings.telethon_session_path,
        state.settings.group_id,
    )
    if not ids:
        _ = await context.bot.send_message(
            chat_id=chat_id,
            text=_NO_SERVICE_TEXT,
        )
        return
    result = await members.delete_messages(
        context.bot,
        state.settings.group_id,
        ids,
    )
    text = (
        f"Avisos de entrada/salida encontrados: {len(ids)}. "
        f"Borrados: {result.deleted}. "
        f"No se pudieron borrar: {result.failed}."
    )
    if result.failed > 0 and result.reason:
        text = f"{text} Motivo de Telegram: {result.reason}."
    if result.deleted == 0 and result.failed > 0:
        text = f"{text}\n{_CLEAN_PERMISSION_HINT}"
    _ = await context.bot.send_message(chat_id=chat_id, text=text)


async def _run_guarded(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    job: Callable[[int, str], Awaitable[None]],
) -> None:
    """Run a Telethon-backed admin job with a single-flight guard.

    Only one audit, warning or removal runs at a time. Telethon errors are
    reported to the admin chat instead of being raised.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        job: Coroutine factory receiving the Telethon api id and hash.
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
        await job(api_id, api_hash)
    except audit.SessionNotAuthorizedError:
        _ = await context.bot.send_message(chat_id=chat_id, text=_SESSION_HINT)
    except audit.GroupNotAccessibleError:
        _LOGGER.warning("audit group not accessible for telethon account")
        _ = await context.bot.send_message(chat_id=chat_id, text=_GROUP_HINT)
    except Exception as err:
        _LOGGER.exception(
            "admin telethon job failed error_type=%s",
            type(err).__name__,
        )
        _ = await context.bot.send_message(
            chat_id=chat_id,
            text=_AUDIT_FAILED_TEXT,
        )
    finally:
        context.bot_data[_AUDIT_RUNNING_KEY] = False


_TelethonJob = Callable[
    [ContextTypes.DEFAULT_TYPE, AppState, int, int, str],
    Awaitable[None],
]
_TELETHON_JOBS: Final[dict[str, _TelethonJob]] = {
    "audit": _audit_job,
    "warn": _warn_job,
    "kick": _kick_preview_job,
    "kickok": _kick_job,
    "clean": _clean_job,
}


async def _run_telethon_action(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
    action: str,
) -> None:
    """Run the guarded Telethon job bound to an admin console action.

    Args:
        context: Callback context of the current handler.
        state: Shared application state.
        chat_id: Admin chat identifier to reply to.
        action: Callback action name without the callback prefix.
    """
    job = _TELETHON_JOBS[action]
    await _run_guarded(
        context,
        state,
        chat_id,
        lambda api_id, api_hash: job(
            context, state, chat_id, api_id, api_hash
        ),
    )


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
    elif action == "warncancel":
        cleared = state.store.clear_warnings()
        _ = await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"Expulsión automática cancelada. Avisos borrados: {cleared}."
            ),
        )
    elif action == "kickok":
        await query.edit_message_reply_markup(reply_markup=None)
        await _run_telethon_action(context, state, chat_id, action)
    elif action in _TELETHON_JOBS:
        await _run_telethon_action(context, state, chat_id, action)
    elif action == "kickno":
        context.bot_data[_KICK_PREVIEW_KEY] = None
        await query.edit_message_text(
            _KICK_CANCELLED_TEXT,
            reply_markup=None,
        )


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
