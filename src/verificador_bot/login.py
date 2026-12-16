"""One-time interactive Telethon login that stores the session file.

Run it with 'python -m verificador_bot.login' from a terminal, since it
prompts for the phone number, login code and 2FA password.
"""

import asyncio
import sys

from verificador_bot.audit import interactive_login
from verificador_bot.config import get_settings

_MISSING_CONFIG: str = "configure [telethon-settings] in config/config.toml"


def main() -> None:
    """Run the interactive Telethon login and report the session path.

    Raises:
        SystemExit: If the Telethon API id or hash is not configured.
    """
    settings = get_settings()
    api_id = settings.telethon_api_id
    api_hash = settings.telethon_api_hash
    if api_id is None or api_hash is None:
        _ = sys.stderr.write(f"{_MISSING_CONFIG}\n")
        raise SystemExit(1)
    asyncio.run(
        interactive_login(api_id, api_hash, settings.telethon_session_path),
    )
    _ = sys.stdout.write(
        f"Sesión guardada en {settings.telethon_session_path}\n"
    )


if __name__ == "__main__":
    main()
