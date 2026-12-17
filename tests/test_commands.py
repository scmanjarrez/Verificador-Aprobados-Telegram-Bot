"""Tests for the command registry, menu, and dynamic help text."""

import re

import pytest

from verificador_bot import commands
from verificador_bot.commands import CommandSpec

_NAME_PATTERN: re.Pattern[str] = re.compile(r"[a-z0-9_]{1,32}")
_MAX_DESCRIPTION_LENGTH: int = 256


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


def test_admin_only_commands_are_estado_enlaces_and_codigo() -> None:
    """Check that the admin-only commands are exactly the expected ones."""
    admin_names = {spec.name for spec in commands.COMMANDS if spec.admin}

    assert admin_names == {"estado", "enlaces", "codigo"}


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
