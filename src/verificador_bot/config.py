"""Load and validate the application settings from the TOML file."""

import tomllib
from pathlib import Path
from typing import Annotated, ClassVar, Final, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PositiveInt,
    ValidationError,
    model_validator,
)

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
"""Logging levels accepted in the TOML configuration."""

DEFAULT_CONFIG_PATH: Final[Path] = Path("config/config.toml")
"""Default location of the TOML configuration file."""

_PEPPER_MIN_LENGTH: Final[int] = 16
"""Minimum number of characters accepted for the pepper secret."""


def _upper(value: object) -> object:
    """Return the upper-case version of a string value.

    Args:
        value: The raw value read from the configuration.

    Returns:
        The upper-case string, or the unchanged value when not a string.
    """
    return value.upper() if isinstance(value, str) else value


def _reject_zero(value: int) -> int:
    """Reject a zero Telegram chat identifier.

    Args:
        value: The chat identifier read from the configuration.

    Returns:
        The unchanged chat identifier.

    Raises:
        ValueError: If the identifier is zero.
    """
    if value == 0:
        msg = "must not be zero"
        raise ValueError(msg)
    return value


def _to_kebab(name: str) -> str:
    """Convert a snake_case attribute name to a kebab-case TOML key.

    Args:
        name: The snake_case Python attribute name.

    Returns:
        The kebab-case key used in the TOML file.
    """
    return name.replace("_", "-")


_SECTION_CONFIG: Final[ConfigDict] = ConfigDict(
    frozen=True,
    alias_generator=_to_kebab,
    populate_by_name=True,
)
"""Shared Pydantic config for TOML sections with kebab-case aliases."""


class BotSection(BaseModel):
    """Bot behaviour settings read from the 'bot-settings' section.

    Attributes:
        log_level: Logging verbosity, normalized to upper case.
        max_attempts: Maximum verification attempts allowed per user.
        attempts_ttl_seconds: Seconds before failed attempts expire.
        use_webhooks: Whether updates are received through webhooks.
        webhook_url: Public base URL; 'webhook_url_path' is appended to it
            to build the URL registered as the Telegram webhook.
        webhook_listen: Local address the webhook server binds to.
        webhook_port: Local port the webhook server listens on.
        webhook_url_path: URL path served by the webhook server.
        webhook_secret_token: Optional secret token checked on webhooks.
        clean_service_messages: Whether group service messages are deleted.
        verification_grace_seconds: Seconds a user has to verify after being
            warned, at least 1.
        verification_check_interval_seconds: Seconds between checks of the
            users pending verification, at least 1.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    log_level: Annotated[LogLevel, BeforeValidator(_upper)] = Field(
        default="INFO",
        description="Logging verbosity, normalized to upper case.",
    )
    max_attempts: PositiveInt = Field(
        default=3,
        description="Maximum verification attempts allowed per user.",
    )
    attempts_ttl_seconds: PositiveInt = Field(
        default=3600,
        description="Seconds before failed attempts expire.",
    )
    use_webhooks: bool = Field(
        default=False,
        description="Whether updates are received through webhooks.",
    )
    webhook_url: str | None = Field(
        default=None,
        description=(
            "Public base URL; the webhook URL path is appended to it to"
            " build the URL registered as the Telegram webhook."
        ),
    )
    webhook_listen: str = Field(
        default="127.0.0.1",
        description="Local address the webhook server binds to.",
    )
    webhook_port: int = Field(
        default=8080,
        ge=1,
        le=65535,
        description="Local port the webhook server listens on.",
    )
    webhook_url_path: str = Field(
        default="",
        description="URL path served by the webhook server.",
    )
    webhook_secret_token: str | None = Field(
        default=None,
        description="Optional secret token checked on incoming webhooks.",
    )
    clean_service_messages: bool = Field(
        default=True,
        description="Whether group service messages are deleted.",
    )
    verification_grace_seconds: PositiveInt = Field(
        default=86400,
        description="Seconds a user has to verify after being warned.",
    )
    verification_check_interval_seconds: PositiveInt = Field(
        default=600,
        description="Seconds between checks of users pending verification.",
    )

    @model_validator(mode="after")
    def _check_webhook_url(self) -> Self:
        """Require a non-empty webhook URL when webhooks are enabled.

        Returns:
            The validated section instance.

        Raises:
            ValueError: If webhooks are enabled and the URL is missing.
        """
        if self.use_webhooks and not (self.webhook_url or "").strip():
            msg = "webhook-url must be set when use-webhooks is enabled"
            raise ValueError(msg)
        return self


class TelegramSection(BaseModel):
    """Telegram settings read from the 'telegram-settings' section.

    Attributes:
        token: Telegram bot API token.
        admin_ids: Telegram user identifiers with admin privileges.
        admin_chat_id: Telegram chat identifier of the administrator.
        group_id: Telegram group chat identifier to monitor.
        group_invite_url: Invite link of the group shown to users.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    token: str = Field(description="Telegram bot API token.")
    admin_ids: list[PositiveInt] = Field(
        description="Telegram user identifiers with admin privileges.",
    )
    admin_chat_id: Annotated[int, AfterValidator(_reject_zero)] = Field(
        description="Telegram chat identifier of the administrator.",
    )
    group_id: Annotated[int, AfterValidator(_reject_zero)] = Field(
        description="Telegram group chat identifier to monitor.",
    )
    group_invite_url: str = Field(
        description="Invite link of the group shown to users.",
    )


