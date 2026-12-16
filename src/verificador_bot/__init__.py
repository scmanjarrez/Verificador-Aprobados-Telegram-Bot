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
from telegram.ext import AIORateLimiter, ApplicationBuilder

from verificador_bot import commands, grace
from verificador_bot.admin import build_admin_handlers
from verificador_bot.attempts import Attempts
from verificador_bot.cleanup import build_cleanup_handlers
from verificador_bot.config import Settings, get_settings
from verificador_bot.handlers import build_handlers
from verificador_bot.panel import build_panel_handlers
from verificador_bot.roster import load_roster
from verificador_bot.state import AppState
from verificador_bot.store import Store
from verificador_bot.verify import Verifier

_LOGGER: logging.Logger = logging.getLogger(__name__)
_ALLOWED_UPDATES: Final[list[str]] = [
    Update.MESSAGE,
    Update.CHAT_JOIN_REQUEST,
    Update.CALLBACK_QUERY,
    Update.CHAT_MEMBER,
]


async def _publish_commands(settings: Settings) -> None:
    """Register the command menus for users and for the administrator.

    Telegram errors are logged as warnings so the bot still starts.

    Args:
        settings: Settings with the bot token and administrator chat id.
    """
    try:
        async with Bot(settings.bot_token) as bot:
            await bot.set_my_commands(
                commands.bot_commands(admin=False),
                scope=BotCommandScopeAllPrivateChats(),
            )
            await bot.set_my_commands(
                commands.bot_commands(admin=True),
                scope=BotCommandScopeChat(settings.admin_chat_id),
            )
    except TelegramError as err:
        _LOGGER.warning("could not register bot commands: %s", err)


async def _remove_commands(settings: Settings) -> None:
    """Remove the command menus registered for the bot.

    Telegram errors are logged as warnings so the shutdown completes.

    Args:
        settings: Settings with the bot token and administrator chat id.
    """
    try:
        async with Bot(settings.bot_token) as bot:
            await bot.delete_my_commands(
                scope=BotCommandScopeAllPrivateChats(),
            )
            await bot.delete_my_commands(
                scope=BotCommandScopeChat(settings.admin_chat_id),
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
    roster = load_roster(settings.roster_path, settings.pepper)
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
            verifier=Verifier(roster, store, settings.pepper),
            store=store,
            attempts=Attempts(settings.max_attempts),
        )
        for handler in [
            *build_handlers(),
            *build_admin_handlers(),
            *build_panel_handlers(),
            *build_cleanup_handlers(),
        ]:
            application.add_handler(handler)
        job_queue = application.job_queue
        if job_queue is None:
            _LOGGER.warning(
                "job queue unavailable: automatic expulsion disabled",
            )
        else:
            interval = settings.verification_check_interval_seconds
            _ = job_queue.run_repeating(
                grace.expel_expired,
                interval=interval,
                first=min(60, interval),
                name="expel_expired",
            )
            _LOGGER.info(
                "expulsion job scheduled every %d seconds",
                interval,
            )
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
