"""Expel members whose verification grace period has run out.

The job runs periodically. Warned users who have not verified before the
grace period ends are removed from the group. Claimed users, admins and
users who already left are skipped. Only counts are logged, never user
data.
"""

import logging
import time

from telegram.ext import ContextTypes

from verificador_bot import members
from verificador_bot.state import get_state

_LOGGER: logging.Logger = logging.getLogger(__name__)

_SECONDS_PER_HOUR: int = 3600


async def expel_expired(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove warned members whose grace period has expired.

    Members who claimed a roster entry, admins and members who already
    left the group are not removed. Every processed warning is cleared,
    so a user is never retried forever. The admin chat is notified with
    counts when anyone was removed or failed to be removed.

    Args:
        context: Callback context of the scheduled job.
    """
    state = get_state(context)
    settings = state.settings
    store = state.store
    bot = context.bot

    cutoff = int(time.time()) - settings.verification_grace_hours * (
        _SECONDS_PER_HOUR
    )
    ids = store.expired_warnings(cutoff)
    if not ids:
        return

    claimed = store.claimed_user_ids()
    admins = frozenset(settings.admin_ids)
    remaining: list[int] = []
    for user_id in ids:
        if user_id in claimed or user_id in admins:
            continue
        if not await members.is_member(bot, settings.group_id, user_id):
            continue
        remaining.append(user_id)

    result = members.KickResult(removed=0, failed=0)
    if remaining:
        result = await members.expel_users(
            bot,
            settings.group_id,
            remaining,
        )
    _ = store.clear_warnings(ids)

    _LOGGER.info(
        "Grace job processed %d warnings, removed %d, failed %d",
        len(ids),
        result.removed,
        result.failed,
    )
    if result.removed or result.failed:
        await bot.send_message(
            chat_id=settings.admin_chat_id,
            text=(
                f"Expulsión automática: {result.removed} expulsados, "
                f"{result.failed} fallidos."
            ),
        )
