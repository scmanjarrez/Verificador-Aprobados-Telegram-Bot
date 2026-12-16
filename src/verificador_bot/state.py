"""Shared application state kept in the PTB application data."""

from dataclasses import dataclass

from telegram.ext import ContextTypes

from verificador_bot.attempts import Attempts
from verificador_bot.config import Settings
from verificador_bot.store import Store
from verificador_bot.verify import Verifier

_STATE_KEY: str = "state"


@dataclass(slots=True, frozen=True)
class AppState:
    """Collaborators shared by every handler.

    Attributes:
        settings: Validated bot configuration.
        verifier: Checker for name and digits pairs against the roster.
        store: SQLite storage for claims and conflicts.
        attempts: In-memory counter of failed verification attempts.
    """

    settings: Settings
    verifier: Verifier
    store: Store
    attempts: Attempts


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
