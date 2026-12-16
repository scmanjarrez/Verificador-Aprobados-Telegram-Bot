"""Tests for the TOML configuration loader."""

from pathlib import Path

import pytest

from verificador_bot.config import Settings, get_settings

_PEPPER: str = "p" * 16
_BOT_ID: str = "123:abc-sample"
_GROUP_ID: int = -1001234567890
_ADMIN_ID: int = 111
_MAX_ATTEMPTS: int = 3
_TTL_SECONDS: int = 3600
_WEBHOOK_DEFAULT_PORT: int = 8080
_WEBHOOK_PORT: int = 9000
_HOOK_SAMPLE: str = "sample-hook-value"
_GRACE_DEFAULT_SECONDS: int = 86400
_GRACE_CUSTOM_SECONDS: int = 60
_CHECK_DEFAULT_SECONDS: int = 600
_CHECK_CUSTOM_SECONDS: int = 5


def _toml(
    *,
    log_level: str = "INFO",
    pepper: str = _PEPPER,
    omit: str | None = None,
) -> str:
    """Build a TOML configuration document for the tests.

    Args:
        log_level: Value written to 'log-level'.
        pepper: Value written to 'pepper'.
        omit: Optional 'key' name left out of the document.

    Returns:
        The TOML text of the configuration.
    """
    lines = [
        "[bot-settings]",
        f'log-level = "{log_level}"',
        "max-attempts = 3",
        "attempts-ttl-seconds = 3600",
        "",
        "[telegram-settings]",
        f'token = "{_BOT_ID}"',
        "admin-ids = [111, 222]",
        "admin-chat-id = 111",
        "group-id = -1001234567890",
        'group-invite-url = "https://t.me/+invite"',
        "",
        "[roster-settings]",
        'convocatoria = "Convocatoria 2026"',
        'path = "docs/aprobados.txt"',
        f'pepper = "{pepper}"',
        "",
        "[paths-settings]",
        'data-dir = "data"',
    ]
    return "\n".join(
        line for line in lines if omit is None or not line.startswith(omit)
    )


def _write(tmp_path: Path, content: str) -> Path:
    """Write a configuration file in the temporary directory.

    Args:
        tmp_path: Pytest temporary directory.
        content: TOML text to store.

    Returns:
        The path of the written configuration file.
    """
    path = tmp_path / "config.toml"
    _ = path.write_text(content, encoding="utf-8")
    return path


def test_valid_config_is_loaded(tmp_path: Path) -> None:
    """Load every value from a complete configuration file."""
    settings = get_settings(_write(tmp_path, _toml()))

    assert isinstance(settings, Settings)
    assert settings.bot_token == _BOT_ID
    assert settings.group_id == _GROUP_ID
    assert settings.admin_chat_id == _ADMIN_ID
    assert settings.admin_ids == (_ADMIN_ID, 222)
    assert settings.group_invite_url == "https://t.me/+invite"
    assert settings.convocatoria == "Convocatoria 2026"
    assert settings.pepper == _PEPPER
    assert settings.roster_path == Path("docs/aprobados.txt")
    assert settings.db_path == Path("data") / "verificador.db"
    assert settings.max_attempts == _MAX_ATTEMPTS
    assert settings.attempts_ttl_seconds == _TTL_SECONDS
    assert settings.log_level == "INFO"


def test_log_level_is_normalized(tmp_path: Path) -> None:
    """Normalize a lower-case log level to upper case."""
    settings = get_settings(_write(tmp_path, _toml(log_level="debug")))

    assert settings.log_level == "DEBUG"


