"""Pure helpers for offline verification codes.

Builds the hashes, MACs and codes used to verify a record without
contacting the server. Every function here is deterministic except
'generate_code', which draws its characters from the 'secrets' module.
"""

import base64
import hashlib
import hmac
import html
import logging
import re
import secrets
from contextlib import suppress
from pathlib import Path

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
    User,
)
from telegram.constants import ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    BaseHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot.admin import is_admin, notify_admins
from verificador_bot.config import Settings
from verificador_bot.normalize import canonical_key, token
from verificador_bot.roster import read_entries
from verificador_bot.state import get_state
from verificador_bot.store import BindResult, InviteLink, Store
from verificador_bot.ticket_views import refresh_cards

_LOGGER: logging.Logger = logging.getLogger(__name__)

_CODE_ALPHABET: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
_CODE_LENGTH: int = 8
_CODE_PATTERN: re.Pattern[str] = re.compile(r"[A-Z2-7]{8}")
_STRIPPED_CHARS: str = "- "
_TRUNCATE_BYTES: int = 16
START_PREFIX: str = "off_"
_PAYLOAD_PATTERN: re.Pattern[str] = re.compile(r"[A-Za-z0-9_-]{44}")
_HASH_LENGTH: int = 22
_GENERIC_ERROR: str = "Código no válido o caducado."
_NETWORK_ERROR_TEXT: str = "Error de red, vuelve a pulsar el botón de la web."
_UNAVAILABLE_TEXT: str = "Método offline no disponible."
_NOT_ON_ROSTER_TEXT: str = "No apareces en el listado."
_SECONDS_PER_HOUR: int = 3600


def _b64url(data: bytes) -> str:
    """Encode bytes as base64url without padding.

    Args:
        data: The raw bytes to encode.

    Returns:
        The base64url text with trailing '=' characters removed.
    """
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def offline_hash(key: str) -> str:
    """Return the public hash of a canonical key.

    Takes the first 16 bytes of the SHA-256 digest of the UTF-8 key and
    encodes them as base64url without padding.

    Args:
        key: The canonical key produced by 'canonical_key'.

    Returns:
        A 22 character base64url string.
    """
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return _b64url(digest[:_TRUNCATE_BYTES])


def offline_mac(code_key: str, code: str, h: str) -> str:
    """Compute the MAC binding a code to a hash.

    Signs the message 'code|h' with HMAC-SHA256 keyed by the code key and
    keeps the first 16 bytes of the digest, encoded as base64url.

    Args:
        code_key: Secret key used as the HMAC key.
        code: The eight character verification code.
        h: The hash returned by 'offline_hash'.

    Returns:
        A 22 character base64url string.
    """
    message = f"{code}|{h}".encode()
    digest = hmac.new(
        code_key.encode("utf-8"),
        message,
        hashlib.sha256,
    ).digest()
    return _b64url(digest[:_TRUNCATE_BYTES])


def normalize_code(raw: str) -> str | None:
    """Normalize a user typed verification code.

    Removes hyphens and spaces and uppercases the remaining text.

    Args:
        raw: The code as typed by the user.

    Returns:
        The normalized code if it is 8 characters from A-Z and 2-7,
        otherwise None.
    """
    cleaned = raw.translate(str.maketrans("", "", _STRIPPED_CHARS))
    candidate = cleaned.upper()
    if _CODE_PATTERN.fullmatch(candidate) is None:
        return None
    return candidate


def generate_code() -> str:
    """Generate a random verification code.

    Draws eight characters from the A-Z and 2-7 alphabet using the
    'secrets' module.

    Returns:
        An eight character code string.
    """
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def find_roster_keys(roster_path: Path, h: str) -> list[str]:
    """Return the distinct canonical keys of the roster matching a hash.

    Duplicated records with the same canonical key count only once.

    Args:
        roster_path: Path to the UTF-8 TXT roster.
        h: The public hash sent by the offline web.

    Returns:
        The distinct canonical keys whose offline hash equals h, in
        file order.
    """
    keys = (canonical_key(e.name, e.digits) for e in read_entries(roster_path))
    return list(dict.fromkeys(key for key in keys if offline_hash(key) == h))


def _mention(user: User) -> str:
    """Build an HTML mention that links to the user profile.

    Args:
        user: Telegram user to mention.

    Returns:
        An HTML anchor with the escaped first name of the user.
    """
    return (
        f'<a href="tg://user?id={user.id}">{html.escape(user.first_name)}</a>'
    )