class RosterSection(BaseModel):
    """Roster settings read from the 'roster-settings' section.

    Attributes:
        convocatoria: Call name shown in the messages sent to users.
        path: Path to the TXT roster of approved names.
        pepper: Secret string mixed into hashes, at least 16 characters.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    convocatoria: str = Field(
        description="Call name shown in the messages sent to users.",
    )
    path: Path = Field(
        default=Path("docs/aprobados.txt"),
        description="Path to the TXT roster of approved names.",
    )
    pepper: str = Field(
        min_length=_PEPPER_MIN_LENGTH,
        description="Secret string mixed into hashes, at least 16 characters.",
    )


class PathsSection(BaseModel):
    """Filesystem locations read from the 'paths-settings' section.

    Attributes:
        data_dir: Directory holding the generated data files.
        database: Optional override of the SQLite database file.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    data_dir: Path = Field(
        default=Path("data"),
        description="Directory holding the generated data files.",
    )
    database: Path | None = Field(
        default=None,
        description=(
            "Optional SQLite database file override. Defaults to"
            " 'verificador.db' inside 'data-dir' when unset."
        ),
    )


class TelethonSection(BaseModel):
    """Telethon settings read from the optional 'telethon-settings' section.

    Attributes:
        api_id: Telegram application identifier, needed by 'audit'.
        api_hash: Telegram application hash, needed by 'audit'.
        session_path: Optional Telethon session file override.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    api_id: PositiveInt | None = Field(
        default=None,
        description="Telegram application identifier, needed by 'audit'.",
    )
    api_hash: str | None = Field(
        default=None,
        min_length=1,
        description="Telegram application hash, needed by 'audit'.",
    )
    session_path: Path | None = Field(
        default=None,
        description=(
            "Optional Telethon session file override. Defaults to"
            " 'telethon.session' inside 'data-dir' when unset."
        ),
    )

    @model_validator(mode="after")
    def _check_api_pair(self) -> Self:
        """Require api-id and api-hash to be set together.

        Returns:
            The validated section instance.

        Raises:
            ValueError: If only one of api-id or api-hash is set.
        """
        if (self.api_id is None) != (self.api_hash is None):
            missing = "api-hash" if self.api_id is not None else "api-id"
            msg = f"{missing} is required when the other key is set"
            raise ValueError(msg)
        return self


class TomlConfig(BaseModel):
    """Raw TOML document layout, one model per kebab-case section.

    Attributes:
        bot_settings: Bot behaviour settings.
        telegram_settings: Telegram settings.
        roster_settings: Roster and secret settings.
        paths_settings: Filesystem locations.
        telethon_settings: Optional Telethon settings for 'audit'.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    bot_settings: BotSection = Field(
        description="Bot behaviour settings, read from 'bot-settings'.",
    )
    telegram_settings: TelegramSection = Field(
        description="Telegram settings, read from 'telegram-settings'.",
    )
    roster_settings: RosterSection = Field(
        description="Roster settings, read from 'roster-settings'.",
    )
    paths_settings: PathsSection = Field(
        description="Filesystem locations, read from 'paths-settings'.",
    )
    telethon_settings: TelethonSection | None = Field(
        default=None,
        description=(
            "Optional Telethon settings, read from 'telethon-settings'."
        ),
    )


