"""Tests for the warn and kick helpers of unverified members."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from telegram import (
    Bot,
    ChatMemberAdministrator,
    ChatMemberLeft,
    ChatMemberMember,
    ChatMemberRestricted,
    User,
)
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError

from verificador_bot.audit import Member
from verificador_bot.members import (
    DeleteResult,
    KickResult,
    WarnResult,
    build_mention_messages,
    build_warning,
    delete_messages,
    expel_users,
    format_duration,
    is_member,
    kick_unverified,
    warn_unverified,
)

_GROUP_ID: int = -1001234567890
_BOT_USERNAME: str = "verificador_sample_bot"
_BATCH_SIZE: int = 2
_DM_USER_ID: int = 10
_FIRST_UID: int = 1
_LAST_UID: int = 5
_GROUP_CALLS: int = 4
_BATCHES: int = 3
_REMOVED: int = 2
_FAILED: int = 1
_MESSAGE_IDS_TOTAL: int = 250
_CHUNK_SIZE: int = 100
_LAST_CHUNK_SIZE: int = 50
_DELETE_CALLS: int = 3
_GRACE_SECONDS: int = 86400
_TWO_MINUTES: int = 120
_FORTY_FIVE_SECONDS: int = 45
_ONE_HOUR_SECONDS: int = 3600
_ONE_MINUTE_SECONDS: int = 60
_TWO_HOURS_SECONDS: int = 7200
_NINETY_MINUTES: int = 5400
_NINETY_SECONDS: int = 90
_ONE_SECOND: int = 1
_FALLBACK_DELETED: int = 1
_FALLBACK_FAILED: int = 3
_LONG_REASON_LENGTH: int = 150
_REASON_MAX_LENGTH: int = 100


def _bot() -> AsyncMock:
    """Build a mocked bot whose username is the sample bot username.

    Returns:
        An async mock bot with get_me answering the sample identity.
    """
    bot = AsyncMock(spec=Bot)
    bot.get_me.return_value = User(
        id=1,
        first_name="Verificador",
        is_bot=True,
        username=_BOT_USERNAME,
    )
    return bot


def _member(user_id: int, name: str = "Ana Lopez") -> Member:
    """Build a member for the tests.

    Args:
        user_id: Telegram user identifier of the member.
        name: Display name of the member.

    Returns:
        A member without username.
    """
    return Member(user_id=user_id, name=name, username=None)


def test_format_duration_table() -> None:
    """Format whole hours, minutes and seconds with Spanish plurals."""
    cases = {
        _ONE_HOUR_SECONDS: "1 hora",
        _GRACE_SECONDS: "24 horas",
        _ONE_MINUTE_SECONDS: "1 minuto",
        _TWO_MINUTES: "2 minutos",
        _NINETY_MINUTES: "90 minutos",
        _ONE_SECOND: "1 segundo",
        _FORTY_FIVE_SECONDS: "45 segundos",
        _NINETY_SECONDS: "90 segundos",
    }

    for seconds, expected in cases.items():
        assert format_duration(seconds) == expected


def test_format_duration_prefers_largest_whole_unit() -> None:
    """Use hours over minutes when the duration is a whole number of hours."""
    assert format_duration(_TWO_HOURS_SECONDS) == "2 horas"


def test_build_warning_includes_bot_and_grace_period() -> None:
    """Mention the bot, the verification steps and the grace period."""
    text = build_warning(_BOT_USERNAME, _GRACE_SECONDS)

    assert f"@{_BOT_USERNAME}" in text
    assert "/verificar" in text
    assert (
        "Tienes 24 horas desde este aviso; pasado ese tiempo "
        "serás expulsado automáticamente del grupo."
    ) in text


def test_build_warning_singular_hour() -> None:
    """Use the singular form when the grace period is one hour."""
    text = build_warning(_BOT_USERNAME, _ONE_HOUR_SECONDS)

    assert "Tienes 1 hora desde este aviso" in text
    assert "horas" not in text


def test_build_warning_minutes_and_seconds() -> None:
    """Show short grace periods in minutes or seconds."""
    assert "Tienes 2 minutos desde este aviso" in build_warning(
        _BOT_USERNAME, _TWO_MINUTES
    )
    assert "Tienes 45 segundos desde este aviso" in build_warning(
        _BOT_USERNAME, _FORTY_FIVE_SECONDS
    )


def test_build_mention_messages_batches_members() -> None:
    """Split mentions into batches with the warning before each one."""
    members = [_member(i) for i in range(_FIRST_UID, _LAST_UID + 1)]

    messages = build_mention_messages(members, "AVISO", batch_size=_BATCH_SIZE)

    assert len(messages) == _BATCHES
    assert all(message.startswith("AVISO\n\n") for message in messages)
    assert f'tg://user?id={_FIRST_UID}"' in messages[0]
    assert f'tg://user?id={_LAST_UID}"' in messages[-1]


def test_build_mention_messages_empty_members() -> None:
    """Return no messages when there is nobody to mention."""
    assert build_mention_messages([], "AVISO") == []


def test_build_mention_messages_fallback_name_and_escape() -> None:
    """Use a fallback name when empty and escape the display name."""
    members = [_member(7, "   "), _member(8, "<i>Eva</i>")]

    messages = build_mention_messages(members, "AVISO")

    assert ">usuario</a>" in messages[0]
    assert "&lt;i&gt;Eva&lt;/i&gt;" in messages[0]


def test_warn_unverified_counts_dm_and_fallback_mentions() -> None:
    """Warn privately and mention only the members DMs cannot reach."""
    bot = _bot()
    bot.send_message.side_effect = [
        None,
        Forbidden("bot was blocked"),
        None,
        None,
    ]
    members = [_member(1), _member(2), _member(3)]

    result = asyncio.run(
        warn_unverified(bot, _GROUP_ID, members, _GRACE_SECONDS)
    )

    assert result == WarnResult(dm_sent=2, mentioned=1)
    assert bot.send_message.await_count == _GROUP_CALLS
    group_call = bot.send_message.await_args_list[-1]
    assert group_call.kwargs["chat_id"] == _GROUP_ID
    assert group_call.kwargs["parse_mode"] == ParseMode.HTML
    assert "tg://user?id=2" in group_call.kwargs["text"]


def test_warn_unverified_sends_dm_with_html_parse_mode() -> None:
    """Send the private warning to each member in HTML mode."""
    bot = _bot()
    members = [_member(_DM_USER_ID)]

    result = asyncio.run(
        warn_unverified(bot, _GROUP_ID, members, _ONE_HOUR_SECONDS)
    )

    assert result == WarnResult(dm_sent=1, mentioned=0)
    bot.send_message.assert_awaited_once()
    dm_call = bot.send_message.await_args
    assert dm_call.kwargs["chat_id"] == _DM_USER_ID
    assert dm_call.kwargs["parse_mode"] == ParseMode.HTML
    assert "Tienes 1 hora desde este aviso" in dm_call.kwargs["text"]


def test_kick_unverified_counts_failures() -> None:
    """Count a failed removal without stopping the remaining members."""
    bot = _bot()
    bot.ban_chat_member.side_effect = [
        None,
        TelegramError("not enough rights"),
        None,
    ]
    members = [_member(1), _member(2), _member(3)]

    result = asyncio.run(kick_unverified(bot, _GROUP_ID, members))

    assert result == KickResult(removed=_REMOVED, failed=_FAILED)
    assert bot.unban_chat_member.await_count == _REMOVED
    unban_call = bot.unban_chat_member.await_args
    assert unban_call.kwargs["chat_id"] == _GROUP_ID
    assert unban_call.kwargs["only_if_banned"] is True


def test_kick_unverified_without_members() -> None:
    """Do nothing when there are no members to remove."""
    bot = _bot()

    result = asyncio.run(kick_unverified(bot, _GROUP_ID, []))

    assert result == KickResult(removed=0, failed=0)
    bot.ban_chat_member.assert_not_awaited()


def test_expel_users_removes_each_user() -> None:
    """Ban and unban every id so the users can rejoin later."""
    bot = _bot()

    result = asyncio.run(expel_users(bot, _GROUP_ID, [1, 2]))

    assert result == KickResult(removed=2, failed=0)
    assert bot.ban_chat_member.await_count == _REMOVED
    assert bot.unban_chat_member.await_count == _REMOVED
    ban_ids = [
        call.kwargs["user_id"] for call in bot.ban_chat_member.await_args_list
    ]
    assert ban_ids == [1, 2]


def test_expel_users_counts_failures() -> None:
    """Count a failed ban and keep removing the remaining users."""
    bot = _bot()
    bot.ban_chat_member.side_effect = [
        TelegramError("user not found"),
        None,
    ]

    result = asyncio.run(expel_users(bot, _GROUP_ID, [1, 2]))

    assert result == KickResult(removed=1, failed=1)
    bot.unban_chat_member.assert_awaited_once()


def test_expel_users_empty_does_not_call_api() -> None:
    """Return zero counts and skip the API when there are no ids."""
    bot = _bot()

    result = asyncio.run(expel_users(bot, _GROUP_ID, []))

    assert result == KickResult(removed=0, failed=0)
    bot.ban_chat_member.assert_not_awaited()


def test_is_member_true_for_regular_roles() -> None:
    """Treat members, administrators and owners as group members."""
    bot = _bot()
    roles = [
        ChatMemberMember(user=User(id=1, first_name="A", is_bot=False)),
        ChatMemberAdministrator(
            user=User(id=1, first_name="A", is_bot=False),
            can_be_edited=False,
            is_anonymous=False,
            can_manage_chat=True,
            can_delete_messages=True,
            can_manage_video_chats=True,
            can_restrict_members=True,
            can_promote_members=False,
            can_change_info=True,
            can_invite_users=True,
            can_post_stories=False,
            can_edit_stories=False,
            can_delete_stories=False,
        ),
    ]
    bot.get_chat_member.side_effect = roles

    assert asyncio.run(is_member(bot, _GROUP_ID, 1)) is True
    assert asyncio.run(is_member(bot, _GROUP_ID, 1)) is True


def _restricted(*, is_member_flag: bool) -> ChatMemberRestricted:
    """Build a restricted chat member with the given membership flag.

    Args:
        is_member_flag: Whether the restricted user is still a member.

    Returns:
        A restricted chat member for the sample user.
    """
    return ChatMemberRestricted(
        user=User(id=1, first_name="A", is_bot=False),
        is_member=is_member_flag,
        can_send_messages=False,
        can_send_audios=False,
        can_send_documents=False,
        can_send_photos=False,
        can_send_videos=False,
        can_send_video_notes=False,
        can_send_voice_notes=False,
        can_send_polls=False,
        can_send_other_messages=False,
        can_add_web_page_previews=False,
        can_change_info=False,
        can_invite_users=False,
        can_pin_messages=False,
        can_manage_topics=False,
        can_edit_tag=False,
        can_react_to_messages=False,
        until_date=datetime(2030, 1, 1, tzinfo=UTC),
    )


def test_is_member_restricted_depends_on_is_member_flag() -> None:
    """Use the is_member flag for restricted users."""
    bot = _bot()
    bot.get_chat_member.side_effect = [
        _restricted(is_member_flag=True),
        _restricted(is_member_flag=False),
    ]

    assert asyncio.run(is_member(bot, _GROUP_ID, 1)) is True
    assert asyncio.run(is_member(bot, _GROUP_ID, 1)) is False


def test_is_member_false_for_left_or_missing_user() -> None:
    """Return False when the user left or the lookup fails."""
    bot = _bot()
    bot.get_chat_member.side_effect = [
        ChatMemberLeft(user=User(id=1, first_name="A", is_bot=False)),
        TelegramError("user not found"),
    ]

    assert asyncio.run(is_member(bot, _GROUP_ID, 1)) is False
    assert asyncio.run(is_member(bot, _GROUP_ID, 1)) is False


def test_delete_messages_chunks_by_hundred() -> None:
    """Delete 250 ids in three chunks and return the submitted count."""
    bot = _bot()
    message_ids = list(range(1, _MESSAGE_IDS_TOTAL + 1))

    result = asyncio.run(delete_messages(bot, _GROUP_ID, message_ids))

    assert result == DeleteResult(
        deleted=_MESSAGE_IDS_TOTAL,
        failed=0,
        reason=None,
    )
    assert bot.delete_messages.await_count == _DELETE_CALLS
    bot.delete_message.assert_not_awaited()
    sizes = [
        len(call.kwargs["message_ids"])
        for call in bot.delete_messages.await_args_list
    ]
    assert sizes == [_CHUNK_SIZE, _CHUNK_SIZE, _LAST_CHUNK_SIZE]
    first_call = bot.delete_messages.await_args_list[0]
    assert first_call.kwargs["chat_id"] == _GROUP_ID


def test_delete_messages_empty_does_not_call_api() -> None:
    """Return zero and skip the API when there are no ids."""
    bot = _bot()

    result = asyncio.run(delete_messages(bot, _GROUP_ID, []))

    assert result == DeleteResult(deleted=0, failed=0, reason=None)
    bot.delete_messages.assert_not_awaited()
    bot.delete_message.assert_not_awaited()


def test_delete_messages_falls_back_to_single_deletes() -> None:
    """Retry a failed chunk one by one and count each outcome exactly."""
    bot = _bot()
    bot.delete_messages.side_effect = [TelegramError("chunk refused")]
    bot.delete_message.side_effect = [
        None,
        TelegramError("message can't be deleted"),
        TelegramError("message to delete not found"),
        TelegramError("message can't be deleted"),
    ]

    result = asyncio.run(delete_messages(bot, _GROUP_ID, [1, 2, 3, 4]))

    assert result == DeleteResult(
        deleted=_FALLBACK_DELETED,
        failed=_FALLBACK_FAILED,
        reason="message can't be deleted",
    )
    assert (
        bot.delete_message.await_count == _FALLBACK_FAILED + _FALLBACK_DELETED
    )
    single = bot.delete_message.await_args_list[0]
    assert single.kwargs["chat_id"] == _GROUP_ID
    assert single.kwargs["message_id"] == 1


def test_delete_messages_all_fail_truncates_reason() -> None:
    """Count every id as failed and cut the reason to 100 characters."""
    bot = _bot()
    long_text = "x" * _LONG_REASON_LENGTH
    bot.delete_messages.side_effect = [TelegramError(long_text)]
    bot.delete_message.side_effect = [
        TelegramError(long_text),
        TelegramError(long_text),
    ]

    result = asyncio.run(delete_messages(bot, _GROUP_ID, [1, 2]))

    assert result == DeleteResult(
        deleted=0,
        failed=2,
        reason="x" * _REASON_MAX_LENGTH,
    )
