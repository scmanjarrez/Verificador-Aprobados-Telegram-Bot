"""Telegram handlers for the /start, /ayuda and /fuente commands.

/start explains how to obtain the personal invite link: the identity is
verified in the external web, which then hands out the link.
"""

import html
import logging
from typing import Final

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ChatType, ParseMode
from telegram.ext import (
    BaseHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot.admin import is_admin
from verificador_bot.commands import admin_keyboard, help_text
from verificador_bot.config import Settings
from verificador_bot.offline import START_PREFIX, handle_offline_start
from verificador_bot.state import get_state
from verificador_bot.ticket_views import TICKET_NEW_DATA

_LOGGER: logging.Logger = logging.getLogger(__name__)

_NO_URL_TEXT: Final[str] = "Pide a la organización el enlace de verificación."
_INVITE_TEXT: Final[str] = (
    "Tras verificarte recibirás un enlace personal de invitación de "
    "<b>un solo uso</b>."
)
_OFFLINE_TEXT: Final[str] = (
    "¿Sin certificado? Pulsa “🙋 No tengo certificado 🙋” y describe tu "
    "caso; un admin lo revisará."
)
_ADMIN_KEYBOARD_TEXT: Final[str] = "Teclado de admin activo."
_BUTTON_PROMPT_TEXT: Final[str] = (
    "👇 Pulsa el botón de abajo 👇 para verificar tu identidad con "
    "certificado digital"
)
REPO_URL: Final[str] = (
    "https://github.com/scmanjarrez/Verificador-Aprobados-Telegram-Bot"
)


def _repo_keyboard() -> InlineKeyboardMarkup:
    """Build the inline keyboard linking to the source repository.

    Returns:
        A keyboard with a single button pointing to REPO_URL.
    """
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("Código fuente (GitHub)", url=REPO_URL)]],
    )


def _verification_keyboard(
    settings: Settings,
) -> InlineKeyboardMarkup | None:
    """Build the inline keyboard of the /start message.

    The first row links to the verification web when a URL is configured.
    The second row opens a support ticket when the offline web is set.

    Args:
        settings: Application settings with the verification and offline
            URLs.

    Returns:
        The keyboard with one row per available option, or None when no
        option is available.
    """
    rows: list[list[InlineKeyboardButton]] = []
    if settings.verification_url:
        verify = InlineKeyboardButton(
            "➡️ Verificar mi identidad ⬅️",
            url=settings.verification_url,
        )
        rows.append([verify])
    if settings.offline_web_url:
        ticket = InlineKeyboardButton(
            "🙋 No tengo certificado 🙋",
            callback_data=TICKET_NEW_DATA,
        )
        rows.append([ticket])
    return InlineKeyboardMarkup(rows) if rows else None


async def on_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Explain how to get the personal invite link to the group.

    Only private chats are answered. The text includes the verification
    URL when one is configured. A start payload with the offline prefix
    is delegated to the offline redemption flow.

    Args:
        update: Incoming /start command.
        context: Callback context of the current handler.
    """
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return
    if chat.type != ChatType.PRIVATE:
        return
    if context.args and context.args[0].startswith(START_PREFIX):
        payload = context.args[0][len(START_PREFIX) :]
        await handle_offline_start(update, context, payload)
        return
    settings = get_state(context).settings
    convocatoria = html.escape(settings.convocatoria)
    if settings.verification_url:
        url = html.escape(settings.verification_url, quote=True)
        link = f'<a href="{url}">verificar tu identidad</a>'
    else:
        link = "verificar tu identidad"
    intro = (
        f"Para acceder al grupo de {convocatoria} debes antes {link} "
        "mediante certificado digital, sólo a modo de consulta "
        "comparando con la lista de aprobados."
    )
    lines = [intro]
    if not settings.verification_url:
        lines.append(_NO_URL_TEXT)
    lines.append(_INVITE_TEXT)
    if settings.offline_web_url:
        lines.append(_OFFLINE_TEXT)
    if settings.verification_url:
        lines.append(_BUTTON_PROMPT_TEXT)
    _ = await message.reply_text(
        "\n\n".join(lines),
        reply_markup=_verification_keyboard(settings),
        parse_mode=ParseMode.HTML,
    )
    user = update.effective_user
    if user is not None and is_admin(settings, chat.id, user.id):
        _ = await message.reply_text(
            _ADMIN_KEYBOARD_TEXT,
            reply_markup=admin_keyboard(),
        )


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
        reply_markup=admin_keyboard() if admin else None,
        parse_mode=ParseMode.HTML,
    )


async def on_source(
    update: Update,
    _context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Reply with a button linking to the source repository.

    Args:
        update: Incoming /fuente command.
        _context: Callback context of the current handler, unused.
    """
    message = update.effective_message
    if message is None:
        return
    _ = await message.reply_text(
        "Código fuente del bot:",
        reply_markup=_repo_keyboard(),
    )


def build_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for the /start, /ayuda and /fuente commands.

    Returns:
        Handlers to register on the PTB application.
    """
    return [
        CommandHandler("start", on_start),
        CommandHandler("ayuda", on_help),
        CommandHandler("fuente", on_source),
    ]
