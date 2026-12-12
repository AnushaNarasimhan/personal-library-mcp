"""Configuration loading and validation.

Scopes and limits are read once from a TOML file at startup — see
docs/threat-model.md §5.5 for why scope enforcement happens at server construction
time (server.py) rather than inside each tool call.
"""

import tomllib
from pathlib import Path

from platformdirs import user_config_dir, user_data_dir
from pydantic import BaseModel, Field, PositiveInt

APP_NAME = "library-mcp"


class ScopesConfig(BaseModel):
    """Which tool groups the server registers. False means "never constructed"."""

    library_read: bool = True
    history_read: bool = True
    notes_read: bool = True
    notes_write: bool = False
    library_write: bool = False


class LimitsConfig(BaseModel):
    """Global bounds applied on top of each tool's own per-call limits."""

    max_calls_per_minute: PositiveInt = 60
    max_note_length: PositiveInt = Field(default=5000, le=50_000)


class TelemetryConfig(BaseModel):
    """Optional OpenTelemetry export.

    Off by default. Enabling this is the one way this server makes an outbound
    network call — see docs/threat-model.md §5.4. It is intentionally a separate
    flag from `[scopes]`, not folded into it, so turning it on can never be mistaken
    for a data-access decision.
    """

    enabled: bool = False
    endpoint: str | None = None


class AppConfig(BaseModel):
    """The full, validated configuration for one server process."""

    scopes: ScopesConfig = Field(default_factory=ScopesConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)


def config_dir() -> Path:
    """Platform-appropriate directory for this app's config file."""
    return Path(user_config_dir(APP_NAME))


def data_dir() -> Path:
    """Platform-appropriate directory for this app's SQLite DB and audit log."""
    return Path(user_data_dir(APP_NAME))


def default_config_path() -> Path:
    """Where `load_config` reads from and writes defaults to when no path is given."""
    return config_dir() / "config.toml"


_DEFAULT_CONFIG_TOML = """\
[scopes]
library_read = true
history_read = true
notes_read = true
notes_write = false
library_write = false

[limits]
max_calls_per_minute = 60
max_note_length = 5000

[telemetry]
enabled = false
"""


def load_config(path: Path | None = None) -> AppConfig:
    """Load the app config, writing and returning the default config if missing.

    Args:
        path: Config file location. Defaults to the platform config directory.

    Returns:
        A validated AppConfig.

    Raises:
        tomllib.TOMLDecodeError: If the file exists but isn't valid TOML.
        pydantic.ValidationError: If the file's values don't match the schema above.
    """
    resolved_path = path if path is not None else default_config_path()
    if not resolved_path.exists():
        resolved_path.parent.mkdir(parents=True, exist_ok=True)
        resolved_path.write_text(_DEFAULT_CONFIG_TOML)
        return AppConfig()

    with resolved_path.open("rb") as config_file:
        raw = tomllib.load(config_file)
    return AppConfig.model_validate(raw)
