"""Tests for the support ticket views."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from verificador_bot.store import Store, Ticket, TicketStatus
from verificador_bot.ticket_views import (
    TICKET_NEW_DATA,
    card_keyboard,
    card_text,
    offline_keyboard,
    refresh_cards,
)


def _ticket(
    status: TicketStatus = TicketStatus.PENDING,
    text: str | None = "necesito ayuda",
) -> Ticket:
    """Build a ticket for the tests.

    Args:
        status: Lifecycle state of the ticket.
        text: User description of the ticket.

    Returns:
        A ticket with fixed identifiers and timestamps.
    """
    return Ticket(
        id=7,
        user_id=42,
        status=status,
        created_at=1,
        updated_at=1,
        text=text,
        admin_id=None,
        code=None,
    )


def test_card_text_escapes_user_text() -> None:
    """Escape HTML in the user description of the card."""
    ticket = _ticket(text="<b>hola</b> & <script>")

    result = card_text(ticket, "Ana")

    assert "&lt;b&gt;hola&lt;/b&gt; &amp; &lt;script&gt;" in result
    assert "<b>hola</b>" not in result


def test_card_text_without_text_shows_placeholder() -> None:
    """Show a placeholder when the description was purged."""
    result = card_text(_ticket(text=None), "Ana")

    assert "(texto eliminado)" in result


def test_card_text_appends_footer() -> None:
    """Append the footer as the last line of the card."""
    result = card_text(_ticket(), "Ana", "✅ Cerrado")

    assert result.splitlines()[-1] == "✅ Cerrado"


def test_card_keyboard_callback_data() -> None:
    """Pending cards carry accept and reject callbacks with the id."""
    markup = card_keyboard(_ticket())

    assert markup is not None
    callbacks = [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]
    assert callbacks == ["tk:a:7", "tk:r:7", "tk:l"]


@pytest.mark.parametrize(
    "status",
    [TicketStatus.REJECTED, TicketStatus.CLOSED],
)
def test_card_keyboard_only_back_when_settled(status: TicketStatus) -> None:
    """Keep only the back button once the ticket is rejected or closed.

    Args:
        status: Settled lifecycle state of the ticket.
    """
    markup = card_keyboard(_ticket(status=status))

    assert [b.callback_data for r in markup.inline_keyboard for b in r] == [
        "tk:l",
    ]


def test_card_keyboard_close_button_when_accepted() -> None:
    """Accepted cards carry the close callback and the back button."""
    markup = card_keyboard(_ticket(status=TicketStatus.ACCEPTED))

    assert markup is not None
    callbacks = [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]
    assert callbacks == ["tk:c:7", "tk:l"]


def test_card_keyboard_renew_button_when_expired() -> None:
    """Expired accepted cards offer a new code before the close button."""
    markup = card_keyboard(_ticket(status=TicketStatus.ACCEPTED), expired=True)

    callbacks = [b.callback_data for r in markup.inline_keyboard for b in r]
    assert callbacks == ["tk:n:7", "tk:c:7", "tk:l"]


def test_ticket_new_data_constant() -> None:
    """Expose the callback data of the user button."""
    assert TICKET_NEW_DATA == "tk:new"


def test_refresh_cards_uses_explicit_cards() -> None:
    """Edit the given cards even when the store no longer tracks them."""
    bot = MagicMock()
    bot.edit_message_text = AsyncMock()
    store = MagicMock(spec=Store)
    store.ticket_cards.return_value = []
    ticket = _ticket(status=TicketStatus.REJECTED)

    asyncio.run(
        refresh_cards(
            bot,
            store,
            ticket,
            "❌ Rechazado",
            cards=[(100, 5), (101, 6)],
        ),
    )

    store.ticket_cards.assert_not_called()
    edited = [
        (call.kwargs["chat_id"], call.kwargs["message_id"])
        for call in bot.edit_message_text.await_args_list
    ]
    assert edited == [(100, 5), (101, 6)]


def test_offline_keyboard_single_command_button() -> None:
    """Build one button with the literal offline command and one-time."""
    markup = offline_keyboard("K7QM-2XPA")

    assert markup.one_time_keyboard is True
    assert markup.resize_keyboard is True
    assert len(markup.keyboard) == 1
    assert len(markup.keyboard[0]) == 1
    assert markup.keyboard[0][0].text == "/offline K7QM-2XPA"