def _join_keyboard(url: str) -> InlineKeyboardMarkup:
    """Build the keyboard that opens the personal invite link.

    Args:
        url: Invite link the button opens.

    Returns:
        A keyboard with a single button pointing to url.
    """
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("➡️ Unirme al grupo ⬅️", url=url)]],
    )


def _verifier_keyboard(url: str) -> InlineKeyboardMarkup:
    """Build the keyboard that opens the offline verification web.

    Args:
        url: Verification URL the button opens.

    Returns:
        A keyboard with a single button pointing to url.
    """
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("➡️ Abrir verificador ⬅️", url=url)]],
    )


def format_code(code: str) -> str:
    """Split an offline code in two halves separated by a hyphen.

    Args:
        code: Normalized eight character code.

    Returns:
        The code written as 'XXXX-XXXX'.
    """
    return f"{code[:4]}-{code[4:]}"


def _log_rejected(flow: str, user_id: int, reason: str) -> None:
    """Log why an offline request was refused, without personal data.

    Args:
        flow: Offline flow that refused the request, 'start' or 'redeem'.
        user_id: Telegram identifier of the user who sent the request.
        reason: Short snake_case reason of the refusal.
    """
    _LOGGER.info(
        "offline %s rejected user_id=%s reason=%s",
        flow,
        user_id,
        reason,
    )


async def on_codigo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Create an offline code for the admin in their private chat.

    Non admin users get no reply. The code is shown once with its
    validity period.

    Args:
        update: Incoming /codigo command.
        context: Callback context of the current handler.
    """
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    state = get_state(context)
    settings = state.settings
    if not is_admin(settings, chat.id, user.id):
        return
    if not settings.offline_web_url:
        _ = await message.reply_text(_UNAVAILABLE_TEXT)
        return
    code = generate_code()
    state.store.add_code(code, user.id)
    _LOGGER.info("offline code issued admin_id=%s", user.id)
    hours = settings.offline_code_ttl_seconds // _SECONDS_PER_HOUR
    _ = await message.reply_text(
        f"<code>{format_code(code)}</code>\nCaduca en {hours} h.",
        parse_mode=ParseMode.HTML,
    )


async def on_offline(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Bind an offline code to the user and offer the verifier button.

    Only private chats are answered. Every unusable code gets the same
    generic error, and a code bound to another user alerts the admins.

    Args:
        update: Incoming /offline command.
        context: Callback context of the current handler.
    """
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type != ChatType.PRIVATE:
        return
    state = get_state(context)
    settings = state.settings
    if not settings.offline_web_url:
        _log_rejected("redeem", user.id, "disabled")
        _ = await message.reply_text(_UNAVAILABLE_TEXT)
        return
    code = normalize_code(" ".join(context.args or []))
    if code is None:
        _log_rejected("redeem", user.id, "bad_code_format")
        _ = await message.reply_text(_GENERIC_ERROR)
        return
    result = state.store.bind_code(
        code,
        user.id,
        settings.offline_code_ttl_seconds,
    )
    if result == BindResult.OK:
        url = f"{settings.offline_web_url}#c={code}"
        _ = await message.reply_text(
            "Código aceptado. Abre el verificador y elige tu justificante.",
            reply_markup=_verifier_keyboard(url),
        )
        return
    _log_rejected("redeem", user.id, result.value)
    if result == BindResult.OTHER_USER:
        await notify_admins(
            context.bot,
            settings,
            f"⚠️ Un código offline ya atado ha sido usado por {_mention(user)}",
            html=True,
        )
    _ = await message.reply_text(_GENERIC_ERROR)


async def _fail(message: Message) -> None:
    """Reply with the generic error of the offline redemption.

    Args:
        message: Message that triggered the redemption.
    """
    _ = await message.reply_text(_GENERIC_ERROR)


def _verified_code(
    store: Store,
    settings: Settings,
    user_id: int,
    payload: str,
) -> str | None:
    """Return the active code of a user when the payload verifies.

    Args:
        store: SQLite store holding the offline codes.
        settings: Application settings with the code key and TTL.
        user_id: Telegram identifier of the user redeeming the payload.
        payload: Start argument after the 'off_' prefix.

    Returns:
        The active code whose MAC matches the payload, or None.
    """
    if _PAYLOAD_PATTERN.fullmatch(payload) is None:
        _log_rejected("start", user_id, "invalid_payload")
        return None
    code = store.active_code(user_id, settings.offline_code_ttl_seconds)
    if code is None:
        _log_rejected("start", user_id, "no_active_code")
        return None
    h = payload[:_HASH_LENGTH]
    mac = payload[_HASH_LENGTH:]
    expected = offline_mac(settings.offline_code_key, code, h)
    if not hmac.compare_digest(mac, expected):
        _log_rejected("start", user_id, "bad_mac")
        return None
    return code


