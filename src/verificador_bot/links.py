"""Generate one private invite link per roster entry and export them.

The '/enlaces' command runs in the background, creates a join-request
invite link for every roster entry and writes the lines
'NOMBRE;CIFRAS;URL' to a private TXT file next to the database. The admin
private chat that sent the command only receives the counts. Links already
stored are reused, so running the command again only creates the missing
ones.
"""

import asyncio
import logging
import math
import os
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from telegram import Bot, Update
from telegram.error import NetworkError, RetryAfter, TelegramError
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

_MAX_ATTEMPTS: int = 5
"""Total attempts allowed when the network fails while creating a link."""

_NETWORK_BACKOFF: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)
"""Seconds to wait before each network retry, in increasing order."""

_READ_TIMEOUT: float = 30.0
"""Seconds to wait for Telegram to answer a link creation request."""

_PACE_SECONDS: float = 3.0
"""Seconds to wait after each new link, that is 20 links per minute."""

_MAX_PACE_SECONDS: float = 30.0
"""Longest wait between two new links after flood control."""

_PACE_GROWTH: float = 2.0
"""Factor applied to the pace after each flood control error."""

_SECONDS_PER_MINUTE: float = 60.0
"""Number of seconds in a minute, used to estimate the duration."""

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


@dataclass(slots=True, frozen=True)
class LinkContext:
    """Services and settings needed to create and reuse links.

    Attributes:
        bot: Bot used to call the Telegram API.
        settings: Application settings with group, pepper and paths.
        store: Storage where the invite links are kept.
    """

    bot: Bot
    settings: Settings
    store: Store


@dataclass(slots=True)
class _Pace:
    """Mutable wait between two new invite links.

    Attributes:
        seconds: Current wait in seconds after each new link.
    """

    seconds: float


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


async def _create_link(
    bot: Bot,
    group_id: int,
    index: int,
    pace: _Pace,
) -> str:
    """Create a join-request invite link, retrying on transient errors.

    Flood control waits the delay Telegram reports and doubles the pace
    for the rest of the run. Network errors, such as timeouts, wait with
    a growing delay until the attempts run out.

    Args:
        bot: Bot used to call the Telegram API.
        group_id: Identifier of the group the link gives access to.
        index: One-based position used to name the link.
        pace: Wait between new links, raised after flood control.

    Returns:
        The URL of the new invite link.

    Raises:
        RetryAfter: If flood control persists after the allowed retries.
        NetworkError: If the network keeps failing after all attempts.
    """
    retries = 0
    attempts = 0
    while True:
        try:
            link = await bot.create_chat_invite_link(
                chat_id=group_id,
                name=f"{_NAME_PREFIX}{index:04d}",
                creates_join_request=True,
                read_timeout=_READ_TIMEOUT,
            )
        except RetryAfter as err:
            retries += 1
            if retries > _MAX_RETRIES:
                raise
            pace.seconds = min(pace.seconds * _PACE_GROWTH, _MAX_PACE_SECONDS)
            await asyncio.sleep(_seconds(err.retry_after))
        except NetworkError:
            attempts += 1
            if attempts >= _MAX_ATTEMPTS:
                raise
            await asyncio.sleep(_NETWORK_BACKOFF[attempts - 1])
        else:
            return link.invite_link


async def _url_for(
    ctx: LinkContext,
    tok: str,
    index: int,
    pace: _Pace,
) -> str:
    """Return the stored invite link of a token, creating it if missing.

    A new link is followed by the pace wait. A stored link is reused
    without waiting.

    Args:
        ctx: Bot, settings and store used to create or reuse the link.
        tok: HMAC token identifying the roster entry.
        index: One-based position used to name a new link.
        pace: Wait between new links, raised after flood control.

    Returns:
        The URL of the invite link reserved for the token.
    """
    existing = ctx.store.get_invite(tok)
    if existing is not None:
        return existing.url
    url = await _create_link(
        ctx.bot,
        ctx.settings.group_id,
        index,
        pace,
    )
    ctx.store.add_invite(tok, url)
    await asyncio.sleep(pace.seconds)
    return url


