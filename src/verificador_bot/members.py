"""Warn and remove group members who have not verified yet.

Unverified members receive a private message explaining how to verify.
Those who cannot be reached in private are mentioned in the group. The
kick removes members by banning and immediately unbanning them, so they
can join again once verified. Only counts are logged, never user data.
"""

import logging
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape

from telegram import Bot, ChatMemberRestricted
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import TelegramError

from verificador_bot.audit import Member

_LOGGER: logging.Logger = logging.getLogger(__name__)

_DEFAULT_BATCH_SIZE: int = 20
_DELETE_CHUNK_SIZE: int = 100
_REASON_MAX_LENGTH: int = 100
_FALLBACK_NAME: str = "usuario"
_MEMBER_STATUSES: frozenset[str] = frozenset(
    {
        ChatMemberStatus.MEMBER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    }
)


@dataclass(slots=True, frozen=True)
class WarnResult:
    """Outcome of warning unverified members.

    Attributes:
        dm_sent: Members who received the private warning.
        mentioned: Members mentioned in the group instead.
    """

    dm_sent: int
    mentioned: int


@dataclass(slots=True, frozen=True)
class KickResult:
    """Outcome of removing unverified members.

    Attributes:
        removed: Members removed from the group.
        failed: Members that could not be removed.
    """

    removed: int
    failed: int


@dataclass(slots=True, frozen=True)
class DeleteResult:
    """Outcome of deleting messages from the group.

    Attributes:
        deleted: Messages confirmed as deleted.
        failed: Messages that could not be deleted.
        reason: Most frequent Telegram error text among the failures,
            or None when nothing failed.
    """

    deleted: int
    failed: int
    reason: str | None


def _plural(count: int, singular: str, plural: str) -> str:
    """Join a count with the Spanish singular or plural noun.

    Args:
        count: Number to show.
        singular: Noun used when the count is 1.
        plural: Noun used otherwise.

    Returns:
        The count followed by the matching noun.
    """
    if count == 1:
        return f"{count} {singular}"
    return f"{count} {plural}"


