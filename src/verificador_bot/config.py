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

_CODE_KEY_MIN_LENGTH: Final[int] = 32
"""Minimum number of characters accepted for the offline code key."""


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
        use_webhooks: Whether updates are received through webhooks.
        webhook_url: Public base URL; 'webhook_url_path' is appended to it
            to build the URL registered as the Telegram webhook.
        webhook_listen: Local address the webhook server binds to.
        webhook_port: Local port the webhook server listens on.
        webhook_url_path: URL path served by the webhook server.
        webhook_secret_token: Optional secret token checked on webhooks.
        clean_service_messages: Whether group service messages are deleted.
        verification_url: Verification web URL shown by the /start command.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    log_level: Annotated[LogLevel, BeforeValidator(_upper)] = Field(
        default="INFO",
        description="Logging verbosity, normalized to upper case.",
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
    verification_url: str = Field(
        default="",
        description="Verification web URL shown by the /start command.",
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
        group_id: Telegram group chat identifier to monitor.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    token: str = Field(description="Telegram bot API token.")
    admin_ids: list[PositiveInt] = Field(
        description="Telegram user identifiers with admin privileges.",
    )
    group_id: Annotated[int, AfterValidator(_reject_zero)] = Field(
        description="Telegram group chat identifier to monitor.",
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


class OfflineSection(BaseModel):
    """Offline verification settings from the 'offline-settings' section.

    Attributes:
        web_url: URL of the offline web, empty when the method is disabled.
        code_key: Secret shared with the offline web, at least 32 characters.
        code_ttl_seconds: Validity period of an offline code in seconds.
    """

    model_config: ClassVar[ConfigDict] = _SECTION_CONFIG

    web_url: str = Field(
        default="",
        description="URL of the offline web; empty disables the method.",
    )
    code_key: str = Field(
        default="",
        description="Secret shared with the offline web, at least 32 chars.",
    )
    code_ttl_seconds: PositiveInt = Field(
        default=86400,
        description="Validity period of an offline code in seconds.",
    )

    @model_validator(mode="after")
    def _check_code_key(self) -> Self:
        """Require a long enough code key when the offline web is set.

        Returns:
            The validated section instance.

        Raises:
            ValueError: If the web URL is set and the code key is too short.
        """
        if self.web_url.strip() and len(self.code_key) < _CODE_KEY_MIN_LENGTH:
            msg = "code-key must have at least 32 characters"
            raise ValueError(msg)
        return self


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


class TomlConfig(BaseModel):
    """Raw TOML document layout, one model per kebab-case section.

    Attributes:
        bot_settings: Bot behaviour settings.
        telegram_settings: Telegram settings.
        roster_settings: Roster and secret settings.
        paths_settings: Filesystem locations.
        offline_settings: Offline verification settings, optional.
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
    offline_settings: OfflineSection = Field(
        default_factory=OfflineSection,
        description=(
            "Offline verification settings, read from 'offline-settings'."
        ),
    )


class Settings(BaseModel):
    """Flat bot configuration used by the application modules.

    Attributes:
        bot_token: Telegram bot API token.
        group_id: Telegram group chat identifier to monitor.
        admin_ids: Telegram user identifiers with admin privileges.
        convocatoria: Call name shown in the messages sent to users.
        pepper: Secret string mixed into hashes, at least 16 characters.
        roster_path: Path to the TXT roster of approved names.
        db_path: Path to the SQLite database file.
        log_level: Logging verbosity, normalized to upper case.
        use_webhooks: Whether updates are received through webhooks.
        webhook_url: Public base URL of the webhook, or None when unset.
        webhook_listen: Local address the webhook server binds to.
        webhook_port: Local port the webhook server listens on.
        webhook_url_path: URL path served by the webhook server.
        webhook_secret_token: Optional secret token checked on webhooks.
        clean_service_messages: Whether group service messages are deleted.
        verification_url: Verification web URL shown by the /start command.
        offline_web_url: Offline web URL, empty when the method is disabled.
        offline_code_key: Secret shared with the offline web.
        offline_code_ttl_seconds: Validity period of an offline code.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    bot_token: str = Field(description="Telegram bot API token.")
    group_id: int = Field(
        description="Telegram group chat identifier to monitor.",
    )
    admin_ids: tuple[int, ...] = Field(
        description="Telegram user identifiers with admin privileges.",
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
    verification_url: str = Field(
        default="",
        description="Verification web URL shown by the /start command.",
    )
    offline_web_url: str = Field(
        default="",
        description="Offline web URL, empty when the method is disabled.",
    )
    offline_code_key: str = Field(
        default="",
        description="Secret shared with the offline web.",
    )
    offline_code_ttl_seconds: int = Field(
        default=86400,
        description="Validity period of an offline code in seconds.",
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
    offline = config.offline_settings
    database = paths.database or paths.data_dir / "verificador.db"
    return Settings(
        bot_token=telegram.token,
        group_id=telegram.group_id,
        admin_ids=tuple(telegram.admin_ids),
        convocatoria=roster.convocatoria,
        pepper=roster.pepper,
        roster_path=roster.path,
        db_path=database,
        log_level=bot.log_level,
        use_webhooks=bot.use_webhooks,
        webhook_url=bot.webhook_url,
        webhook_listen=bot.webhook_listen,
        webhook_port=bot.webhook_port,
        webhook_url_path=bot.webhook_url_path,
        webhook_secret_token=bot.webhook_secret_token,
        clean_service_messages=bot.clean_service_messages,
        verification_url=bot.verification_url,
        offline_web_url=offline.web_url,
        offline_code_key=offline.code_key,
        offline_code_ttl_seconds=offline.code_ttl_seconds,
    )