def _distinct_entries(
    settings: Settings,
    entries: Sequence[RosterEntry],
) -> list[tuple[str, RosterEntry]]:
    """Pair each distinct roster entry with its HMAC token.

    Args:
        settings: Application settings with the pepper for the tokens.
        entries: Roster entries, in export order.

    Returns:
        The token and entry of every distinct person, first occurrence.
    """
    seen: set[str] = set()
    pairs: list[tuple[str, RosterEntry]] = []
    for entry in entries:
        tok = token(settings.pepper, canonical_key(entry.name, entry.digits))
        if tok not in seen:
            seen.add(tok)
            pairs.append((tok, entry))
    return pairs


def _saved_rows(
    ctx: LinkContext,
    entries: Sequence[RosterEntry],
) -> list[LinkRow]:
    """Rebuild the rows of the entries that already have a stored link.

    Args:
        ctx: Settings with the pepper and store with the invite links.
        entries: Roster entries, in export order.

    Returns:
        One row per distinct entry that has a stored invite link.
    """
    rows: list[LinkRow] = []
    for tok, entry in _distinct_entries(ctx.settings, entries):
        invite = ctx.store.get_invite(tok)
        if invite is not None:
            rows.append(
                LinkRow(name=entry.name, digits=entry.digits, url=invite.url),
            )
    return rows


async def generate_links(
    ctx: LinkContext,
    entries: Sequence[RosterEntry],
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    pace_seconds: float = _PACE_SECONDS,
    on_new_link: Callable[[Sequence[LinkRow]], None] | None = None,
) -> list[LinkRow]:
    """Create or reuse one invite link per distinct roster entry.

    Entries that share the same canonical token are processed once, using
    the first occurrence. Existing links are reused without calling
    Telegram again. Each new link is followed by a pause.

    Args:
        ctx: Bot, settings and store used to create or reuse the links.
        entries: Roster entries to process, in export order.
        on_progress: Optional callback receiving the processed and total
            entry counts every 50 entries.
        pace_seconds: Pause in seconds after each new invite link.
        on_new_link: Optional callback receiving the rows processed so
            far right after each new link is created, used to save the
            export incrementally.

    Returns:
        One row per distinct entry, with its invite link.

    Raises:
        TelegramError: If an invite link cannot be created.
    """
    rows: list[LinkRow] = []
    seen: set[str] = set()
    pace = _Pace(seconds=pace_seconds)
    total = len(entries)
    for done, entry in enumerate(entries, start=1):
        tok = token(
            ctx.settings.pepper,
            canonical_key(entry.name, entry.digits),
        )
        if tok not in seen:
            seen.add(tok)
            is_new = ctx.store.get_invite(tok) is None
            url = await _url_for(ctx, tok, len(rows) + 1, pace)
            rows.append(
                LinkRow(name=entry.name, digits=entry.digits, url=url),
            )
            if is_new and on_new_link is not None:
                on_new_link(rows)
        if on_progress is not None and done % _PROGRESS_STEP == 0:
            await on_progress(done, total)
    return rows


def _progress_reporter(
    ctx: LinkContext,
    entries: Sequence[RosterEntry],
    path: Path,
    chat_id: int,
) -> Callable[[int, int], Awaitable[None]]:
    """Build a progress callback that saves the export and reports.

    Args:
        ctx: Bot, settings and store used by the generation.
        entries: Roster entries being processed.
        path: Destination of the partial TXT export.
        chat_id: Private chat of the admin that requested the generation.

    Returns:
        A coroutine function that rewrites the partial export and sends
        the processed and total counts.
    """

    async def report(done: int, total: int) -> None:
        """Rewrite the partial export and send the current progress.

        Args:
            done: Number of entries processed so far.
            total: Number of entries to process.
        """
        write_links_file(path, _saved_rows(ctx, entries))
        _ = await ctx.bot.send_message(
            chat_id=chat_id,
            text=f"Progreso: {done}/{total}",
        )

    return report


