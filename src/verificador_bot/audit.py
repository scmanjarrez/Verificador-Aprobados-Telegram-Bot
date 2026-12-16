"""Read-only audit of group members against the verified user ids.

Telethon is used only to list the participants of a group. Nothing is
sent, banned or modified in the group.
"""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from telethon import TelegramClient
from telethon.tl.types import (
    ChannelParticipantsAdmins,
    MessageActionChatAddUser,
    MessageActionChatDeleteUser,
    MessageActionChatJoinedByLink,
    MessageActionChatJoinedByRequest,
    PeerChannel,
    PeerChat,
    User,
)

_SESSION_EXT: str = ".session"
_SESSION_MODE: int = 0o600
_CHANNEL_PREFIX: str = "-100"
_CHANNEL_OFFSET: int = 10**12
_NOT_VERIFIED: str = "Sin verificar"


class SessionNotAuthorizedError(RuntimeError):
    """Session file is missing or the Telethon session is not logged in."""


class GroupNotAccessibleError(RuntimeError):
    """The Telethon account cannot resolve the group.

    The account must be a member of the group to list its participants.
    """


@dataclass(slots=True, frozen=True)
class Member:
    """A group member considered for the audit.

    Attributes:
        user_id: Telegram user identifier.
        name: Display name made of first and last name.
        username: Telegram username without '@', if any.
    """

    user_id: int
    name: str
    username: str | None


def find_unverified(
    members: Sequence[Member],
    claimed: frozenset[int],
) -> list[Member]:
    """Select the members whose user id is not verified.

    Args:
        members: Members of the group to check.
        claimed: User ids already verified.

    Returns:
        The members not in 'claimed', sorted by name and then by id.
    """
    unverified = [m for m in members if m.user_id not in claimed]
    return sorted(
        unverified,
        key=lambda m: (m.name.casefold(), m.user_id),
    )


def _format_line(member: Member) -> str:
    """Format one member as a report line.

    Args:
        member: The member to describe.

    Returns:
        A line with id, name and username, using '-' when missing.
    """
    username = f"@{member.username}" if member.username else "-"
    return f"{member.user_id} | {member.name} | {username}"


def format_report(total: int, unverified: Sequence[Member]) -> str:
    """Build the plain text audit report in Spanish.

    Args:
        total: Number of members checked, without admins and bots.
        unverified: Members that are not verified.

    Returns:
        The report with counters followed by one line per member.
    """
    verified = total - len(unverified)
    lines = [
        f"Miembros (sin admins ni bots): {total}",
        f"Verificados: {verified}",
        f"{_NOT_VERIFIED}: {len(unverified)}",
        *(_format_line(m) for m in unverified),
    ]
    return "\n".join(lines)


def _to_peer(group_id: int) -> PeerChannel | PeerChat:
    """Convert a Bot API group id into a Telethon peer.

    Args:
        group_id: Bot API chat id, for example -100XXXXXXXXXX.

    Returns:
        A PeerChannel for supergroups or a PeerChat for basic groups.
    """
    if str(group_id).startswith(_CHANNEL_PREFIX):
        return PeerChannel(channel_id=-group_id - _CHANNEL_OFFSET)
    return PeerChat(chat_id=-group_id)


def _session_file(session_path: Path) -> Path:
    """Return the file Telethon writes for a session path.

    Args:
        session_path: Path given to the Telethon client.

    Returns:
        The path of the '.session' file on disk.
    """
    if session_path.name.endswith(_SESSION_EXT):
        return session_path
    return session_path.with_name(session_path.name + _SESSION_EXT)


def _display_name(user: User) -> str:
    """Build the display name of a user.

    Args:
        user: Telethon user object.

    Returns:
        First and last name joined by a space and stripped.
    """
    parts = [user.first_name or "", user.last_name or ""]
    return " ".join(p for p in parts if p).strip()


_JOIN_LEAVE_ACTIONS: tuple[type[object], ...] = (
    MessageActionChatAddUser,
    MessageActionChatJoinedByLink,
    MessageActionChatJoinedByRequest,
    MessageActionChatDeleteUser,
)