async def _resolve_invite(
    context: ContextTypes.DEFAULT_TYPE,
    code: str,
    keys: list[str],
    user: User,
) -> InviteLink | None:
    """Find the invite link of the roster entry for an offline code.

    Admins are alerted when the roster is ambiguous, when the link was
    never generated or when it is bound to another user.

    Args:
        context: Callback context of the current handler.
        code: Offline code being redeemed, used in the admin alerts.
        keys: Distinct canonical keys matching the payload hash.
        user: Telegram user redeeming the code.

    Returns:
        The invite link the user may receive, or None if redemption
        must be refused.
    """
    state = get_state(context)
    settings = state.settings
    shown = format_code(code)
    if len(keys) > 1:
        _log_rejected("start", user.id, "multiple_matches")
        await notify_admins(
            context.bot,
            settings,
            f"⚠️ Código <code>{shown}</code>: el hash coincide con más de "
            "una persona del listado.",
            html=True,
        )
        return None
    invite = state.store.get_invite(token(settings.pepper, keys[0]))
    if invite is None:
        _log_rejected("start", user.id, "no_invite")
        await notify_admins(
            context.bot,
            settings,
            f"⚠️ Código <code>{shown}</code> sin enlace: falta ejecutar "
            "/enlaces.",
            html=True,
        )
        return None
    if invite.user_id is not None and invite.user_id != user.id:
        _log_rejected("start", user.id, "invite_other_user")
        await notify_admins(
            context.bot,
            settings,
            f"⚠️ Código <code>{shown}</code>: el enlace ya está atado a "
            f"otra cuenta. Solicitud de {_mention(user)}",
            html=True,
        )
        return None
    return invite


async def handle_offline_start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    payload: str,
) -> None:
    """Hand the personal invite link to a user who proved their identity.

    The payload is the hash and the MAC built by the offline web, without
    the start prefix. The active code bound to the user must verify the
    MAC and match exactly one roster entry with an invite link. The code
    is consumed only after the link was delivered; a failed delivery keeps
    it active. A link bound to another user is refused and the code is
    kept unused.

    Args:
        update: Incoming /start update carrying the payload.
        context: Callback context of the current handler.
        payload: Start argument after the 'off_' prefix.
    """
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    _LOGGER.info("offline start received user_id=%s", user.id)
    state = get_state(context)
    settings = state.settings
    code = _verified_code(state.store, settings, user.id, payload)
    if code is None:
        await _fail(message)
        return
    keys = find_roster_keys(settings.roster_path, payload[:_HASH_LENGTH])
    if not keys:
        _log_rejected("start", user.id, "not_on_roster")
        _ = await message.reply_text(_NOT_ON_ROSTER_TEXT)
        return
    invite = await _resolve_invite(context, code, keys, user)
    if invite is None:
        await _fail(message)
        return
    try:
        _ = await message.reply_text(
            "Verificación completada. Únete al grupo con tu enlace personal.",
            reply_markup=_join_keyboard(invite.url),
        )
    except TelegramError:
        _LOGGER.warning("offline link delivery failed user_id=%s", user.id)
        with suppress(TelegramError):
            _ = await message.reply_text(_NETWORK_ERROR_TEXT)
        return
    ticket = state.store.open_ticket_of(user.id)
    cards = (
        state.store.ticket_cards(ticket.id)
        if ticket is not None and ticket.code == code
        else []
    )
    state.store.mark_code_used(code, invite.token)
    closed = state.store.close_ticket_by_code(code)
    if closed is not None:
        with suppress(TelegramError):
            await refresh_cards(
                context.bot,
                state.store,
                closed,
                "✅ Cerrado: código canjeado",
                cards=cards,
            )
    _LOGGER.info("offline code redeemed user_id=%s", user.id)
    admin_id = state.store.code_admin(code)
    if admin_id is not None:
        with suppress(TelegramError):
            _ = await context.bot.send_message(
                chat_id=admin_id,
                text=(
                    f"✅ Código <code>{format_code(code)}</code> canjeado por "
                    f"{_mention(user)}"
                ),
                parse_mode=ParseMode.HTML,
            )


def build_offline_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for the '/codigo' and '/offline' commands.

    Returns:
        The handlers to register on the application.
    """
    return [
        CommandHandler("codigo", on_codigo),
        CommandHandler("offline", on_offline),
    ]