def test_optional_values_fall_back_to_defaults(tmp_path: Path) -> None:
    """Use defaults for optional bot and path settings."""
    content = "\n".join(
        [
            "[bot-settings]",
            "",
            "[telegram-settings]",
            f'token = "{_BOT_ID}"',
            "admin-ids = [111]",
            "admin-chat-id = 111",
            "group-id = -1001",
            'group-invite-url = "https://t.me/+invite"',
            "",
            "[roster-settings]",
            'convocatoria = "Convocatoria"',
            f'pepper = "{_PEPPER}"',
            "",
            "[paths-settings]",
        ]
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.log_level == "INFO"
    assert settings.max_attempts == _MAX_ATTEMPTS
    assert settings.attempts_ttl_seconds == _TTL_SECONDS
    assert settings.roster_path == Path("docs/aprobados.txt")
    assert settings.db_path == Path("data") / "verificador.db"


def test_database_override_is_used(tmp_path: Path) -> None:
    """Use the explicit database path when it is configured."""
    content = _toml() + '\ndatabase = "custom/db.sqlite"\n'

    settings = get_settings(_write(tmp_path, content))

    assert settings.db_path == Path("custom/db.sqlite")


def test_missing_key_names_the_key(tmp_path: Path) -> None:
    """Name the missing TOML key in the raised error."""
    path = _write(tmp_path, _toml(omit="token"))

    with pytest.raises(ValueError, match=r"telegram-settings\.token"):
        _ = get_settings(path)


def test_missing_file_is_reported(tmp_path: Path) -> None:
    """Raise FileNotFoundError when the configuration file is absent."""
    with pytest.raises(FileNotFoundError):
        _ = get_settings(tmp_path / "missing.toml")


def test_short_pepper_is_rejected_without_leaking_it(tmp_path: Path) -> None:
    """Reject a pepper shorter than 16 characters without echoing it."""
    short = "shortpepper"
    path = _write(tmp_path, _toml(pepper=short))

    with pytest.raises(ValueError, match=r"roster-settings\.pepper") as info:
        _ = get_settings(path)

    assert short not in str(info.value)


def test_bad_log_level_is_rejected(tmp_path: Path) -> None:
    """Reject a log level outside the accepted set."""
    path = _write(tmp_path, _toml(log_level="verbose"))

    with pytest.raises(ValueError, match=r"bot-settings\.log-level"):
        _ = get_settings(path)


def test_polling_is_default_without_webhook_keys(tmp_path: Path) -> None:
    """Use polling and webhook defaults when no webhook key is set."""
    settings = get_settings(_write(tmp_path, _toml()))

    assert settings.use_webhooks is False
    assert settings.webhook_url is None
    assert settings.webhook_listen == "127.0.0.1"
    assert settings.webhook_port == _WEBHOOK_DEFAULT_PORT
    assert settings.webhook_url_path == ""
    assert settings.webhook_secret_token is None


def test_clean_service_messages_defaults_to_true(tmp_path: Path) -> None:
    """Enable service message cleanup when the key is absent."""
    settings = get_settings(_write(tmp_path, _toml()))

    assert settings.clean_service_messages is True


def test_clean_service_messages_can_be_disabled(tmp_path: Path) -> None:
    """Disable service message cleanup when set to false."""
    content = _toml().replace(
        "[telegram-settings]",
        "clean-service-messages = false\n\n[telegram-settings]",
        1,
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.clean_service_messages is False


def test_verification_grace_seconds_defaults_to_86400(
    tmp_path: Path,
) -> None:
    """Use 86400 seconds of grace when the key is absent."""
    settings = get_settings(_write(tmp_path, _toml()))

    assert settings.verification_grace_seconds == _GRACE_DEFAULT_SECONDS


def test_verification_grace_seconds_explicit_value_is_loaded(
    tmp_path: Path,
) -> None:
    """Load the grace seconds written in the bot section."""
    line = f"verification-grace-seconds = {_GRACE_CUSTOM_SECONDS}"
    content = _toml().replace(
        "[telegram-settings]",
        f"{line}\n\n[telegram-settings]",
        1,
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.verification_grace_seconds == _GRACE_CUSTOM_SECONDS


@pytest.mark.parametrize("seconds", [0, -1])
def test_verification_grace_seconds_below_one_is_rejected(
    tmp_path: Path,
    seconds: int,
) -> None:
    """Reject grace seconds that are zero or negative."""
    content = _toml().replace(
        "[telegram-settings]",
        f"verification-grace-seconds = {seconds}\n\n[telegram-settings]",
        1,
    )

    with pytest.raises(ValueError, match="verification-grace-seconds"):
        get_settings(_write(tmp_path, content))


def test_verification_check_interval_defaults_to_600(
    tmp_path: Path,
) -> None:
    """Use 600 seconds between checks when the key is absent."""
    settings = get_settings(_write(tmp_path, _toml()))

    assert (
        settings.verification_check_interval_seconds == _CHECK_DEFAULT_SECONDS
    )


def test_verification_check_interval_explicit_value_is_loaded(
    tmp_path: Path,
) -> None:
    """Load the check interval written in the bot section."""
    line = f"verification-check-interval-seconds = {_CHECK_CUSTOM_SECONDS}"
    content = _toml().replace(
        "[telegram-settings]",
        f"{line}\n\n[telegram-settings]",
        1,
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.verification_check_interval_seconds == (
        _CHECK_CUSTOM_SECONDS
    )


@pytest.mark.parametrize("seconds", [0, -1])
def test_verification_check_interval_below_one_is_rejected(
    tmp_path: Path,
    seconds: int,
) -> None:
    """Reject check intervals that are zero or negative."""
    content = _toml().replace(
        "[telegram-settings]",
        f"verification-check-interval-seconds = {seconds}\n\n"
        "[telegram-settings]",
        1,
    )

    with pytest.raises(
        ValueError,
        match="verification-check-interval-seconds",
    ):
        get_settings(_write(tmp_path, content))


def test_webhook_settings_are_loaded(tmp_path: Path) -> None:
    """Load every webhook value when webhooks are enabled."""
    webhook_block = "\n".join(
        [
            "use-webhooks = true",
            'webhook-url = "https://example.com"',
            'webhook-listen = "192.168.0.10"',
            "webhook-port = 9000",
            'webhook-url-path = "/hook"',
            f'webhook-secret-token = "{_HOOK_SAMPLE}"',
            "",
        ]
    )
    content = _toml().replace(
        "[telegram-settings]",
        f"{webhook_block}\n[telegram-settings]",
        1,
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.use_webhooks is True
    assert settings.webhook_url == "https://example.com"
    assert settings.webhook_listen == "192.168.0.10"
    assert settings.webhook_port == _WEBHOOK_PORT
    assert settings.webhook_url_path == "/hook"
    assert settings.webhook_secret_token == _HOOK_SAMPLE


def test_webhook_without_url_is_rejected(tmp_path: Path) -> None:
    """Reject enabled webhooks when 'webhook-url' is missing."""
    content = _toml().replace(
        "[telegram-settings]",
        "use-webhooks = true\n\n[telegram-settings]",
        1,
    )

    with pytest.raises(ValueError, match=r"webhook-url"):
        _ = get_settings(_write(tmp_path, content))


def test_bad_webhook_port_is_rejected(tmp_path: Path) -> None:
    """Reject a webhook port outside the 1-65535 range."""
    content = _toml().replace(
        "[telegram-settings]",
        "webhook-port = 70000\n\n[telegram-settings]",
        1,
    )

    with pytest.raises(ValueError, match=r"bot-settings\.webhook-port"):
        _ = get_settings(_write(tmp_path, content))


def test_negative_admin_chat_id_is_accepted(tmp_path: Path) -> None:
    """Accept a negative supergroup identifier as admin chat id."""
    content = _toml().replace(
        "admin-chat-id = 111",
        "admin-chat-id = -1001234567890",
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.admin_chat_id == _GROUP_ID


def test_zero_admin_chat_id_is_rejected(tmp_path: Path) -> None:
    """Reject a zero admin chat id."""
    content = _toml().replace("admin-chat-id = 111", "admin-chat-id = 0")

    with pytest.raises(ValueError, match=r"telegram-settings\.admin-chat-id"):
        _ = get_settings(_write(tmp_path, content))


_TELETHON_ID: int = 12345
_TELETHON_HASH: str = "sample-api-hash"


def _telethon_block(*lines: str) -> str:
    """Build a 'telethon-settings' section with the given key lines.

    Args:
        *lines: TOML key lines placed under the section header.

    Returns:
        The TOML text of the section.
    """
    return "\n".join(["", "[telethon-settings]", *lines, ""])


def test_telethon_section_is_optional(tmp_path: Path) -> None:
    """Leave Telethon values unset when the section is absent."""
    settings = get_settings(_write(tmp_path, _toml()))

    assert settings.telethon_api_id is None
    assert settings.telethon_api_hash is None
    assert settings.telethon_session_path == Path("data/telethon.session")


def test_telethon_pair_is_loaded(tmp_path: Path) -> None:
    """Load api-id and api-hash when both are present."""
    content = _toml() + _telethon_block(
        f"api-id = {_TELETHON_ID}",
        f'api-hash = "{_TELETHON_HASH}"',
    )

    settings = get_settings(_write(tmp_path, content))

    assert settings.telethon_api_id == _TELETHON_ID
    assert settings.telethon_api_hash == _TELETHON_HASH


def test_telethon_api_id_without_hash_is_rejected(tmp_path: Path) -> None:
    """Reject api-id when api-hash is missing."""
    content = _toml() + _telethon_block(f"api-id = {_TELETHON_ID}")

    with pytest.raises(ValueError, match=r"api-hash is required"):
        _ = get_settings(_write(tmp_path, content))


def test_telethon_api_hash_without_id_is_rejected(tmp_path: Path) -> None:
    """Reject api-hash when api-id is missing."""
    content = _toml() + _telethon_block(f'api-hash = "{_TELETHON_HASH}"')

    with pytest.raises(ValueError, match=r"api-id is required"):
        _ = get_settings(_write(tmp_path, content))


def test_telethon_session_follows_data_dir(tmp_path: Path) -> None:
    """Place the default Telethon session inside the data directory."""
    content = _toml().replace('data-dir = "data"', 'data-dir = "custom"')

    settings = get_settings(_write(tmp_path, content))

    assert settings.telethon_session_path == Path("custom/telethon.session")


def test_telethon_session_override_is_used(tmp_path: Path) -> None:
    """Use the explicit Telethon session path when configured."""
    content = _toml() + _telethon_block('session-path = "sessions/a.session"')

    settings = get_settings(_write(tmp_path, content))

    assert settings.telethon_session_path == Path("sessions/a.session")


def test_negative_admin_id_is_rejected(tmp_path: Path) -> None:
    """Reject a negative admin user identifier."""
    content = _toml().replace("admin-ids = [111, 222]", "admin-ids = [-111]")

    with pytest.raises(ValueError, match=r"telegram-settings\.admin-ids"):
        _ = get_settings(_write(tmp_path, content))
