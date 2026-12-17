"""Shared application state kept in the PTB application data."""

from dataclasses import dataclass

from telegram.ext import ContextTypes

from verificador_bot.config import Settings
from verificador_bot.store import Store

_STATE_KEY: str = "state"


@dataclass(slots=True, frozen=True)
class AppState:
    """Collaborators shared by every handler.

    Attributes:
        settings: Validated bot configuration.
        store: SQLite storage for invitation links.
    """

    settings: Settings
    store: Store


def get_state(context: ContextTypes.DEFAULT_TYPE) -> AppState:
    """Return the shared application state.

    Args:
        context: Callback context of the current handler.

    Returns:
        The AppState stored under the 'state' key of the bot data.

    Raises:
        TypeError: If the state was never stored in the bot data.
    """
    state = context.bot_data.get(_STATE_KEY)
    if not isinstance(state, AppState):
        msg = "application state is missing from bot_data"
        raise TypeError(msg)
    return state
