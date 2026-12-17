"""Generate one private invite link per roster entry and export them.

The '/enlaces' command runs in the background, creates a join-request
invite link for every roster entry and writes the lines
'NOMBRE;CIFRAS;URL' to a private TXT file next to the database. The admin
chat only receives the counts. Links already stored are reused, so
running the command again only creates the missing ones.
"""

import asyncio
import logging
import os
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from telegram import Bot, Update
from telegram.error import RetryAfter, TelegramError
from telegram.ext import (
    BaseHandler,
    CommandHandler,
    ContextTypes,
)

from verificador_bot.admin import is_admin
from verificador_bot.config import Settings
from verificador_bot.normalize import canonical_key, token
from verificador_bot.roster import RosterEntry, read_entries
from verificador_bot.state import AppState, get_state
from verificador_bot.store import Store

_LOGGER: logging.Logger = logging.getLogger(__name__)

_PROGRESS_STEP: int = 50
"""Number of entries between two progress callbacks."""

_MAX_RETRIES: int = 5
"""Number of retries allowed after a Telegram flood-control error."""

_RUNNING_KEY: str = "links_running"
"""Bot data key flagging that a generation is in progress."""

_TASK_KEY: str = "links_task"
"""Bot data key holding the reference of the running generation task."""

OUTPUT_NAME: str = "aprobados-enlaces.txt"
"""File name of the TXT export stored next to the database."""

_SEPARATOR: str = ";"
"""Field separator of the exported TXT document."""

_NAME_PREFIX: str = "ap"
"""Prefix of the invite link names created by the bot."""


@dataclass(slots=True, frozen=True)
class LinkRow:
    """One exported line of the links document.

    Attributes:
        name: Name of the person as written in the roster.
        digits: The four digits identifying the record.
        url: Private invite link reserved for the person.
    """

    name: str
    digits: str
    url: str


def format_txt(rows: Sequence[LinkRow]) -> str:
    """Render the rows as 'NOMBRE;CIFRAS;URL' lines.

    Semicolons inside names are replaced by spaces so that every line
    keeps exactly three fields.

    Args:
        rows: The links to export, in the order they must appear.

    Returns:
        The document text, with one newline-terminated line per row.
    """
    return "".join(
        f"{row.name.replace(_SEPARATOR, ' ')}{_SEPARATOR}{row.digits}"
        f"{_SEPARATOR}{row.url}\n"
        for row in rows
    )


def write_links_file(path: Path, rows: Sequence[LinkRow]) -> None:
    """Write the rows to a private TXT file, replacing any previous one.

    The text goes to a temporary file in the same folder, created with
    owner-only permissions, which then replaces the target atomically.

    Args:
        path: Destination file of the export.
        rows: The links to export, in the order they must appear.

    Raises:
        OSError: If the file cannot be written or replaced.
    """
    tmp_path = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            _ = handle.write(format_txt(rows))
        _ = tmp_path.replace(path)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


def _seconds(retry_after: int | timedelta) -> float:
    """Convert a flood-control delay into seconds.

    Args:
        retry_after: Delay reported by Telegram, as seconds or timedelta.

    Returns:
        The delay in seconds.
    """
    if isinstance(retry_after, timedelta):
        return retry_after.total_seconds()
    return float(retry_after)


async def _create_link(bot: Bot, group_id: int, index: int) -> str:
    """Create a join-request invite link, retrying on flood control.

    Args:
        bot: Bot used to call the Telegram API.
        group_id: Identifier of the group the link gives access to.
        index: One-based position used to name the link.

    Returns:
        The URL of the new invite link.

    Raises:
        RetryAfter: If flood control persists after the allowed retries.
    """
    retries = 0
    while True:
        try:
            link = await bot.create_chat_invite_link(
                chat_id=group_id,
                name=f"{_NAME_PREFIX}{index:04d}",
                creates_join_request=True,
            )
        except RetryAfter as err:
            retries += 1
            if retries > _MAX_RETRIES:
                raise
            await asyncio.sleep(_seconds(err.retry_after))
        else:
            return link.invite_link


async def _url_for(
    bot: Bot,
    settings: Settings,
    store: Store,
    tok: str,
    index: int,
) -> str:
    """Return the stored invite link of a token, creating it if missing.

    Args:
        bot: Bot used to call the Telegram API.
        settings: Application settings with the group identifier.
        store: Storage where the invite links are kept.
        tok: HMAC token identifying the roster entry.
        index: One-based position used to name a new link.

    Returns:
        The URL of the invite link reserved for the token.
    """
    existing = store.get_invite(tok)
    if existing is not None:
        return existing.url
    url = await _create_link(bot, settings.group_id, index)
    store.add_invite(tok, url)
    return url