def format_duration(seconds: int) -> str:
    """Format a duration in seconds as readable Spanish text.

    Whole hours are shown in hours, other whole minutes in minutes and
    anything else in seconds.

    Args:
        seconds: Duration in seconds.

    Returns:
        The duration in Spanish, such as '1 hora' or '90 segundos'.
    """
    if seconds % 3600 == 0:
        return _plural(seconds // 3600, "hora", "horas")
    if seconds % 60 == 0:
        return _plural(seconds // 60, "minuto", "minutos")
    return _plural(seconds, "segundo", "segundos")


def build_warning(bot_username: str, grace_seconds: int) -> str:
    """Build the HTML warning asking members to verify.

    Args:
        bot_username: Username of the verification bot, without '@'.
        grace_seconds: Seconds members have to verify after this warning.

    Returns:
        The HTML warning text in Spanish.
    """
    return "\n".join(
        [
            "Para seguir en el grupo debes verificarte:",
            f"1. Abre @{escape(bot_username)}.",
            "2. Envía /verificar.",
            "3. Escribe tu nombre y los 4 dígitos de tu DNI.",
            (
                f"Tienes {format_duration(grace_seconds)} desde este aviso; "
                "pasado "
                "ese tiempo serás expulsado automáticamente del grupo."
            ),
        ]
    )


def _mention(member: Member) -> str:
    """Build an HTML mention for a member.

    Args:
        member: The member to mention.

    Returns:
        An HTML anchor linking to the member's user id.
    """
    name = escape(member.name.strip() or _FALLBACK_NAME)
    return f'<a href="tg://user?id={member.user_id}">{name}</a>'


def build_mention_messages(
    members: Sequence[Member],
    warning: str,
    batch_size: int = _DEFAULT_BATCH_SIZE,
) -> list[str]:
    """Build group messages mentioning members in batches.

    Args:
        members: Members to mention.
        warning: HTML warning placed before each batch of mentions.
        batch_size: Maximum number of members mentioned per message.

    Returns:
        One HTML message per batch, empty when there are no members.
    """
    messages: list[str] = []
    for start in range(0, len(members), batch_size):
        batch = members[start : start + batch_size]
        mentions = " ".join(_mention(member) for member in batch)
        messages.append(f"{warning}\n\n{mentions}")
    return messages


async def warn_unverified(
    bot: Bot,
    group_id: int,
    members: Sequence[Member],
    grace_seconds: int,
) -> WarnResult:
    """Privately warn unverified members and mention the unreachable ones.

    Args:
        bot: The Telegram bot used to send the messages.
        group_id: Identifier of the group where fallback mentions go.
        members: Unverified members to warn.
        grace_seconds: Seconds members have to verify after the warning.

    Returns:
        Counts of private warnings sent and members mentioned.
    """
    me = await bot.get_me()
    warning = build_warning(me.username or "", grace_seconds)
    unreachable: list[Member] = []
    for member in members:
        try:
            await bot.send_message(
                chat_id=member.user_id,
                text=warning,
                parse_mode=ParseMode.HTML,
            )
        except TelegramError:
            unreachable.append(member)

    for text in build_mention_messages(unreachable, warning):
        await bot.send_message(
            chat_id=group_id,
            text=text,
            parse_mode=ParseMode.HTML,
        )

    _LOGGER.info(
        "Warned %d members privately, mentioned %d in the group",
        len(members) - len(unreachable),
        len(unreachable),
    )
    return WarnResult(
        dm_sent=len(members) - len(unreachable),
        mentioned=len(unreachable),
    )


async def expel_users(
    bot: Bot,
    group_id: int,
    user_ids: Sequence[int],
) -> KickResult:
    """Remove users from the group without keeping them banned.

    Each user is banned and then unbanned, so the removal does not
    keep them out of the group permanently.

    Args:
        bot: The Telegram bot performing the removal.
        group_id: Identifier of the group to clean.
        user_ids: Telegram user identifiers to remove.

    Returns:
        Counts of users removed and users that failed.
    """
    removed = 0
    failed = 0
    for user_id in user_ids:
        try:
            await bot.ban_chat_member(
                chat_id=group_id,
                user_id=user_id,
            )
            await bot.unban_chat_member(
                chat_id=group_id,
                user_id=user_id,
                only_if_banned=True,
            )
        except TelegramError as err:
            failed += 1
            _LOGGER.warning(
                "Could not remove a member (%s)",
                type(err).__name__,
            )
        else:
            removed += 1

    _LOGGER.info("Removed %d members, %d failed", removed, failed)
    return KickResult(removed=removed, failed=failed)


async def kick_unverified(
    bot: Bot,
    group_id: int,
    members: Sequence[Member],
) -> KickResult:
    """Remove unverified members from the group.

    Args:
        bot: The Telegram bot performing the removal.
        group_id: Identifier of the group to clean.
        members: Unverified members to remove.

    Returns:
        Counts of members removed and members that failed.
    """
    return await expel_users(
        bot,
        group_id,
        [member.user_id for member in members],
    )


async def is_member(bot: Bot, group_id: int, user_id: int) -> bool:
    """Check whether a user is currently a member of the group.

    Args:
        bot: The Telegram bot performing the lookup.
        group_id: Identifier of the group to check.
        user_id: Telegram user identifier to look up.

    Returns:
        True when the user is in the group, False when they left, were
        kicked or cannot be found.
    """
    try:
        chat_member = await bot.get_chat_member(
            chat_id=group_id,
            user_id=user_id,
        )
    except TelegramError:
        return False
    if isinstance(chat_member, ChatMemberRestricted):
        return chat_member.is_member
    return chat_member.status in _MEMBER_STATUSES


def _most_common_reason(errors: Sequence[str]) -> str | None:
    """Pick the most frequent error text and truncate it.

    Args:
        errors: Telegram error texts collected from failed deletions.

    Returns:
        The most common text cut to 100 characters, or None when there
        are no errors.
    """
    if not errors:
        return None
    text, _ = Counter(errors).most_common(1)[0]
    return text[:_REASON_MAX_LENGTH]


async def _delete_one_by_one(
    bot: Bot,
    group_id: int,
    message_ids: Sequence[int],
    errors: list[str],
) -> int:
    """Delete messages one at a time and collect the failure texts.

    Args:
        bot: The Telegram bot performing the deletion.
        group_id: Identifier of the group holding the messages.
        message_ids: Identifiers of the messages to delete.
        errors: List that receives the text of each failed deletion.

    Returns:
        The number of messages deleted.
    """
    deleted = 0
    for message_id in message_ids:
        try:
            await bot.delete_message(
                chat_id=group_id,
                message_id=message_id,
            )
        except TelegramError as err:
            errors.append(err.message)
        else:
            deleted += 1
    return deleted


async def delete_messages(
    bot: Bot,
    group_id: int,
    message_ids: Sequence[int],
) -> DeleteResult:
    """Delete messages from the group in chunks of up to 100 ids.

    When a chunk fails with a Telegram error, its messages are retried
    one by one so that only the ones Telegram refuses are counted as
    failed.

    Args:
        bot: The Telegram bot performing the deletion.
        group_id: Identifier of the group holding the messages.
        message_ids: Identifiers of the messages to delete.

    Returns:
        Counts of messages deleted and failed, plus the most frequent
        failure reason.
    """
    deleted = 0
    errors: list[str] = []
    for start in range(0, len(message_ids), _DELETE_CHUNK_SIZE):
        chunk = list(message_ids[start : start + _DELETE_CHUNK_SIZE])
        try:
            await bot.delete_messages(
                chat_id=group_id,
                message_ids=chunk,
            )
        except TelegramError as err:
            _LOGGER.warning(
                "Chunk of %d messages failed (%s), retrying one by one",
                len(chunk),
                type(err).__name__,
            )
            deleted += await _delete_one_by_one(
                bot,
                group_id,
                chunk,
                errors,
            )
        else:
            deleted += len(chunk)

    reason = _most_common_reason(errors)
    _LOGGER.info(
        "Deleted %d messages, %d failed (reason: %s)",
        deleted,
        len(errors),
        reason or "none",
    )
    return DeleteResult(deleted=deleted, failed=len(errors), reason=reason)