@asynccontextmanager
async def _open_group(
    api_id: int,
    api_hash: str,
    session_path: Path,
    group_id: int,
) -> AsyncGenerator[tuple[TelegramClient, PeerChannel | PeerChat, int | None]]:
    """Connect an authorized client and resolve the group peer.

    Args:
        api_id: Telegram API id of the application.
        api_hash: Telegram API hash of the application.
        session_path: Telethon session file location, created if needed.
        group_id: Bot API group id, for example -100XXXXXXXXXX.

    Yields:
        The connected client, the group peer and the account user id.

    Raises:
        SessionNotAuthorizedError: If the session is missing or not logged in.
        GroupNotAccessibleError: If the account cannot see the group.
    """
    session_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session_path), api_id, api_hash)
    peer = _to_peer(group_id)
    try:
        await client.connect()
        session_file = _session_file(session_path)
        if session_file.exists():
            session_file.chmod(_SESSION_MODE)
        if not await client.is_user_authorized():
            msg = "Telethon session is missing or not logged in"
            raise SessionNotAuthorizedError(msg)
        me = await client.get_me()
        self_id: int | None = me.id if me is not None else None
        _ = await client.get_dialogs()
        try:
            _ = await client.get_input_entity(peer)
        except ValueError as err:
            msg = (
                "the Telethon account cannot see the group; "
                "it must be a member"
            )
            raise GroupNotAccessibleError(msg) from err
        yield client, peer, self_id
    finally:
        await client.disconnect()


def _is_join_or_leave(action: object | None) -> bool:
    """Tell whether a service message action is a join or leave notice.

    Args:
        action: The action of a Telegram message, if any.

    Returns:
        True for user additions, joins by link or request and removals.
    """
    return isinstance(action, _JOIN_LEAVE_ACTIONS)


async def fetch_members(
    api_id: int,
    api_hash: str,
    session_path: Path,
    group_id: int,
) -> list[Member]:
    """List the non-admin, non-bot members of a group.

    Args:
        api_id: Telegram API id of the application.
        api_hash: Telegram API hash of the application.
        session_path: Telethon session file location, created if needed.
        group_id: Bot API group id, for example -100XXXXXXXXXX.

    Returns:
        The members that are humans and not administrators.

    Raises:
        SessionNotAuthorizedError: If the session is missing or not logged in.
        GroupNotAccessibleError: If the account cannot see the group.
        RPCError: If Telegram rejects a participant request.
    """
    async with _open_group(
        api_id,
        api_hash,
        session_path,
        group_id,
    ) as (client, peer, self_id):
        admin_ids: set[int] = {
            user.id
            async for user in client.iter_participants(
                peer,
                filter=ChannelParticipantsAdmins(),
            )
        }
        members: list[Member] = []
        async for user in client.iter_participants(peer):
            if (
                user.bot
                or user.deleted
                or user.id in admin_ids
                or user.id == self_id
            ):
                continue
            members.append(
                Member(
                    user_id=user.id,
                    name=_display_name(user),
                    username=user.username,
                ),
            )
    return members


async def fetch_service_message_ids(
    api_id: int,
    api_hash: str,
    session_path: Path,
    group_id: int,
) -> list[int]:
    """List the ids of the join and leave service messages of a group.

    Reads the whole history. Nothing is deleted or modified.

    Args:
        api_id: Telegram API id of the application.
        api_hash: Telegram API hash of the application.
        session_path: Telethon session file location, created if needed.
        group_id: Bot API group id, for example -100XXXXXXXXXX.

    Returns:
        Ascending ids of the messages announcing joins or leaves.

    Raises:
        SessionNotAuthorizedError: If the session is missing or not logged in.
        GroupNotAccessibleError: If the account cannot see the group.
    """
    async with _open_group(
        api_id,
        api_hash,
        session_path,
        group_id,
    ) as (client, peer, _):
        ids = [
            message.id
            async for message in client.iter_messages(peer)
            if _is_join_or_leave(message.action)
        ]
    return sorted(ids)


async def interactive_login(
    api_id: int,
    api_hash: str,
    session_path: Path,
) -> None:
    """Log in to Telegram interactively and store the session file.

    Prompts on the terminal for phone, login code and 2FA password, so it
    must be run outside the bot event loop.

    Args:
        api_id: Telegram API id of the application.
        api_hash: Telegram API hash of the application.
        session_path: Telethon session file location, created if needed.
    """
    session_path.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(session_path), api_id, api_hash)
    try:
        _ = await client.start()
        session_file = _session_file(session_path)
        if session_file.exists():
            session_file.chmod(_SESSION_MODE)
    finally:
        await client.disconnect()
