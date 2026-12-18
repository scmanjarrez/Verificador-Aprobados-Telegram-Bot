"""Entry point of the verification bot.

Running the package starts the Telegram bot, polling or webhook.
"""

import asyncio
import logging
from typing import Final

from telegram import (
    Bot,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import (
    AIORateLimiter,
    ApplicationBuilder,
)

from verificador_bot import commands
from verificador_bot.admin import build_admin_handlers
from verificador_bot.cleanup import build_cleanup_handlers
from verificador_bot.config import Settings, get_settings
from verificador_bot.handlers import build_handlers
from verificador_bot.invites import build_invite_handlers
from verificador_bot.links import build_links_handlers
from verificador_bot.offline import build_offline_handlers
from verificador_bot.state import AppState
from verificador_bot.store import Store
from verificador_bot.tickets import build_ticket_handlers

_LOGGER: logging.Logger = logging.getLogger(__name__)
_ALLOWED_UPDATES: Final[list[str]] = [
    Update.MESSAGE,
    Update.CHAT_JOIN_REQUEST,
    Update.CALLBACK_QUERY,
]


async def _publish_commands(settings: Settings) -> None:
    """Register the command menus for users and for each administrator.

    Telegram errors are logged per administrator so one missing private
    chat does not stop the others from being registered.

    Args:
        settings: Settings with the bot token and administrator ids.
    """
    try:
        async with Bot(settings.bot_token) as bot:
            _ = await bot.set_my_commands(
                commands.bot_commands(admin=False),
                scope=BotCommandScopeAllPrivateChats(),
            )
            for admin_id in settings.admin_ids:
                try:
                    _ = await bot.set_my_commands(
                        commands.bot_commands(admin=True),
                        scope=BotCommandScopeChat(admin_id),
                    )
                except TelegramError as err:
                    _LOGGER.warning(
                        "could not register commands for admin %d: %s",
                        admin_id,
                        err,
                    )
    except TelegramError as err:
        _LOGGER.warning("could not register bot commands: %s", err)


async def _remove_commands(settings: Settings) -> None:
    """Remove the command menus registered for the bot.

    Telegram errors are logged per administrator so the shutdown completes.

    Args:
        settings: Settings with the bot token and administrator ids.
    """
    try:
        async with Bot(settings.bot_token) as bot:
            _ = await bot.delete_my_commands(
                scope=BotCommandScopeAllPrivateChats(),
            )
            for admin_id in settings.admin_ids:
                try:
                    _ = await bot.delete_my_commands(
                        scope=BotCommandScopeChat(admin_id),
                    )
                except TelegramError as err:
                    _LOGGER.warning(
                        "could not delete commands for admin %d: %s",
                        admin_id,
                        err,
                    )
    except TelegramError as err:
        _LOGGER.warning("could not delete bot commands: %s", err)


def _webhook_url(settings: Settings) -> str:
    """Build the public URL registered as the Telegram webhook.

    Args:
        settings: Settings with the webhook base URL and path.

    Returns:
        The base URL joined with the path, without a trailing slash.
    """
    base = (settings.webhook_url or "").rstrip("/")
    path = settings.webhook_url_path.strip("/")
    return f"{base}/{path}" if path else base


def _run_bot() -> None:
    """Start the Telegram bot until it is stopped.

    Uses webhooks when enabled in the settings, polling otherwise.
    """
    settings = get_settings()
    _configure_logging(settings.log_level)
    store = Store(settings.db_path)
    try:
        application = (
            ApplicationBuilder()
            .token(settings.bot_token)
            .rate_limiter(AIORateLimiter())
            .build()
        )
        application.bot_data["state"] = AppState(
            settings=settings,
            store=store,
        )
        for handler in [
            *build_handlers(),
            *build_admin_handlers(),
            *build_invite_handlers(),
            *build_links_handlers(),
            *build_offline_handlers(),
            *build_ticket_handlers(),
            *build_cleanup_handlers(),
        ]:
            application.add_handler(handler)
        asyncio.run(_publish_commands(settings))
        try:
            if settings.use_webhooks:
                _LOGGER.info(
                    "bot started, receiving updates by webhook on port %d",
                    settings.webhook_port,
                )
                application.run_webhook(
                    listen=settings.webhook_listen,
                    port=settings.webhook_port,
                    url_path=settings.webhook_url_path.strip("/"),
                    webhook_url=_webhook_url(settings),
                    secret_token=settings.webhook_secret_token,
                    allowed_updates=_ALLOWED_UPDATES,
                )
            else:
                _LOGGER.info("bot started, polling for updates")
                application.run_polling(allowed_updates=_ALLOWED_UPDATES)
        finally:
            asyncio.run(_remove_commands(settings))
    finally:
        store.close()


def _configure_logging(level: str) -> None:
    """Configure logging and keep HTTP client logs above WARNING.

    The httpx logger prints request URLs, which contain the bot token.

    Args:
        level: Logging level name taken from the settings.
    """
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> None:
    """Start the Telegram bot until it is stopped."""
    _run_bot()