async def run_generation(
    bot: Bot,
    settings: Settings,
    store: Store,
    chat_id: int,
) -> None:
    """Generate the links and store the TXT export on the server.

    The export is written next to the database after every new link and
    on errors. The requesting admin receives only
    the counts, never names or links. Errors are logged without the roster
    content and reported to the same chat with a short message.

    Args:
        bot: Bot used to call the Telegram API.
        settings: Application settings with the roster and database paths.
        store: Storage where the invite links are kept.
        chat_id: Private chat of the admin that requested the generation.
    """
    ctx = LinkContext(bot=bot, settings=settings, store=store)
    path = settings.db_path.parent / OUTPUT_NAME
    entries: list[RosterEntry] | None = None
    try:
        entries = read_entries(settings.roster_path)
        total = len(_distinct_entries(settings, entries))
        pending = total - len(_saved_rows(ctx, entries))
        if pending == 0:
            start_text = "Generando enlaces… no quedan pendientes."
        else:
            minutes = math.ceil(
                pending * _PACE_SECONDS / _SECONDS_PER_MINUTE,
            )
            per_minute = round(_SECONDS_PER_MINUTE / _PACE_SECONDS)
            start_text = (
                f"Generando enlaces… quedan {pending}; "
                f"~{minutes} min a {per_minute} por minuto."
            )
        _ = await bot.send_message(
            chat_id=chat_id,
            text=start_text,
        )
        before = store.count_invites()
        rows = await generate_links(
            ctx,
            entries,
            on_progress=_progress_reporter(ctx, entries, path, chat_id),
            on_new_link=lambda done_rows: write_links_file(path, done_rows),
        )
        write_links_file(path, rows)
        created = store.count_invites() - before
        _ = await bot.send_message(
            chat_id=chat_id,
            text=(
                f"Enlaces generados: {len(rows)} ({created} nuevos). "
                f"Guardados en el servidor: {OUTPUT_NAME} "
                "(carpeta de datos)."
            ),
        )
    except (OSError, ValueError, sqlite3.Error, TelegramError) as err:
        _LOGGER.exception("Link generation failed: %s", type(err).__name__)
        if entries is None:
            error_text = (
                "Error generando los enlaces. Revisa los logs. "
                "Envía /enlaces de nuevo para continuar."
            )
        else:
            saved_rows = _saved_rows(ctx, entries)
            write_links_file(path, saved_rows)
            total = len(_distinct_entries(settings, entries))
            error_text = (
                f"Interrumpido: {len(saved_rows)} de {total} guardados "
                "(TXT parcial escrito). Vuelve a enviar /enlaces para "
                "continuar."
            )
        _ = await bot.send_message(
            chat_id=chat_id,
            text=error_text,
        )


async def _background(
    context: ContextTypes.DEFAULT_TYPE,
    state: AppState,
    chat_id: int,
) -> None:
    """Run a generation and clear the in-progress flag afterwards.

    Args:
        context: Callback context whose bot data holds the flag.
        state: Shared state holding the settings and the store.
        chat_id: Private chat of the admin that requested the generation.
    """
    try:
        await run_generation(
            context.bot,
            state.settings,
            state.store,
            chat_id,
        )
    finally:
        _ = context.bot_data.pop(_RUNNING_KEY, None)
        _ = context.bot_data.pop(_TASK_KEY, None)


def _all_links_exist(bot: Bot, state: AppState) -> bool:
    """Tell whether every distinct roster person already has a link.

    An unreadable roster counts as not complete, so the generation runs
    and reports the error itself.

    Args:
        bot: Bot of the current context.
        state: Shared state holding the settings and the store.

    Returns:
        True when the stored links cover all the distinct roster entries.
    """
    ctx = LinkContext(
        bot=bot,
        settings=state.settings,
        store=state.store,
    )
    try:
        entries = read_entries(state.settings.roster_path)
    except (OSError, ValueError):
        return False
    total = len(_distinct_entries(state.settings, entries))
    return total > 0 and len(_saved_rows(ctx, entries)) == total


async def on_enlaces(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Start a links generation when an admin requests it.

    Only admins acting in their private chat with the bot may run it, so
    the command is ignored in groups and for other users. Progress and
    results go back to that private chat. A second request while a
    generation is running, or when all the links exist, is refused.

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
    if _all_links_exist(context.bot, state):
        _ = await message.reply_text(
            "Los enlaces ya están generados para todo el listado.",
        )
        return
    context.bot_data[_RUNNING_KEY] = True
    _ = await message.reply_text("Generando enlaces…")
    context.bot_data[_TASK_KEY] = asyncio.create_task(
        _background(context, state, chat.id),
    )


def build_links_handlers() -> list[
    BaseHandler[Update, ContextTypes.DEFAULT_TYPE, object]
]:
    """Build the handlers for the '/enlaces' command.

    Returns:
        The handlers to register on the application.
    """
    return [CommandHandler("enlaces", on_enlaces)]
