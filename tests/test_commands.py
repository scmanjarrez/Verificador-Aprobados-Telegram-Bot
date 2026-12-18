"""Tests for the command registry, menu, and dynamic help text."""

import re

import pytest

from verificador_bot import commands
from verificador_bot.commands import CommandSpec

_NAME_PATTERN: re.Pattern[str] = re.compile(r"[a-z0-9_]{1,32}")
_MAX_DESCRIPTION_LENGTH: int = 256
_KEYBOARD_ROW_SIZE: int = 2


def test_public_menu_excludes_admin_commands() -> None:
    """Check that the public menu omits admin-only commands."""
    names = [cmd.command for cmd in commands.bot_commands(admin=False)]

    assert names == ["start", "ayuda", "fuente", "offline"]


def test_admin_menu_includes_admin_commands() -> None:
    """Check that the admin menu includes every registered command."""
    names = [cmd.command for cmd in commands.bot_commands(admin=True)]

    assert names == [
        "start",
        "ayuda",
        "fuente",
        "offline",
        "estado",
        "enlaces",
        "codigo",
        "tickets",
    ]
    assert len(names) == len(commands.COMMANDS)


def test_help_text_hides_admin_section_for_public_users() -> None:
    """Check that the public help text omits admin commands."""
    text = commands.help_text(admin=False)

    assert "/start" in text
    assert "/fuente" in text
    assert "/estado" not in text
    assert "/enlaces" not in text
    assert "Solo admins" not in text


def test_help_text_shows_admin_section_for_admins() -> None:
    """Check that the admin help text lists admin commands."""
    text = commands.help_text(admin=True)

    assert "Solo admins" in text
    assert "/estado" in text
    assert "/enlaces" in text


def test_tickets_command_is_admin_only() -> None:
    """Check that /tickets is in the admin menu but not the public one."""
    public = [cmd.command for cmd in commands.bot_commands(admin=False)]
    admin = [cmd.command for cmd in commands.bot_commands(admin=True)]

    assert "tickets" not in public
    assert "tickets" in admin


def test_admin_only_commands_are_estado_enlaces_codigo_and_tickets() -> None:
    """Check that the admin-only commands are exactly the expected ones."""
    admin_names = {spec.name for spec in commands.COMMANDS if spec.admin}

    assert admin_names == {"estado", "enlaces", "codigo", "tickets"}


def test_admin_keyboard_excludes_start_and_ayuda() -> None:
    """Check that the admin keyboard omits the start and ayuda commands."""
    texts = [
        button.text
        for row in commands.admin_keyboard().keyboard
        for button in row
    ]

    assert "/start" not in texts
    assert "/ayuda" not in texts


def test_admin_keyboard_includes_every_other_command() -> None:
    """Check that the admin keyboard lists all remaining commands."""
    texts = [
        button.text
        for row in commands.admin_keyboard().keyboard
        for button in row
    ]
    expected = [
        f"/{spec.name}"
        for spec in commands.COMMANDS
        if spec.name not in {"start", "ayuda"}
    ]

    assert texts == expected
    assert "/tickets" in texts


def test_admin_keyboard_has_two_buttons_per_row() -> None:
    """Check that the admin keyboard is persistent and uses 2-button rows."""
    markup = commands.admin_keyboard()

    assert markup.is_persistent is True
    assert markup.resize_keyboard is True
    assert all(len(row) <= _KEYBOARD_ROW_SIZE for row in markup.keyboard)
    assert all(len(row) == _KEYBOARD_ROW_SIZE for row in markup.keyboard[:-1])


def test_help_text_reflects_monkeypatched_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check that the help text is generated from COMMANDS at call time."""
    custom = (CommandSpec(name="prueba", description="Comando <nuevo> & más"),)
    monkeypatch.setattr(commands, "COMMANDS", custom)

    text = commands.help_text(admin=False)

    assert "/prueba - Comando &lt;nuevo&gt; &amp; más" in text
    assert "/start" not in text


def test_command_names_follow_telegram_rules() -> None:
    """Check that every registered command name is valid for Telegram."""
    for spec in commands.COMMANDS:
        assert _NAME_PATTERN.fullmatch(spec.name), spec.name
        assert len(spec.description) <= _MAX_DESCRIPTION_LENGTH