class Settings(BaseModel):
    """Flat bot configuration used by the application modules.

    Attributes:
        bot_token: Telegram bot API token.
        group_id: Telegram group chat identifier to monitor.
        admin_chat_id: Telegram chat identifier of the administrator.
        admin_ids: Telegram user identifiers with admin privileges.
        group_invite_url: Invite link of the group shown to users.
        convocatoria: Call name shown in the messages sent to users.
        pepper: Secret string mixed into hashes, at least 16 characters.
        roster_path: Path to the TXT roster of approved names.
        db_path: Path to the SQLite database file.
        max_attempts: Maximum verification attempts allowed per user.
        attempts_ttl_seconds: Seconds before failed attempts expire.
        log_level: Logging verbosity, normalized to upper case.
        use_webhooks: Whether updates are received through webhooks.
        webhook_url: Public base URL of the webhook, or None when unset.
        webhook_listen: Local address the webhook server binds to.
        webhook_port: Local port the webhook server listens on.
        webhook_url_path: URL path served by the webhook server.
        webhook_secret_token: Optional secret token checked on webhooks.
        clean_service_messages: Whether group service messages are deleted.
        telethon_api_id: Telegram application identifier, or None when unset.
        telethon_api_hash: Telegram application hash, or None when unset.
        telethon_session_path: Path to the Telethon session file.
        verification_grace_seconds: Seconds a user has to verify after being
            warned, at least 1.
        verification_check_interval_seconds: Seconds between checks of the
            users pending verification, at least 1.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    bot_token: str = Field(description="Telegram bot API token.")
    group_id: int = Field(
        description="Telegram group chat identifier to monitor.",
    )
    admin_chat_id: int = Field(
        description="Telegram chat identifier of the administrator.",
    )
    admin_ids: tuple[int, ...] = Field(
        description="Telegram user identifiers with admin privileges.",
    )
    group_invite_url: str = Field(
        description="Invite link of the group shown to users.",
    )
    convocatoria: str = Field(
        description="Call name shown in the messages sent to users.",
    )
    pepper: str = Field(
        min_length=_PEPPER_MIN_LENGTH,
        description="Secret string mixed into hashes, at least 16 characters.",
    )
    roster_path: Path = Field(
        description="Path to the TXT roster of approved names.",
    )
    db_path: Path = Field(description="Path to the SQLite database file.")
    max_attempts: PositiveInt = Field(
        description="Maximum verification attempts allowed per user.",
    )
    attempts_ttl_seconds: PositiveInt = Field(
        description="Seconds before failed attempts expire.",
    )
    log_level: LogLevel = Field(
        description="Logging verbosity, normalized to upper case.",
    )
    use_webhooks: bool = Field(
        default=False,
        description="Whether updates are received through webhooks.",
    )
    webhook_url: str | None = Field(
        default=None,
        description="Public base URL of the webhook, or None when unset.",
    )
    webhook_listen: str = Field(
        default="127.0.0.1",
        description="Local address the webhook server binds to.",
    )
    webhook_port: int = Field(
        default=8080,
        ge=1,
        le=65535,
        description="Local port the webhook server listens on.",
    )
    webhook_url_path: str = Field(
        default="",
        description="URL path served by the webhook server.",
    )
    webhook_secret_token: str | None = Field(
        default=None,
        description="Optional secret token checked on incoming webhooks.",
    )
    clean_service_messages: bool = Field(
        default=True,
        description="Whether group service messages are deleted.",
    )
    telethon_api_id: int | None = Field(
        default=None,
        description="Telegram application identifier, or None when unset.",
    )
    telethon_api_hash: str | None = Field(
        default=None,
        description="Telegram application hash, or None when unset.",
    )
    telethon_session_path: Path = Field(
        default=Path("data/telethon.session"),
        description="Path to the Telethon session file.",
    )
    verification_grace_seconds: int = Field(
        default=86400,
        ge=1,
        description="Seconds a user has to verify after being warned.",
    )
    verification_check_interval_seconds: int = Field(
        default=600,
        ge=1,
        description="Seconds between checks of users pending verification.",
    )


def _read_toml(path: Path) -> dict[str, object]:
    """Read the raw TOML document from disk.

    Args:
        path: Location of the TOML configuration file.

    Returns:
        The parsed TOML document as a dictionary.

    Raises:
        FileNotFoundError: If the configuration file does not exist.
    """
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError as err:
        msg = f"configuration file not found: {path}"
        raise FileNotFoundError(msg) from err


def _describe(err: ValidationError) -> str:
    """Summarize validation errors without echoing the offending values.

    Args:
        err: The Pydantic validation error raised for the TOML document.

    Returns:
        One line per error with the TOML key path and the reason.
    """
    return "; ".join(
        f"{'.'.join(str(part) for part in detail['loc'])}: {detail['msg']}"
        for detail in err.errors(include_input=False, include_url=False)
    )


def get_settings(path: Path = DEFAULT_CONFIG_PATH) -> Settings:
    """Build and return the application settings from the TOML file.

    Args:
        path: Location of the TOML configuration file.

    Returns:
        The validated application settings.

    Raises:
        FileNotFoundError: If the configuration file does not exist.
        ValueError: If a section or key is missing or has an invalid value.
    """
    raw = _read_toml(path)
    try:
        config = TomlConfig.model_validate(raw)
    except ValidationError as err:
        # 'from None' keeps the secret-bearing input out of the traceback.
        msg = f"invalid configuration in {path}: {_describe(err)}"
        raise ValueError(msg) from None

    telegram = config.telegram_settings
    roster = config.roster_settings
    paths = config.paths_settings
    bot = config.bot_settings
    telethon = config.telethon_settings or TelethonSection()
    database = paths.database or paths.data_dir / "verificador.db"
    session = telethon.session_path or paths.data_dir / "telethon.session"
    return Settings(
        telethon_api_id=telethon.api_id,
        telethon_api_hash=telethon.api_hash,
        telethon_session_path=session,
        bot_token=telegram.token,
        group_id=telegram.group_id,
        admin_chat_id=telegram.admin_chat_id,
        admin_ids=tuple(telegram.admin_ids),
        group_invite_url=telegram.group_invite_url,
        convocatoria=roster.convocatoria,
        pepper=roster.pepper,
        roster_path=roster.path,
        db_path=database,
        max_attempts=bot.max_attempts,
        attempts_ttl_seconds=bot.attempts_ttl_seconds,
        log_level=bot.log_level,
        use_webhooks=bot.use_webhooks,
        webhook_url=bot.webhook_url,
        webhook_listen=bot.webhook_listen,
        webhook_port=bot.webhook_port,
        webhook_url_path=bot.webhook_url_path,
        webhook_secret_token=bot.webhook_secret_token,
        clean_service_messages=bot.clean_service_messages,
        verification_grace_seconds=bot.verification_grace_seconds,
        verification_check_interval_seconds=(
            bot.verification_check_interval_seconds
        ),
    )