async def generate_links(
    bot: Bot,
    settings: Settings,
    store: Store,
    entries: Sequence[RosterEntry],
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
) -> list[LinkRow]:
    """Create or reuse one invite link per distinct roster entry.

    Entries that share the same canonical token are processed once, using
    the first occurrence. Existing links are reused without calling
    Telegram again.

    Args:
        bot: Bot used to create the invite links.
        settings: Application settings with the group identifier and
            the pepper used to compute the tokens.
        store: Storage where the invite links are kept.
        entries: Roster entries to process, in export order.
        on_progress: Optional callback receiving the processed and total
            entry counts every 50 entries.

    Returns:
        One row per distinct entry, with its invite link.

    Raises:
        TelegramError: If an invite link cannot be created.
    """
    rows: list[LinkRow] = []
    seen: set[str] = set()
    total = len(entries)
    for done, entry in enumerate(entries, start=1):
        tok = token(settings.pepper, canonical_key(entry.name, entry.digits))
        if tok not in seen:
            seen.add(tok)
            url = await _url_for(
                bot,
                settings,
                store,
                tok,
                len(rows) + 1,
            )
            rows.append(
                LinkRow(name=entry.name, digits=entry.digits, url=url),
            )
        if on_progress is not None and done % _PROGRESS_STEP == 0:
            await on_progress(done, total)
    return rows


def _progress_reporter(
    bot: Bot,
    chat_id: int,
) -> Callable[[int, int], Awaitable[None]]:
    """Build a progress callback that reports to the admin chat.

    Args:
        bot: Bot used to send the progress messages.
        chat_id: Identifier of the admin chat.

    Returns:
        A coroutine function that sends the processed and total counts.
    """

    async def report(done: int, total: int) -> None:
        """Send the current progress to the admin chat.

        Args:
            done: Number of entries processed so far.
            total: Number of entries to process.
        """
        _ = await bot.send_message(
            chat_id=chat_id,
            text=f"Progreso: {done}/{total}",
        )

    return report


async def run_generation(bot: Bot, settings: Settings, store: Store) -> None:
    """Generate the links and store the TXT export on the server.

    The export is written next to the database. The admin chat receives
    only the counts, never names or links. Errors are logged without the
    roster content and reported to the admin chat with a short message.

    Args:
        bot: Bot used to call the Telegram API.
        settings: Application settings with the admin chat, roster and
            database paths.
        store: Storage where the invite links are kept.
    """
    try:
        entries = read_entries(settings.roster_path)
        before = store.count_invites()
        rows = await generate_links(
            bot,
            settings,
            store,
            entries,
            on_progress=_progress_reporter(bot, settings.admin_chat_id),
        )
        write_links_file(settings.db_path.parent / OUTPUT_NAME, rows)
        created = store.count_invites() - before
        _ = await bot.send_message(
            chat_id=settings.admin_chat_id,
            text=(
                f"Enlaces generados: {len(rows)} ({created} nuevos). "
                f"Guardados en el servidor: {OUTPUT_NAME} "
                "(carpeta de datos)."
            ),
        )
    except (OSError, ValueError, sqlite3.Error, TelegramError) as err:
        _LOGGER.exception("Link generation failed: %s", type(err).__name__)
        _ = await bot.send_message(
            chat_id=settings.admin_chat_id,
            text="Error generando los enlaces. Revisa los logs.",
        )


async def _background(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
) -> None:
    """Run a generation and clear the in-progress flag afterwards.

    Args:
        context: Callback context whose bot data holds the flag.
        state: Shared state holding the settings and the store.
    """
    try:
        await run_generation(context.bot, state.settings, state.store)
    finally:
        _ = context.bot_data.pop(_RUNNING_KEY, None)
        _ = context.bot_data.pop(_TASK_KEY, None)


async def on_enlaces(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Start a links generation when an admin requests it.

    Only admins acting in the admin chat may run it. A second request
    while a generation is running is refused.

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
    if context.bot_data.get(_RUNNING_KEY):
        _ = await message.reply_text("Ya hay una generación en curso")
        return
    context.bot_data[_RUNNING_KEY] = True
    _ = await message.reply_text("Generando enlaces…")
    context.bot_data[_TASK_KEY] = asyncio.create_task(
        _background(context, state),
    )


def build_links_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for the '/enlaces' command.

    Returns:
        The handlers to register on the application.
    """
    return [CommandHandler("enlaces", on_enlaces)]
