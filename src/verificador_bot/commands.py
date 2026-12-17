"""Register the bot command menu and the dynamic help text.

COMMANDS is the single source for both the Telegram command menu and the
'/ayuda' message, so adding or removing an entry updates both.
"""

import html
from dataclasses import dataclass

from telegram import BotCommand


@dataclass(slots=True, frozen=True)
class CommandSpec:
    """Describe one bot command shown in the menu and help text.

    Attributes:
        name: Command name without the leading slash.
        description: Spanish description shown next to the command.
        admin: Whether the command is only available to admins.
    """

    name: str
    description: str
    admin: bool = False


COMMANDS: tuple[CommandSpec, ...] = (
    CommandSpec(
        name="start",
        description="Cómo obtener tu acceso al grupo",
    ),
    CommandSpec(
        name="ayuda",
        description="Lista de comandos",
    ),
    CommandSpec(
        name="fuente",
        description="Código fuente del bot",
    ),
    CommandSpec(
        name="offline",
        description="Canjea el código de un admin (sin certificado)",
    ),
    CommandSpec(
        name="estado",
        description="Enlaces generados y usados",
        admin=True,
    ),
    CommandSpec(
        name="enlaces",
        description="Genera el TXT con los enlaces de invitación",
        admin=True,
    ),
    CommandSpec(
        name="codigo",
        description="Genera un código de un solo uso para /offline",
        admin=True,
    ),
)


def bot_commands(*, admin: bool) -> list[BotCommand]:
    """Build the Telegram command menu for a user profile.

    Args:
        admin: Whether to include the admin-only commands.

    Returns:
        The public commands, plus the admin commands when admin is True.
    """
    return [
        BotCommand(command=spec.name, description=spec.description)
        for spec in COMMANDS
        if admin or not spec.admin
    ]


def help_text(*, admin: bool) -> str:
    """Build the HTML help message listing the available commands.

    Args:
        admin: Whether to include the admin-only commands section.

    Returns:
        An HTML message with one line per visible command.
    """
    public = [spec for spec in COMMANDS if not spec.admin]
    lines: list[str] = ["<b>Comandos disponibles</b>"]
    lines.extend(_format_line(spec) for spec in public)
    if admin:
        lines.append("")
        lines.append("<b>Solo admins</b>")
        lines.extend(_format_line(spec) for spec in COMMANDS if spec.admin)
    return "\n".join(lines)


def _format_line(spec: CommandSpec) -> str:
    """Format one command as a help line.

    Args:
        spec: Command whose name and description are rendered.

    Returns:
        A line like '/name - description' with the description escaped.
    """
    return f"/{spec.name} - {html.escape(spec.description)}"
