"""Command line entry point of the verification bot.

Subcommands are 'run' (default), which starts the Telegram polling loop,
'check-roster', which validates the TXT roster, and 'extract', which
builds the TXT roster from the source PDF files.
"""

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from telegram import (
    Bot,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import AIORateLimiter, ApplicationBuilder

from verificador_bot import commands
from verificador_bot.admin import build_admin_handlers
from verificador_bot.attempts import Attempts
from verificador_bot.config import Settings, get_settings
from verificador_bot.extract import write_txt
from verificador_bot.handlers import build_handlers
from verificador_bot.roster import check_roster, load_roster
from verificador_bot.state import AppState
from verificador_bot.store import Store
from verificador_bot.verify import Verifier

_LOGGER: logging.Logger = logging.getLogger(__name__)
_DEFAULT_ROSTER: Final[Path] = Path("docs/aprobados.txt")
_DEFAULT_PDF_DIR: Final[Path] = Path("docs")
_ALLOWED_UPDATES: Final[list[str]] = [
    Update.MESSAGE,
    Update.CHAT_JOIN_REQUEST,
    Update.CALLBACK_QUERY,
    Update.CHAT_MEMBER,
]


class CliArgs(argparse.Namespace):
    """Typed command line arguments.

    Attributes:
        command: Subcommand name, or None to run the bot.
        path: Roster file checked by the 'check-roster' subcommand.
        verbose: Whether 'check-roster' prints every valid entry.
        pdf_dir: Directory with source PDFs for the 'extract' subcommand.
        out: Destination TXT file for the 'extract' subcommand.
    """

    command: str | None
    path: Path
    verbose: bool
    pdf_dir: Path
    out: Path

    def __init__(self) -> None:
        """Set the default values used when no options are given."""
        super().__init__()
        self.command = None
        self.path = _DEFAULT_ROSTER
        self.verbose = False
        self.pdf_dir = _DEFAULT_PDF_DIR
        self.out = _DEFAULT_ROSTER


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with all subcommands.

    Returns:
        The configured argument parser.
    """
    parser = argparse.ArgumentParser(
        prog="verificador-bot",
        description="Verification bot for approved candidates.",
    )
    subparsers = parser.add_subparsers(dest="command")
    _ = subparsers.add_parser("run", help="Start the Telegram bot.")

    check = subparsers.add_parser(
        "check-roster",
        help="Validate the TXT roster file.",
    )
    _ = check.add_argument(
        "--path",
        type=Path,
        default=_DEFAULT_ROSTER,
        help="Roster TXT file to check.",
    )
    _ = check.add_argument(
        "--verbose",
        action="store_true",
        help="Print every valid entry.",
    )

    extract_cmd = subparsers.add_parser(
        "extract",
        help="Build the TXT roster from the source PDF files.",
    )
    _ = extract_cmd.add_argument(
        "pdf_dir",
        nargs="?",
        type=Path,
        default=_DEFAULT_PDF_DIR,
        help="Directory containing the source PDF files.",
    )
    _ = extract_cmd.add_argument(
        "out",
        nargs="?",
        type=Path,
        default=_DEFAULT_ROSTER,
        help="Destination TXT file path.",
    )
    return parser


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
        for handler in [*build_handlers(), *build_admin_handlers()]:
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


def _check_roster(path: Path, *, verbose: bool) -> None:
    """Print the roster report to standard output.

    Args:
        path: Roster TXT file to check.
        verbose: Whether to print every valid entry.
    """
    report = check_roster(path, verbose=verbose)
    _ = sys.stdout.write(f"{report}\n")


def _extract(pdf_dir: Path, out: Path) -> None:
    """Generate the roster TXT from the source PDF files.

    Args:
        pdf_dir: Directory containing the source PDF files.
        out: Destination TXT file path.
    """
    total = write_txt(pdf_dir, out)
    _ = sys.stdout.write(f"{total} unique lines written to {out}\n")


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


def main(argv: Sequence[str] | None = None) -> None:
    """Parse the command line and dispatch to the chosen subcommand.

    Args:
        argv: Command line arguments without the program name, or None
            to read them from sys.argv.
    """
    args = _build_parser().parse_args(argv, namespace=CliArgs())
    if args.command == "check-roster":
        _check_roster(args.path, verbose=args.verbose)
    elif args.command == "extract":
        _extract(args.pdf_dir, args.out)
    else:
        _run_bot()
