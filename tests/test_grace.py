"""Tests for the automatic expulsion job of expired warnings."""

import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from telegram import Bot
from telegram.ext import Application, CallbackContext, ContextTypes

from verificador_bot import members
from verificador_bot.attempts import Attempts
from verificador_bot.config import Settings
from verificador_bot.grace import expel_expired
from verificador_bot.members import KickResult
from verificador_bot.state import AppState
from verificador_bot.store import Store
from verificador_bot.verify import Verifier

_BOT_ID: str = "123:abc-sample"
_ADMIN_CHAT_ID: int = -1009999999999
_GROUP_ID: int = -1001234567890
_ADMIN_ID: int = 111
_STATE_KEY: str = "state"
_GRACE_SECONDS: int = 60
_EXPIRED: int = int(time.time()) - 120
_FRESH: int = int(time.time()) - 30


def _settings() -> Settings:
    """Build settings for the expulsion job tests.

    Returns:
        The application settings with a 60 second grace period.
    """
    return Settings(
        bot_token=_BOT_ID,
        group_id=_GROUP_ID,
        admin_chat_id=_ADMIN_CHAT_ID,
        admin_ids=(_ADMIN_ID,),
        group_invite_url="https://t.me/+invite",
        convocatoria="Convocatoria 2026",
        pepper="p" * 16,
        roster_path=Path("docs/aprobados.txt"),
        db_path=Path("data/verificador.db"),
        max_attempts=3,
        attempts_ttl_seconds=3600,
        log_level="INFO",
        clean_service_messages=True,
        verification_grace_seconds=_GRACE_SECONDS,
    )


def _context(store: Store) -> ContextTypes.DEFAULT_TYPE:
    """Build a callback context holding the state with the given store.

    Args:
        store: The store backing the application state.

    Returns:
        A callback context with the application state in bot data.
    """
    application = Application.builder().token(_BOT_ID).build()
    context = CallbackContext(application)
    context.bot_data[_STATE_KEY] = AppState(
        settings=_settings(),
        verifier=MagicMock(spec=Verifier),
        store=store,
        attempts=MagicMock(spec=Attempts),
    )
    return context


def _run(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    is_member: bool = True,
) -> tuple[AsyncMock, AsyncMock]:
    """Run the expulsion job with the membership and kick calls mocked.

    Args:
        context: Callback context of the job.
        is_member: Value returned by the mocked membership check.

    Returns:
        The mocked expel_users and send_message coroutines.
    """
    fake_expel = AsyncMock(return_value=KickResult(removed=1, failed=0))
    fake_send = AsyncMock()
    with (
        patch.object(
            members, "is_member", new=AsyncMock(return_value=is_member)
        ),
        patch.object(members, "expel_users", new=fake_expel),
        patch.object(Bot, "send_message", new=fake_send),
    ):
        asyncio.run(expel_expired(context))
    return fake_expel, fake_send


def test_expired_unverified_member_is_expelled() -> None:
    """Expel a warned member past the grace period and notify admins."""
    store = Store(":memory:")
    store.add_warnings([500], warned_at=_EXPIRED)
    context = _context(store)

    fake_expel, fake_send = _run(context)

    fake_expel.assert_awaited_once()
    expel_call = fake_expel.await_args
    assert expel_call is not None
    assert list(expel_call.args[2]) == [500]
    assert store.warned_user_ids() == frozenset()
    fake_send.assert_awaited_once()
    send_call = fake_send.await_args
    assert send_call is not None
    assert "1 expulsados, 0 fallidos" in send_call.kwargs["text"]


def test_claimed_member_is_not_expelled_but_warning_cleared() -> None:
    """Keep a warned member who claimed a roster entry and clear the flag."""
    store = Store(":memory:")
    store.add_claim("token-a", 500)
    store.add_warnings([500], warned_at=_EXPIRED)
    context = _context(store)

    fake_expel, fake_send = _run(context)

    fake_expel.assert_not_awaited()
    fake_send.assert_not_awaited()
    assert store.warned_user_ids() == frozenset()


def test_fresh_warning_is_untouched() -> None:
    """Leave warnings inside the grace period alone."""
    store = Store(":memory:")
    store.add_warnings([500], warned_at=_FRESH)
    context = _context(store)

    fake_expel, fake_send = _run(context)

    fake_expel.assert_not_awaited()
    fake_send.assert_not_awaited()
    assert store.warned_user_ids() == frozenset({500})


def test_admin_is_skipped() -> None:
    """Never expel a configured admin even when the warning expired."""
    store = Store(":memory:")
    store.add_warnings([_ADMIN_ID], warned_at=_EXPIRED)
    context = _context(store)

    fake_expel, fake_send = _run(context)

    fake_expel.assert_not_awaited()
    fake_send.assert_not_awaited()
    assert store.warned_user_ids() == frozenset()


def test_user_who_left_is_not_banned() -> None:
    """Skip a warned user who already left the group, without a ban."""
    store = Store(":memory:")
    store.add_warnings([500], warned_at=_EXPIRED)
    context = _context(store)

    fake_expel, fake_send = _run(context, is_member=False)

    fake_expel.assert_not_awaited()
    fake_send.assert_not_awaited()
    assert store.warned_user_ids() == frozenset()


def test_admin_not_notified_when_nothing_happened() -> None:
    """Stay silent when every expired warning was skipped."""
    store = Store(":memory:")
    store.add_claim("token-a", 500)
    store.add_warnings([500], warned_at=_EXPIRED)
    context = _context(store)

    _, fake_send = _run(context)

    fake_send.assert_not_awaited()


def test_no_expired_warnings_does_nothing() -> None:
    """Return early without touching the group when nothing is expired."""
    store = Store(":memory:")
    context = _context(store)

    fake_expel, fake_send = _run(context)

    fake_expel.assert_not_awaited()
    fake_send.assert_not_awaited()
