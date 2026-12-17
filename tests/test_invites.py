"""Tests for the single-use invite links and join request handling."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import (
    Bot,
    Chat,
    ChatInviteLink,
    ChatJoinRequest,
    Update,
    User,
)
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot.config import Settings
from verificador_bot.invites import on_join_request
from verificador_bot.store import Store

_BOT_ID: str = "123:abc-sample"
_USER_ID: int = 424242
_GROUP_ID: int = -1001234567890
_ADMIN_CHAT_ID: int = -1009999999999
_OTHER_CHAT_ID: int = -1005555555555
_INVITE_URL: str = "https://t.me/+sample"


def _settings() -> Settings:
    """Build settings with a known group and admin chat.

    Returns:
        The application settings used by the invite tests.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_chat_id=_ADMIN_CHAT_ID,
        admin_ids=(111,),
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        log_level="INFO",
    )


def _context() -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context backed by an offline application.

    Returns:
        A callback context whose bot is an offline Bot instance.
    """
    application = Application.builder().token(_BOT_ID).build()
    return CallbackContext(application)


def _invite_link() -> ChatInviteLink:
    """Build the chat invite link used in join requests.

    Returns:
        The invite link object as received in a join request.
    """
    creator = User(id=111, first_name="Admin", is_bot=False)
    return ChatInviteLink(
        invite_link=_INVITE_URL,
        creator=creator,
        creates_join_request=True,
        is_primary=False,
        is_revoked=False,
    )


def _join_update(
    *,
    chat_id: int,
    user_id: int,
    with_link: bool,
) -> Update:
    """Build a join request update, optionally through an invite link.

    Args:
        chat_id: Identifier of the chat receiving the request.
        user_id: Telegram identifier of the requesting user.
        with_link: Whether the request comes through the invite link.

    Returns:
        An update carrying the join request.
    """
    request = ChatJoinRequest(
        chat=Chat(id=chat_id, type=Chat.SUPERGROUP),
        from_user=User(id=user_id, first_name="Test", is_bot=False),
        date=datetime.now(tz=UTC),
        user_chat_id=user_id,
        invite_link=_invite_link() if with_link else None,
    )
    return Update(update_id=1, chat_join_request=request)


def _state(store: MagicMock) -> SimpleNamespace:
    """Build a stand-in for the shared application state.

    Args:
        store: Fake store answering the invite queries.

    Returns:
        A namespace exposing the settings and the store.
    """
    return SimpleNamespace(settings=_settings(), store=store)


def _store(*, known: bool, bound: bool) -> MagicMock:
    """Build a fake store with the given invite answers.

    Args:
        known: Whether the invite link exists in the store.
        bound: Whether binding the link to the user succeeds.

    Returns:
        A mock store with the invite methods configured.
    """
    store = MagicMock(spec=Store)
    store.get_invite_by_url.return_value = MagicMock() if known else None
    store.bind_invite.return_value = bound
    return store


def _kwargs(mock: AsyncMock) -> dict[str, object]:
    """Return the keyword arguments of the last awaited call.

    Args:
        mock: Async mock that was awaited.

    Returns:
        The keyword arguments of the last await.
    """
    call = mock.await_args
    assert call is not None
    return dict(call.kwargs)


def _assert_kwargs(mock: AsyncMock, expected: dict[str, object]) -> None:
    """Assert that the last awaited call received the expected keywords.

    Args:
        mock: Async mock that was awaited.
        expected: Keyword arguments that must match the call.
    """
    kwargs = _kwargs(mock)
    for key, value in expected.items():
        assert kwargs[key] == value


def _run(
    update: Update,
    store: MagicMock,
) -> tuple[AsyncMock, AsyncMock, AsyncMock, AsyncMock, AsyncMock]:
    """Run the join request handler with every Telegram call mocked.

    Args:
        update: Update carrying the join request.
        store: Fake store answering the invite queries.

    Returns:
        The approve, revoke, decline, send and state mocks in that order.
    """
    context = _context()
    with (
        patch(
            "verificador_bot.invites.get_state",
            return_value=_state(store),
        ),
        patch.object(
            Bot,
            "approve_chat_join_request",
            new_callable=AsyncMock,
        ) as approve,
        patch.object(
            Bot,
            "revoke_chat_invite_link",
            new_callable=AsyncMock,
        ) as revoke,
        patch.object(
            Bot,
            "decline_chat_join_request",
            new_callable=AsyncMock,
        ) as decline,
        patch.object(
            Bot,
            "send_message",
            new_callable=AsyncMock,
        ) as send,
    ):
        asyncio.run(on_join_request(update, context))
    return approve, revoke, decline, send, AsyncMock()


def test_first_use_is_approved_and_revoked() -> None:
    """Approve the request and revoke the link on first use."""
    store = _store(known=True, bound=True)
    update = _join_update(chat_id=_GROUP_ID, user_id=_USER_ID, with_link=True)
    approve, revoke, decline, send, _ = _run(update, store)

    store.bind_invite.assert_called_once_with(_INVITE_URL, _USER_ID)
    approve.assert_awaited_once()
    _assert_kwargs(approve, {"chat_id": _GROUP_ID, "user_id": _USER_ID})
    revoke.assert_awaited_once()
    _assert_kwargs(
        revoke,
        {
            "chat_id": _GROUP_ID,
            "invite_link": _INVITE_URL,
        },
    )
    decline.assert_not_awaited()
    send.assert_not_awaited()


def test_unknown_invite_link_is_declined() -> None:
    """Decline the request when the link is not one of the generated ones."""
    store = _store(known=False, bound=True)
    update = _join_update(chat_id=_GROUP_ID, user_id=_USER_ID, with_link=True)
    approve, revoke, decline, send, _ = _run(update, store)

    store.bind_invite.assert_not_called()
    decline.assert_awaited_once()
    _assert_kwargs(decline, {"chat_id": _GROUP_ID, "user_id": _USER_ID})
    approve.assert_not_awaited()
    revoke.assert_not_awaited()
    send.assert_not_awaited()


def test_join_without_invite_link_is_declined() -> None:
    """Decline the request when it does not come through an invite link."""
    store = _store(known=True, bound=True)
    update = _join_update(chat_id=_GROUP_ID, user_id=_USER_ID, with_link=False)
    approve, revoke, decline, send, _ = _run(update, store)

    decline.assert_awaited_once()
    _assert_kwargs(decline, {"chat_id": _GROUP_ID, "user_id": _USER_ID})
    approve.assert_not_awaited()
    revoke.assert_not_awaited()
    send.assert_not_awaited()


def test_used_link_by_other_user_is_declined_and_alerted() -> None:
    """Decline a second user of a bound link and warn the admin chat."""
    store = _store(known=True, bound=False)
    update = _join_update(chat_id=_GROUP_ID, user_id=_USER_ID, with_link=True)
    approve, revoke, decline, send, _ = _run(update, store)

    decline.assert_awaited_once()
    _assert_kwargs(decline, {"chat_id": _GROUP_ID, "user_id": _USER_ID})
    approve.assert_not_awaited()
    revoke.assert_not_awaited()
    send.assert_awaited_once()
    assert _kwargs(send)["parse_mode"] == "HTML"
    assert _kwargs(send)["chat_id"] == _ADMIN_CHAT_ID
    text = _kwargs(send)["text"]
    assert isinstance(text, str)
    assert f"tg://user?id={_USER_ID}" in text


def test_same_user_retrying_bound_link_is_approved() -> None:
    """Approve again when the bound link is retried by the same user."""
    store = _store(known=True, bound=True)
    update = _join_update(chat_id=_GROUP_ID, user_id=_USER_ID, with_link=True)
    approve, revoke, decline, send, _ = _run(update, store)

    approve.assert_awaited_once()
    _assert_kwargs(approve, {"chat_id": _GROUP_ID, "user_id": _USER_ID})
    revoke.assert_awaited_once()
    decline.assert_not_awaited()
    send.assert_not_awaited()


def test_join_for_other_chat_is_ignored() -> None:
    """Leave requests for other chats untouched."""
    store = _store(known=True, bound=True)
    update = _join_update(
        chat_id=_OTHER_CHAT_ID,
        user_id=_USER_ID,
        with_link=True,
    )
    approve, revoke, decline, send, _ = _run(update, store)

    store.bind_invite.assert_not_called()
    approve.assert_not_awaited()
    revoke.assert_not_awaited()
    decline.assert_not_awaited()
    send.assert_not_awaited()
